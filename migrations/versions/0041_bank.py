"""Schema bank: Bankverbindungen von depot-gateway (D9.1)

- ``connection``: Besitzer, Quelle (``dkb-fints``, …), Anmeldename bei der Bank
- ``connection_version``: Name der Verbindung, gueltig ist die juengste Zeile
- ``connection_status``: aktiv oder beendet, gueltig ist die juengste Zeile
- ``connection_state``: Zustand der Bank-Sitzung (ab D9.2), verschluesselt, mit ``key_id``; ohne
  Zustand gilt keiner mehr
- ``account``: Konten der Verbindung (ab D9.3), HMAC der Nummer und maskiert
- ``outbox``, ``inbox`` wie in jedem Schema
- ``bank.erase_user(user_id)``: loescht die Zeilen einer Person auf ihren Wunsch
  (``src.erase_user``), nur fuer den Besitzer der Tabellen

Nur additiv, nur zum Anfuegen (``protect_table``). Persoenliche Daten: nur ``va_bank``
(``bank_grant_statements``); ``bank`` steht nicht in ``SCHEMAS``, ``va_read`` und ``va_app``
bekommen nichts. Die Modelle liegen in depot-gateway (``va_depot_gateway.adapters.postgres``), das
nicht im App-Image steht: Diese Migration importiert sie nicht, ein Test vergleicht beides.

Revision ID: 0041
Revises: 0040
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from va_platform.db.ddl import bank_grant_statements, protect_table

if TYPE_CHECKING:
    from sqlalchemy.schema import SchemaItem

revision: str = "0041"
down_revision: str | None = "0040"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "bank"
STATUSES = ("active", "ended")
KINDS = ("depot", "cash")
TABLES = (
    "connection",
    "connection_version",
    "connection_status",
    "connection_state",
    "account",
    "inbox",
    "outbox",
)

# Abhaengige vor denen, auf die sie verweisen. Die Trigger gegen DELETE nur in dieser Transaktion
# aus; ALTER TABLE darf nur der Besitzer der Tabellen, deshalb hilft die Funktion keiner anderen
# Rolle (EXECUTE hat ohnehin nur er). Die Outbox traegt noch keine Events mit Nutzer; was dort
# kuenftig ``user_id`` oder ``owner_user_id`` nennt, loescht sie schon jetzt mit (wie portfolio).
ERASE_USER = """
CREATE FUNCTION bank.erase_user(target bigint)
RETURNS TABLE (erased_table text, erased_rows bigint)
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    t text;
    n bigint;
BEGIN
    FOREACH t IN ARRAY ARRAY['account', 'connection_state', 'connection_status',
                             'connection_version', 'outbox', 'connection'] LOOP
        EXECUTE format('ALTER TABLE bank.%I DISABLE TRIGGER va_no_delete', t);
    END LOOP;
    FOREACH t IN ARRAY ARRAY['account', 'connection_state', 'connection_status',
                             'connection_version'] LOOP
        EXECUTE format(
            'DELETE FROM bank.%I WHERE connection_id IN '
            '(SELECT id FROM bank.connection WHERE owner_user_id = $1)', t)
            USING target;
        GET DIAGNOSTICS n = ROW_COUNT;
        erased_table := 'bank.' || t;
        erased_rows := n;
        RETURN NEXT;
    END LOOP;
    DELETE FROM bank.outbox
    WHERE payload -> 'data' ->> 'owner_user_id' = target::text
       OR payload -> 'data' ->> 'user_id' = target::text;
    GET DIAGNOSTICS n = ROW_COUNT;
    erased_table := 'bank.outbox';
    erased_rows := n;
    RETURN NEXT;
    DELETE FROM bank.connection WHERE owner_user_id = target;
    GET DIAGNOSTICS n = ROW_COUNT;
    erased_table := 'bank.connection';
    erased_rows := n;
    RETURN NEXT;
    FOREACH t IN ARRAY ARRAY['account', 'connection_state', 'connection_status',
                             'connection_version', 'outbox', 'connection'] LOOP
        EXECUTE format('ALTER TABLE bank.%I ENABLE TRIGGER va_no_delete', t);
    END LOOP;
END
$$;
REVOKE ALL ON FUNCTION bank.erase_user(bigint) FROM PUBLIC;
"""


def _id() -> sa.Column:
    return sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False)


def _at(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False)


def _connection_id(table: str) -> list[SchemaItem]:
    return [
        sa.Column("connection_id", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(
            ["connection_id"],
            [f"{SCHEMA}.connection.id"],
            name=op.f(f"fk_{table}_connection_id_connection"),
        ),
    ]


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    op.execute(f"CREATE SCHEMA {SCHEMA}")
    op.create_table(
        "connection",
        _id(),
        sa.Column("owner_user_id", sa.BigInteger(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("login_name", sa.Text(), nullable=False),
        _at("created_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_connection")),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_connection_owner_user_id", "connection", ["owner_user_id"], unique=False, schema=SCHEMA
    )
    op.create_table(
        "connection_version",
        _id(),
        *_connection_id("connection_version"),
        sa.Column("label", sa.Text(), nullable=False),
        _at("created_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_connection_version")),
        schema=SCHEMA,
    )
    op.create_table(
        "connection_status",
        _id(),
        *_connection_id("connection_status"),
        sa.Column("status", sa.Text(), nullable=False),
        _at("at"),
        sa.CheckConstraint(_in("status", STATUSES), name=op.f("ck_connection_status_status")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_connection_status")),
        schema=SCHEMA,
    )
    op.create_table(
        "connection_state",
        _id(),
        *_connection_id("connection_state"),
        sa.Column("state", sa.LargeBinary(), nullable=True),
        sa.Column("key_id", sa.Text(), nullable=True),
        _at("created_at"),
        sa.CheckConstraint(
            "(state IS NULL) = (key_id IS NULL)", name=op.f("ck_connection_state_key")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_connection_state")),
        schema=SCHEMA,
    )
    op.create_table(
        "account",
        _id(),
        *_connection_id("account"),
        sa.Column("account_key", sa.Text(), nullable=False),
        sa.Column("masked", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        _at("first_seen_at"),
        sa.CheckConstraint("account_key ~ '^[0-9a-f]{64}$'", name=op.f("ck_account_account_key")),
        sa.CheckConstraint("masked ~ '^…[A-Za-z0-9]{0,4}$'", name=op.f("ck_account_masked")),
        sa.CheckConstraint(_in("kind", KINDS), name=op.f("ck_account_kind")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_account")),
        sa.UniqueConstraint(
            "connection_id", "account_key", name="uq_account_connection_id_account_key"
        ),
        schema=SCHEMA,
    )
    for table in ("connection_version", "connection_status", "connection_state"):
        op.create_index(
            f"ix_{table}_connection_id", table, ["connection_id"], unique=False, schema=SCHEMA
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
    op.execute(ERASE_USER)
    op.execute(bank_grant_statements())


def downgrade() -> None:
    msg = "Downgrades wuerden Daten loeschen und sind nicht vorgesehen"
    raise NotImplementedError(msg)
