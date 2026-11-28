"""News im Schema ``market_data`` (D6.2, Port ``NewsStore``).

Ein Abruf ist eine Transaktion: ``news_fetch_run`` mit Ende, Ergebnis und Fehlern, dazu die
Meldungen und ihre Zuordnungen. Eine Meldung, die schon gespeichert ist (gleiche kanonische URL
oder gleiche Schlagzeile, Quelle und Tag), bekommt nur neue Zuordnungen; eine bekannte Zuordnung
fuegt nichts an. Der Lauf ist nur anfuegbar: Erst wird geprueft, was neu ist, dann kommt der Lauf
mit seinen Zahlen, dann kommen Meldungen und Zuordnungen. Die Abdeckung mit allen Listings ist
die Liste der Wertpapiere fuer den Abruf.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING

from sqlalchemy import insert, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from va_platform.db import session_scope

from ...application.news import StoredNews
from ...domain.news import NewsEntry, NewsLink, NewsRef
from .models import Listing as ListingRow
from .models import NewsFetchRun, NewsItem
from .models import NewsLink as NewsLinkRow
from .repository import MarketDataRepository

if TYPE_CHECKING:
    from datetime import datetime

    from sqlalchemy import Connection, Engine

    from ...application.news import NewsRunStatus


class PostgresNewsStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def news_refs(self) -> list[NewsRef]:
        """Die juengste Abdeckung; Symbole aus Abdeckung und Listings, gefragt wird mit dem
        Symbol der Fundamentaldaten, sonst dem der Kurse."""
        with session_scope(self._engine) as session:
            items = MarketDataRepository(session).get_coverage()
        if not items:
            return []
        with self._engine.connect() as conn:
            rows = conn.execute(
                select(ListingRow.isin, ListingRow.symbol).where(
                    ListingRow.isin.in_([item.isin for item in items]),
                    ListingRow.symbol.is_not(None),
                )
            ).all()
        listed: dict[str, set[str]] = defaultdict(set)
        for isin, symbol in rows:
            if symbol:
                listed[isin].add(symbol)
        refs = []
        for item in sorted(items, key=lambda i: i.isin):
            own = {s for s in (item.fundamentals_symbol, item.price_symbol) if s}
            refs.append(
                NewsRef(
                    isin=item.isin,
                    name=item.name,
                    symbols=frozenset(own | listed[item.isin]),
                    query_symbol=item.fundamentals_symbol or item.price_symbol,
                    asset_class=item.asset_class,
                )
            )
        return refs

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
        with self._engine.begin() as conn:
            known = _known_items(conn, entries)
            ids = [
                known.get(entry.item.url_hash, known.get(entry.item.dedupe_key))
                for entry in entries
            ]
            linked = _known_links(conn, [i for i in ids if i is not None])
            new_links = [
                [
                    link
                    for link in entry.links
                    if news_id is None or (news_id, link.isin, link.matched_by) not in linked
                ]
                for entry, news_id in zip(entries, ids, strict=True)
            ]
            run_id = conn.execute(
                insert(NewsFetchRun)
                .values(
                    provider=provider,
                    started_at=started_at,
                    finished_at=finished_at,
                    status=status,
                    item_count=sum(news_id is None for news_id in ids),
                    link_count=sum(len(links) for links in new_links),
                    error_count=len(errors),
                    errors=[
                        {"isin": isin, "message": message}
                        for isin, message in sorted(errors.items())
                    ],
                )
                .returning(NewsFetchRun.id)
            ).scalar_one()
            stored: list[StoredNews] = []
            for entry, known_id, links in zip(entries, ids, new_links, strict=True):
                news_id = known_id if known_id is not None else _insert_item(conn, entry, run_id)
                for link in links:
                    _insert_link(conn, news_id, link, run_id)
                stored.append(StoredNews(news_id, entry, known_id is None, tuple(links)))
        return int(run_id), stored


def _known_items(conn: Connection, entries: Sequence[NewsEntry]) -> dict[str, int]:
    """Je ``url_hash`` und ``dedupe_key`` der Eingabe die ID einer schon gespeicherten Meldung."""
    if not entries:
        return {}
    hashes = [entry.item.url_hash for entry in entries]
    keys = [entry.item.dedupe_key for entry in entries]
    rows = conn.execute(
        select(NewsItem.id, NewsItem.url_hash, NewsItem.dedupe_key)
        .where(or_(NewsItem.url_hash.in_(hashes), NewsItem.dedupe_key.in_(keys)))
        .order_by(NewsItem.id)
    ).all()
    known: dict[str, int] = {}
    for row in rows:
        known.setdefault(row.url_hash, row.id)
        known.setdefault(row.dedupe_key, row.id)
    return known


def _known_links(conn: Connection, news_ids: Sequence[int]) -> set[tuple[int, str, str]]:
    if not news_ids:
        return set()
    rows = conn.execute(
        select(NewsLinkRow.news_id, NewsLinkRow.isin, NewsLinkRow.matched_by).where(
            NewsLinkRow.news_id.in_(sorted(set(news_ids)))
        )
    ).all()
    return {(row.news_id, row.isin, row.matched_by) for row in rows}


def _insert_item(conn: Connection, entry: NewsEntry, run_id: int) -> int:
    item = entry.item
    created = conn.execute(
        pg_insert(NewsItem)
        .values(
            provider=item.provider,
            provider_id=item.provider_id,
            url=item.url,
            url_hash=item.url_hash,
            dedupe_key=item.dedupe_key,
            title=item.title,
            snippet=item.snippet,
            published_at=item.published_at,
            fetched_at=item.fetched_at,
            source=item.source,
            language=item.language,
            kind=item.kind,
            news_fetch_run_id=run_id,
        )
        .on_conflict_do_nothing()
        .returning(NewsItem.id)
    ).first()
    if created is not None:
        return int(created[0])
    # Gleichzeitig gespeichert (zweiter Abruf): die erste Fassung bleibt
    return int(
        conn.execute(
            select(NewsItem.id)
            .where(or_(NewsItem.url_hash == item.url_hash, NewsItem.dedupe_key == item.dedupe_key))
            .order_by(NewsItem.id)
            .limit(1)
        ).scalar_one()
    )


def _insert_link(conn: Connection, news_id: int, link: NewsLink, run_id: int) -> None:
    conn.execute(
        pg_insert(NewsLinkRow)
        .values(
            news_id=news_id,
            isin=link.isin,
            matched_by=link.matched_by,
            relevance=link.relevance,
            confidence=link.confidence,
            news_fetch_run_id=run_id,
        )
        .on_conflict_do_nothing(constraint="uq_news_link_news_id_isin_matched_by")
    )
