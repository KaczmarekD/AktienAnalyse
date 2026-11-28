"""News abrufen (D6.2, NEWS-03 teilweise, NEWS-06): Adapter yfinance und ``collect_news``.

- ``raw_news`` liest eine Meldung von ``get_news`` (yfinance >= 1.8) ueber ``NEWS_FIELDS``.
- ``YahooNews`` fragt nur Aktien mit Symbol; ein Fehler kostet das Wertpapier, nie den Abruf.
- ``collect_news``: je Quelle ein Abruflauf, ``success``, ``partial`` (einzelne Fehler) oder
  ``failed``; Meldungen vor ``since`` fallen weg.

yfinance wird nicht aufgerufen: ein kleiner Fake mit der Form der Antwort aus der Live-Pruefung
(Recherche, 28.11.2026), mit ausgedachten Texten.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from va_market_data.adapters.yahoo import NEWS_BUDGET, NEWS_BUDGET_ERROR, YahooNews, raw_news
from va_market_data.application.news import NewsBatch, StoredNews, collect_news
from va_market_data.domain.news import NewsEntry, NewsRef

SAP = NewsRef("DE0007164600", "SAP SE", frozenset({"SAP.DE", "SAP"}), "SAP.DE", "equity")
ALV = NewsRef("DE0008404005", "Allianz SE", frozenset({"ALV.DE"}), "ALV.DE", "equity")
WORLD = NewsRef("IE00B4L5Y983", "iShares Core MSCI World", frozenset({"EUNL.DE"}), "EUNL.DE", "etf")
NOW = datetime(2026, 11, 28, 8, 0, tzinfo=UTC)


def _item(n: int, *, tickers: tuple[str, ...] = ("SAP",), provider: str = "Example Wire") -> dict:
    return {
        "id": f"id-{n}",
        "content": {
            "id": f"id-{n}",
            "contentType": "STORY",
            "title": f"Made-up headline number {n}",
            "summary": "<p>Invented text, only for the test.</p>",
            "description": "",
            "pubDate": "2026-11-27T14:03:00Z",
            "displayTime": "2026-11-27T14:05:00Z",
            "provider": {"displayName": provider, "url": "https://example.com"},
            "canonicalUrl": {"url": f"https://finance.example.com/news/{n}.html", "site": "x"},
            "clickThroughUrl": None,
            "finance": {
                "premiumFinance": {"isPremiumNews": False},
                "stockTickers": [{"symbol": symbol} for symbol in tickers],
            },
            "isHosted": True,
            "previewUrl": None,
            "thumbnail": None,
        },
    }


class FakeTicker:
    def __init__(self, items: list[dict] | Exception) -> None:
        self._items = items

    def get_news(self, count: int = 10, tab: str = "news") -> list[dict]:
        assert (count, tab) == (10, "news")
        if isinstance(self._items, Exception):
            raise self._items
        return self._items


def _yahoo(answers: dict[str, list[dict] | Exception]) -> tuple[YahooNews, list[str]]:
    asked: list[str] = []

    def ticker(symbol: str) -> FakeTicker:
        asked.append(symbol)
        return FakeTicker(answers[symbol])

    return YahooNews(ticker=ticker, pause=0), asked


class TestRawNews:
    def test_the_fields_of_get_news(self):
        raw = raw_news(_item(1, tickers=("SAP", "SAP", "DDOG")))
        assert raw is not None
        assert (raw.provider_id, raw.title, raw.source) == (
            "id-1",
            "Made-up headline number 1",
            "Example Wire",
        )
        assert raw.url == "https://finance.example.com/news/1.html"
        assert raw.published_at == datetime(2026, 11, 27, 14, 3, tzinfo=UTC)
        assert raw.tickers == ("SAP", "SAP", "DDOG")
        assert raw.summary == "<p>Invented text, only for the test.</p>"
        assert raw.kind == "press"

    def test_wires_of_companies_are_company_news(self):
        raw = raw_news(_item(2, provider="Business Wire"))
        assert raw is not None
        assert raw.kind == "company"

    def test_without_url_or_date_nothing(self):
        broken = _item(3)
        broken["content"]["canonicalUrl"] = None
        assert raw_news(broken) is None
        broken = _item(4)
        broken["content"]["pubDate"] = "gestern"
        assert raw_news(broken) is None


class TestYahooNews:
    def test_only_stocks_and_errors_per_security(self):
        provider, asked = _yahoo({"SAP.DE": [_item(1)], "ALV.DE": RuntimeError("429")})
        batch = provider.fetch([SAP, ALV, WORLD], NOW - timedelta(days=7))
        assert asked == ["SAP.DE", "ALV.DE"]  # ETFs haben bei Yahoo keine News
        assert [(isin, raw.provider_id) for isin, raw in batch.raw] == [(SAP.isin, "id-1")]
        assert set(batch.errors) == {ALV.isin}
        assert batch.language == "en"

    def test_after_the_budget_the_rest_are_errors(self):
        """D6.3: Ein haengendes Yahoo haelt den Consumer hoechstens ``NEWS_BUDGET`` auf."""
        clock = iter([0.0, 1.0, NEWS_BUDGET.total_seconds()])
        asked: list[str] = []

        def ticker(symbol: str) -> FakeTicker:
            asked.append(symbol)
            return FakeTicker([_item(1)])

        provider = YahooNews(ticker=ticker, pause=0, timer=lambda: next(clock))
        batch = provider.fetch([SAP, WORLD, ALV], NOW - timedelta(days=7))
        assert asked == ["SAP.DE"]
        assert (batch.asked, batch.errors) == (1, {ALV.isin: NEWS_BUDGET_ERROR})


class FakeStore:
    def __init__(self, refs: list[NewsRef]) -> None:
        self.refs = refs
        self.runs: list[dict[str, Any]] = []

    def news_refs(self) -> list[NewsRef]:
        return self.refs

    def write_news(self, *, provider, started_at, finished_at, status, entries, errors):
        self.runs.append(
            {
                "provider": provider,
                "status": status,
                "entries": list(entries),
                "errors": dict(errors),
                "took": finished_at - started_at,
            }
        )
        return len(self.runs), [StoredNews(i + 1, e, True, e.links) for i, e in enumerate(entries)]


class FixedProvider:
    def __init__(self, name: str, batch: NewsBatch | Exception) -> None:
        self.name = name
        self._batch = batch

    def fetch(self, securities, since):
        if isinstance(self._batch, Exception):
            raise self._batch
        return self._batch


class TestCollectNews:
    def test_a_run_per_source_with_status(self):
        provider, _ = _yahoo({"SAP.DE": [_item(1), _item(2)], "ALV.DE": RuntimeError("429")})
        store = FakeStore([SAP, ALV])
        result = collect_news(store, [provider], since=NOW - timedelta(days=7), now=lambda: NOW)
        [run] = store.runs
        assert (run["provider"], run["status"]) == ("yahoo", "partial")
        assert len(run["entries"]) == 2
        assert set(run["errors"]) == {ALV.isin}
        assert all(isinstance(stored.entry, NewsEntry) for stored in result.stored)
        assert result.status == {"yahoo": "partial"}

    def test_older_than_since_is_skipped(self):
        provider, _ = _yahoo({"SAP.DE": [_item(1)]})
        store = FakeStore([SAP])
        collect_news(store, [provider], since=NOW, now=lambda: NOW)
        assert store.runs[0]["entries"] == []
        assert store.runs[0]["status"] == "success"

    def test_a_failing_source_does_not_stop_the_others(self):
        good, _ = _yahoo({"SAP.DE": [_item(1)]})
        store = FakeStore([SAP])
        result = collect_news(
            store,
            [FixedProvider("broken", RuntimeError("down")), good],
            since=NOW - timedelta(days=7),
            now=lambda: NOW,
        )
        assert [(r["provider"], r["status"]) for r in store.runs] == [
            ("broken", "failed"),
            ("yahoo", "success"),
        ]
        assert result.status == {"broken": "failed", "yahoo": "success"}

    def test_all_securities_failing_is_failed(self):
        provider, _ = _yahoo({"SAP.DE": RuntimeError("429")})
        store = FakeStore([SAP])
        collect_news(store, [provider], since=NOW - timedelta(days=7), now=lambda: NOW)
        assert store.runs[0]["status"] == "failed"
