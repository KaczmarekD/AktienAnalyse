"""News im Schema market_data (D6.2, NEWS-01, 04, 05, 06).

- ``news_fetch_run``: ein Abruf je Quelle, nur angefuegt, mit Ende, Ergebnis und den Fehlern je
  Wertpapier in einem Schritt (wie ``price_run``).
- ``news_item``: eine Meldung, einmal je kanonischer URL und je Schlagzeile, Quelle und Tag; der
  Auszug hat hoechstens 300 Zeichen, das prueft die Datenbank selbst.
- ``news_link``: Zuordnung zu einer ISIN mit Herkunft und Relevanz, je Meldung, ISIN und Herkunft
  einmal; ein spaeterer Lauf fuegt nur neue Zuordnungen an.
- Die Abdeckung mit allen Listings ist die Liste fuer den Abruf.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from va_market_data.adapters.postgres.news import PostgresNewsStore
from va_market_data.adapters.postgres.securities import PostgresSecurityCatalog
from va_market_data.adapters.postgres.store import PostgresSnapshotStore
from va_market_data.application.news import NewsRunStatus
from va_market_data.domain.coverage import CoverageItem
from va_market_data.domain.news import NewsRef, RawNews, merge, normalize
from va_market_data.domain.securities import Listing, SecurityMaster

T0 = datetime(2026, 11, 28, 8, 0, tzinfo=UTC)
AT = datetime(2026, 11, 27, 14, 3, tzinfo=UTC)
SAP = NewsRef("DE0007164600", "SAP SE", frozenset({"SAP.DE", "SAP"}), "SAP.DE", "equity")
ALV = NewsRef("DE0008404005", "Allianz SE", frozenset({"ALV.DE"}), "ALV.DE", "equity")


def _entry(n: int, *, query: NewsRef = SAP, tickers: tuple[str, ...] = ("SAP",), **values):
    raw = RawNews(
        provider_id=f"id-{n}",
        title=values.pop("title", f"Made-up headline number {n}"),
        url=values.pop("url", f"https://finance.example.com/news/{n}.html"),
        published_at=AT,
        source="Example Wire",
        summary="Invented text, only for the test.",
        tickers=tickers,
        kind="press",
    )
    entry = normalize(raw, provider="yahoo", query=query, refs=(SAP, ALV), fetched_at=T0)
    assert entry is not None
    return entry


def _count(engine: Engine, table: str) -> int:
    with engine.connect() as conn:
        return int(conn.execute(text(f"SELECT count(*) FROM market_data.{table}")).scalar_one())


@pytest.fixture
def store(engine: Engine) -> PostgresNewsStore:
    return PostgresNewsStore(engine)


def _write(store: PostgresNewsStore, entries, errors=None, status: NewsRunStatus = "success"):
    return store.write_news(
        provider="yahoo",
        started_at=T0,
        finished_at=T0 + timedelta(seconds=30),
        status=status,
        entries=entries,
        errors=errors or {},
    )


class TestRefs:
    def test_the_coverage_with_all_listings(self, engine, store):
        coverage = PostgresSnapshotStore(engine, provider="yfinance", provider_version="test")
        coverage.write_coverage(
            [
                CoverageItem(SAP.isin, "equity", "SAP.DE", "SAP.DE", "SAP SE"),
                CoverageItem("IE00B4L5Y983", "etf", None, "EUNL.DE", "iShares Core MSCI World"),
            ],
            source="test",
            at=T0,
        )
        PostgresSecurityCatalog(engine).save(
            SecurityMaster(SAP.isin, "SAP SE", "equity", "EUR"),
            (Listing("SAP.DE", "SAP", "GER", "EUR"), Listing("SAP", "SAP", "US", "USD")),
            at=T0,
        )
        refs = {ref.isin: ref for ref in store.news_refs()}
        assert refs[SAP.isin] == NewsRef(
            SAP.isin, "SAP SE", frozenset({"SAP.DE", "SAP"}), "SAP.DE", "equity"
        )
        assert refs["IE00B4L5Y983"].asset_class == "etf"

    def test_without_coverage_no_refs(self, store):
        assert store.news_refs() == []


class TestWrite:
    def test_a_run_with_items_links_and_errors(self, store, engine):
        run_id, stored = _write(
            store,
            [_entry(1), _entry(2, tickers=("SAP", "ALV.DE"))],
            errors={ALV.isin: "RuntimeError: 429"},
            status="partial",
        )
        assert run_id > 0
        assert [s.new for s in stored] == [True, True]
        assert (_count(engine, "news_item"), _count(engine, "news_link")) == (2, 3)
        with engine.connect() as conn:
            run = conn.execute(
                text(
                    "SELECT status, item_count, link_count, error_count, errors "
                    "FROM market_data.news_fetch_run"
                )
            ).one()
        assert (run.status, run.item_count, run.link_count, run.error_count) == (
            "partial",
            2,
            3,
            1,
        )
        assert run.errors == [{"isin": ALV.isin, "message": "RuntimeError: 429"}]

    def test_a_second_run_adds_only_new_links(self, store, engine):
        _write(store, [_entry(1)])
        _, stored = _write(store, [_entry(1, query=ALV, tickers=("SAP",))])
        assert [(s.new, [link.isin for link in s.new_links]) for s in stored] == [
            (False, [ALV.isin])
        ]
        assert (_count(engine, "news_item"), _count(engine, "news_link")) == (1, 2)
        _write(store, [_entry(1)])
        assert _count(engine, "news_link") == 2

    def test_same_title_source_and_day_is_one_item(self, store, engine):
        _write(store, [_entry(1, title="Same Headline")])
        _write(store, [_entry(2, title="Same Headline", url="https://mirror.example.org/x")])
        assert _count(engine, "news_item") == 1

    def test_a_merged_batch_is_one_row(self, store, engine):
        merged = merge([_entry(1), _entry(1, query=ALV)])
        _write(store, merged)
        assert (_count(engine, "news_item"), _count(engine, "news_link")) == (1, 2)


class TestProtection:
    def test_the_snippet_has_at_most_300_characters(self, store, engine):
        _write(store, [_entry(1)])
        with pytest.raises(DBAPIError), engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO market_data.news_item (provider, provider_id, url, url_hash, "
                    "dedupe_key, title, snippet, published_at, fetched_at, source, language, kind,"
                    " news_fetch_run_id) SELECT provider, 'x', url || '?x', 'h', 'k', title, "
                    "repeat('a', 301), published_at, fetched_at, source, language, kind, "
                    "news_fetch_run_id FROM market_data.news_item LIMIT 1"
                )
            )

    @pytest.mark.parametrize("table", ["news_fetch_run", "news_item", "news_link"])
    def test_nothing_is_changed_or_deleted(self, store, engine, table):
        _write(store, [_entry(1)])
        for statement in (
            f"DELETE FROM market_data.{table}",
            f"UPDATE market_data.{table} SET id = id",
        ):
            with pytest.raises(DBAPIError), engine.begin() as conn:
                conn.execute(text(statement))
