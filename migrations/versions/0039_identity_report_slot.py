"""Schema identity: Slots der Depotberichte (D7.3)

- ``report_slot``: ein Bericht zu einem Termin eines Abos (BER-05), eindeutig je Abo, Art
  (``scheduled``, ``alert``, ``manual``) und Termin; mit festem Zeitraum (BER-04).
- ``report_slot_event``: Zustand eines Versuchs (``requested``, ``sent``, ``failed``), eindeutig
  je Slot, Versuch und Zustand, gueltig der juengste. Ohne Inhalte.

Nur additiv, nur zum Anfuegen (``protect_table``). Persoenliche Daten: nur ``va_identity``;
``src.erase_user`` loescht sie mit dem Konto.

Revision ID: 0039
Revises: 0038
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from va_platform.db.ddl import identity_grant_statements, protect_table

revision: str = "0039"
down_revision: str | None = "0038"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "identity"
KINDS = ("scheduled", "alert", "manual")
STATES = ("requested", "sent", "failed")


def _id() -> sa.Column:
    return sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False)


def _at(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False)


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    op.create_table(
        "report_slot",
        _id(),
        sa.Column("subscription_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        _at("due_at"),
        _at("period_from"),
        _at("period_to"),
        _at("created_at"),
        sa.CheckConstraint(_in("kind", KINDS), name=op.f("ck_report_slot_kind")),
        sa.ForeignKeyConstraint(
            ["subscription_id"],
            [f"{SCHEMA}.report_subscription.id"],
            name=op.f("fk_report_slot_subscription_id_report_subscription"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_report_slot")),
        sa.UniqueConstraint(
            "subscription_id",
            "kind",
            "due_at",
            name=op.f("uq_report_slot_subscription_id_kind_due_at"),
        ),
        schema=SCHEMA,
    )
    op.create_table(
        "report_slot_event",
        _id(),
        sa.Column("slot_id", sa.BigInteger(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("attempt", sa.BigInteger(), nullable=False),
        sa.Column("stage", sa.Text(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        _at("at"),
        sa.CheckConstraint(_in("state", STATES), name=op.f("ck_report_slot_event_state")),
        sa.ForeignKeyConstraint(
            ["slot_id"],
            [f"{SCHEMA}.report_slot.id"],
            name=op.f("fk_report_slot_event_slot_id_report_slot"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_report_slot_event")),
        sa.UniqueConstraint(
            "slot_id",
            "attempt",
            "state",
            name=op.f("uq_report_slot_event_slot_id_attempt_state"),
        ),
        schema=SCHEMA,
    )
    for table in ("report_slot", "report_slot_event"):
        for statement in protect_table(f"{SCHEMA}.{table}"):
            op.execute(statement)
    op.execute(identity_grant_statements())


def downgrade() -> None:
    msg = "Downgrades wuerden Daten loeschen und sind nicht vorgesehen"
    raise NotImplementedError(msg)
