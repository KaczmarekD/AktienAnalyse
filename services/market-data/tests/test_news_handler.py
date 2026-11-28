"""News im Takt (D6.3): ``marketdata.news.requested`` -> ``marketdata.news.collected``.

- Gemeldet werden nur Meldungen mit neuen Zuordnungen, je Event hoechstens ``MAX_NEWS_PER_EVENT``;
  ohne Neues kein Event.
- Arten, Herkunft und Relevanz im Contract sind dieselben wie in der Domain.
- Mit allen Adaptern abonniert market-data nur, was sein Consumer filtert; sonst startet der Dienst
  an NATS nicht (``NatsBus.subscribe`` lehnt ab).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, get_args
from unittest.mock import Mock

from va_contracts import Envelope, new_envelope
from va_contracts.events.v1 import (
    NEWS_COLLECTED,
    NEWS_REQUESTED,
    NewsKind,
    NewsMatchedBy,
    NewsRelevance,
    NewsRequestedV1,
)
from va_market_data.application.news import NewsCollection, StoredNews
from va_market_data.domain.news import (
    MATCHED_BY,
    NEWS_KINDS,
    RELEVANCES,
    NewsRef,
    RawNews,
    normalize,
)
from va_market_data.entrypoints.handlers import MAX_NEWS_PER_EVENT, NewsRequestedHandler
from va_market_data.entrypoints.service import MarketDataAdapters, wire
from va_market_data.entrypoints.settings import MarketDataSettings
from va_platform.bus import InProcessBus
from va_platform.nats import CONSUMERS_BY_NAME

SLOT = datetime(2026, 11, 28, 9, 0, tzinfo=UTC)
SAP = NewsRef("DE0007164600", "SAP SE", frozenset({"SAP.DE", "SAP"}), "SAP.DE", "equity")


def _stored(n: int, *, new: bool = True, with_links: bool = True) -> StoredNews:
    raw = RawNews(
        provider_id=f"id-{n}",
        title=f"Made-up headline number {n}",
        url=f"https://finance.example.com/news/{n}.html",
        published_at=SLOT,
        source="Example Wire",
        summary="Invented text, only for the test.",
        tickers=("SAP",),
    )
    entry = normalize(raw, provider="yahoo", query=SAP, refs=(SAP,), fetched_at=SLOT)
    assert entry is not None
    return StoredNews(n, entry, new, entry.links if with_links else ())


def _run(collection: NewsCollection) -> list[Envelope[Any]]:
    bus = InProcessBus(max_deliver=1)
    seen: list[Envelope[Any]] = []
    bus.subscribe(NEWS_COLLECTED, "probe", seen.append)
    NewsRequestedHandler(bus, collect=lambda: collection).subscribe()
    bus.publish(new_envelope(NEWS_REQUESTED, NewsRequestedV1(slot=SLOT), source="va/web-api"))
    return seen


def test_only_items_with_new_links_are_reported():
    seen = _run(
        NewsCollection(
            stored=[_stored(1), _stored(2, new=False, with_links=False)],
            status={"yahoo": "success"},
        )
    )
    [event] = seen
    assert event.data.slot == SLOT
    assert event.data.status == {"yahoo": "success"}
    [item] = event.data.items
    assert (item.news_id, item.title, item.kind, item.language) == (
        1,
        "Made-up headline number 1",
        "press",
        "en",
    )
    assert [(link.isin, link.relevance) for link in item.links] == [(SAP.isin, "main")]


def test_large_collections_are_split():
    seen = _run(NewsCollection(stored=[_stored(n) for n in range(1, 2 * MAX_NEWS_PER_EVENT + 2)]))
    assert [len(event.data.items) for event in seen] == [MAX_NEWS_PER_EVENT, MAX_NEWS_PER_EVENT, 1]


def test_nothing_new_no_event():
    assert _run(NewsCollection(stored=[_stored(1, new=False, with_links=False)])) == []


def test_the_contract_knows_the_same_values():
    assert set(get_args(NewsKind)) == set(NEWS_KINDS)
    assert set(get_args(NewsMatchedBy)) == set(MATCHED_BY)
    assert set(get_args(NewsRelevance)) == set(RELEVANCES)


class _Recording:
    def __init__(self) -> None:
        self.subscriptions: list[tuple[str, str]] = []

    def subscribe(self, spec: Any, consumer: str, handler: Any) -> None:
        self.subscriptions.append((spec.subject, consumer))

    def publish(self, env: Any) -> None:
        raise AssertionError("die Verdrahtung sendet nichts")


def test_every_subscription_is_covered_by_the_consumer(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://x:x@127.0.0.1:1/none")
    adapters = MarketDataAdapters(
        store=Mock(),
        load_universe=Mock(),
        fetch=Mock(),
        coverage=Mock(),
        prices=Mock(),
        securities=Mock(),
        follow_coverage=Mock(),
        refresh_items=Mock(),
        fetch_added=Mock(),
        news=Mock(),
    )
    bus = _Recording()
    wire(bus, adapters, MarketDataSettings())  # type: ignore[arg-type,call-arg]
    assert (NEWS_REQUESTED.subject, "market-data") in bus.subscriptions
    for subject, consumer in bus.subscriptions:
        assert subject in CONSUMERS_BY_NAME[consumer].subjects, (subject, consumer)
