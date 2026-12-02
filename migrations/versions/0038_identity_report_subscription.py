"""Schema identity: Abos der Depotberichte (D7.2)

- ``report_subscription``: ein Abo eines Nutzers (BER-01), die Einstellungen in den Versionen.
- ``report_subscription_version``: Depots (leer: alle eigenen), Termin (``ReportScheduleV1``),
  Bausteine, Sofortmeldung und Status (aktiv, pausiert, beendet); eindeutig je Abo und Version,
  gueltig die juengste (BER-09).

Nur additiv, nur zum Anfuegen (``protect_table``). Persoenliche Daten: nur ``va_identity``;
``src.erase_user`` loescht sie mit dem Konto.

Revision ID: 0038
Revises: 0036 (0037 reserviert fuer Track F)
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from va_platform.db.ddl import identity_grant_statements, protect_table

revision: str = "0038"
down_revision: str | None = "0036"  # 0037 ist fuer Track F reserviert (F2.5a), noch nicht gemergt
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "identity"
STATUSES = ("active", "paused", "ended")


def _id() -> sa.Column:
    return sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False)


def _jsonb(name: str) -> sa.Column:
    return sa.Column(name, postgresql.JSONB(astext_type=sa.Text()), nullable=False)


def upgrade() -> None:
    op.create_table(
        "report_subscription",
        _id(),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            [f"{SCHEMA}.user_account.id"],
            name=op.f("fk_report_subscription_user_id_user_account"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_report_subscription")),
        schema=SCHEMA,
    )
    op.create_index(
        op.f("ix_report_subscription_user_id"),
        "report_subscription",
        ["user_id"],
        unique=False,
        schema=SCHEMA,
    )
    statuses = ", ".join(f"'{s}'" for s in STATUSES)
    op.create_table(
        "report_subscription_version",
        _id(),
        sa.Column("subscription_id", sa.BigInteger(), nullable=False),
        sa.Column("version", sa.BigInteger(), nullable=False),
        _jsonb("depot_ids"),
        _jsonb("schedule"),
        _jsonb("modules"),
        sa.Column("alerts", sa.Boolean(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            f"status IN ({statuses})", name=op.f("ck_report_subscription_version_status")
        ),
        sa.ForeignKeyConstraint(
            ["subscription_id"],
            [f"{SCHEMA}.report_subscription.id"],
            name=op.f("fk_report_subscription_version_subscription_id_report_subscription"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_report_subscription_version")),
        sa.UniqueConstraint(
            "subscription_id",
            "version",
            name=op.f("uq_report_subscription_version_subscription_id_version"),
        ),
        schema=SCHEMA,
    )
    for table in ("report_subscription", "report_subscription_version"):
        for statement in protect_table(f"{SCHEMA}.{table}"):
            op.execute(statement)
    op.execute(identity_grant_statements())


def downgrade() -> None:
    msg = "Downgrades wuerden Daten loeschen und sind nicht vorgesehen"
    raise NotImplementedError(msg)
