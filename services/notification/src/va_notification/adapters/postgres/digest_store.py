"""Depotberichte im Schema ``digest`` (D7.5, Port ``DigestStore``).

Nur ``INSERT`` und ``SELECT`` mit der Rolle ``va_notification``. Ein Bericht je Slot und Versuch:
Kommt derselbe Versuch noch einmal (erneute Zustellung), bleibt der gespeicherte. Verschickt ist ein
Slot, sobald ein Versuch einen erfolgreichen Versand hat.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from sqlalchemy import exists, insert, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from va_platform.db import session_scope

from ...application.ports import DigestRecord
from .digest_models import Digest, DigestDelivery

if TYPE_CHECKING:
    from datetime import datetime

    from sqlalchemy import Engine

    from va_contracts.events.v1 import DigestPreparedV1

    from ...domain.digest import DigestMail


def _delivered(digest_id: Any) -> Any:
    return exists().where(DigestDelivery.digest_id == digest_id, DigestDelivery.ok)


_SUMMARY = (
    Digest.id,
    Digest.user_id,
    Digest.subscription_id,
    Digest.slot_id,
    Digest.period_from,
    Digest.period_to,
    Digest.subject,
    Digest.created_at,
    Digest.csv_filename,
    _delivered(Digest.id).label("delivered"),
)


def _record(row: Any, html: str | None = None) -> DigestRecord:
    return DigestRecord(
        id=int(row.id),
        user_id=int(row.user_id),
        subscription_id=int(row.subscription_id),
        slot_id=int(row.slot_id),
        period_from=row.period_from,
        period_to=row.period_to,
        subject=row.subject,
        created_at=row.created_at,
        delivered=bool(row.delivered),
        csv_filename=row.csv_filename,
        html=html,
    )


class PostgresDigestStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def delivered(self, slot_id: int) -> int | None:
        with self._engine.connect() as conn:
            return conn.execute(
                select(Digest.id)
                .where(Digest.slot_id == slot_id, _delivered(Digest.id))
                .order_by(Digest.id)
                .limit(1)
            ).scalar()

    def save(self, prepared: DigestPreparedV1, mail: DigestMail, *, at: datetime) -> int:
        with session_scope(self._engine) as session:
            created = session.execute(
                pg_insert(Digest)
                .values(
                    user_id=prepared.user_id,
                    subscription_id=prepared.subscription_id,
                    slot_id=prepared.slot_id,
                    attempt=prepared.attempt,
                    kind=prepared.kind,
                    period_from=prepared.period_from,
                    period_to=prepared.period_to,
                    subject=mail.subject,
                    html=mail.html,
                    csv_bytes=mail.csv_bytes,
                    csv_filename=mail.csv_filename,
                    created_at=at,
                )
                .on_conflict_do_nothing(index_elements=["slot_id", "attempt"])
                .returning(Digest.id)
            ).scalar()
            if created is not None:
                return int(created)
            return int(
                session.execute(
                    select(Digest.id).where(
                        Digest.slot_id == prepared.slot_id, Digest.attempt == prepared.attempt
                    )
                ).scalar_one()
            )

    def record_delivery(
        self, digest_id: int, *, recipient: str, ok: bool, error: str | None, at: datetime
    ) -> None:
        with session_scope(self._engine) as session:
            session.execute(
                insert(DigestDelivery).values(
                    digest_id=digest_id,
                    channel="mail",
                    recipient=recipient,
                    ok=ok,
                    error=error,
                    at=at,
                )
            )

    def digests(self, user_id: int, *, limit: int) -> list[DigestRecord]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                select(*_SUMMARY)
                .where(Digest.user_id == user_id)
                .order_by(Digest.created_at.desc(), Digest.id.desc())
                .limit(limit)
            ).all()
        return [_record(row) for row in rows]

    def digest(self, digest_id: int) -> DigestRecord | None:
        with self._engine.connect() as conn:
            row = conn.execute(select(*_SUMMARY, Digest.html).where(Digest.id == digest_id)).first()
        return None if row is None else _record(row, row.html)
