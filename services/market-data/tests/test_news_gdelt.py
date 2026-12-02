"""GDELT als Ersatzquelle der News (D6.6, NEWS-10; docs/architecture/depot/news.md).

- Namensabgleich (``matched_by = name``) nur ueber die Schlagzeile: „SAP“ trifft nicht „SAPPI“.
  Kurze (hoechstens drei Zeichen) oder allgemeine Namen brauchen ihr Kuerzel (genau so
  geschrieben), den vollen Namen mit Rechtsform oder die ISIN.
- ``GdeltNews`` fragt je Aktie mit Namen einmal, Deutsch und Englisch, mit Pause dazwischen. Ein
  429 beendet den Abruf (der naechste Termin versucht es wieder), eine Antwort ohne JSON oder ein
  Fehler kostet nur das Wertpapier, nach dem Zeitbudget ist Schluss.
- ``collect_news`` fragt eine Ersatzquelle nur nach Wertpapieren ohne Treffer der vorherigen.

Antworten im Aufbau der Live-Pruefung vom 02.12.2026 (``articles`` mit ``url``, ``title``,
``seendate``, ``domain``, ``language``); Schlagzeilen und Adressen sind ausgedacht.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from va_market_data.adapters.gdelt import (
    GDELT_BUDGET,
    GDELT_PAUSE,
    RATE_LIMITED,
    GdeltNews,
)
from va_market_data.application.news import NewsBatch, StoredNews, collect_news
from va_market_data.domain.news import NewsRef, RawNews, name_matches, normalize

SAP = NewsRef("DE0007164600", "SAP SE", frozenset({"SAP.DE", "SAP"}), "SAP.DE", "equity")
HENSOLDT = NewsRef("DE000HAG0005", "Hensoldt AG", frozenset({"HAG.DE"}), "HAG.DE", "equity")
CONTI = NewsRef("DE0005439004", "Continental AG", frozenset({"CON.DE"}), "CON.DE", "equity")
WORLD = NewsRef("IE00B4L5Y983", "iShares Core MSCI World", frozenset({"EUNL.DE"}), "EUNL.DE", "etf")
SINCE = datetime(2026, 11, 25, 8, 0, tzinfo=UTC)
NOW = datetime(2026, 12, 2, 8, 0, tzinfo=UTC)


def _article(n: int, title: str, *, language: str = "German", seen: str = "20261201T091500Z"):
    return {
        "url": f"https://news.example.de/artikel/{n}.html",
        "url_mobile": "",
        "title": title,
        "seendate": seen,
        "socialimage": "",
        "domain": "news.example.de",
        "language": language,
        "sourcecountry": "Germany",
    }


class FakeHttp:
    """Antworten je Aufruf der Reihe nach: (Status, Text) oder eine Ausnahme."""

    def __init__(self, *answers: tuple[int, str] | Exception) -> None:
        self.answers = list(answers)
        self.calls: list[Mapping[str, str]] = []

    def __call__(self, params: Mapping[str, str]) -> tuple[int, str]:
        self.calls.append(params)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def _json(*articles: dict[str, Any]) -> tuple[int, str]:
    return 200, json.dumps({"articles": list(articles)})


class Sleeps:
    def __init__(self) -> None:
        self.calls: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


class TestNameMatches:
    def test_the_name_as_a_whole_word(self):
        assert name_matches(HENSOLDT, "Hensoldt wins a radar order")
        assert not name_matches(HENSOLDT, "Rheinmetall wins a radar order")

    def test_a_short_name_only_as_written(self):
        assert name_matches(SAP, "SAP-Aktie legt zu")
        assert not name_matches(SAP, "Maple sap season starts early")
        assert not name_matches(SAP, "SAPPI reports higher pulp prices")

    def test_a_general_name_needs_more(self):
        assert not name_matches(CONTI, "Continental breakfast trends in hotels")
        assert name_matches(CONTI, "Continental AG hebt die Prognose an")
        assert name_matches(CONTI, "CON gains after strong tyre sales")

    def test_the_isin_always_counts(self):
        assert name_matches(CONTI, "Ad-hoc: DE0005439004 Continental breakfast")

    def test_without_name_nothing(self):
        assert not name_matches(NewsRef("DE000A0Z2ZZ5", None, frozenset(), None, "equity"), "x")


class TestNormalize:
    def test_a_name_match_with_its_language(self):
        raw = RawNews(
            provider_id="https://news.example.de/artikel/1.html",
            title="Hensoldt gewinnt Radarauftrag",
            url="https://news.example.de/artikel/1.html",
            published_at=NOW,
            source="news.example.de",
            language="de",
            matched_by="name",
        )
        entry = normalize(raw, provider="gdelt", query=HENSOLDT, refs=(HENSOLDT,), fetched_at=NOW)
        assert entry is not None
        assert entry.item.language == "de"
        [link] = entry.links
        assert (link.isin, link.matched_by, link.relevance) == (HENSOLDT.isin, "name", "main")
        assert link.confidence < 1


class TestGdeltNews:
    def _provider(self, http: FakeHttp, sleeps: Sleeps | None = None, timer=None) -> GdeltNews:
        clock = iter(range(1000))
        return GdeltNews(
            get=http,
            sleep=sleeps or Sleeps(),
            timer=timer or (lambda: float(next(clock))),
        )

    def test_one_query_per_stock_with_name_and_languages(self):
        http = FakeHttp(_json(_article(1, "Hensoldt gewinnt Radarauftrag")))
        batch = self._provider(http).fetch([HENSOLDT, WORLD], SINCE)
        [params] = http.calls  # ETFs fragt GDELT nicht
        assert '"Hensoldt"' in params["query"]
        assert "sourcelang:german" in params["query"]
        assert "sourcelang:english" in params["query"]
        assert (params["mode"], params["format"]) == ("ArtList", "json")
        assert params["startdatetime"] == "20261125080000"
        [(isin, raw)] = batch.raw
        assert (isin, raw.title, raw.source, raw.language, raw.matched_by) == (
            HENSOLDT.isin,
            "Hensoldt gewinnt Radarauftrag",
            "news.example.de (GDELT)",  # Quellenangabe
            "de",
            "name",
        )
        assert raw.published_at == datetime(2026, 12, 1, 9, 15, tzinfo=UTC)
        assert (batch.asked, batch.errors) == (1, {})

    def test_only_titles_with_the_name_and_known_languages(self):
        http = FakeHttp(
            _json(
                _article(1, "Ukraine wird zum Ruestungsproduzenten"),  # Name nur im Text
                _article(2, "Hensoldt hebt Prognose an", language="English"),
                _article(3, "Hensoldt remporte un contrat", language="French"),
            )
        )
        batch = self._provider(http).fetch([HENSOLDT], SINCE)
        assert [(raw.title, raw.language) for _, raw in batch.raw] == [
            ("Hensoldt hebt Prognose an", "en")
        ]

    def test_a_pause_between_queries(self):
        http = FakeHttp(_json(), _json())
        sleeps = Sleeps()
        self._provider(http, sleeps).fetch([HENSOLDT, CONTI], SINCE)
        assert sleeps.calls == [GDELT_PAUSE]

    def test_rate_limited_stops_the_run(self):
        http = FakeHttp((429, "Please limit requests to one every 5 seconds"))
        batch = self._provider(http).fetch([HENSOLDT, CONTI, SAP], SINCE)
        assert len(http.calls) == 1
        assert batch.errors == {i.isin: RATE_LIMITED for i in (HENSOLDT, CONTI, SAP)}

    def test_no_json_or_an_error_costs_the_security(self):
        http = FakeHttp((200, "The specified phrase is too short."), TimeoutError("read"), _json())
        batch = self._provider(http).fetch([SAP, CONTI, HENSOLDT], SINCE)
        assert len(http.calls) == 3
        assert set(batch.errors) == {SAP.isin, CONTI.isin}
        assert batch.raw == []

    def test_after_the_budget_the_rest_are_errors(self):
        times = iter([0.0, 1.0, GDELT_BUDGET.total_seconds() + 1])
        http = FakeHttp(_json())
        batch = self._provider(http, timer=lambda: next(times)).fetch([HENSOLDT, CONTI], SINCE)
        assert len(http.calls) == 1
        assert set(batch.errors) == {CONTI.isin}


class FakeStore:
    def __init__(self, refs: list[NewsRef]) -> None:
        self.refs = refs
        self.runs: list[dict[str, Any]] = []

    def news_refs(self) -> list[NewsRef]:
        return self.refs

    def write_news(self, *, provider, started_at, finished_at, status, entries, errors):
        del started_at, finished_at
        self.runs.append({"provider": provider, "status": status, "errors": dict(errors)})
        return len(self.runs), [StoredNews(i + 1, e, True, e.links) for i, e in enumerate(entries)]


class FixedProvider:
    def __init__(self, name: str, batch: NewsBatch) -> None:
        self.name = name
        self._batch = batch

    def fetch(self, securities, since):
        del securities, since
        return self._batch


class RecordingProvider(FixedProvider):
    fallback = True

    def __init__(self, name: str, batch: NewsBatch) -> None:
        super().__init__(name, batch)
        self.asked: list[str] = []

    def fetch(self, securities, since):
        self.asked = [ref.isin for ref in securities]
        return super().fetch(securities, since)


def test_a_fallback_source_only_for_securities_without_hits():
    hit = RawNews(
        provider_id="1",
        title="SAP shares rise",
        url="https://finance.example.com/news/1.html",
        published_at=NOW - timedelta(hours=1),
        source="Example Wire",
        tickers=("SAP",),
    )
    yahoo = FixedProvider("yahoo", NewsBatch(raw=[(SAP.isin, hit)], asked=2))
    gdelt = RecordingProvider("gdelt", NewsBatch())
    store = FakeStore([SAP, HENSOLDT])
    collect_news(store, [yahoo, gdelt], since=SINCE, now=lambda: NOW)
    assert gdelt.asked == [HENSOLDT.isin]
    assert [run["provider"] for run in store.runs] == ["yahoo", "gdelt"]


def test_old_news_are_no_hit():
    """yfinance liefert immer die juengsten zehn; aeltere als ``since`` zaehlen nicht als Treffer."""
    old = RawNews(
        provider_id="2",
        title="Hensoldt order from last month",
        url="https://finance.example.com/news/2.html",
        published_at=SINCE - timedelta(days=20),
        source="Example Wire",
        tickers=("HAG.DE",),
    )
    yahoo = FixedProvider("yahoo", NewsBatch(raw=[(HENSOLDT.isin, old)], asked=1))
    gdelt = RecordingProvider("gdelt", NewsBatch())
    collect_news(FakeStore([HENSOLDT]), [yahoo, gdelt], since=SINCE, now=lambda: NOW)
    assert gdelt.asked == [HENSOLDT.isin]
