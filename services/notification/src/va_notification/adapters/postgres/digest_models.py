"""Schema ``digest``: die Depotberichte von notification (D7.5, docs/architecture/depot/berichte.md).

Persoenliche Daten: Werte, Positionen und Empfaenger. Nur die Rolle ``va_notification`` liest und
fuegt an (``digest_grant_statements``); ``digest`` steht nicht in ``SCHEMAS`` von
``va_platform.db.ddl``, ``va_read`` und ``va_app`` bekommen nichts. Der Marktbericht bleibt in
``reporting``. Alles nur zum Anfuegen; ``erase_user`` (``digest_erasure``) loescht die Zeilen einer
Person auf ihren Wunsch.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Identity, LargeBinary, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from va_platform.db import Base, in_values
from va_platform.messaging import InboxMixin, OutboxMixin, outbox_table_args

SCHEMA = "digest"
CHANNELS = ("mail",)


class Digest(Base):
    """Ein gerenderter Bericht zu einem Versuch eines Slots (eindeutig je Slot und Versuch)."""

    __tablename__ = "digest"
    __table_args__ = (UniqueConstraint("slot_id", "attempt"), {"schema": SCHEMA})

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    user_id: Mapped[int] = mapped_column(index=True)  # -> identity.user_account (logisch)
    subscription_id: Mapped[int]  # -> identity.report_subscription (logisch)
    slot_id: Mapped[int]  # -> identity.report_slot (logisch)
    attempt: Mapped[int]
    kind: Mapped[str]
    period_from: Mapped[datetime]
    period_to: Mapped[datetime]
    subject: Mapped[str]
    html: Mapped[str]
    csv_bytes: Mapped[bytes | None] = mapped_column(LargeBinary)
    csv_filename: Mapped[str | None]
    created_at: Mapped[datetime]


class DigestDelivery(Base):
    """Ein Versandversuch; ``error`` nur die Art des Fehlers."""

    __tablename__ = "digest_delivery"
    __table_args__ = (
        CheckConstraint(in_values("channel", CHANNELS), name="channel"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    digest_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.digest.id"), index=True)
    channel: Mapped[str]
    recipient: Mapped[str]
    ok: Mapped[bool]
    error: Mapped[str | None]
    at: Mapped[datetime]


class DigestOutbox(OutboxMixin, Base):
    """``va.notification.digest.sent`` und ``va.digest.run.failed`` der Depotberichte."""

    __table_args__ = outbox_table_args(SCHEMA)


class DigestInbox(InboxMixin, Base):
    """Die Berichte von portfolio, die notification verarbeitet hat (Consumer
    ``notification-private``)."""

    __table_args__ = {"schema": SCHEMA}  # noqa: RUF012
