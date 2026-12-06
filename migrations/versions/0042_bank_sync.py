"""Schema bank: Abrufe bei der Bank (D9.3a)

- ``sync_run``: ein Abruf einer Verbindung (ID wie im Contract, Nutzer, Start); zaehlt fuer das
  Rate-Limit je Verbindung
- ``sync_event``: die Zustaende eines Abrufs, ohne Geheimnisse und ohne Text, ``reason`` nur bei
  ``failed``
- ``bank.erase_user(user_id)`` neu, mit beiden Tabellen

Nur additiv, nur zum Anfuegen (``protect_table``), Rechte wie die uebrigen Tabellen des Schemas
(``bank_grant_statements``). Die Modelle liegen in depot-gateway; ein Test vergleicht beides.

Revision ID: 0042
Revises: 0041
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from va_platform.db.ddl import bank_grant_statements, protect_table

revision: str = "0042"
down_revision: str | None = "0041"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "bank"
STATES = ("started", "challenge", "done", "failed", "cancelled")
REASONS = ("auth", "sca_timeout", "unsupported", "bank_error", "parse_error")

# Wie in 0041, dazu die Abrufe: ``sync_event`` vor ``sync_run`` vor ``connection``
ERASE_USER = """
CREATE OR REPLACE FUNCTION bank.erase_user(target bigint)
RETURNS TABLE (erased_table text, erased_rows bigint)
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    t text;
    n bigint;
BEGIN
    FOREACH t IN ARRAY ARRAY['sync_event', 'sync_run', 'account', 'connection_state',
                             'connection_status', 'connection_version', 'outbox',
                             'connection'] LOOP
        EXECUTE format('ALTER TABLE bank.%I DISABLE TRIGGER va_no_delete', t);
    END LOOP;
    DELETE FROM bank.sync_event WHERE sync_id IN (
        SELECT r.id FROM bank.sync_run r
        JOIN bank.connection c ON c.id = r.connection_id
        WHERE c.owner_user_id = target);
    GET DIAGNOSTICS n = ROW_COUNT;
    erased_table := 'bank.sync_event';
    erased_rows := n;
    RETURN NEXT;
    FOREACH t IN ARRAY ARRAY['sync_run', 'account', 'connection_state', 'connection_status',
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
    FOREACH t IN ARRAY ARRAY['sync_event', 'sync_run', 'account', 'connection_state',
                             'connection_status', 'connection_version', 'outbox',
                             'connection'] LOOP
        EXECUTE format('ALTER TABLE bank.%I ENABLE TRIGGER va_no_delete', t);
    END LOOP;
END
$$;
REVOKE ALL ON FUNCTION bank.erase_user(bigint) FROM PUBLIC;
"""


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    op.create_table(
        "sync_run",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("connection_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("id ~ '^[0-9a-f]{32}$'", name=op.f("ck_sync_run_id")),
        sa.ForeignKeyConstraint(
            ["connection_id"],
            [f"{SCHEMA}.connection.id"],
            name=op.f("fk_sync_run_connection_id_connection"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sync_run")),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_sync_run_connection_id_started_at",
        "sync_run",
        ["connection_id", "started_at"],
        unique=False,
        schema=SCHEMA,
    )
    op.create_table(
        "sync_event",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("sync_id", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(_in("state", STATES), name=op.f("ck_sync_event_state")),
        sa.CheckConstraint(
            f"(reason IS NULL AND state <> 'failed') OR (state = 'failed' AND reason IS NOT NULL"
            f" AND {_in('reason', REASONS)})",
            name=op.f("ck_sync_event_reason"),
        ),
        sa.ForeignKeyConstraint(
            ["sync_id"], [f"{SCHEMA}.sync_run.id"], name=op.f("fk_sync_event_sync_id_sync_run")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sync_event")),
        schema=SCHEMA,
    )
    op.create_index("ix_sync_event_sync_id", "sync_event", ["sync_id"], unique=False, schema=SCHEMA)
    for table in ("sync_run", "sync_event"):
        for statement in protect_table(f"{SCHEMA}.{table}"):
            op.execute(statement)
    op.execute(ERASE_USER)
    op.execute(bank_grant_statements())


def downgrade() -> None:
    msg = "Downgrades wuerden Daten loeschen und sind nicht vorgesehen"
    raise NotImplementedError(msg)
