"""Slots der Depotberichte im Schema ``identity`` (D7.3, Port ``SlotStore``).

Nur ``INSERT`` und ``SELECT`` mit der Rolle ``va_identity``. Ein Slot ist eindeutig je Abo, Art und
Termin, ein Zustand je Slot, Versuch und Zustand (``ON CONFLICT DO NOTHING``): Ein doppelter Takt
oder ein wiederholtes Event aendert nichts. Die Anfrage geht ueber die Outbox in ``identity``, in
derselben Transaktion wie Slot oder Zustand; der Takt der Outbox im web-api schickt sie los.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from sqlalchemy import func, insert, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session as OrmSession

from va_contracts.reports import ReportScheduleV1
from va_platform.messaging import Outbox

from ...reports.slots import Slot, SlotStatus, SlotTarget
from ...reports.subscriptions import SubscriptionSettings
from .identity_models import IdentityOutbox, ReportSlot, ReportSlotEvent

if TYPE_CHECKING:
    from collections.abc import Callable, Collection
    from datetime import datetime

    from sqlalchemy import Engine

    from va_contracts import Envelope
    from va_contracts.reports import SlotKind

    from ...reports.slots import SlotState

# Aktive Abos (juengste Version) aktiver Konten mit Mail-Adresse (juengstes Profil, BER-06)
_TARGETS = """
SELECT s.id AS subscription_id, s.user_id, v.depot_ids, v.schedule, v.modules, v.alerts,
       v.created_at AS changed_at, p.email
FROM identity.report_subscription s
JOIN LATERAL (
    SELECT depot_ids, schedule, modules, alerts, status, created_at
    FROM identity.report_subscription_version
    WHERE subscription_id = s.id ORDER BY version DESC LIMIT 1
) v ON true
LEFT JOIN LATERAL (
    SELECT email FROM identity.user_profile_version
    WHERE user_id = s.user_id ORDER BY id DESC LIMIT 1
) p ON true
LEFT JOIN LATERAL (
    SELECT status FROM identity.user_status WHERE user_id = s.user_id ORDER BY id DESC LIMIT 1
) st ON true
WHERE v.status = 'active'
  AND p.email IS NOT NULL AND p.email <> ''
  AND COALESCE(st.status, 'active') = 'active'
  AND (CAST(:subscription_id AS bigint) IS NULL OR s.id = :subscription_id)
ORDER BY s.id
"""

_LAST_SENT = """
SELECT max(sl.period_to) FROM identity.report_slot sl
WHERE sl.subscription_id = :subscription_id AND sl.period_to <= :before
  AND (CAST(:kinds AS text[]) IS NULL OR sl.kind = ANY(CAST(:kinds AS text[])))
  AND EXISTS (SELECT 1 FROM identity.report_slot_event e
              WHERE e.slot_id = sl.id AND e.state = 'sent')
"""

# Ein Zustand nur zu einem bekannten Slot (des genannten Abos); verschickt und gescheitert nur
# auf eine Anfrage desselben Versuchs; jeder Zustand eines Versuchs einmal
_ADD_EVENT = """
INSERT INTO identity.report_slot_event (slot_id, state, attempt, stage, reason, at)
SELECT sl.id, :state, :attempt, :stage, :reason, :at
FROM identity.report_slot sl
WHERE sl.id = :slot_id
  AND (CAST(:subscription_id AS bigint) IS NULL OR sl.subscription_id = :subscription_id)
  AND (:state = 'requested' OR EXISTS (
      SELECT 1 FROM identity.report_slot_event r
      WHERE r.slot_id = sl.id AND r.state = 'requested' AND r.attempt = :attempt))
ON CONFLICT (slot_id, attempt, state) DO NOTHING
RETURNING id
"""

_LATEST = """
SELECT sl.id, sl.subscription_id, sl.kind, sl.due_at, sl.period_from, sl.period_to,
       sl.created_at, e.state, e.attempt, e.at, e.stage, e.reason
