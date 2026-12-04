"""Scheduler und Slots der Depotberichte (D7.3, BER-04, BER-05; docs/architecture/depot/berichte.md).

Ein Slot ist ein Bericht zu einem Termin eines Abos. Im Takt der Runs (60 s) legt der
``ReportScheduler`` je faelligem Termin einen Slot an und fordert ihn an:
``priv.va.digest.run.requested`` ueber die Outbox im Schema ``identity``, in derselben Transaktion
wie Slot und erster Zustand. Den Rest erledigen portfolio (D7.4) und notification (D7.5).

- Faellig ist der juengste Termin bis jetzt, hoechstens ``REPORT_GRACE`` alt
  (``schedule.latest_due``). Ein Termin vor der juengsten Version des Abos zaehlt nicht: Ein neues,
  geaendertes oder fortgesetztes Abo schickt nicht sofort einen Bericht fuer einen Termin, an dem es
  so noch nicht bestand.
- Eindeutig je Abo, Art und Termin (BER-05): Ein doppelter Takt ergibt einen Slot.
- Zeitraum ab dem Ende des letzten verschickten Berichts vor dem Termin (BER-04), ohne einen ab dem
  Beginn des ersten Slots, ohne Slot ab dem vorigen Termin; hoechstens 92 Tage
  (``schedule.report_period``). Ein gescheiterter Bericht zaehlt nicht: Der naechste deckt seinen
  Zeitraum mit ab.
- Nur aktive Abos aktiver Konten mit Mail-Adresse (``SlotStore.targets``); Empfaenger ist die
  Adresse beim Anfordern (BER-06).
- ``va.digest.run.failed`` (``record``) vermerkt den Fehlschlag eines Versuchs. Nach
  ``RETRY_DELAY`` fordert der Takt denselben Slot erneut an, hoechstens ``MAX_ATTEMPTS`` Versuche
  und nur, solange der Slot hoechstens ``REPORT_GRACE`` alt und das Abo noch aktiv ist.
- Kommt auf eine Anfrage nach ``ANSWER_TIMEOUT`` (dem Hoechstalter der Kette) keine Antwort, gilt
  der Versuch als gescheitert (Stufe ``web-api``, Grund ``timeout``), ohne Wiederholung.
- D7.7 (BER-10): ``va.portfolio.alert.raised`` (``alert``) ergibt je aktivem Abo des Besitzers mit
  Sofortmeldung, das das Depot umfasst, einen Slot ``alert``. Termin ist Mitternacht des Tages, an
  dem portfolio das Event ausloeste, in der Zeitzone des Abos: hoechstens eine Sofortmeldung je Abo
  und Tag. Bausteine Hinweise und News (``ALERT_MODULES``), Zeitraum ab der letzten Mail des Abos
  gleich welcher Art. Die regulaeren Berichte rechnen ihren Zeitraum ohne Sofortmeldungen
  (``REGULAR_KINDS``). Wiederholt wird ab dem Anlegen gerechnet und nur mit Sofortmeldung. Ein
  Anlass aelter als ``ALERT_MAX_AGE`` (der Consumer des web-api prueft kein Alter) oder vor dem
  Ende der letzten Mail ist mit dieser bzw. dem naechsten Bericht erledigt. Scheitert ein Abo,
  wirft ``alert`` nach den anderen: JetStream stellt erneut zu, die Slots sind eindeutig.

Jeder Zustand ist eine neue Zeile (``report_slot_event``), gueltig die juengste. Die Zeilen tragen
keine Inhalte: Empfaenger, Depots und Bausteine reisen nur im privaten Event.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from functools import partial
from typing import TYPE_CHECKING, Any, Literal, Protocol
from zoneinfo import ZoneInfo

from va_contracts import new_envelope
from va_contracts.events.v1 import (
    ALERT_RAISED,
    DIGEST_RUN_REQUESTED,
    AlertRaisedV1,
    DigestRunFailedV1,
    DigestRunRequestedV1,
    DigestSentV1,
)
from va_contracts.reports import MAX_DIGEST_ATTEMPTS

from .schedule import REPORT_GRACE, latest_due, report_period

if TYPE_CHECKING:
    from va_contracts import Envelope
    from va_contracts.reports import ReportModule, SlotKind

    from .subscriptions import SubscriptionSettings

log = logging.getLogger(__name__)

SOURCE = "va/web-api"
SlotState = Literal["requested", "sent", "failed"]
SLOT_STATES: tuple[SlotState, ...] = ("requested", "sent", "failed")
MAX_ATTEMPTS = MAX_DIGEST_ATTEMPTS
RETRY_DELAY = timedelta(minutes=5)  # Pause vor einer Wiederholung
ANSWER_TIMEOUT = timedelta(hours=24)  # wie das Hoechstalter der Events der Kette
TIMEOUT_REASON = "timeout"
# D7.4: Gruende, bei denen eine Wiederholung nichts aendert (keine eigenen Depots, zu gross)
FINAL_REASONS = frozenset({TIMEOUT_REASON, "no_depots", "too_large"})
# D7.7: Arten, die den Zeitraum der regulaeren Berichte bestimmen; Bausteine der Sofortmeldung
REGULAR_KINDS: tuple[SlotKind, ...] = ("scheduled", "manual")
ALERT_MODULES: tuple[ReportModule, ...] = ("hints", "news")
ALERT_MAX_AGE = ALERT_RAISED.max_age or timedelta(hours=24)

type Period = tuple[datetime, datetime]
type Request = Callable[[int], Envelope[Any]]  # Slot-ID -> Event der Anfrage


@dataclass(frozen=True)
class SlotTarget:
    """Ein aktives Abo eines aktiven Kontos mit Mail-Adresse: Kandidat fuer einen Slot."""

    subscription_id: int
    user_id: int
    settings: SubscriptionSettings
    changed_at: datetime  # die juengste Version des Abos
    recipient: str


@dataclass(frozen=True)
class Slot:
    id: int
    subscription_id: int
    kind: SlotKind
    due_at: datetime
    period_from: datetime
    period_to: datetime
    created_at: datetime


@dataclass(frozen=True)
class SlotStatus:
    """Ein Slot mit seinem juengsten Zustand."""

    slot: Slot
    state: SlotState
    attempt: int
    at: datetime
    stage: str | None = None
    reason: str | None = None


class SlotStore(Protocol):
    """Slots und ihre Zustaende im Schema ``identity``, nur zum Anfuegen."""

    def targets(self, subscription_id: int | None = None) -> list[SlotTarget]:
        """Aktive Abos aktiver Konten mit Mail-Adresse (mit ``subscription_id`` nur dieses)."""
        ...

    def last_sent(
        self,
        subscription_id: int,
        *,
        before: datetime,
        kinds: Collection[SlotKind] | None = None,
    ) -> datetime | None:
        """Ende des Zeitraums des juengsten verschickten Berichts bis ``before`` (mit ``kinds``
        nur dieser Arten)."""
        ...

    def first_start(
        self,
        subscription_id: int,
        *,
        before: datetime,
        kinds: Collection[SlotKind] | None = None,
    ) -> datetime | None:
        """Beginn des Zeitraums des ersten Slots mit Termin vor ``before`` (mit ``kinds`` nur
        dieser Arten)."""
        ...

    def open_slot(
        self,
        subscription_id: int,
        kind: SlotKind,
        due_at: datetime,
        period: Period,
        at: datetime,
        request: Request,
    ) -> Slot | None:
        """Slot, Zustand ``requested`` (Versuch 1) und das Event aus ``request`` in einer
        Transaktion; ``None``, wenn es den Slot schon gibt."""
        ...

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
        """Ein Zustand, mit ``request`` samt Event in derselben Transaktion. ``False`` ohne den
        Slot (auch zu einem anderen Abo als ``subscription_id``), fuer ``sent`` und ``failed`` ohne
        die Anfrage dieses Versuchs, und wenn es den Zustand dieses Versuchs schon gibt."""
        ...

    def statuses(self, *, created_since: datetime) -> list[SlotStatus]:
        """Slots ab ``created_since`` mit ihrem juengsten Zustand."""
        ...

    def waiting(self, *, before: datetime) -> list[SlotStatus]:
        """Slots, deren juengster Zustand ``requested`` ist und vor ``before`` liegt."""
        ...


class NotActive(Exception):
    """D7.6: Abo nicht aktiv, Konto deaktiviert oder ohne Mail-Adresse."""


class TooSoon(Exception):
    """D7.6: In dieser Minute ist der Bericht des Abos schon angefordert."""


def _utcnow() -> datetime:
    return datetime.now(UTC)


def request_envelope(
    target: SlotTarget, kind: SlotKind, period: Period, attempt: int, slot_id: int
) -> Envelope[Any]:
    """Das private Event der Anfrage (``priv.va.digest.run.requested``); die Sofortmeldung mit
    Hinweisen und News statt der Bausteine des Abos."""
    settings = target.settings
    modules = ALERT_MODULES if kind == "alert" else settings.modules
    data = DigestRunRequestedV1(
        subscription_id=target.subscription_id,
        slot_id=slot_id,
        kind=kind,
        attempt=attempt,
        user_id=target.user_id,
        depot_ids=list(settings.depot_ids),
        period_from=period[0],
        period_to=period[1],
        modules=list(modules),
        recipient=target.recipient,
        timezone=settings.schedule.timezone,
    )
    return new_envelope(DIGEST_RUN_REQUESTED, data, source=SOURCE)


class ReportScheduler:
    """Takt der Depotberichte im web-api; ``record`` haengt am Event-Consumer (``digest.run.failed``)."""

    def __init__(
        self,
        store: SlotStore,
        *,
        clock: Callable[[], datetime] = _utcnow,
        grace: timedelta = REPORT_GRACE,
    ) -> None:
        self._store = store
        self._clock = clock
        self._grace = grace

    def period(self, subscription_id: int, schedule: Any, until: datetime | None = None) -> Period:
        """Der Zeitraum eines Berichts bis ``until`` (ohne: jetzt): ab dem Ende des letzten
        verschickten, ohne einen ab dem Beginn des ersten Slots, ohne Slot ab dem vorigen Termin
        (BER-04). Sofortmeldungen zaehlen nicht (D7.7)."""
        until = self._clock() if until is None else until
        last = self._store.last_sent(
            subscription_id, before=until, kinds=REGULAR_KINDS
        ) or self._store.first_start(subscription_id, before=until, kinds=REGULAR_KINDS)
        return report_period(schedule, until, last_sent=last)

    def request_now(self, subscription_id: int) -> Slot:
        """D7.6 (BER-07): „Jetzt senden“, ein Slot der Art ``manual`` mit dem Termin auf die
        Minute. Wirft ``NotActive`` ohne aktives Abo mit Adresse, ``TooSoon`` beim zweiten in
        derselben Minute."""
        targets = self._store.targets(subscription_id)
        if not targets:
            msg = f"Abo {subscription_id} ist nicht aktiv oder ohne Adresse"
            raise NotActive(msg)
        target = targets[0]
        now = self._clock()
        due = now.replace(second=0, microsecond=0)
        period = self.period(subscription_id, target.settings.schedule, due)
        request = partial(request_envelope, target, "manual", period, 1)
        slot = self._store.open_slot(subscription_id, "manual", due, period, now, request)
        if slot is None:
            msg = f"Bericht des Abos {subscription_id} in dieser Minute schon angefordert"
            raise TooSoon(msg)
        log.info("Depotbericht von Hand angefordert (Abo %s, Slot %s)", subscription_id, slot.id)
        return slot

    def tick(self) -> list[int]:
        """Fordert faellige Slots und Wiederholungen an; gibt ihre IDs zurueck. Die Events gehen
        mit dem Takt der Outbox in ``identity`` raus."""
        now = self._clock()
        requested = [*self._schedule(now), *self._retry(now)]
        self._expire(now)
        return requested

    def alert(self, envelope: Envelope[Any]) -> list[int]:
        """D7.7 (BER-10): ``va.portfolio.alert.raised`` fordert je passendem Abo eine
        Sofortmeldung an, hoechstens eine je Abo und Tag; gibt die IDs der neuen Slots zurueck.
        Idempotent: Eine Wiederholung des Events trifft denselben Slot."""
        data = envelope.data
        if not isinstance(data, AlertRaisedV1):
            return []
        now = self._clock()
        if now - envelope.time > ALERT_MAX_AGE:
            log.info("Sofortmeldung fuer Depot %s zu alt, uebergangen", data.depot_id)
            return []
        requested: list[int] = []
        errors: list[Exception] = []
        for target in self._store.targets():
            settings = target.settings
            if (
                target.user_id != data.owner_user_id
                or not settings.alerts
                or (settings.depot_ids and data.depot_id not in settings.depot_ids)
                or envelope.time < target.changed_at  # Anlass vor dieser Version des Abos
            ):
                continue
            try:
                slot = self._alert_slot(target, envelope.time, now)
            except Exception as error:
                # Die anderen Abos zuerst; danach werfen, damit JetStream erneut zustellt
                log.warning(
                    "Sofortmeldung fuer Abo %s nicht angefordert",
                    target.subscription_id,
                    exc_info=True,
                )
                errors.append(error)
                continue
            if slot is not None:
                log.info(
                    "Sofortmeldung angefordert (Abo %s, Slot %s, Depot %s)",
                    target.subscription_id,
                    slot.id,
                    data.depot_id,
                )
                requested.append(slot.id)
        if errors:
            raise errors[0]
        return requested

    def record(self, envelope: Envelope[Any]) -> bool:
        """``va.digest.run.failed``: der Versuch ist gescheitert; seit D7.5
        ``va.notification.digest.sent``: verschickt (der naechste Zeitraum beginnt am Ende dieses).
        Idempotent; ``False`` fuer einen unbekannten Slot, einen Versuch ohne Anfrage oder eine
        Wiederholung des Events."""
        data = envelope.data
        if isinstance(data, DigestSentV1):
            sent = self._store.add_event(
                data.slot_id,
                "sent",
                data.attempt,
                self._clock(),
                stage="notification",
                subscription_id=data.subscription_id,
            )
            if sent:
                log.info(
                    "Depotbericht verschickt (Slot %s, Versuch %s)", data.slot_id, data.attempt
                )
            return sent
        if not isinstance(data, DigestRunFailedV1):
            return False
        recorded = self._store.add_event(
            data.slot_id,
            "failed",
            data.attempt,
            self._clock(),
            stage=data.stage,
            reason=data.reason,
            subscription_id=data.subscription_id,
        )
        if recorded:
            log.warning(
                "Depotbericht gescheitert (Slot %s, Versuch %s, Stufe %s: %s)",
                data.slot_id,
                data.attempt,
                data.stage,
                data.reason,
            )
        return recorded

    # -- intern -------------------------------------------------------------------------------

    def _schedule(self, now: datetime) -> list[int]:
        requested: list[int] = []
        for target in self._store.targets():
            try:
                slot = self._due_slot(target, now)
            except Exception:
                # Ein Abo, das nicht geht, haelt die anderen nicht auf
                log.warning("Abo %s nicht angefordert", target.subscription_id, exc_info=True)
                continue
            if slot is not None:
                log.info(
                    "Depotbericht angefordert (Abo %s, Slot %s, Termin %s)",
                    target.subscription_id,
                    slot.id,
                    slot.due_at.isoformat(),
                )
                requested.append(slot.id)
        return requested

    def _due_slot(self, target: SlotTarget, now: datetime) -> Slot | None:
        schedule = target.settings.schedule
        due = latest_due(schedule, now, self._grace)
        if due is None or due < target.changed_at:
            return None
        sub_id = target.subscription_id
        # Noch nie verschickt: ab dem Beginn des ersten Slots, sonst fehlte dessen Zeitraum
        period = self.period(sub_id, schedule, due)
        request = partial(request_envelope, target, "scheduled", period, 1)
        return self._store.open_slot(target.subscription_id, "scheduled", due, period, now, request)

    def _alert_slot(self, target: SlotTarget, raised: datetime, now: datetime) -> Slot | None:
        schedule = target.settings.schedule
        zone = ZoneInfo(schedule.timezone)
        day = datetime.combine(raised.astimezone(zone).date(), time(), tzinfo=zone)
        due = day.astimezone(UTC)
        sub_id = target.subscription_id
        # Seit der letzten Mail gleich welcher Art: Die Sofortmeldung wiederholt nichts
        last = self._store.last_sent(sub_id, before=now)
        if last is not None and last >= raised:
            return None  # eine Mail seit dem Anlass hat ihn schon abgedeckt
        start = last or self._store.first_start(sub_id, before=now)
        period = report_period(schedule, now, last_sent=start)
        request = partial(request_envelope, target, "alert", period, 1)
        return self._store.open_slot(sub_id, "alert", due, period, now, request)

    def _retry(self, now: datetime) -> list[int]:
        requested: list[int] = []
        for status in self._store.statuses(created_since=now - self._grace):
            # Spaet angelegt: ab Termin gerechnet; der Termin der Sofortmeldung ist Mitternacht
            since = status.slot.created_at if status.slot.kind == "alert" else status.slot.due_at
            if (
                status.state != "failed"
                or status.attempt >= MAX_ATTEMPTS
                or status.reason in FINAL_REASONS
                or since < now - self._grace
                or now - status.at < RETRY_DELAY
            ):
                continue
            slot = status.slot
            targets = self._store.targets(slot.subscription_id)
            if not targets:
                continue  # pausiert, beendet, Konto deaktiviert oder ohne Adresse
            if slot.kind == "alert" and not targets[0].settings.alerts:
                continue  # Sofortmeldung inzwischen abgeschaltet
            attempt = status.attempt + 1
            try:
                request = request_envelope(
                    targets[0], slot.kind, (slot.period_from, slot.period_to), attempt, slot.id
                )
            except Exception:
                log.warning("Slot %s nicht wiederholt", slot.id, exc_info=True)
                continue
            if self._store.add_event(slot.id, "requested", attempt, now, request=request):
                log.info("Depotbericht wiederholt (Slot %s, Versuch %s)", slot.id, attempt)
                requested.append(slot.id)
        return requested

    def _expire(self, now: datetime) -> None:
        for status in self._store.waiting(before=now - ANSWER_TIMEOUT):
            if self._store.add_event(
                status.slot.id,
                "failed",
                status.attempt,
                now,
                stage="web-api",
                reason=TIMEOUT_REASON,
            ):
                log.warning(
                    "Depotbericht ohne Antwort (Slot %s, Versuch %s)",
                    status.slot.id,
                    status.attempt,
                )
