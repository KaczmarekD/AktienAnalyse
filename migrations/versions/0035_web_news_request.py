"""Schema web: angestossene Termine der News (D6.3)

- ``news_request``: je Termin des Schedulers im web-api eine Zeile (``slot`` eindeutig), wie
  ``price_request``; das Event ``marketdata.news.requested`` geht in derselben Transaktion in die
  Outbox.

Nur additiv, nur zum Anfuegen (``protect_table``); Rechte wie im uebrigen Schema ``web``.

Revision ID: 0035
Revises: 0034
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from va_platform.db.ddl import protect_table, web_grant_statements

revision: str = "0035"
down_revision: str | None = "0034"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "news_request",
        sa.Column("slot", sa.DateTime(timezone=True), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("slot", name=op.f("pk_news_request")),
        schema="web",
    )
    for statement in protect_table("web.news_request"):
        op.execute(statement)
    op.execute(web_grant_statements())


def downgrade() -> None:
    msg = "Downgrades wuerden Daten loeschen und sind nicht vorgesehen"
    raise NotImplementedError(msg)