FROM identity.report_slot sl
JOIN LATERAL (
    SELECT state, attempt, at, stage, reason FROM identity.report_slot_event
    WHERE slot_id = sl.id ORDER BY id DESC LIMIT 1
) e ON true
"""


def _target(row: Any) -> SlotTarget:
    settings = SubscriptionSettings(
        depot_ids=tuple(int(d) for d in row.depot_ids),
        schedule=ReportScheduleV1.model_validate(row.schedule),
        modules=tuple(row.modules),
        alerts=bool(row.alerts),
    )
    return SlotTarget(
        subscription_id=int(row.subscription_id),
        user_id=int(row.user_id),
        settings=settings,
        changed_at=row.changed_at,
        recipient=row.email,
    )


def _slot(row: Any) -> Slot:
    return Slot(
        id=int(row.id),
        subscription_id=int(row.subscription_id),
        kind=row.kind,
        due_at=row.due_at,
        period_from=row.period_from,
        period_to=row.period_to,
        created_at=row.created_at,
    )


def _status(row: Any) -> SlotStatus:
    return SlotStatus(_slot(row), row.state, int(row.attempt), row.at, row.stage, row.reason)


class PostgresSlotStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._outbox = Outbox(IdentityOutbox)

    def targets(self, subscription_id: int | None = None) -> list[SlotTarget]:
        with self._engine.connect() as conn:
            rows = conn.execute(text(_TARGETS), {"subscription_id": subscription_id}).all()
        return [_target(row) for row in rows]

    def last_sent(
        self,
        subscription_id: int,
        *,
        before: datetime,
        kinds: Collection[SlotKind] | None = None,
    ) -> datetime | None:
        params = {
            "subscription_id": subscription_id,
            "before": before,
            "kinds": None if kinds is None else list(kinds),
        }
        with self._engine.connect() as conn:
            return conn.execute(text(_LAST_SENT), params).scalar()

    def first_start(
        self,
        subscription_id: int,
        *,
        before: datetime,
        kinds: Collection[SlotKind] | None = None,
    ) -> datetime | None:
        query = select(func.min(ReportSlot.period_from)).where(
            ReportSlot.subscription_id == subscription_id, ReportSlot.due_at < before
        )
        if kinds is not None:
            query = query.where(ReportSlot.kind.in_(list(kinds)))
        with self._engine.connect() as conn:
            return conn.execute(query).scalar()

    def open_slot(
        self,
        subscription_id: int,
        kind: SlotKind,
        due_at: datetime,
        period: tuple[datetime, datetime],
        at: datetime,
        request: Callable[[int], Envelope[Any]],
    ) -> Slot | None:
        with OrmSession(self._engine) as session, session.begin():
            row = session.execute(
                pg_insert(ReportSlot)
                .values(
                    subscription_id=subscription_id,
                    kind=kind,
                    due_at=due_at,
                    period_from=period[0],
                    period_to=period[1],
                    created_at=at,
                )
                .on_conflict_do_nothing(index_elements=["subscription_id", "kind", "due_at"])
                .returning(*ReportSlot.__table__.columns)
            ).first()
            if row is None:
                return None
            slot = _slot(row)
            session.execute(
                insert(ReportSlotEvent).values(slot_id=slot.id, state="requested", attempt=1, at=at)
            )
            self._outbox.add(session, request(slot.id))  # wirft es, rollt alles zurueck
        return slot

    def add_event(
        self,
        slot_id: int,
        state: SlotState,
        attempt: int,
        at: datetime,
        *,
        stage: str | None = None,
        reason: str | None = None,
        subscription_id: int | None = None,
        request: Envelope[Any] | None = None,
    ) -> bool:
        values = {
            "slot_id": slot_id,
            "state": state,
            "attempt": attempt,
            "stage": stage,
            "reason": reason,
            "at": at,
            "subscription_id": subscription_id,
        }
        with OrmSession(self._engine) as session, session.begin():
            added = session.execute(text(_ADD_EVENT), values).scalar() is not None
            if added and request is not None:
                self._outbox.add(session, request)
        return added

    def statuses(self, *, created_since: datetime) -> list[SlotStatus]:
        query = f"{_LATEST} WHERE sl.created_at >= :since ORDER BY sl.id"
        with self._engine.connect() as conn:
            rows = conn.execute(text(query), {"since": created_since}).all()
        return [_status(row) for row in rows]

    def waiting(self, *, before: datetime) -> list[SlotStatus]:
        query = f"{_LATEST} WHERE e.state = 'requested' AND e.at <= :before ORDER BY sl.id"
        with self._engine.connect() as conn:
            rows = conn.execute(text(query), {"before": before}).all()
        return [_status(row) for row in rows]

    def slots(self, subscription_id: int) -> list[Slot]:
        """Die Slots eines Abos, aelteste zuerst (Tests, spaeter das Archiv)."""
        with self._engine.connect() as conn:
            rows = conn.execute(
                select(*ReportSlot.__table__.columns)
                .where(ReportSlot.subscription_id == subscription_id)
                .order_by(ReportSlot.id)
            ).all()
        return [_slot(row) for row in rows]
