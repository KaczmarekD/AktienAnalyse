"""News in portfolio (D6.4, docs/architecture/depot/news.md).

portfolio haelt eine Kopie der Meldungen, die ein gehaltenes Wertpapier betreffen
(``news_view``): je Meldung, ISIN und Herkunft der Zuordnung eine Zeile. Daraus entstehen die
News eines Depots (``group``), die Zahlen fuer ``portfolio.news.matched`` (``matched``) und die
Hinweise HIN-N01/N02 (``va_portfolio.domain.hints``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Sequence
    from datetime import datetime

RELEVANCE_ORDER = {"main": 0, "mention": 1}
# Nur Links ins Web; ``javascript:`` oder ``data:`` kaemen sonst bis ins UI
WEB_SCHEMES = ("http://", "https://")


@dataclass(frozen=True)
class NewsMention:
    """Eine Meldung zu einer ISIN, wie market-data sie zugeordnet hat; ohne Volltext."""

    news_id: int
    isin: str
    title: str
    url: str
    source: str
    published_at: datetime
    kind: str
    language: str
    snippet: str | None
    matched_by: str
    relevance: str
    confidence: float
    received_at: datetime | None = None  # wann portfolio sie gespeichert hat


@dataclass(frozen=True)
class NewsLinkRef:
    isin: str
    matched_by: str
    relevance: str
    confidence: float


@dataclass(frozen=True)
class DepotNewsItem:
    """Eine Meldung mit ihren Zuordnungen zu Positionen des Depots."""

    news_id: int
    title: str
    url: str
    source: str
    published_at: datetime
    kind: str
    language: str
    snippet: str | None
    received_at: datetime
    new: bool  # nach der Marke "gelesen bis" eingegangen
    links: tuple[NewsLinkRef, ...]


@dataclass(frozen=True)
class DepotNews:
    depot_id: int
    read_until: datetime | None
    items: list[DepotNewsItem]


@dataclass(frozen=True)
class SecurityNews:
    """D6.5: die News zu einem Wertpapier aus den eigenen Depots."""

    isin: str
    read_until: datetime | None
    items: list[DepotNewsItem]


@dataclass(frozen=True)
class ReadMarker:
    """Die Marke "gelesen bis" (``news_read_marker``); gueltig ist die juengste."""

    read_until: datetime
    at: datetime


@dataclass(frozen=True)
class Matched:
    """Neue Meldungen zu einem Depot, fuer ``portfolio.news.matched`` (nur Zahlen)."""

    depot_id: int
    owner_user_id: int
    count: int
    adhoc: int  # davon Ad-hoc-Mitteilungen als Hauptthema


def newest_first(mentions: Iterable[NewsMention]) -> list[NewsMention]:
    """Neueste Meldung zuerst, bei Gleichstand die juengere ID; darin nach ISIN und Herkunft."""
    return sorted(
        mentions,
        key=lambda m: (-m.published_at.timestamp(), -m.news_id, m.isin, m.matched_by),
    )


def group(mentions: Sequence[NewsMention], read_until: datetime | None) -> list[DepotNewsItem]:
    """Je Meldung ein Eintrag, neueste zuerst; Hauptthemen vor Erwaehnungen. Eingegangen ist sie,
    als portfolio sie zum ersten Mal fuer eine dieser ISINs gespeichert hat."""
    by_id: dict[int, list[NewsMention]] = {}
    for mention in newest_first(mentions):
        by_id.setdefault(mention.news_id, []).append(mention)
    items = []
    for rows in by_id.values():
        first = rows[0]
        received = min(m.received_at or m.published_at for m in rows)
        links = sorted(
            (NewsLinkRef(m.isin, m.matched_by, m.relevance, m.confidence) for m in rows),
            key=lambda link: (RELEVANCE_ORDER.get(link.relevance, 9), link.isin, link.matched_by),
        )
        items.append(
            DepotNewsItem(
                news_id=first.news_id,
                title=first.title,
                url=first.url,
                source=first.source,
                published_at=first.published_at,
                kind=first.kind,
                language=first.language,
                snippet=first.snippet,
                received_at=received,
                new=read_until is None or received > read_until,
                links=tuple(links),
            )
        )
    return items


def matched(
    new: Sequence[NewsMention], depots: Iterable[tuple[int, int, Collection[str]]]
) -> list[Matched]:
    """Je Depot (ID, Besitzer, ISINs des neuesten Depotstands) die Zahl neuer Meldungen."""
    result = []
    for depot_id, owner, isins in depots:
        held = set(isins)
        rows = [m for m in new if m.isin in held]
        if not rows:
            continue
        adhoc = {m.news_id for m in rows if m.kind == "adhoc" and m.relevance == "main"}
        result.append(Matched(depot_id, owner, len({m.news_id for m in rows}), len(adhoc)))
    return result
