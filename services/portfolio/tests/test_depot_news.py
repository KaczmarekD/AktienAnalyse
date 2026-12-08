"""News in portfolio (D6.4, HIN-N01, HIN-N02, NEWS-07 teilweise; docs/architecture/depot/news.md).

- ``marketdata.news.collected`` -> Kopie in ``news_view``, nur fuer gehaltene ISINs (Depots und
  Beobachtungslisten aller Nutzer); dieselbe Zuordnung zweimal ergibt eine Zeile.
- Je Depot mit neuen Meldungen ``portfolio.news.matched`` an den Besitzer, nur mit Zahlen.
- Danach rechnen die Depots neu (Ausloeser ``news``), nur wenn eine neue Meldung einen Hinweis
  aendern kann: HIN-N01 (Ad-hoc, 7 Tage, Warnung) und HIN-N02 (Eigengeschaefte, 30 Tage, Info)
  nur aus Hauptthemen, je Meldung ein Hinweis (``<ISIN>@<news_id>``). Eine neue Meldung ist ein
  neuer Hinweis, auch wenn zugleich eine alte aus dem Zeitraum faellt.
- ``depots.news``: Meldungen zu den Positionen, neueste zuerst, mit Zuordnungen und "neu seit
  der Marke"; Filter nach Wertpapier, Art und Zeitraum. ``depots.news.read`` setzt die Marke.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from va_contracts import new_envelope
from va_contracts.events.v1 import (
    ALERT_RAISED,
    ANALYSIS_COMPLETED,
    NEWS_COLLECTED,
    NEWS_MATCHED,
    NewsCollectedV1,
    NewsItemV1,
    NewsLinkV1,
)
from va_contracts.portfolio import HintParamsV1
from va_contracts.rpc.v1 import (
    DEPOTS_EXPORT,
    DEPOTS_HINTS,
    DEPOTS_NEWS,
    HINT_ACK,
    HINTS_CATALOG,
    NEWS_READ,
    DepotExportRequestV1,
    DepotNewsRequestV1,
    DepotRefRequestV1,
    HintAckRequestV1,
    HintCatalogRequestV1,
    NewsReadRequestV1,
)
from va_platform.bus import InProcessBus
from va_portfolio.adapters.memory import MemoryDepotStore, MemoryMarketStore
from va_portfolio.application.depots import DepotService
from va_portfolio.application.market import SecurityCopy
from va_portfolio.domain.depots import HoldingLine
from va_portfolio.domain.valuation import Quote, SecurityInfo
from va_portfolio.entrypoints import handlers as market_handlers
from va_portfolio.entrypoints.rpc import handlers

ANNA, BEN = 1, 2
SAP = "DE0007164600"
ALV = "DE0008404005"
BMW = "DE0005190003"  # haelt niemand
FRIDAY = date(2026, 11, 27)
NOW = datetime(2026, 11, 28, 9, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


def _link(isin: str, relevance: str = "main", matched_by: str = "source_symbol") -> NewsLinkV1:
    return NewsLinkV1(isin=isin, matched_by=matched_by, relevance=relevance, confidence=1.0)  # type: ignore[arg-type]


def _item(
    news_id: int,
    *links: NewsLinkV1,
    kind: str = "press",
    published: datetime = NOW - timedelta(hours=2),
    url: str | None = None,
) -> NewsItemV1:
    return NewsItemV1(
        news_id=news_id,
        title=f"Made-up headline number {news_id}",
        url=url or f"https://finance.example.com/news/{news_id}.html",
        source="Example Wire",
        published_at=published,
        kind=kind,  # type: ignore[arg-type]
        language="en",
        snippet="Invented text, only for the test.",
        links=list(links),
    )


def _collected(bus: InProcessBus, *items: NewsItemV1) -> None:
    data = NewsCollectedV1(slot=NOW, items=list(items), status={"yahoo": "success"})
    bus.publish(new_envelope(NEWS_COLLECTED, data, source="va/market-data"))


class World:
    def __init__(self) -> None:
        self.clock = Clock()
        self.market = MemoryMarketStore()
        for isin, name in ((SAP, "SAP SE"), (ALV, "Allianz SE")):
            info = SecurityInfo(isin, name, "equity", "EUR")
            self.market.record_securities(
                [SecurityCopy(info, {"isin": isin})], as_of=FRIDAY, at=NOW
            )
            self.market.record_prices([Quote(isin, FRIDAY, Decimal(100), "EUR")], [], at=NOW)
        self.store = MemoryDepotStore()
        self.service = DepotService(self.store, market=self.market, clock=self.clock)
        self.bus = InProcessBus(max_deliver=1)
        self.matched: list[Any] = []
        self.bus.subscribe(NEWS_MATCHED, "probe", self.matched.append)
        market_handlers.wire(
            self.bus,
            self.market,
            after=self.service.refresh_all,
            news=market_handlers.NewsHooks(
                held=self.service.held_isins, matched=self.service.news_matched
            ),
            clock=self.clock,
        )
        self.rpc = handlers(self.service)

    def depot(self, user: int, *isins: str, kind: str = "depot") -> int:
        depot = self.service.create(user, kind, f"Depot {user}", None).depot  # type: ignore[arg-type]
        quantity = None if kind == "watchlist" else Decimal(10)
        self.service.save(user, depot.id, 0, [HoldingLine(i, quantity) for i in isins], [])  # type: ignore[arg-type]
        return depot.id

    def hints(self, depot_id: int, user: int = ANNA):
        reply: Any = self.rpc[DEPOTS_HINTS](DepotRefRequestV1(user_id=user, depot_id=depot_id))
        assert reply.error is None
        assert reply.hints is not None
        return {h.key: h for h in reply.hints.hints}

    def news(self, depot_id: int, user: int = ANNA, **kwargs: Any):
        return self.rpc[DEPOTS_NEWS](DepotNewsRequestV1(user_id=user, depot_id=depot_id, **kwargs))


@pytest.fixture
def world() -> World:
    return World()


class TestCopies:
    def test_only_held_isins_are_kept(self, world):
        depot = world.depot(ANNA, SAP)
        _collected(world.bus, _item(1, _link(SAP), _link(BMW)), _item(2, _link(BMW)))
        assert [(m.news_id, m.isin) for m in world.market.news([SAP, BMW])] == [(1, SAP)]
        [item] = world.news(depot).news.items
        assert [link.isin for link in item.links] == [SAP]

    def test_watchlists_count_as_held(self, world):
        world.depot(BEN, ALV, kind="watchlist")
        _collected(world.bus, _item(3, _link(ALV)))
        assert [m.isin for m in world.market.news([ALV])] == [ALV]

    def test_only_links_into_the_web(self, world):
        world.depot(ANNA, SAP)
        _collected(world.bus, _item(1, _link(SAP), url="javascript:alert(1)"))
        assert world.market.news([SAP]) == []
        assert world.matched == []

    def test_the_same_link_twice_is_one_row(self, world):
        world.depot(ANNA, SAP)
        _collected(world.bus, _item(1, _link(SAP)))
        _collected(world.bus, _item(1, _link(SAP)))
        assert len(world.market.news([SAP])) == 1
        assert len(world.matched) == 1  # die Wiederholung ist nichts Neues


class TestMatchedEvent:
    def test_only_numbers_to_the_owner_of_each_depot(self, world):
        anna = world.depot(ANNA, SAP)
        ben = world.depot(BEN, ALV)
        world.depot(BEN, BMW)  # nichts Neues: kein Event
        _collected(
            world.bus,
            _item(1, _link(SAP), kind="adhoc"),
            _item(2, _link(SAP, "mention"), kind="adhoc"),  # Erwaehnung: kein Ad-hoc fuer SAP
            _item(3, _link(ALV)),
        )
        got = {
            (e.data.depot_id, e.data.owner_user_id, e.data.count, e.data.adhoc)
            for e in world.matched
        }
        assert got == {(anna, ANNA, 2, 1), (ben, BEN, 1, 0)}
        fields = set(type(world.matched[0].data).model_fields)
        assert fields == {"depot_id", "owner_user_id", "count", "adhoc"}

    def test_archived_depots_are_not_told(self, world):
        depot = world.depot(ANNA, SAP)
        world.service.archive(ANNA, depot)
        world.depot(BEN, SAP)
        _collected(world.bus, _item(1, _link(SAP)))
        assert {e.data.owner_user_id for e in world.matched} == {BEN}


class TestHints:
    def test_adhoc_as_main_topic_within_seven_days(self, world):
        depot = world.depot(ANNA, SAP, ALV)
        _collected(
            world.bus,
            _item(1, _link(SAP), kind="adhoc"),
            _item(2, _link(SAP), kind="adhoc", published=NOW - timedelta(days=3)),
            _item(3, _link(ALV, "mention"), kind="adhoc"),  # nur erwaehnt
            _item(4, _link(ALV), kind="adhoc", published=NOW - timedelta(days=8)),  # zu alt
        )
        hints = world.hints(depot)
        n01 = {k: h for k, h in hints.items() if k.startswith("HIN-N01")}
        assert set(n01) == {f"HIN-N01:{SAP}@1", f"HIN-N01:{SAP}@2"}
        first = n01[f"HIN-N01:{SAP}@1"]
        assert (first.severity, first.measured, first.threshold, first.as_of) == (
            "warning",
            None,
            7.0,
            NOW.date(),
        )
        assert n01[f"HIN-N01:{SAP}@2"].as_of == (NOW - timedelta(days=3)).date()

    def test_directors_dealings_within_thirty_days(self, world):
        depot = world.depot(ANNA, SAP)
        _collected(
            world.bus,
            _item(5, _link(SAP), kind="directors_dealings", published=NOW - timedelta(days=20)),
        )
        n02 = world.hints(depot)[f"HIN-N02:{SAP}@5"]
        assert (n02.severity, n02.measured, n02.threshold) == ("info", None, 30.0)

    def test_press_gives_no_hint(self, world):
        depot = world.depot(ANNA, SAP)
        _collected(world.bus, _item(1, _link(SAP), kind="press"))
        assert not {k for k in world.hints(depot) if k.startswith("HIN-N")}

    def test_only_news_that_can_change_a_hint_recompute(self, world):
        """Presse und Erwaehnungen aendern HIN-N01/N02 nicht: kein Neurechnen aller Depots."""
        world.depot(ANNA, SAP)
        _collected(
            world.bus,
            _item(1, _link(SAP), kind="press"),
            _item(2, _link(SAP, "mention"), kind="adhoc"),
        )
        assert "news" not in world.store.triggers
        assert len(world.matched) == 1  # gemeldet werden sie trotzdem

    def test_new_news_starts_a_run_with_trigger_news(self, world):
        depot = world.depot(ANNA, SAP)
        runs = len([e for e in world.store.events if e.type == ANALYSIS_COMPLETED.type])
        _collected(world.bus, _item(1, _link(SAP), kind="adhoc"))
        events = [e for e in world.store.events if e.type == ANALYSIS_COMPLETED.type]
        assert len(events) == runs + 1
        assert world.store.latest_run(depot) is not None
        assert world.store.triggers[-1] == "news"

    def test_a_new_adhoc_raises_an_alert(self, world):
        """D7.7 (BER-10): eine neue Ad-hoc-Mitteilung als Hauptthema ist Anlass einer
        Sofortmeldung; dieselbe Meldung noch einmal nicht."""
        depot = world.depot(ANNA, SAP)
        before = len([e for e in world.store.events if e.type == ALERT_RAISED.type])
        _collected(world.bus, _item(1, _link(SAP), kind="adhoc"))
        _collected(world.bus, _item(1, _link(SAP), kind="adhoc"))
        alerts = [e for e in world.store.events if e.type == ALERT_RAISED.type][before:]
        assert [(a.data.depot_id, a.data.owner_user_id, a.data.adhoc) for a in alerts] == [
            (depot, ANNA, 1)
        ]

    def test_a_new_adhoc_is_a_new_hint_even_when_an_old_one_expires(self, world):
        depot = world.depot(ANNA, SAP)
        old = NOW - timedelta(days=6)
        _collected(world.bus, _item(1, _link(SAP), kind="adhoc", published=old))
        key = f"HIN-N01:{SAP}@1"
        world.rpc[HINT_ACK](HintAckRequestV1(user_id=ANNA, depot_id=depot, key=key))
        assert world.hints(depot)[key].acknowledged
        # zwei Tage spaeter: die alte faellt aus dem Zeitraum, eine neue kommt
        world.clock.now += timedelta(days=2)
        _collected(world.bus, _item(2, _link(SAP), kind="adhoc", published=world.clock.now))
        hints = world.hints(depot)
        new = hints[f"HIN-N01:{SAP}@2"]
        assert (new.status, new.acknowledged) == ("new", False)
        assert hints[key].status == "resolved"

    def test_disabled_and_window_from_the_params(self, world):
        depot = world.depot(ANNA, SAP)
        world.service.save_hint_params(
            ANNA, depot, 0, HintParamsV1(disabled=["HIN-N01"], n02_days=10)
        )
        _collected(
            world.bus,
            _item(1, _link(SAP), kind="adhoc"),
            _item(2, _link(SAP), kind="directors_dealings", published=NOW - timedelta(days=12)),
        )
        assert not {k for k in world.hints(depot) if k.startswith("HIN-N")}

    def test_the_catalog_now_evaluates_the_news(self, world):
        rules = world.rpc[HINTS_CATALOG](HintCatalogRequestV1()).rules
        assert {r.rule for r in rules if not r.available} == set()  # D9.3b: auch HIN-D02


class TestNewsOfADepot:
    def test_newest_first_with_links_and_limit(self, world):
        depot = world.depot(ANNA, SAP, ALV)
        _collected(
            world.bus,
            _item(1, _link(SAP), published=NOW - timedelta(days=2)),
            _item(2, _link(SAP), _link(ALV, "mention"), published=NOW - timedelta(hours=1)),
            _item(3, _link(ALV), published=NOW - timedelta(days=1)),
        )
        news = world.news(depot).news
        assert [i.news_id for i in news.items] == [2, 3, 1]
        assert [(lk.isin, lk.relevance) for lk in news.items[0].links] == [
            (SAP, "main"),
            (ALV, "mention"),
        ]
        assert [i.news_id for i in world.news(depot, limit=2).news.items] == [2, 3]

    def test_filters(self, world):
        depot = world.depot(ANNA, SAP, ALV)
        _collected(
            world.bus,
            _item(1, _link(SAP), kind="adhoc", published=NOW - timedelta(days=2)),
            _item(2, _link(ALV), kind="press", published=NOW - timedelta(hours=1)),
        )
        assert [i.news_id for i in world.news(depot, isin=ALV).news.items] == [2]
        assert [i.news_id for i in world.news(depot, kinds=["adhoc"]).news.items] == [1]
        since = NOW - timedelta(days=1)
        assert [i.news_id for i in world.news(depot, since=since).news.items] == [2]

    def test_a_security_outside_the_depot_and_a_foreign_depot_are_unknown(self, world):
        depot = world.depot(ANNA, SAP)
        assert world.news(depot, isin=ALV).error.code == "not_found"
        assert world.news(depot, user=BEN).error.code == "not_found"

    def test_new_since_the_marker(self, world):
        depot = world.depot(ANNA, SAP)
        _collected(world.bus, _item(1, _link(SAP)))
        assert world.news(depot).news.read_until is None
        assert [i.new for i in world.news(depot).news.items] == [True]
        world.clock.now += timedelta(minutes=5)
        reply = world.rpc[NEWS_READ](NewsReadRequestV1(user_id=ANNA, depot_id=depot))
        assert reply.read_until == world.clock.now
        world.clock.now += timedelta(hours=4)
        _collected(world.bus, _item(2, _link(SAP)))
        news = world.news(depot).news
        assert news.read_until == NOW + timedelta(minutes=5)
        assert [(i.news_id, i.new) for i in news.items] == [(2, True), (1, False)]

    def test_a_marker_in_the_future_is_now(self, world):
        depot = world.depot(ANNA, SAP)
        later = NOW + timedelta(days=3)
        reply = world.rpc[NEWS_READ](
            NewsReadRequestV1(user_id=ANNA, depot_id=depot, read_until=later)
        )
        assert reply.read_until == NOW

    def test_a_marker_without_zone_counts_as_utc(self, world):
        depot = world.depot(ANNA, SAP)
        naive = datetime(2026, 11, 27, 8, 0)
        reply = world.rpc[NEWS_READ](
            NewsReadRequestV1(user_id=ANNA, depot_id=depot, read_until=naive)
        )
        assert reply.read_until == naive.replace(tzinfo=UTC)
        since = datetime(2026, 11, 27, 0, 0)
        assert world.news(depot, since=since).error is None

    def test_the_marker_of_a_foreign_depot(self, world):
        depot = world.depot(ANNA, SAP)
        reply = world.rpc[NEWS_READ](NewsReadRequestV1(user_id=BEN, depot_id=depot))
        assert reply.error.code == "not_found"

    def test_the_export_has_the_markers(self, world):
        depot = world.depot(ANNA, SAP)
        world.rpc[NEWS_READ](NewsReadRequestV1(user_id=ANNA, depot_id=depot))
        [exported] = world.rpc[DEPOTS_EXPORT](DepotExportRequestV1(user_id=ANNA)).depots
        assert [(m.read_until, m.at) for m in exported.news_read] == [(NOW, NOW)]
