"""GDELT DOC 2.0 als Ersatzquelle der News (D6.6, NEWS-10; docs/architecture/depot/news.md).

GDELT erlaubt die Nutzung mit Quellenangabe (Recherche 11/2026); die Meldungen tragen
``provider = gdelt`` und als Quelle die Domain des Mediums mit dem Zusatz ``(GDELT)``. Gefragt wird je Aktie mit Namen einmal,
Deutsch und Englisch (``sourcelang``), hoechstens eine Anfrage je ``GDELT_PAUSE`` Sekunden. Die
Zuordnung laeuft ueber den Namen in der Schlagzeile (``name_matches``, ``matched_by = name``):
GDELT sucht im ganzen Text, die Schlagzeile allein nennt das Unternehmen oft nicht.

Live-Pruefung 02.12.2026: ``articles`` mit ``url``, ``title``, ``seendate`` (``YYYYMMDDTHHMMSSZ``),
``domain``, ``language`` (``English``, ``German``); zu viele Anfragen ergeben HTTP 429 mit Text
statt JSON, auch noch einige Zeit nach dem Verstoss. Deshalb endet ein Abruf beim ersten 429; der
naechste Termin versucht es wieder. Feldnamen und Parameter stehen nur am Kopf dieser Datei.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import requests

from ..application.news import NewsBatch
from ..domain.news import NewsRef, RawNews, company_name, name_matches
from .http import USER_AGENT

log = logging.getLogger(__name__)

GDELT_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
# Felder einer Antwort von ``mode=ArtList``
GDELT_FIELDS = {
    "articles": "articles",
    "url": "url",
    "title": "title",
    "seen": "seendate",
    "domain": "domain",
    "language": "language",
}
GDELT_SEEN_FORMAT = "%Y%m%dT%H%M%SZ"
GDELT_SINCE_FORMAT = "%Y%m%d%H%M%S"
# Sprachen, die der Abruf annimmt: Name bei GDELT -> Kuerzel in news_item.language
GDELT_LANGUAGES = {"German": "de", "English": "en"}
GDELT_QUERY_LANGUAGES = "(sourcelang:german OR sourcelang:english)"
GDELT_MAX_RECORDS = 25
GDELT_PAUSE = 6.0  # Sekunden zwischen zwei Anfragen; GDELT verlangt mindestens 5
GDELT_BUDGET = timedelta(
    minutes=10
)  # wie bei yfinance: der Consumer ist derselbe wie im Wochenlauf
GDELT_TIMEOUT = 30.0
GDELT_ATTRIBUTION = "GDELT"  # Quellenangabe hinter der Domain des Mediums
RATE_LIMITED = "Ratenlimit von GDELT, der naechste Abruf versucht es wieder"

# Eine Anfrage: Parameter -> (HTTP-Status, Text der Antwort)
Get = Callable[[Mapping[str, str]], tuple[int, str]]


def http_get(params: Mapping[str, str]) -> tuple[int, str]:
    response = requests.get(
        GDELT_URL, params=dict(params), headers={"User-Agent": USER_AGENT}, timeout=GDELT_TIMEOUT
    )
    return response.status_code, response.text


def _query(ref: NewsRef) -> str:
    name = company_name(ref.name or "").replace('"', "")
    return f'"{name}" {GDELT_QUERY_LANGUAGES}'


def _seen(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value, GDELT_SEEN_FORMAT).replace(tzinfo=UTC)
    except ValueError:
        return None


def raw_articles(ref: NewsRef, answer: Any) -> list[RawNews]:
    """Die Artikel einer Antwort, die das Wertpapier in der Schlagzeile nennen und eine der
    angenommenen Sprachen haben."""
    articles = answer.get(GDELT_FIELDS["articles"], []) if isinstance(answer, dict) else []
    found = []
    for article in articles if isinstance(articles, list) else []:
        if not isinstance(article, dict):
            continue
        title, url = article.get(GDELT_FIELDS["title"]), article.get(GDELT_FIELDS["url"])
        language = GDELT_LANGUAGES.get(str(article.get(GDELT_FIELDS["language"])))
        seen = _seen(article.get(GDELT_FIELDS["seen"]))
        if not isinstance(title, str) or not isinstance(url, str) or language is None:
            continue
        if seen is None or not name_matches(ref, title):
            continue
        domain = article.get(GDELT_FIELDS["domain"])
        source = f"{domain} ({GDELT_ATTRIBUTION})" if isinstance(domain, str) else GDELT_ATTRIBUTION
        found.append(
            RawNews(
                provider_id=url,
                title=title,
                url=url,
                published_at=seen,
                source=source,
                language=language,
                matched_by="name",
            )
        )
    return found


class GdeltNews:
    """``NewsProvider`` ueber GDELT DOC 2.0, Ersatzquelle (``fallback``): ``collect_news`` fragt
    sie nur nach Wertpapieren ohne Treffer bei yfinance."""

    name = "gdelt"
    fallback = True

    def __init__(
        self,
        *,
        get: Get = http_get,
        pause: float = GDELT_PAUSE,
        budget: timedelta = GDELT_BUDGET,
        sleep: Callable[[float], object] = time.sleep,
        timer: Callable[[], float] = time.monotonic,
    ) -> None:
        self._get = get
        self._pause = pause
        self._budget = budget.total_seconds()
        self._sleep = sleep
        self._timer = timer

    def fetch(self, securities: Sequence[NewsRef], since: datetime) -> NewsBatch:
        wanted = [
            ref
            for ref in securities
            if ref.asset_class == "equity" and len(company_name(ref.name or "")) >= 2
        ]
        raw: list[tuple[str, RawNews]] = []
        errors: dict[str, str] = {}
        deadline = self._timer() + self._budget
        asked = 0
        for index, ref in enumerate(wanted):
            if self._timer() >= deadline:
                errors.update({r.isin: "Zeitbudget des Abrufs erschoepft" for r in wanted[index:]})
                break
            if asked and self._pause:
                self._sleep(self._pause)
            asked += 1
            params = {
                "query": _query(ref),
                "mode": "ArtList",
                "format": "json",
                "maxrecords": str(GDELT_MAX_RECORDS),
                "sort": "DateDesc",
                "startdatetime": since.astimezone(UTC).strftime(GDELT_SINCE_FORMAT),
            }
            try:
                status, text = self._get(params)
            except Exception as error:
                errors[ref.isin] = f"{type(error).__name__}: {error}"
                continue
            if status == 429:
                log.warning("GDELT drosselt: Abruf nach %d Anfragen beendet", asked)
                errors.update({r.isin: RATE_LIMITED for r in wanted[index:]})
                break
            if status != 200:
                errors[ref.isin] = f"HTTP {status}"
                continue
            try:
                answer = json.loads(text)
            except json.JSONDecodeError:
                errors[ref.isin] = f"keine Daten: {text[:100]}"
                continue
            raw.extend((ref.isin, news) for news in raw_articles(ref, answer))
        return NewsBatch(raw, errors, asked=len(wanted), language="en")
