"""portfolio am Bus (D3.4): Kopien von Stammdaten und Kursen aus market-data.

- ``marketdata.securities.updated`` -> ``MarketStore.record_securities``
- ``marketdata.prices.completed`` -> ``MarketStore.record_prices`` (Kurse und Waehrungskurse)
- ``scoring.run.completed`` -> ``MarketStore.record_scores`` (D4.2): Ranking-Zeilen und
  Einordnungen (D4.1) mit ISIN; ohne ISIN kann portfolio sie keiner Position zuordnen
- ``scoring.placements.updated`` -> ebenso (D4.6): neue Aktien, sofort gegen den letzten
  Bewertungslauf eingeordnet; der naechste Wochenlauf ersetzt sie
- ``marketdata.news.collected`` -> ``MarketStore.record_news`` (D6.4): nur Zuordnungen zu
  gehaltenen ISINs; je Depot mit Neuem ``portfolio.news.matched`` (ueber die Outbox des
  ``ReliableBus``), danach rechnen die Depots neu

Wirft der Speicher, stellt der Bus erneut zu. Folge-Events gibt es nur fuer die News: Die
Bewertung rechnet portfolio bei jeder Anfrage aus den Kopien (``DepotService``).
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from va_contracts.events.v1 import (
    NEWS_COLLECTED,
    PLACEMENTS_UPDATED,
    PRICES_COMPLETED,
    SCORING_RUN_COMPLETED,
    SECURITIES_UPDATED,
)

from ..application.market import FxRate, SecurityCopy
from ..domain.hints import NEWS_KINDS
from ..domain.news import WEB_SCHEMES, NewsMention
from ..domain.valuation import Quote, Score, SecurityInfo, score_reason

if TYPE_CHECKING:
    from va_contracts import Envelope
    from va_contracts.events.v1 import (
        NewsCollectedV1,
        PlacementsUpdatedV1,
        PlacementV1,
        PricesCompletedV1,
        RankingRowV1,
        ScoringRunCompletedV1,
        SecuritiesUpdatedV1,
    )
    from va_platform.bus import EventBus

    from ..application.market import MarketStore

CONSUMER = "portfolio"


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _decimal(value: float) -> Decimal:
    """Ein Kurs aus dem Event (JSON-Zahl) so, wie er dort steht."""
    return Decimal(str(value))


class SecuritiesUpdatedHandler:
    def __init__(
        self,
        bus: EventBus,
        store: MarketStore,
        *,
        clock: Callable[[], datetime] = _utcnow,
        after: Callable[[str], object] | None = None,
    ) -> None:
        self._bus = bus
        self._store = store
        self._clock = clock
        self._after = after

    def subscribe(self) -> None:
        self._bus.subscribe(SECURITIES_UPDATED, CONSUMER, self)

    def __call__(self, env: Envelope[SecuritiesUpdatedV1]) -> None:
        copies = [
            SecurityCopy(
                SecurityInfo(s.isin, s.name, s.asset_class, s.currency),
                s.model_dump(mode="json"),
            )
            for s in env.data.securities
        ]
        self._store.record_securities(copies, as_of=env.data.as_of, at=self._clock())
        if self._after is not None:
            self._after("securities")  # D5.2: Analysen neu rechnen


class PricesCompletedHandler:
    def __init__(
        self,
        bus: EventBus,
        store: MarketStore,
        *,
        clock: Callable[[], datetime] = _utcnow,
        after: Callable[[str], object] | None = None,
    ) -> None:
        self._bus = bus
        self._store = store
        self._clock = clock
        self._after = after

    def subscribe(self) -> None:
        self._bus.subscribe(PRICES_COMPLETED, CONSUMER, self)

    def __call__(self, env: Envelope[PricesCompletedV1]) -> None:
        quotes = [
            Quote(
                isin=c.isin,
                trade_date=c.trade_date,
                close=_decimal(c.close),
                currency=c.currency,
                percent_of_par=c.percent_of_par,
                source=c.source,
                symbol=c.symbol,
            )
            for c in env.data.closes
        ]
        rates = [FxRate(f.currency, f.trade_date, _decimal(f.rate_to_eur)) for f in env.data.fx]
        self._store.record_prices(quotes, rates, at=self._clock())
        if self._after is not None:
            self._after("prices")  # D5.2: Analysen neu rechnen


class ScoringRunCompletedHandler:
    """D4.2: Scores je ISIN aus dem Ranking und den Einordnungen eines Bewertungslaufs."""

    def __init__(
        self,
        bus: EventBus,
        store: MarketStore,
        *,
        clock: Callable[[], datetime] = _utcnow,
        after: Callable[[str], object] | None = None,
    ) -> None:
        self._bus = bus
        self._store = store
        self._clock = clock
        self._after = after

    def subscribe(self) -> None:
        self._bus.subscribe(SCORING_RUN_COMPLETED, CONSUMER, self)

    def __call__(self, env: Envelope[ScoringRunCompletedV1]) -> None:
        data = env.data
        scores = [
            _ranked(row, data.scoring_run_id, data.as_of) for row in data.ranking if row.isin
        ] + [_placed(p, data.scoring_run_id, data.as_of) for p in data.placements if p.isin]
        self._store.record_scores(scores, at=self._clock())
        if self._after is not None:
            self._after("scores")  # D5.2: Analysen neu rechnen


class PlacementsUpdatedHandler:
    """D4.6: sofort eingeordnete Aktien, mit Bewertungslauf und Tag des Abrufs."""

    def __init__(
        self,
        bus: EventBus,
        store: MarketStore,
        *,
        clock: Callable[[], datetime] = _utcnow,
        after: Callable[[str], object] | None = None,
    ) -> None:
        self._bus = bus
        self._store = store
        self._clock = clock
        self._after = after

    def subscribe(self) -> None:
        self._bus.subscribe(PLACEMENTS_UPDATED, CONSUMER, self)

    def __call__(self, env: Envelope[PlacementsUpdatedV1]) -> None:
        data = env.data
        scores = [_placed(p, data.scoring_run_id, data.as_of) for p in data.placements if p.isin]
        self._store.record_scores(scores, at=self._clock())
        if self._after is not None:
            self._after("scores")  # D5.2: Analysen neu rechnen


@dataclass(frozen=True)
class NewsHooks:
    """D6.4: was der Handler der News aus den Depots braucht (``DepotService``)."""

    held: Callable[[], Collection[str]]  # ISINs der neuesten Depotstaende aktiver Depots
    matched: Callable[[Sequence[NewsMention]], Sequence[Envelope[Any]]]  # news.matched je Depot


class NewsCollectedHandler:
    """D6.4: neue Meldungen und Zuordnungen von market-data, nur zu gehaltenen ISINs."""

    def __init__(
        self,
        bus: EventBus,
        store: MarketStore,
        hooks: NewsHooks,
        *,
        clock: Callable[[], datetime] = _utcnow,
        after: Callable[[str], object] | None = None,
    ) -> None:
        self._bus = bus
        self._store = store
        self._hooks = hooks
        self._clock = clock
        self._after = after

    def subscribe(self) -> None:
        self._bus.subscribe(NEWS_COLLECTED, CONSUMER, self)

    def __call__(self, env: Envelope[NewsCollectedV1]) -> None:
        held = set(self._hooks.held())
        mentions = [
            NewsMention(
                news_id=item.news_id,
                isin=str(link.isin),
                title=item.title,
                url=item.url,
                source=item.source,
                published_at=item.published_at,
                kind=item.kind,
                language=item.language,
                snippet=item.snippet,
                matched_by=link.matched_by,
                relevance=link.relevance,
                confidence=link.confidence,
            )
            for item in env.data.items
            if item.url.lower().startswith(WEB_SCHEMES)  # nur Links ins Web
            for link in item.links
            if link.isin in held
        ]
        new = self._store.record_news(mentions, at=self._clock())
        for event in self._hooks.matched(new):
            self._bus.publish(event)
        # HIN-N01/N02 neu rechnen, aber nur, wenn eine neue Meldung sie aendern kann
        if self._after is not None and any(
            m.kind in NEWS_KINDS and m.relevance == "main" for m in new
        ):
            self._after("news")


def _ranked(row: RankingRowV1, scoring_run_id: int, as_of: date) -> Score:
    """Ein Titel des Rankings: dieselben Werte wie dort, mit Rang."""
    return Score(
        isin=str(row.isin),
        scoring_run_id=scoring_run_id,
        as_of=as_of,
        symbol=row.fundamentals.symbol,
        reference="universe",
        rank=row.rank_overall,
        value_score=row.value_score,
        quality_score=row.quality_score,
        composite_score=row.composite_score,
        composite_percentile=row.composite_percentile,
        value_trap_flag=row.value_trap_flag,
        value_trap_reason=row.value_trap_reason,
        industry_rule=row.industry_rule,
        reason=score_reason(row.value_score, row.quality_score),
        sector=row.fundamentals.identity.sector,
        name=row.fundamentals.identity.name,
    )


def _placed(placement: PlacementV1, scoring_run_id: int, as_of: date) -> Score:
    """Eine eingeordnete Aktie (D4.1): unter dem Groessenfilter oder von ausserhalb."""
    return Score(
        isin=str(placement.isin),
        scoring_run_id=scoring_run_id,
        as_of=as_of,
        symbol=placement.symbol,
        reference="below_size_filter" if placement.below_size_filter else "outside",
        value_score=placement.value_score,
        quality_score=placement.quality_score,
        composite_score=placement.composite_score,
        composite_percentile=placement.composite_percentile,
        value_trap_flag=placement.value_trap_flag,
        value_trap_reason=placement.value_trap_reason,
        industry_rule=placement.industry_rule,
        reason=placement.reason,
        sector=placement.sector,
    )


def wire(
    bus: EventBus,
    store: MarketStore,
    *,
    after: Callable[[str], object] | None = None,
    news: NewsHooks | None = None,
    clock: Callable[[], datetime] = _utcnow,
) -> None:
    """``after``: seit D5.2 die Analysen neu rechnen (``DepotService.refresh_all``); ``news``: seit
    D6.4 die News, ohne (Tests der Kopien) kein Handler fuer ``marketdata.news.collected``;
    ``clock``: Zeitpunkt des Empfangs."""
    SecuritiesUpdatedHandler(bus, store, clock=clock, after=after).subscribe()
    PricesCompletedHandler(bus, store, clock=clock, after=after).subscribe()
    ScoringRunCompletedHandler(bus, store, clock=clock, after=after).subscribe()
    PlacementsUpdatedHandler(bus, store, clock=clock, after=after).subscribe()
    if news is not None:
        NewsCollectedHandler(bus, store, news, clock=clock, after=after).subscribe()
