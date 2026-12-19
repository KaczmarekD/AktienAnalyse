"""News im Schema portfolio (D6.4, docs/architecture/depot/news.md).

Mit der Rolle des Dienstes (``va_portfolio``):
- ``record_news`` speichert je Meldung, ISIN und Herkunft einmal und gibt nur Neues zurueck,
- ``news`` liest neueste zuerst, nach Zeitpunkt und Art, mit Grenze je Meldung (alle ihre
  Zuordnungen zu diesen ISINs),
- die Datenbank lehnt einen Auszug ueber 300 Zeichen und eine unbekannte Art ab,
- die Marke "gelesen bis" gilt je Nutzer und Depot, die juengste; der Export enthaelt alle,
- HIN-N01 auf PostgreSQL, mit dem Ausloeser ``news``.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from va_portfolio.adapters.postgres.market import PostgresMarketStore
from va_portfolio.adapters.postgres.store import PostgresDepotStore
from va_portfolio.application.depots import DepotService
from va_portfolio.domain.depots import HoldingLine
from va_portfolio.domain.news import NewsMention, ReadMarker
from va_portfolio.domain.valuation import Quote

T0 = datetime(2026, 11, 28, 9, 0, tzinfo=UTC)
SAP = "DE0007164600"
ALV = "DE0008404005"
ANNA, BEN = 1, 2


@pytest.fixture
def market(portfolio_engine: Engine) -> PostgresMarketStore:
    return PostgresMarketStore(portfolio_engine)


def _mention(
    news_id: int,
    isin: str = SAP,
    *,
    kind: str = "press",
    relevance: str = "main",
    published: datetime = T0 - timedelta(hours=2),
    matched_by: str = "source_symbol",
) -> NewsMention:
    return NewsMention(
        news_id=news_id,
        isin=isin,
        title=f"Made-up headline number {news_id}",
        url=f"https://finance.example.com/news/{news_id}.html",
        source="Example Wire",
        published_at=published,
        kind=kind,
        language="en",
        snippet="Invented text, only for the test.",
        matched_by=matched_by,
        relevance=relevance,
        confidence=1.0,
    )


def test_only_new_rows_come_back(market):
    first = market.record_news([_mention(1), _mention(1, ALV, relevance="mention")], at=T0)
    assert [(m.news_id, m.isin, m.received_at) for m in first] == [(1, SAP, T0), (1, ALV, T0)]
    later = T0 + timedelta(hours=4)
    again = market.record_news([_mention(1), _mention(1, matched_by="name"), _mention(2)], at=later)
    assert [(m.news_id, m.matched_by) for m in again] == [(1, "name"), (2, "source_symbol")]
    assert market.record_news([], at=later) == []


def test_reading_newest_first_with_filters_and_limit(market):
    market.record_news(
        [
            _mention(1, published=T0 - timedelta(days=3), kind="adhoc"),
            _mention(2, published=T0 - timedelta(hours=1)),
            _mention(2, ALV, relevance="mention", published=T0 - timedelta(hours=1)),
            _mention(3, ALV, published=T0 - timedelta(days=1)),
        ],
        at=T0,
    )
    # je Meldung nach ISIN: SAP (DE0007...) vor Allianz (DE0008...)
    assert [(m.news_id, m.isin) for m in market.news([SAP, ALV])] == [
        (2, SAP),
        (2, ALV),
        (3, ALV),
        (1, SAP),
    ]
    assert [m.news_id for m in market.news([SAP])] == [2, 1]
    assert [m.news_id for m in market.news([SAP, ALV], kinds=["adhoc"])] == [1]
    since = T0 - timedelta(days=2)
    assert {m.news_id for m in market.news([SAP, ALV], since=since)} == {2, 3}
    limited = market.news([SAP, ALV], limit=2)
    assert [(m.news_id, m.isin) for m in limited] == [(2, SAP), (2, ALV), (3, ALV)]
    assert market.news([]) == []


def test_the_database_checks_snippet_and_kind(market):
    with pytest.raises(DBAPIError):
        market.record_news([replace(_mention(1), snippet="x" * 301)], at=T0)
    with pytest.raises(DBAPIError):
        market.record_news([replace(_mention(2), kind="rumour")], at=T0)


def test_only_appending(engine: Engine, market):
    market.record_news([_mention(1)], at=T0)
    for statement in (
        "DELETE FROM portfolio.news_view",
        "UPDATE portfolio.news_view SET title = 'x'",
    ):
        with pytest.raises(DBAPIError), engine.begin() as conn:
            conn.execute(text(statement))


def test_the_marker_per_user_and_depot(portfolio_engine, market):
    store = PostgresDepotStore(portfolio_engine)
    service = DepotService(store, clock=lambda: T0, market=market)
    depot = service.create(ANNA, "depot", "DKB", None).depot
    assert store.read_until(depot.id, ANNA) is None
    store.save_read_marker(depot.id, user_id=ANNA, read_until=T0, at=T0)
    later = T0 + timedelta(hours=1)
    store.save_read_marker(depot.id, user_id=ANNA, read_until=later, at=later)
    store.save_read_marker(depot.id, user_id=BEN, read_until=T0 - timedelta(days=1), at=later)
    assert store.read_until(depot.id, ANNA) == later
    marks = store.export_rows(depot.id, "news_read", offset=0, limit=2)
    assert marks == [ReadMarker(T0, T0), ReadMarker(later, later)]


def test_adhoc_hint_on_postgres(portfolio_engine, market):
    market.record_prices([Quote(SAP, T0.date(), Decimal(100), "EUR")], [], at=T0)
    store = PostgresDepotStore(portfolio_engine)
    service = DepotService(store, clock=lambda: T0, market=market)
    depot = service.create(ANNA, "depot", "DKB", None).depot
    service.save(ANNA, depot.id, 0, [HoldingLine(SAP, Decimal(3))], [])
    market.record_news([_mention(1, kind="adhoc")], at=T0)
    assert service.refresh_all("news") == 1
    run = store.latest_run(depot.id)
    assert run is not None
    n01 = next(t.hint for t in run.hints if t.hint.rule == "HIN-N01")
    assert (n01.subject, n01.measured, n01.threshold) == (f"{SAP}@1", None, 7.0)
    news = service.news(ANNA, depot.id)
    assert news is not None
    assert [(i.news_id, i.new) for i in news.items] == [(1, True)]
