"""Abos (Port ``SubscriptionStore``, D7.2) und Slots (Port ``SlotStore``, D7.3) der Depotberichte
im Speicher, fuer Tests."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any

from .slots import Slot, SlotStatus
from .subscriptions import Subscription, SubscriptionVersion, VersionTaken

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable
    from datetime import datetime

    from va_contracts import Envelope
    from va_contracts.reports import SlotKind, SubscriptionStatus

    from .slots import SlotState, SlotTarget
    from .subscriptions import SubscriptionSettings


class MemorySubscriptionStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._owners: dict[int, tuple[int, datetime]] = {}  # Abo -> (Nutzer, angelegt)
        self._versions: dict[int, list[SubscriptionVersion]] = {}

    def subscriptions(self, user_id: int) -> list[Subscription]:
        return [
            sub
            for sub_id, (owner, _) in sorted(self._owners.items())
            if owner == user_id and (sub := self.subscription(sub_id)) is not None
        ]

    def subscription(self, subscription_id: int) -> Subscription | None:
        known = self._owners.get(subscription_id)
        if known is None:
            return None
        owner, created_at = known
        return Subscription(subscription_id, owner, created_at, self._versions[subscription_id][-1])

    def create(
        self,
        user_id: int,
        settings: SubscriptionSettings,
        status: SubscriptionStatus,
        at: datetime,
    ) -> Subscription:
        with self._lock:
            sub_id = len(self._owners) + 1
            self._owners[sub_id] = (user_id, at)
            self._versions[sub_id] = [SubscriptionVersion(1, settings, status, at)]
        found = self.subscription(sub_id)
        assert found is not None
        return found

    def add_version(
        self,
        subscription_id: int,
        version: int,
        settings: SubscriptionSettings,
        status: SubscriptionStatus,
        at: datetime,
    ) -> None:
        with self._lock:
            versions = self._versions[subscription_id]
            if any(v.version == version for v in versions):
                raise VersionTaken(version)
            versions.append(SubscriptionVersion(version, settings, status, at))

    def versions(self, subscription_id: int) -> list[SubscriptionVersion]:
        return list(self._versions.get(subscription_id, []))


class MemorySlotStore:
    """Slots im Speicher (Port ``SlotStore``, D7.3). ``target_list`` sind die Kandidaten, wie sie
    die Datenbank aus Abos und Konten liest; ``outbox`` sammelt die Events der Anfragen."""

    def __init__(self, targets: Iterable[SlotTarget] = ()) -> None:
        self._lock = threading.Lock()
        self.target_list = list(targets)
        self.slots: dict[int, Slot] = {}
        self.events: dict[int, list[SlotStatus]] = {}
        self.outbox: list[Envelope[Any]] = []

    def targets(self, subscription_id: int | None = None) -> list[SlotTarget]:
        return [
            t
            for t in self.target_list
            if subscription_id is None or t.subscription_id == subscription_id
        ]

    def last_sent(
        self,
        subscription_id: int,
        *,
        before: datetime,
        kinds: Collection[SlotKind] | None = None,
    ) -> datetime | None:
        ends = [
            slot.period_to
            for slot in self.slots.values()
            if slot.subscription_id == subscription_id
            and (kinds is None or slot.kind in kinds)
            and slot.period_to <= before
            and any(e.state == "sent" for e in self.events[slot.id])
        ]
        return max(ends, default=None)

    def first_start(
        self,
        subscription_id: int,
        *,
        before: datetime,
        kinds: Collection[SlotKind] | None = None,
    ) -> datetime | None:
        starts = [
            slot.period_from
            for slot in self.slots.values()
            if slot.subscription_id == subscription_id
            and (kinds is None or slot.kind in kinds)
            and slot.due_at < before
        ]
        return min(starts, default=None)

    def open_slot(
        self,
        subscription_id: int,
        kind: SlotKind,
        due_at: datetime,
        period: tuple[datetime, datetime],
        at: datetime,
        request: Callable[[int], Envelope[Any]],
    ) -> Slot | None:
        with self._lock:
            if any(
                (s.subscription_id, s.kind, s.due_at) == (subscription_id, kind, due_at)
                for s in self.slots.values()
            ):
                return None
            slot_id = len(self.slots) + 1
            envelope = request(slot_id)  # wirft es, entsteht nichts (wie der Rollback)
            slot = Slot(slot_id, subscription_id, kind, due_at, period[0], period[1], at)
            self.slots[slot_id] = slot
            self.events[slot_id] = [SlotStatus(slot, "requested", 1, at)]
            self.outbox.append(envelope)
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
        with self._lock:
            slot = self.slots.get(slot_id)
            if slot is None or subscription_id not in (None, slot.subscription_id):
                return False
            events = self.events[slot_id]
            if any((e.state, e.attempt) == (state, attempt) for e in events):
                return False
            if state != "requested" and not any(
                (e.state, e.attempt) == ("requested", attempt) for e in events
            ):
                return False
            events.append(SlotStatus(slot, state, attempt, at, stage, reason))
            if request is not None:
                self.outbox.append(request)
            return True

    def statuses(self, *, created_since: datetime) -> list[SlotStatus]:
        return [
            self.events[slot.id][-1]
            for slot in self.slots.values()
            if slot.created_at >= created_since
        ]

    def waiting(self, *, before: datetime) -> list[SlotStatus]:
        return [
            latest
            for events in self.events.values()
            if (latest := events[-1]).state == "requested" and latest.at <= before
        ]
