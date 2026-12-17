"""Schema portfolio: Ergebnis je Abruf bei der Bank und Depot (D9.6)

- ``bank_import``: je Depot, Abruf und Ergebnis eine Zeile: ``saved`` mit der Version des
  Depotstands (in derselben Transaktion geschrieben), ``rejected`` mit den Zeilen und Gruenden
  (JSONB), ``failed`` mit Meldung, ``outdated``; dazu die Anmerkungen des Abgleichs. ``sync_id``
  verweist per ID auf ``bank.sync_run`` (depot-gateway), ohne Fremdschluessel ueber das Schema
  hinaus.

Nur additiv, nur zum Anfuegen (``protect_table``). Nur ``va_portfolio``; ``src.erase_user``
loescht die Zeilen mit dem Depot.

Revision ID: 0044
Revises: 0037
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from va_platform.db.ddl import portfolio_grant_statements, protect_table

revision: str = "0044"
down_revision: str | None = "0037"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "portfolio"
OUTCOMES = ("saved", "rejected", "failed", "outdated")


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    op.create_table(
        "bank_import",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("depot_id", sa.BigInteger(), nullable=False),
        sa.Column("sync_id", sa.Text(), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("version", sa.BigInteger(), nullable=True),
        sa.Column("rejected", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("rejected_total", sa.BigInteger(), nullable=False),
        sa.Column("warnings", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("message", sa.Text(), nullable=True),
        sa.CheckConstraint(_in("outcome", OUTCOMES), name=op.f("ck_bank_import_outcome")),
        sa.CheckConstraint(
            "(outcome = 'saved') = (version IS NOT NULL)", name=op.f("ck_bank_import_version")
        ),
        sa.CheckConstraint("sync_id ~ '^[0-9a-f]{32}$'", name=op.f("ck_bank_import_sync_id")),
        sa.CheckConstraint("rejected_total >= 0", name=op.f("ck_bank_import_rejected_total")),
        sa.ForeignKeyConstraint(
            ["depot_id"], [f"{SCHEMA}.depot.id"], name=op.f("fk_bank_import_depot_id_depot")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bank_import")),
        sa.UniqueConstraint(
            "depot_id",
            "sync_id",
            "outcome",
            name=op.f("uq_bank_import_depot_id_sync_id_outcome"),
        ),
        schema=SCHEMA,
    )
    for statement in protect_table(f"{SCHEMA}.bank_import"):
        op.execute(statement)
    op.execute(portfolio_grant_statements())


def downgrade() -> None:
    msg = "Downgrades wuerden Daten loeschen und sind nicht vorgesehen"
    raise NotImplementedError(msg)
