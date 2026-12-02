"""Abos der Depotberichte im Speicher (Port ``SubscriptionStore``), fuer Tests (D7.2)."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

from .subscriptions import Subscription, SubscriptionVersion, VersionTaken

if TYPE_CHECKING:
    from datetime import datetime

    from va_contracts.reports import SubscriptionStatus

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
