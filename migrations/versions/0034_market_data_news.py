"""Schema market_data: News zu den Wertpapieren der Abdeckung (D6.2)

- ``news_fetch_run``: ein Abruf je Quelle, mit Ende, Ergebnis und Fehlern je Wertpapier in einem
  Schritt (wie ``price_run``).
- ``news_item``: eine Meldung, eindeutig je kanonischer URL (``url_hash``) und je Schlagzeile,
  Quelle und Tag (``dedupe_key``). Kein Volltext: der Auszug hat hoechstens 300 Zeichen
  (Pruefung in der Datenbank).
- ``news_link``: Zuordnung zu einer ISIN mit Herkunft und Relevanz, eindeutig je Meldung, ISIN
  und Herkunft.

Nur additiv, nur zum Anfuegen (``protect_table``). Ohne Nutzer; Rechte wie im uebrigen Schema
``market_data`` (``grant_statements``, die Rolle ``va_market_data`` ueber die Standardrechte).

Revision ID: 0034
Revises: 0033
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from va_platform.db.ddl import grant_statements, protect_table

revision: str = "0034"
down_revision: str | None = "0033"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "market_data"
STATUSES = ("success", "partial", "failed")
KINDS = ("adhoc", "directors_dealings", "voting_rights", "company", "press")
MATCHED_BY = ("source_symbol", "disclosure", "name")
RELEVANCES = ("main", "mention")


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    op.create_table(
        "news_fetch_run",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("item_count", sa.BigInteger(), nullable=False),
        sa.Column("link_count", sa.BigInteger(), nullable=False),
        sa.Column("error_count", sa.BigInteger(), nullable=False),
        sa.Column("errors", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.CheckConstraint(_in("status", STATUSES), name=op.f("ck_news_fetch_run_status")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_news_fetch_run")),
        schema=SCHEMA,
    )
    op.create_table(
        "news_item",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("provider_id", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("url_hash", sa.Text(), nullable=False),
        sa.Column("dedupe_key", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("snippet", sa.Text(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("language", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("news_fetch_run_id", sa.BigInteger(), nullable=False),
        sa.CheckConstraint(_in("kind", KINDS), name=op.f("ck_news_item_kind")),
        sa.CheckConstraint(
            "snippet IS NULL OR char_length(snippet) <= 300",
            name=op.f("ck_news_item_snippet_length"),
        ),
        sa.CheckConstraint("char_length(title) <= 500", name=op.f("ck_news_item_title_length")),
        sa.ForeignKeyConstraint(
            ["news_fetch_run_id"],
            [f"{SCHEMA}.news_fetch_run.id"],
            name=op.f("fk_news_item_news_fetch_run_id_news_fetch_run"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_news_item")),
        sa.UniqueConstraint("dedupe_key", name="uq_news_item_dedupe_key"),
        sa.UniqueConstraint("url_hash", name="uq_news_item_url_hash"),
        schema=SCHEMA,
    )
    op.create_index(op.f("ix_news_item_published_at"), "news_item", ["published_at"], schema=SCHEMA)
    op.create_table(
        "news_link",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("news_id", sa.BigInteger(), nullable=False),
        sa.Column("isin", sa.Text(), nullable=False),
        sa.Column("matched_by", sa.Text(), nullable=False),
        sa.Column("relevance", sa.Text(), nullable=False),
        sa.Column("confidence", sa.Double(), nullable=False),
        sa.Column("news_fetch_run_id", sa.BigInteger(), nullable=False),
        sa.CheckConstraint(
            "confidence >= 0 AND confidence <= 1", name=op.f("ck_news_link_confidence")
        ),
        sa.CheckConstraint(_in("matched_by", MATCHED_BY), name=op.f("ck_news_link_matched_by")),
        sa.CheckConstraint(_in("relevance", RELEVANCES), name=op.f("ck_news_link_relevance")),
        sa.ForeignKeyConstraint(
            ["news_fetch_run_id"],
            [f"{SCHEMA}.news_fetch_run.id"],
            name=op.f("fk_news_link_news_fetch_run_id_news_fetch_run"),
        ),
        sa.ForeignKeyConstraint(
            ["news_id"], [f"{SCHEMA}.news_item.id"], name=op.f("fk_news_link_news_id_news_item")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_news_link")),
        sa.UniqueConstraint(
            "news_id", "isin", "matched_by", name="uq_news_link_news_id_isin_matched_by"
        ),
        schema=SCHEMA,
    )
    op.create_index(op.f("ix_news_link_isin"), "news_link", ["isin"], schema=SCHEMA)
    for table in ("news_fetch_run", "news_item", "news_link"):
        for statement in protect_table(f"{SCHEMA}.{table}"):
            op.execute(statement)
    op.execute(grant_statements((SCHEMA,)))


def downgrade() -> None:
    msg = "Downgrades wuerden Daten loeschen und sind nicht vorgesehen"
    raise NotImplementedError(msg)
