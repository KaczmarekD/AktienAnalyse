"""Schema portfolio: Depot und Depotkonto der Bank (D9.3b, BANK-08)

- ``depot_link``: je Aenderung eine Zeile, gueltig ist die juengste je Depot; ohne Konto ist das
  Depot geloest. ``connection_id`` und ``account_id`` verweisen per ID auf ``bank.connection``
  und ``bank.account`` (depot-gateway), ohne Fremdschluessel ueber das Schema hinaus.
  ``cash_account_id`` (Verrechnungskonto als Kasse) kommt mit D9.3c, leer heisst aus.

Nur additiv, nur zum Anfuegen (``protect_table``). Nur ``va_portfolio``; ``src.erase_user``
loescht die Zeilen mit dem Depot.

Revision ID: 0043
Revises: 0042
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from va_platform.db.ddl import portfolio_grant_statements, protect_table

revision: str = "0043"
down_revision: str | None = "0042"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "portfolio"


def upgrade() -> None:
    op.create_table(
        "depot_link",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("depot_id", sa.BigInteger(), nullable=False),
        sa.Column("connection_id", sa.BigInteger(), nullable=True),
        sa.Column("account_id", sa.BigInteger(), nullable=True),
        sa.Column("cash_account_id", sa.BigInteger(), nullable=True),
        sa.Column("created_by", sa.BigInteger(), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "(connection_id IS NULL) = (account_id IS NULL)", name=op.f("ck_depot_link_account")
        ),
        sa.CheckConstraint(
            "cash_account_id IS NULL OR account_id IS NOT NULL", name=op.f("ck_depot_link_cash")
        ),
        sa.ForeignKeyConstraint(
            ["depot_id"], [f"{SCHEMA}.depot.id"], name=op.f("fk_depot_link_depot_id_depot")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_depot_link")),
        schema=SCHEMA,
    )
    op.create_index(
        op.f("ix_depot_link_depot_id"), "depot_link", ["depot_id"], unique=False, schema=SCHEMA
    )
    op.create_index(
        op.f("ix_depot_link_connection_id_account_id"),
        "depot_link",
        ["connection_id", "account_id"],
        unique=False,
        schema=SCHEMA,
    )
    for statement in protect_table(f"{SCHEMA}.depot_link"):
        op.execute(statement)
    op.execute(portfolio_grant_statements())


def downgrade() -> None:
    msg = "Downgrades wuerden Daten loeschen und sind nicht vorgesehen"
    raise NotImplementedError(msg)
