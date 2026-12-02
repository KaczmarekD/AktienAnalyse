"""Anwendungsfall News abrufen (D6.2, NEWS-03, 04, 06; docs/architecture/depot/news.md).

Je Quelle (Port ``NewsProvider``) ein Abruflauf ueber die Abdeckung: abrufen, normieren,
Duplikate zusammenfassen, speichern (``news_fetch_run``, ``news_item``, ``news_link`` in einer
Transaktion). Faellt eine Quelle aus, laufen die anderen weiter (NEWS-06): Der Fehler steht im
Log und im Abruflauf, Status ``partial`` bei einzelnen Wertpapieren, ``failed`` ohne ein einziges.
Meldungen vor ``since`` fallen weg; die Quellen liefern ohnehin nur die juengsten.

Ersatzquellen (D6.6, NEWS-10, Attribut ``fallback`` am Adapter, heute GDELT) fragen nur nach den
Wertpapieren, zu denen die Quellen davor in diesem Abruf nichts im Zeitraum (ab ``since``)
geliefert haben.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal, Protocol

from ..domain.news import NewsEntry, NewsLink, NewsRef, RawNews, merge, normalize

log = logging.getLogger(__name__)

NewsRunStatus = Literal["success", "partial", "failed"]
NEWS_RUN_STATUSES: tuple[NewsRunStatus, ...] = ("success", "partial", "failed")
MAX_ERROR = 200  # Zeichen je Fehlermeldung im Abruflauf
NEWS_LOOKBACK = timedelta(days=7)  # D6.3: aeltere Meldungen speichert der Abruf nicht


@dataclass(frozen=True)
class NewsBatch:
    """Was eine Quelle liefert: je gefragtem Wertpapier (ISIN) die Meldungen, Fehler je ISIN."""

    raw: list[tuple[str, RawNews]] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)
    asked: int = 0  # gefragte Wertpapiere
    language: str = "en"


class NewsProvider(Protocol):
    """Eine Quelle der News (yfinance, GDELT, spaeter EQS-Postfach); wirft nie. Ein Adapter mit
    ``fallback = True`` ist Ersatzquelle (D6.6)."""

    name: str

    def fetch(self, securities: Sequence[NewsRef], since: datetime) -> NewsBatch: ...


@dataclass(frozen=True)
class StoredNews:
    """Eine gespeicherte Meldung: ihre ID, ob sie neu ist und ihre in diesem Lauf neuen
    Zuordnungen (bei einer neuen Meldung alle)."""

    news_id: int
    entry: NewsEntry
    new: bool
    new_links: tuple[NewsLink, ...]


class NewsStore(Protocol):
    def news_refs(self) -> list[NewsRef]:
        """Die Wertpapiere der juengsten Abdeckung mit allen bekannten Symbolen."""
        ...

    def write_news(
        self,
        *,
        provider: str,
        started_at: datetime,
        finished_at: datetime,
        status: NewsRunStatus,
        entries: Sequence[NewsEntry],
        errors: Mapping[str, str],
    ) -> tuple[int, list[StoredNews]]:
        """Ein Abruflauf in einer Transaktion; je Meldung ihre ID und ob sie neu ist."""
        ...


@dataclass(frozen=True)
class NewsCollection:
    stored: list[StoredNews] = field(default_factory=list)
    status: dict[str, NewsRunStatus] = field(default_factory=dict)


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _status(batch: NewsBatch) -> NewsRunStatus:
    if not batch.errors:
        return "success"
    return "failed" if len(batch.errors) >= batch.asked else "partial"


def collect_news(
    store: NewsStore,
    providers: Sequence[NewsProvider],
    *,
    since: datetime,
    now: Callable[[], datetime] = _utcnow,
) -> NewsCollection:
    """Alle Quellen nacheinander; eine Quelle, die wirft, ergibt einen Lauf ``failed``."""
    refs = store.news_refs()
    by_isin = {ref.isin: ref for ref in refs}
    result = NewsCollection()
    hits: set[str] = set()  # Wertpapiere mit Meldungen der Quellen davor
    for provider in providers:
        started = now()
        # D6.6: eine Ersatzquelle nur fuer Wertpapiere ohne Treffer
        asked = (
            [r for r in refs if r.isin not in hits]
            if getattr(provider, "fallback", False)
            else refs
        )
        try:
            batch = provider.fetch(asked, since)
        except Exception as error:
            log.warning("News von %s nicht abrufbar", provider.name, exc_info=True)
            batch = NewsBatch(errors={"*": f"{type(error).__name__}: {error}"[:MAX_ERROR]})
        entries = [
            entry
            for isin, raw in batch.raw
            if raw.published_at >= since
            and isin in by_isin
            and (
                entry := normalize(
                    raw,
                    provider=provider.name,
                    query=by_isin[isin],
                    refs=refs,
                    fetched_at=started,
                    language=batch.language,
                )
            )
            is not None
        ]
        # Treffer nur im Zeitraum: yfinance liefert immer die juengsten zehn, auch alte
        hits.update(isin for isin, raw in batch.raw if raw.published_at >= since)
        status = _status(batch)
        if batch.errors:
            log.warning(
                "News von %s: %d Wertpapiere ohne Abruf (%s)",
                provider.name,
                len(batch.errors),
                ", ".join(sorted(batch.errors)[:10]),
            )
        errors = {isin: message[:MAX_ERROR] for isin, message in batch.errors.items()}
        _, stored = store.write_news(
            provider=provider.name,
            started_at=started,
            finished_at=now(),
            status=status,
            entries=merge(entries),
            errors=errors,
        )
        result.stored.extend(stored)
        result.status[provider.name] = status
    return result
