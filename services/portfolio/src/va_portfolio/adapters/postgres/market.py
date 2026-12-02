"""Kopien der Marktdaten im Schema ``portfolio`` (D3.4, Port ``MarketStore``).

Nur ``INSERT`` und ``SELECT``. Gelesen wird je ISIN bzw. Waehrung die juengste Zeile
(``DISTINCT ON``): Stammdaten nach ``as_of``, Kurse und Waehrungskurse nach Handelstag, Scores
(D4.2) nach Bewertungslauf, bei Gleichstand die zuletzt empfangene. Die News (D6.4) stehen je
Meldung, ISIN und Herkunft einmal (``ON CONFLICT DO NOTHING``).
"""

from __future__ import annotations

from dataclasses import asdict, fields
from typing import TYPE_CHECKING, Any

from sqlalchemy import insert, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from va_platform.db import session_scope

from ...domain.news import NewsMention
from ...domain.valuation import Market, Quote, Score, SecurityInfo
from .models import FxView, NewsView, PriceView, ScoreView, SecurityView

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from datetime import date, datetime

    from sqlalchemy import Engine

    from ...application.market import FxRate, SecurityCopy

_SECURITIES = """
SELECT DISTINCT ON (isin) isin, name, asset_class, currency
FROM portfolio.security_view WHERE isin = ANY(:isins)
ORDER BY isin, as_of DESC, id DESC
"""
_QUOTES = """
SELECT DISTINCT ON (isin) isin, trade_date, close, currency, percent_of_par, source, symbol
FROM portfolio.price_view WHERE isin = ANY(:isins)
ORDER BY isin, trade_date DESC, id DESC
"""
# D5.2: je ISIN der zweitjuengste Bewertungslauf, darin die zuletzt empfangene Zeile
_PREVIOUS_SCORES = """
SELECT DISTINCT ON (isin) isin, scoring_run_id, as_of, payload FROM (
    SELECT *, dense_rank() OVER (PARTITION BY isin ORDER BY scoring_run_id DESC) AS run_rank
    FROM portfolio.score_view WHERE isin = ANY(:isins)
) ranked WHERE run_rank = 2
ORDER BY isin, id DESC
"""
_PAYLOADS = """
SELECT DISTINCT ON (isin) isin, payload
FROM portfolio.security_view WHERE isin = ANY(:isins)
ORDER BY isin, as_of DESC, id DESC
"""
_SCORES = """
SELECT DISTINCT ON (isin) isin, scoring_run_id, as_of, payload
FROM portfolio.score_view WHERE isin = ANY(:isins)
ORDER BY isin, scoring_run_id DESC, id DESC
"""
# D5.5: die Titel des Rankings eines Bewertungslaufs, je ISIN die juengste Zeile
_UNIVERSE = """
SELECT DISTINCT ON (isin) isin, scoring_run_id, as_of, payload
FROM portfolio.score_view
WHERE scoring_run_id = :run AND payload ->> 'reference' = 'universe'
ORDER BY isin, id DESC
"""
# D7.4: der Stand zu einem Tag (Beginn eines Berichtszeitraums): Kurse und Waehrungskurse bis zu
# diesem Handelstag, Scores der Bewertungslaeufe mit Abruf bis dahin
_QUOTES_ON = """
SELECT DISTINCT ON (isin) isin, trade_date, close, currency, percent_of_par, source, symbol
FROM portfolio.price_view WHERE isin = ANY(:isins) AND trade_date <= :day
ORDER BY isin, trade_date DESC, id DESC
"""
_SCORES_ON = """
SELECT DISTINCT ON (isin) isin, scoring_run_id, as_of, payload
FROM portfolio.score_view WHERE isin = ANY(:isins) AND as_of <= :day
ORDER BY isin, scoring_run_id DESC, id DESC
"""
_FX_ON = """
SELECT DISTINCT ON (currency) currency, rate_to_eur
FROM portfolio.fx_view WHERE trade_date <= :day
ORDER BY currency, trade_date DESC, id DESC
"""
_LATEST_RUN = """
SELECT max(scoring_run_id) FROM portfolio.score_view WHERE payload ->> 'reference' = 'universe'
"""
# Spalten statt payload; payload enthaelt die uebrigen Felder von Score
_SCORE_COLUMNS = ("isin", "scoring_run_id", "as_of")
_SCORE_FIELDS = {f.name for f in fields(Score)}
_FX = """
SELECT DISTINCT ON (currency) currency, rate_to_eur
FROM portfolio.fx_view
ORDER BY currency, trade_date DESC, id DESC
"""
# D6.4: die Meldungen zu diesen ISINs, neueste zuerst; mit Grenze die juengsten Meldungen (je
# Meldung alle Zuordnungen zu diesen ISINs). Zeitpunkt und Arten optional.
_NEWS_FILTER = """
isin = ANY(:isins)
AND (CAST(:since AS timestamptz) IS NULL OR published_at >= CAST(:since AS timestamptz))
AND (cardinality(CAST(:kinds AS text[])) = 0 OR kind = ANY(CAST(:kinds AS text[])))
"""
_NEWS = f"""
SELECT * FROM portfolio.news_view WHERE {_NEWS_FILTER}
ORDER BY published_at DESC, news_id DESC, isin, matched_by
"""
_NEWS_LIMITED = f"""
WITH picked AS (
    SELECT news_id, max(published_at) AS published_at FROM portfolio.news_view
    WHERE {_NEWS_FILTER}
    GROUP BY news_id ORDER BY max(published_at) DESC, news_id DESC LIMIT :limit
)
SELECT v.* FROM portfolio.news_view v JOIN picked p USING (news_id)
WHERE v.isin = ANY(:isins)
ORDER BY v.published_at DESC, v.news_id DESC, v.isin, v.matched_by
"""
_MENTION_FIELDS = (
    "news_id",
    "isin",
    "title",
    "url",
    "source",
    "published_at",
    "kind",
    "language",
    "snippet",
    "matched_by",
    "relevance",
    "confidence",
    "received_at",
)


class PostgresMarketStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def record_securities(
        self, copies: Sequence[SecurityCopy], *, as_of: date, at: datetime
    ) -> None:
        if not copies:
            return
        with session_scope(self._engine) as session:
            session.execute(
                insert(SecurityView),
                [
                    {
                        "isin": copy.info.isin,
                        "as_of": as_of,
                        "name": copy.info.name,
                        "asset_class": copy.info.asset_class,
                        "currency": copy.info.currency,
                        "payload": copy.payload,
                        "received_at": at,
                    }
                    for copy in copies
                ],
            )

    def record_prices(
        self, quotes: Sequence[Quote], rates: Sequence[FxRate], *, at: datetime
    ) -> None:
        with session_scope(self._engine) as session:
            if quotes:
                session.execute(
                    insert(PriceView),
                    [
                        {
                            "isin": q.isin,
                            "trade_date": q.trade_date,
                            "close": q.close,
                            "currency": q.currency,
                            "percent_of_par": q.percent_of_par,
                            "source": q.source,
                            "symbol": q.symbol,
                            "received_at": at,
                        }
                        for q in quotes
                    ],
                )
            if rates:
                session.execute(
                    insert(FxView),
                    [
                        {
                            "currency": r.currency,
                            "trade_date": r.trade_date,
                            "rate_to_eur": r.rate_to_eur,
                            "received_at": at,
                        }
                        for r in rates
                    ],
                )

    def record_scores(self, scores: Sequence[Score], *, at: datetime) -> None:
        if not scores:
            return
        with session_scope(self._engine) as session:
            session.execute(
                insert(ScoreView),
                [
                    {
                        "isin": score.isin,
                        "scoring_run_id": score.scoring_run_id,
                        "as_of": score.as_of,
                        "payload": {
                            key: value
                            for key, value in asdict(score).items()
                            if key not in _SCORE_COLUMNS
                        },
                        "received_at": at,
                    }
                    for score in scores
                ],
            )

    def record_news(self, mentions: Sequence[NewsMention], *, at: datetime) -> list[NewsMention]:
        if not mentions:
            return []
        rows = [
            {**{f: getattr(m, f) for f in _MENTION_FIELDS if f != "received_at"}, "received_at": at}
            for m in mentions
        ]
        with session_scope(self._engine) as session:
            inserted = session.execute(
                pg_insert(NewsView)
                .values(rows)
                .on_conflict_do_nothing(index_elements=["news_id", "isin", "matched_by"])
                .returning(*(getattr(NewsView, f) for f in _MENTION_FIELDS))
            ).all()
        return [NewsMention(**{f: getattr(r, f) for f in _MENTION_FIELDS}) for r in inserted]

    def news(
        self,
        isins: Collection[str],
        *,
        since: datetime | None = None,
        kinds: Collection[str] = (),
        limit: int | None = None,
    ) -> list[NewsMention]:
        wanted = sorted(set(isins))
        if not wanted:
            return []
        params: dict[str, Any] = {"isins": wanted, "since": since, "kinds": sorted(set(kinds))}
        query = _NEWS if limit is None else _NEWS_LIMITED
        if limit is not None:
            params["limit"] = limit
        with self._engine.connect() as conn:
            rows = conn.execute(text(query), params).all()
        return [NewsMention(**{f: getattr(r, f) for f in _MENTION_FIELDS}) for r in rows]

    def previous_scores(self, isins: Collection[str]) -> dict[str, Score]:
        wanted = sorted(set(isins))
        if not wanted:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(text(_PREVIOUS_SCORES), {"isins": wanted}).all()
        return {r.isin: _score(r.isin, r.scoring_run_id, r.as_of, r.payload) for r in rows}

    def universe(self, scoring_run_id: int) -> list[Score]:
        with self._engine.connect() as conn:
            rows = conn.execute(text(_UNIVERSE), {"run": scoring_run_id}).all()
        return [_score(r.isin, r.scoring_run_id, r.as_of, r.payload) for r in rows]

    def security_payloads(self, isins: Collection[str]) -> dict[str, dict[str, Any]]:
        wanted = sorted(set(isins))
        if not wanted:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(text(_PAYLOADS), {"isins": wanted}).all()
        return {r.isin: r.payload for r in rows}

    def market(self, isins: Collection[str]) -> Market:
        return self._market(isins, None)

    def market_on(self, isins: Collection[str], day: date) -> Market:
        return self._market(isins, day)

    def latest_scoring_run(self) -> int | None:
        with self._engine.connect() as conn:
            return conn.execute(text(_LATEST_RUN)).scalar()

    def _market(self, isins: Collection[str], day: date | None) -> Market:
        wanted = sorted(set(isins))
        quotes_sql, scores_sql, fx_sql = (
            (_QUOTES, _SCORES, _FX) if day is None else (_QUOTES_ON, _SCORES_ON, _FX_ON)
        )
        values = {"isins": wanted, "day": day}
        with self._engine.connect() as conn:
            securities = conn.execute(text(_SECURITIES), values).all() if wanted else []
            quotes = conn.execute(text(quotes_sql), values).all() if wanted else []
            scores = conn.execute(text(scores_sql), values).all() if wanted else []
            fx = conn.execute(text(fx_sql), {"day": day}).all()
        return Market(
            securities={
                r.isin: SecurityInfo(r.isin, r.name, r.asset_class, r.currency) for r in securities
            },
            quotes={
                r.isin: Quote(
                    isin=r.isin,
                    trade_date=r.trade_date,
                    close=r.close,
                    currency=r.currency,
                    percent_of_par=r.percent_of_par,
                    source=r.source,
                    symbol=r.symbol,
                )
                for r in quotes
            },
            fx={r.currency: r.rate_to_eur for r in fx},
            scores={r.isin: _score(r.isin, r.scoring_run_id, r.as_of, r.payload) for r in scores},
        )


def _score(isin: str, scoring_run_id: int, as_of: date, payload: dict[str, object]) -> Score:
    """Eine Zeile aus ``score_view``; Felder, die ``Score`` (nicht mehr) kennt, fallen weg."""
    known = {k: v for k, v in payload.items() if k in _SCORE_FIELDS and k not in _SCORE_COLUMNS}
    return Score(isin=isin, scoring_run_id=scoring_run_id, as_of=as_of, **known)  # type: ignore[arg-type]
