"""Schema portfolio: News der gehaltenen Wertpapiere und Marke "gelesen bis" (D6.4)

- ``news_view``: Kopie der Meldungen aus ``marketdata.news.collected``, nur zu gehaltenen ISINs;
  je Meldung, ISIN und Herkunft der Zuordnung eine Zeile (eindeutig), ohne Volltext (Auszug
  hoechstens 300 Zeichen). Kein Bezug zu Nutzern.
- ``news_read_marker``: die Marke "gelesen bis" je Nutzer und Depot, gueltig die juengste Zeile.
- ``analysis_run.trigger`` kennt dazu ``news``.

Nur additiv, nur zum Anfuegen (``protect_table``). Nur ``va_portfolio``; ``src.erase_user``
loescht die Marken mit dem Depot.

Revision ID: 0036
Revises: 0035
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from va_platform.db.ddl import portfolio_grant_statements, protect_table

revision: str = "0036"
down_revision: str | None = "0035"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "portfolio"
TRIGGERS = ("holdings", "prices", "scores", "securities", "request", "settings", "news")
KINDS = ("adhoc", "directors_dealings", "voting_rights", "company", "press")
MATCHED_BY = ("source_symbol", "disclosure", "name")
RELEVANCES = ("main", "mention")


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    op.create_table(
        "news_view",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("news_id", sa.BigInteger(), nullable=False),
        sa.Column("isin", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("language", sa.Text(), nullable=False),
        sa.Column("snippet", sa.Text(), nullable=True),
        sa.Column("matched_by", sa.Text(), nullable=False),
        sa.Column("relevance", sa.Text(), nullable=False),
        sa.Column("confidence", sa.Double(), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(_in("kind", KINDS), name=op.f("ck_news_view_kind")),
        sa.CheckConstraint(_in("matched_by", MATCHED_BY), name=op.f("ck_news_view_matched_by")),
        sa.CheckConstraint(_in("relevance", RELEVANCES), name=op.f("ck_news_view_relevance")),
        sa.CheckConstraint("char_length(snippet) <= 300", name=op.f("ck_news_view_snippet")),
        sa.CheckConstraint("char_length(title) <= 500", name=op.f("ck_news_view_title")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_news_view")),
        sa.UniqueConstraint(
            "news_id", "isin", "matched_by", name=op.f("uq_news_view_news_id_isin_matched_by")
        ),
        schema=SCHEMA,
    )
    op.create_index(
        op.f("ix_news_view_isin_published_at"),
        "news_view",
        ["isin", "published_at"],
        unique=False,
        schema=SCHEMA,
    )
    op.create_table(
        "news_read_marker",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("depot_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("read_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["depot_id"], [f"{SCHEMA}.depot.id"], name=op.f("fk_news_read_marker_depot_id_depot")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_news_read_marker")),
        schema=SCHEMA,
    )
    op.create_index(
        op.f("ix_news_read_marker_depot_id_user_id"),
        "news_read_marker",
        ["depot_id", "user_id"],
        unique=False,
        schema=SCHEMA,
    )
    # Ein Ausloeser mehr: die Pruefung um "news" erweitert, keine Zeile aendert sich
    op.drop_constraint(op.f("ck_analysis_run_trigger"), "analysis_run", schema=SCHEMA)
    op.create_check_constraint(
        op.f("ck_analysis_run_trigger"), "analysis_run", _in("trigger", TRIGGERS), schema=SCHEMA
    )
    for table in ("news_view", "news_read_marker"):
        for statement in protect_table(f"{SCHEMA}.{table}"):
            op.execute(statement)
    op.execute(portfolio_grant_statements())


def downgrade() -> None:
    msg = "Downgrades wuerden Daten loeschen und sind nicht vorgesehen"
    raise NotImplementedError(msg)
