"""Schema digest: Depotberichte von notification (D7.5)

- ``digest``: ein gerenderter Bericht je Slot und Versuch (Nutzer, Abo, Zeitraum, Betreff, HTML,
  CSV der Positionen)
- ``digest_delivery``: jeder Versandversuch (Empfaenger, ok, Art des Fehlers)
- ``outbox``, ``inbox`` wie in jedem Schema

Nur additiv, nur zum Anfuegen (``protect_table``). Persoenliche Daten: nur ``va_notification``
(``digest_grant_statements``); ``digest`` steht nicht in ``SCHEMAS``, ``va_read`` und ``va_app``
bekommen nichts. ``src.erase_user`` loescht die Zeilen einer Person.

Revision ID: 0040
Revises: 0039
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from va_platform.db.ddl import digest_grant_statements, protect_table

revision: str = "0040"
down_revision: str | None = "0039"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "digest"
CHANNELS = ("mail",)
TABLES = ("digest", "digest_delivery", "inbox", "outbox")


def _id() -> sa.Column:
    return sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False)


def _at(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False)


def upgrade() -> None:
    op.execute(f"CREATE SCHEMA {SCHEMA}")
    op.create_table(
        "digest",
        _id(),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("subscription_id", sa.BigInteger(), nullable=False),
        sa.Column("slot_id", sa.BigInteger(), nullable=False),
        sa.Column("attempt", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        _at("period_from"),
        _at("period_to"),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("html", sa.Text(), nullable=False),
        sa.Column("csv_bytes", sa.LargeBinary(), nullable=True),
        sa.Column("csv_filename", sa.Text(), nullable=True),
        _at("created_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_digest")),
        sa.UniqueConstraint("slot_id", "attempt", name=op.f("uq_digest_slot_id_attempt")),
        schema=SCHEMA,
    )
    op.create_index(op.f("ix_digest_user_id"), "digest", ["user_id"], unique=False, schema=SCHEMA)
    channels = ", ".join(repr(c) for c in CHANNELS)
    op.create_table(
        "digest_delivery",
        _id(),
        sa.Column("digest_id", sa.BigInteger(), nullable=False),
        sa.Column("channel", sa.Text(), nullable=False),
        sa.Column("recipient", sa.Text(), nullable=False),
        sa.Column("ok", sa.Boolean(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        _at("at"),
        sa.CheckConstraint(f"channel IN ({channels})", name=op.f("ck_digest_delivery_channel")),
        sa.ForeignKeyConstraint(
            ["digest_id"],
            [f"{SCHEMA}.digest.id"],
            name=op.f("fk_digest_delivery_digest_id_digest"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_digest_delivery")),
        schema=SCHEMA,
    )
    op.create_index(
        op.f("ix_digest_delivery_digest_id"),
        "digest_delivery",
        ["digest_id"],
        unique=False,
        schema=SCHEMA,
    )
    op.create_table(
        "inbox",
        sa.Column("message_id", sa.Uuid(), nullable=False),
        sa.Column("consumer", sa.Text(), nullable=False),
        sa.Column(
            "processed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("error", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("message_id", "consumer", name=op.f("pk_inbox")),
        schema=SCHEMA,
    )
    op.create_table(
        "outbox",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_outbox")),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_outbox_pending",
        "outbox",
        ["created_at"],
        unique=False,
        schema=SCHEMA,
        postgresql_where=sa.text("published_at IS NULL"),
    )
    for table in TABLES:
        for statement in protect_table(f"{SCHEMA}.{table}"):
            op.execute(statement)
    op.execute(digest_grant_statements())


def downgrade() -> None:
    msg = "Downgrades wuerden Daten loeschen und sind nicht vorgesehen"
    raise NotImplementedError(msg)
