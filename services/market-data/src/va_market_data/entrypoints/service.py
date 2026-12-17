"""market-data als eigener Service (P5.1a): ``python -m va_market_data``.

Baut die Adapter aus den eigenen Settings (Datenbank, iShares/Deka/CSV oder Replay, Yahoo) und
haengt den Handler fuer ``screening.run.requested`` an den ``ReliableBus``. Der Batch und der
Worker nutzen dieselben Funktionen (``src/composition.py``). Seit D2.1 beantwortet der Dienst
Suche und Aufloesung von Wertpapieren per Request/Reply (``rpc``), seit F3.2b auch die Wertlinie
eines Titels. Seit D3.3 uebernimmt er die Abdeckung von portfolio (``portfolio.coverage.changed``),
nur im echten Abruf.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from functools import cached_property, partial
from typing import TYPE_CHECKING, Any

from va_platform.messaging import ReliableBus
from va_platform.service import rpc_key, service_main

from ..adapters.bundesbank import BundesbankPrices
from ..adapters.csv_universe import load_fallback
from ..adapters.deka import DekaSource
from ..adapters.eqs import EqsNews, ImapAccess
from ..adapters.firds import FirdsSource
from ..adapters.gdelt import GdeltNews
from ..adapters.ishares import IsharesFunds, IsharesSource
from ..adapters.openfigi import OpenFigiLookup, resolve_isins_openfigi
from ..adapters.postgres.etf import PostgresEtfStore
from ..adapters.postgres.models import MarketDataInbox, MarketDataOutbox
from ..adapters.postgres.news import PostgresNewsStore
from ..adapters.postgres.prices import PostgresPriceStore
from ..adapters.postgres.securities import PostgresSecurityCatalog
from ..adapters.postgres.store import PostgresSnapshotStore
from ..adapters.postgres.value_inputs import PostgresValueInputs
from ..adapters.replay import PROVIDER as REPLAY_PROVIDER
from ..adapters.replay import ReplayFundamentals, load_replay_rows, replay_universe
from ..adapters.yahoo import (
    PROVIDER,
    FetcherConfig,
    YahooFundamentals,
    YahooFunds,
    YahooNews,
    YahooPrices,
    YahooTextSearch,
    provider_version,
)
from ..application.coverage import (
    CoverageUpdate,
    CoverageWriter,
    Fetched,
    fetch_added,
    follow_portfolio,
)
from ..application.fetch import fetch_all
from ..application.news import NEWS_LOOKBACK, NewsCollection, NewsProvider, collect_news
from ..application.prices import (
    PricesResult,
    collect_bond_prices,
    collect_prices,
    with_bonds,
)
from ..application.securities import RefreshResult, SecurityService, refresh_securities
from ..application.universe import load_universe as load_universe_chain
from ..application.value_history import ValueHistoryService
from ..domain.universe import UniverseConfig
from . import rpc
from .handlers import (
    CoverageChangedHandler,
    NewsRequestedHandler,
    PricesRequestedHandler,
    RunRequestedHandler,
)
from .settings import MarketDataSettings

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

    import pandas as pd
    from sqlalchemy import Engine

    from va_platform.bus import EventBus
    from va_platform.nats import NatsBus
    from va_platform.signing import RpcKey

    from ..application.coverage import CoverageStore
    from ..application.ports import Fetch, FundamentalsProvider, SnapshotStore
    from ..domain.coverage import CoverageItem
    from ..domain.fundamentals import Fundamentals
    from ..domain.history import HistoryState
    from ..domain.universe import Ticker, Universe


@dataclass(frozen=True)
class MarketDataAdapters:
    store: SnapshotStore
    load_universe: Callable[[], Universe]
    fetch: Fetch
    # D2.2: Abdeckung im Wochenlauf; ohne (Replay, Tests) nur das Referenzuniversum
    coverage: CoverageStore | None = None
    # D2.3: Tageskurse fuer einen Handelstag; ohne (Replay, Tests) keine Antwort auf
    # marketdata.prices.requested
    prices: Callable[[date], PricesResult] | None = None
    # D2.4: Stammdaten und ETF-Daten der Abdeckung im Wochenlauf; ohne kein
    # marketdata.securities.updated
    securities: Callable[[], RefreshResult] | None = None
    # D3.3: Abdeckung von portfolio uebernehmen, Stammdaten neuer Wertpapiere; ohne (Replay,
    # Batch, Tests) kein Handler fuer portfolio.coverage.changed
    follow_coverage: Callable[[Sequence[str], datetime], CoverageUpdate] | None = None
    refresh_items: Callable[[Sequence[CoverageItem]], RefreshResult] | None = None
    # D4.6: Kennzahlen neu abgedeckter Aktien sofort; ohne wartet die Einordnung auf den Wochenlauf
    fetch_added: Callable[[Sequence[CoverageItem]], Fetched] | None = None
    # D6.3: News der Abdeckung; ohne (Replay, Batch, Tests) keine Antwort auf
    # marketdata.news.requested
    news: Callable[[], NewsCollection] | None = None


def live_universe(
    fallback_csv: Path,
    cfg: UniverseConfig | None = None,
    *,
    force_fallback: bool = False,
    today: date | None = None,
) -> Universe:
    """DAX + MDAX aus der ersten gueltigen Quelle: iShares -> Deka -> Fallback-CSV."""
    return load_universe_chain(
        [IsharesSource(), DekaSource(resolver=resolve_isins_openfigi)],
        load_fallback(fallback_csv),
        cfg or UniverseConfig(),
        today or date.today(),
        force_fallback=force_fallback,
    )


class _ReplayFile:
    """Eine Replay-Fixture als Quelle (U5). Gelesen erst im Lauf: Ein Fehler in der Datei
    laesst dann den Lauf scheitern, statt wie eine ausgefallene Datenbank auszusehen."""

    def __init__(self, path: Path, fallback_csv: Path) -> None:
        self._path = path
        self._fallback_csv = fallback_csv

    @cached_property
    def _rows(self) -> list[dict[str, Any]]:
        return load_replay_rows(self._path)

    def universe(self) -> Universe:
        return replay_universe(self._rows, load_fallback(self._fallback_csv))

    def fundamentals(self) -> FundamentalsProvider:
        return ReplayFundamentals(self._rows)


def build_adapters(
    settings: MarketDataSettings, engine: Engine, *, fallback_csv: Path | None = None
) -> MarketDataAdapters:
    """Die echten Adapter; mit ``REPLAY_SOURCE`` (U5) kommen Universum und Daten aus der Datei."""
    csv = fallback_csv or settings.fallback_csv
    fetcher = FetcherConfig(default_tax_rate=settings.default_tax_rate)
    universe: Callable[[], Universe]
    if settings.replay_source is None:
        provider_name, version = PROVIDER, provider_version()
        universe, sleep_between = partial(live_universe, csv), fetcher.sleep_between
        provider: Callable[[], FundamentalsProvider] = partial(YahooFundamentals, fetcher)
    else:
        replay = _ReplayFile(settings.replay_source, csv)
        provider_name, version = REPLAY_PROVIDER, settings.replay_source.name
        universe, sleep_between = replay.universe, 0.0
        provider = replay.fundamentals

    def fetch(
        tickers: list[Ticker],
        *,
        on_result: Callable[[Fundamentals], None],
        history: Mapping[str, HistoryState],
    ) -> pd.DataFrame:
        return fetch_all(
            tickers,
            provider(),
            sleep_between=sleep_between,
            on_result=on_result,
            history=history,
        )

    store = PostgresSnapshotStore(engine, provider=provider_name, provider_version=version)
    live = settings.replay_source is None
    return MarketDataAdapters(
        store=store,
        load_universe=universe,
        fetch=fetch,
        # Eine Replay-Datei kennt nur das Universum: Abdeckung, Tageskurse und Stammdaten nur im
        # echten Abruf
        coverage=store if live else None,
        prices=daily_prices(store, PostgresPriceStore(engine)) if live else None,
        securities=master_data(store, engine) if live else None,
        follow_coverage=portfolio_coverage(store, engine) if live else None,
        refresh_items=refresh_items(engine) if live else None,
        fetch_added=partial(fetch_added, store=store, fetch=fetch) if live else None,
        news=(
            news_collection(engine, gdelt=settings.news_gdelt, eqs=settings.eqs_access())
            if live
            else None
        ),
    )


def news_providers(*, gdelt: bool = True, eqs: ImapAccess | None = None) -> list[NewsProvider]:
    """Die Quellen der News in ihrer Reihenfolge: yfinance, seit D6.7 die EQS-Alarme im eigenen
    Postfach (nur mit Zugang, ``EQS_IMAP_*``), zuletzt GDELT als Ersatzquelle (D6.6)."""
    providers: list[NewsProvider] = [YahooNews()]
    if eqs is not None:
        providers.append(EqsNews(eqs))
    if gdelt:
        providers.append(GdeltNews())
    return providers


def news_collection(
    engine: Engine, *, gdelt: bool = True, eqs: ImapAccess | None = None
) -> Callable[[], NewsCollection]:
    """D6.3: alle Quellen der News ueber die Abdeckung, die letzten 7 Tage (``news_providers``)."""
    store = PostgresNewsStore(engine)
    providers = news_providers(gdelt=gdelt, eqs=eqs)

    def collect() -> NewsCollection:
        now = datetime.now(UTC)
        return collect_news(
            store, providers, since=now - NEWS_LOOKBACK, now=lambda: datetime.now(UTC)
        )

    return collect


def refresh_items(engine: Engine) -> Callable[[Sequence[CoverageItem]], RefreshResult]:
    """Stammdaten und ETF-Daten dieser Wertpapiere (D2.4): ESMA FIRDS, iShares, dann yfinance.

    Je Aufruf eine neue Fondsliste von iShares (``IsharesFunds`` liest sie einmal je Instanz).
    """

    def refresh(items: Sequence[CoverageItem]) -> RefreshResult:
        return refresh_securities(
            items,
            catalog=PostgresSecurityCatalog(engine),
            master=FirdsSource(),
            etf_sources=[IsharesFunds(), YahooFunds()],
            compositions=PostgresEtfStore(engine),
        )

    return refresh


def master_data(coverage: CoverageStore, engine: Engine) -> Callable[[], RefreshResult]:
    """Stammdaten und ETF-Daten der ganzen Abdeckung im Wochenlauf (D2.4)."""
    refresh = refresh_items(engine)
    return lambda: refresh(coverage.coverage())


def portfolio_coverage(
    store: CoverageWriter, engine: Engine
) -> Callable[[Sequence[str], datetime], CoverageUpdate]:
    """D3.3: die Menge von portfolio uebernehmen; neue ISINs aus den eigenen Wertpapieren, sonst
    ueber ESMA FIRDS und OpenFIGI (wie die Aufloesung per Request/Reply)."""
    catalog = PostgresSecurityCatalog(engine)
    resolver = securities(engine)

    def follow(isins: Sequence[str], as_of: datetime) -> CoverageUpdate:
        return follow_portfolio(
            isins, as_of=as_of, store=store, known=catalog.get, resolve=resolver.resolve
        )

    return follow


def daily_prices(
    coverage: CoverageStore, store: PostgresPriceStore
) -> Callable[[date], PricesResult]:
    """Tageskurse der Abdeckung fuer einen Handelstag (D2.3) ueber yfinance, seit D2.5 dazu die
    Bundesanleihen aus der Liste der Bundesbank."""
    yahoo = YahooPrices()
    bundesbank = BundesbankPrices()

    def collect(trade_date: date) -> PricesResult:
        items = coverage.coverage()
        prices = collect_prices(
            items,
            store=store,
            quotes=yahoo.latest_closes,
            currency_of=yahoo.currency,
            rate_to_eur=yahoo.rate_to_eur,
            trade_date=trade_date,
        )
        bonds = collect_bond_prices(
            items, store=store, quotes=bundesbank.closes, trade_date=trade_date
        )
        return with_bonds(prices, bonds)

    return collect


def wire(bus: EventBus, adapters: MarketDataAdapters, settings: MarketDataSettings) -> None:
    RunRequestedHandler(
        bus,
        load_universe=adapters.load_universe,
        store=adapters.store,
        fetch=adapters.fetch,
        coverage=adapters.coverage,
        securities=adapters.securities,
        dax_only=settings.universe == "DAX_ONLY",
    ).subscribe()
    if adapters.prices is not None:
        PricesRequestedHandler(bus, collect=adapters.prices).subscribe()
    if adapters.news is not None:
        NewsRequestedHandler(bus, collect=adapters.news).subscribe()
    if adapters.follow_coverage is not None:
        CoverageChangedHandler(
            bus,
            follow=adapters.follow_coverage,
            refresh=adapters.refresh_items,
            fetch_added=adapters.fetch_added,
        ).subscribe()


def reliable(bus: EventBus, engine: Engine, settings: MarketDataSettings) -> EventBus:
    """Jedes Event einmal, Folge-Events ueber die Outbox (P4.3b)."""
    max_age = timedelta(minutes=settings.run_timeout_minutes)
    return ReliableBus(bus, engine, inbox=MarketDataInbox, outbox=MarketDataOutbox, max_age=max_age)


QUEUE = "market-data"  # Queue-Gruppe fuer Request/Reply (D2.1)


def securities(engine: Engine) -> SecurityService:
    """Suche und Aufloesung (D2.1): eigene Wertpapiere, OpenFIGI, Yahoo, ESMA FIRDS."""
    return SecurityService(
        catalog=PostgresSecurityCatalog(engine),
        lookup=OpenFigiLookup(),
        text=YahooTextSearch(),
        master=FirdsSource(),
        compositions=PostgresEtfStore(engine),  # D2.4: ETFs mit gespeicherter Zusammensetzung
    )


def value_histories(engine: Engine) -> ValueHistoryService:
    """Wertlinie eines Titels (F3.2b) aus Abschluessen und Kursen im Schema ``market_data``."""
    return ValueHistoryService(PostgresValueInputs(engine))


def serve(
    bus: NatsBus, service: rpc.Securities, values: rpc.ValueHistories, *, key: RpcKey
) -> None:
    """Request/Reply von market-data, seit D10.1 nur mit Signatur (``MARKET_DATA_RPC_KEY``)."""
    for spec, handler in rpc.handlers(service, values).items():
        bus.serve(spec, handler, queue=QUEUE, key=key)


def setup(
    bus: NatsBus,
    engine: Engine,
    *,
    settings: MarketDataSettings,
    adapters: MarketDataAdapters | None = None,
    securities_service: rpc.Securities | None = None,
    value_service: rpc.ValueHistories | None = None,
) -> None:
    key = rpc_key(settings)  # D10.1: zuerst, ohne Schluessel wird nichts verdrahtet
    wire(reliable(bus, engine, settings), adapters or build_adapters(settings, engine), settings)
    serve(
        bus,
        securities_service or securities(engine),
        value_service or value_histories(engine),
        key=key,
    )


def main() -> int:
    return service_main(
        "market-data",
        MarketDataSettings,  # type: ignore[arg-type] - Pflichtfelder kommen aus der Umgebung
        lambda settings: partial(setup, settings=settings),  # type: ignore[arg-type]
    )
