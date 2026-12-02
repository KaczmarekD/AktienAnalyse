"""Abos der Depotberichte (D7.2, BER-01, 02, 03, 06, 09; docs/architecture/depot/berichte.md).

- Ein Abo gehoert einem Nutzer; ein fremdes ist wie ein unbekanntes (``SubscriptionNotFound``).
- Jede Aenderung ist eine neue Version im Schema ``identity`` (nur anfuegen); gueltig ist die
  juengste. Aendern auf eine alte Version ergibt ``SubscriptionConflict`` mit der neuesten.
- Status aktiv, pausiert, beendet. Beendet bleibt beendet (``SubscriptionEnded``); pausieren,
  fortsetzen und beenden ohne Wirkung legen keine Version an.
- Depots: nur eigene, leer heisst alle eigenen zusammen. Die eigenen nennt der Aufrufer
  (portfolio). Bausteine aus ``REPORT_MODULES``, Doppelte fallen weg.
- Aktiv nur mit Mail-Adresse am Konto (BER-06, ``NoRecipient``); ein Starttag von „alle N Tage“
  hoechstens ``MAX_ANCHOR_AHEAD`` voraus, sonst faende ``next_due`` keinen Termin.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Protocol

from .schedule import next_due

if TYPE_CHECKING:
    from va_contracts.reports import ReportModule, ReportScheduleV1, SubscriptionStatus

    from ..identity.service import User

MAX_DEPOTS = 50  # Depots je Abo
MAX_ANCHOR_AHEAD = timedelta(days=366)


class SubscriptionNotFound(LookupError):
    """Kein Abo dieses Nutzers."""


class SubscriptionEnded(Exception):
    """Ein beendetes Abo aendert sich nicht mehr."""


class SubscriptionConflict(Exception):
    """Die Version, auf der die Aenderung beruht, ist nicht mehr die neueste."""

    def __init__(self, newest: int) -> None:
        super().__init__(f"Neueste Version: {newest}")
        self.newest = newest


class InvalidSubscription(ValueError):
    """Eingabe passt nicht (fremdes Depot, keine Bausteine, Starttag zu weit voraus)."""


class NoRecipient(Exception):
    """Aktiv nur mit Mail-Adresse am Konto (BER-06)."""


class VersionTaken(Exception):
    """Der Speicher hat diese Version schon (gleichzeitig gespeichert)."""


@dataclass(frozen=True)
class SubscriptionSettings:
    depot_ids: tuple[int, ...]  # leer: alle eigenen Depots zusammen
    schedule: ReportScheduleV1
    modules: tuple[ReportModule, ...]
    alerts: bool = False  # Sofortmeldung (BER-10, D7.7)


@dataclass(frozen=True)
class SubscriptionVersion:
    version: int
    settings: SubscriptionSettings
    status: SubscriptionStatus
    created_at: datetime


@dataclass(frozen=True)
class Subscription:
    id: int
    user_id: int
    created_at: datetime
    current: SubscriptionVersion


class SubscriptionStore(Protocol):
    """Abos im Schema ``identity``: je Abo eine Zeile, je Aenderung eine Version."""

    def subscriptions(self, user_id: int) -> list[Subscription]:
        """Die Abos des Nutzers mit ihrer juengsten Version, aelteste zuerst."""
        ...

    def subscription(self, subscription_id: int) -> Subscription | None: ...

    def create(
        self,
        user_id: int,
        settings: SubscriptionSettings,
        status: SubscriptionStatus,
        at: datetime,
    ) -> Subscription:
        """Abo und Version 1 in einer Transaktion."""
        ...

    def add_version(
        self,
        subscription_id: int,
        version: int,
        settings: SubscriptionSettings,
        status: SubscriptionStatus,
        at: datetime,
    ) -> None:
        """Wirft ``VersionTaken``, wenn die Version schon vergeben ist."""
        ...

    def versions(self, subscription_id: int) -> list[SubscriptionVersion]:
        """Alle Versionen, aelteste zuerst."""
        ...


def _utcnow() -> datetime:
    return datetime.now(UTC)


class ReportSubscriptions:
    def __init__(
        self, store: SubscriptionStore, *, clock: Callable[[], datetime] = _utcnow
    ) -> None:
        self._store = store
        self._clock = clock

    def list(self, user: User) -> list[Subscription]:
        return self._store.subscriptions(user.id)

    def get(self, user: User, subscription_id: int) -> Subscription:
        sub = self._store.subscription(subscription_id)
        if sub is None or sub.user_id != user.id:
            msg = f"Kein Abo {subscription_id}"
            raise SubscriptionNotFound(msg)
        return sub

    def versions(self, user: User, subscription_id: int) -> list[SubscriptionVersion]:
        return self._store.versions(self.get(user, subscription_id).id)

    def create(
        self,
        user: User,
        settings: SubscriptionSettings,
        *,
        own_depots: Collection[int] | None,
    ) -> Subscription:
        """Ein neues aktives Abo; ``own_depots``: die eigenen Depots (``None``, wenn keine
        genannt sind)."""
        checked = self._checked(settings, own_depots)
        _need_recipient(user, "active")
        return self._store.create(user.id, checked, "active", self._clock())

    def update(
        self,
        user: User,
        subscription_id: int,
        base_version: int,
        settings: SubscriptionSettings,
        *,
        own_depots: Collection[int] | None,
    ) -> Subscription:
        """Neue Einstellungen auf ``base_version``; der Status bleibt."""
        sub = self._changeable(user, subscription_id)
        if base_version != sub.current.version:
            raise SubscriptionConflict(sub.current.version)
        checked = self._checked(settings, own_depots)
        _need_recipient(user, sub.current.status)
        return self._add(sub, checked, sub.current.status)

    def pause(self, user: User, subscription_id: int) -> Subscription:
        return self._status(user, subscription_id, "paused")

    def resume(self, user: User, subscription_id: int) -> Subscription:
        return self._status(user, subscription_id, "active")

    def end(self, user: User, subscription_id: int) -> Subscription:
        sub = self.get(user, subscription_id)
        if sub.current.status == "ended":
            return sub
        return self._add(sub, sub.current.settings, "ended")

    def next_due(self, sub: Subscription) -> datetime | None:
        """Der naechste Termin eines aktiven Abos, sonst ``None``."""
        if sub.current.status != "active":
            return None
        return next_due(sub.current.settings.schedule, self._clock())

    # --- intern ---

    def _changeable(self, user: User, subscription_id: int) -> Subscription:
        sub = self.get(user, subscription_id)
        if sub.current.status == "ended":
            msg = f"Abo {subscription_id} ist beendet"
            raise SubscriptionEnded(msg)
        return sub

    def _status(self, user: User, subscription_id: int, status: SubscriptionStatus) -> Subscription:
        sub = self._changeable(user, subscription_id)
        if sub.current.status == status:
            return sub
        _need_recipient(user, status)
        return self._add(sub, sub.current.settings, status)

    def _add(
        self, sub: Subscription, settings: SubscriptionSettings, status: SubscriptionStatus
    ) -> Subscription:
        version = sub.current.version + 1
        try:
            self._store.add_version(sub.id, version, settings, status, self._clock())
        except VersionTaken as error:
            newest = self._store.subscription(sub.id)
            raise SubscriptionConflict(newest.current.version if newest else version) from error
        found = self._store.subscription(sub.id)
        assert found is not None  # eben gespeichert
        return found

    def _checked(
        self, settings: SubscriptionSettings, own_depots: Collection[int] | None
    ) -> SubscriptionSettings:
        modules = tuple(dict.fromkeys(settings.modules))
        if not modules:
            msg = "Ein Bericht braucht mindestens einen Baustein"
            raise InvalidSubscription(msg)
        depots = tuple(dict.fromkeys(settings.depot_ids))
        if len(depots) > MAX_DEPOTS:
            msg = f"Höchstens {MAX_DEPOTS} Depots je Abo"
            raise InvalidSubscription(msg)
        foreign = set(depots) - set(own_depots or ())
        if foreign:
            msg = f"Kein eigenes Depot: {', '.join(str(d) for d in sorted(foreign))}"
            raise InvalidSubscription(msg)
        anchor = settings.schedule.anchor
        if anchor is not None and anchor > (self._clock() + MAX_ANCHOR_AHEAD).date():
            msg = "Der Starttag liegt mehr als ein Jahr in der Zukunft"
            raise InvalidSubscription(msg)
        return replace(settings, depot_ids=depots, modules=modules)


def _need_recipient(user: User, status: SubscriptionStatus) -> None:
    if status == "active" and not user.email:
        msg = "Für Berichte braucht das Konto eine Mail-Adresse"
        raise NoRecipient(msg)
