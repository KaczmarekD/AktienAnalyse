"""Abrufe fuehren (D8.1, depot/bankanbindung.md, Der Port und Ablauf eines Abrufs).

``SyncRunner`` haelt die offenen Abrufe im Speicher, ruft die Adapter und meldet jeden neuen
Zustand an ``listener`` (ab D9 der Fortschritt an das UI):

    started → challenge ⇄ (App, TAN) → done
       └─────────┴──────────────────→ failed | cancelled

- Ein Abruf gehoert dem Nutzer, der ihn startete. Fuer jeden anderen gibt es ihn nicht
  (``UnknownSync``), auch nicht beim Abbrechen.
- Hoechstens ein offener Abruf je Verbindung (``AlreadyRunning``); Dateien haben keine. Offen
  ist ein Abruf auch nach dem Abbruch, solange sein Adapter noch arbeitet: sonst liefen zwei
  Anmeldungen mit derselben PIN parallel.
- Kein Retry (BANK-14): Ein Fehler beendet den Abruf, der Nutzer startet neu. Jeder Aufruf des
  Adapters geschieht genau einmal.
- Ohne Freigabe endet der Abruf nach ``SCA_TIMEOUT`` (BANK-07, ``expire`` oder eine zu spaete
  Antwort), der Adapter bekommt ``cancel``. Wiederholt der Adapter dieselbe Challenge (warten auf
  die App), laeuft die Frist weiter; eine neue Challenge startet sie neu. Eine Antwort, die vor
  der Frist kam, schneidet sie nicht ab. Ein Adapter, der ``CALL_TIMEOUT`` lang nicht
  zurueckkehrt, beendet den Abruf (``bank_error``).
- Abbruch und Ablauf erreichen den Adapter auch waehrend ``start`` oder ``resume``. Kommt danach
  noch eine Challenge (ein offener Dialog), bekommt er ein zweites ``cancel``. Nach dem Abbruch
  ruft der Runner den Adapter nicht mehr.
- PIN und TAN reichen nur bis zum Adapter (BANK-04): Der Runner behaelt weder Anfrage noch
  Antwort, und eine Ausnahme des Adapters erscheint im Log nur mit ihrem Typ, nie mit ihrem
  Text (der eine PIN enthalten koennte).
- Ein fertiger Abruf bleibt ``KEEP_FINISHED`` lang lesbar (``status``), dann vergisst ``expire``
  ihn mitsamt seinen Bestaenden.

Der Runner ist threadsicher; Adapter und ``listener`` laufen ausserhalb der Sperre. Waehrend
ein Adapter arbeitet, nimmt der Abruf keine weitere Antwort an (``NotWaiting``). Der
``listener`` hoert die Zustaende eines Abrufs in ihrer Reihenfolge, einen ueberholten nicht.

Seit D9.3a mit ``executor``: ``start`` und ``resume`` pruefen und melden wie bisher, den Adapter
ruft dann eine Aufgabe im Hintergrund, und sie antworten sofort mit dem aktuellen Stand. Ohne
``executor`` arbeitet der Adapter im Aufruf selbst (Tests, Dateien).
"""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Literal

from va_contracts.bank import HoldingsStatementV1
from va_depot_gateway.application.ports import (
    Challenge,
    ChallengeAnswer,
    DepotSource,
    FailReason,
    HoldingsResult,
    SyncFailed,
    SyncHandle,
    SyncRequest,
    SyncStep,
)

_log = logging.getLogger(__name__)

SCA_TIMEOUT = timedelta(minutes=5)  # BANK-07
CALL_TIMEOUT = timedelta(minutes=5)  # ein Aufruf des Adapters, der so lange haengt, scheitert
KEEP_FINISHED = timedelta(minutes=15)
SyncState = Literal["started", "challenge", "done", "failed", "cancelled"]
FINISHED: frozenset[SyncState] = frozenset({"done", "failed", "cancelled"})

TEXTS: dict[str, str] = {
    "bank_error": "Die Quelle hat einen Fehler gemeldet. Bitte später erneut versuchen.",
    "no_answer": "Die Quelle antwortet nicht. Bitte später erneut versuchen.",
    "sca_timeout": "Die Freigabe kam nicht rechtzeitig. Bitte den Abruf neu starten.",
}


class SyncError(Exception):
    """Basis der Fehler eines Abrufs."""


class UnknownSource(SyncError):
    """Diese Quelle gibt es nicht."""


class UnknownSync(SyncError):
    """Diesen Abruf gibt es nicht, nicht mehr oder nicht fuer diesen Nutzer."""


class AlreadyRunning(SyncError):
    """Fuer diese Verbindung laeuft schon ein Abruf."""


class NotWaiting(SyncError):
    """Der Abruf wartet gerade auf keine Antwort."""


@dataclass(frozen=True)
class SyncStatus:
    """Zustand eines Abrufs, ohne Geheimnisse. ``statements`` und ``connection_state`` nur bei
    ``done``; ``reason`` und ``text`` nur bei ``failed``."""

    sync_id: str
    user_id: int
    connection_id: int | None
    source_id: str
    state: SyncState
    changed_at: datetime
    challenge: Challenge | None = None
    statements: tuple[HoldingsStatementV1, ...] = field(default=(), repr=False)
    connection_state: bytes | None = field(default=None, repr=False)
    reason: FailReason | None = None
    text: str | None = None


@dataclass
class _Sync:
    handle: SyncHandle
    source: DepotSource = field(repr=False)
    status: SyncStatus
    waiting_since: datetime | None = None  # seit wann die aktuelle Challenge gilt
    busy_since: datetime | None = None  # seit wann ein Adapter an diesem Abruf arbeitet

    @property
    def busy(self) -> bool:
        return self.busy_since is not None


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _same_approval(before: Challenge | None, after: Challenge) -> bool:
    """Dieselbe Freigabe (Art und Nummer) behaelt ihre Frist, auch wenn der Adapter ihren Takt
    aendert (D9.3a: erste Nachfrage, dann die folgenden, zuletzt der Nutzer)."""
    return before is not None and (before.kind, before.number) == (after.kind, after.number)


class SyncRunner:
    """Fuehrt Abrufe ueber die Adapter ``sources`` (Adapter-ID → Adapter)."""

    def __init__(
        self,
        sources: Mapping[str, DepotSource],
        *,
        clock: Callable[[], datetime] = _utcnow,
        listener: Callable[[SyncStatus], None] | None = None,
        executor: Callable[[Callable[[], None]], object] | None = None,
    ) -> None:
        self._sources = dict(sources)
        self._clock = clock
        self._listener = listener
        self._executor = executor
        self._syncs: dict[str, _Sync] = {}
        self._lock = threading.Lock()
        # Meldungen nacheinander, damit keine ueberholte nach einer neueren ankommt; RLock,
        # weil ein listener den Runner wieder aufrufen darf
        self._notify_lock = threading.RLock()

    def start(
        self,
        *,
        user_id: int,
        connection_id: int | None,
        source_id: str,
        request: SyncRequest,
        sync_id: str | None = None,
    ) -> SyncStatus:
        """``sync_id``: vom Aufrufer vergeben (D9.3a, damit er ihn vorher speichern kann),
        sonst eine neue UUID."""
        source = self._sources.get(source_id)
        if source is None:
            raise UnknownSource(source_id)
        with self._lock:
            if connection_id is not None and self._running(connection_id):
                raise AlreadyRunning(connection_id)
            if sync_id is not None and sync_id in self._syncs:
                raise AlreadyRunning(connection_id)
            now = self._clock()
            handle = SyncHandle(sync_id=sync_id or uuid.uuid4().hex, connection_id=connection_id)
            status = SyncStatus(
                sync_id=handle.sync_id,
                user_id=user_id,
                connection_id=connection_id,
                source_id=source_id,
                state="started",
                changed_at=now,
            )
            sync = _Sync(handle=handle, source=source, status=status, busy_since=now)
            self._syncs[handle.sync_id] = sync
        self._notify(sync, status)
        return self._run(sync, lambda: source.start(handle, request))

    def resume(self, sync_id: str, *, user_id: int, answer: ChallengeAnswer | None) -> SyncStatus:
        with self._lock:
            sync = self._own(sync_id, user_id)
            if sync.status.state != "challenge" or sync.busy:
                raise NotWaiting(sync_id)
            now = self._clock()
            late: SyncStatus | None = None
            if sync.waiting_since is not None and now - sync.waiting_since > SCA_TIMEOUT:
                late = self._finish(
                    sync, state="failed", reason="sca_timeout", text=TEXTS["sca_timeout"]
                )
            else:
                sync.busy_since = now
        if late is not None:
            self._cancel_adapter(sync)
            self._notify(sync, late)
            return late
        return self._run(sync, lambda: sync.source.resume(sync.handle, answer))

    def cancel(self, sync_id: str, *, user_id: int) -> SyncStatus:
        with self._lock:
            sync = self._own(sync_id, user_id)
            if sync.status.state in FINISHED:
                return sync.status
            status = self._finish(sync, state="cancelled")
        self._cancel_adapter(sync)
        self._notify(sync, status)
        return status

    def status(self, sync_id: str, *, user_id: int) -> SyncStatus:
        with self._lock:
            return self._own(sync_id, user_id).status

    def running(self, connection_id: int) -> bool:
        """D9.3a: Laeuft fuer die Verbindung ein Abruf (oder arbeitet sein Adapter noch)?"""
        with self._lock:
            return self._running(connection_id)

    def finished(self, sync_id: str) -> bool:
        """D9.3a: Ist der Abruf vorbei (oder unbekannt)?"""
        with self._lock:
            sync = self._syncs.get(sync_id)
            return sync is None or sync.status.state in FINISHED

    def ids(self) -> frozenset[str]:
        """D9.3a: Die Abrufe, die der Runner noch kennt."""
        with self._lock:
            return frozenset(self._syncs)

    def expire(self, *, spare: Callable[[str], bool] | None = None) -> list[str]:
        """Beendet Abrufe ohne Freigabe nach ``SCA_TIMEOUT`` und solche, deren Adapter
        ``CALL_TIMEOUT`` lang nicht zurueckkehrt; vergisst fertige nach ``KEEP_FINISHED``, aber
        nie, solange ihr Adapter noch arbeitet. Liefert die IDs der beendeten Abrufe.

        ``spare`` (D9.3a): Abrufe, deren Adapter laenger brauchen darf, weil sein Ergebnis gerade
        uebergeben wird; gefragt unter der Sperre des Runners, also nie zugleich mit einem
        Schritt, der ``finished`` prueft."""
        now = self._clock()
        ended: list[tuple[_Sync, SyncStatus]] = []
        with self._lock:
            for sync_id, sync in list(self._syncs.items()):
                finished = sync.status.state in FINISHED
                if sync.busy_since is not None:
                    if (
                        not finished
                        and now - sync.busy_since > CALL_TIMEOUT
                        and not (spare is not None and spare(sync_id))
                    ):
                        status = self._finish(
                            sync, state="failed", reason="bank_error", text=TEXTS["no_answer"]
                        )
                        ended.append((sync, status))
                elif finished:
                    if now - sync.status.changed_at > KEEP_FINISHED:
                        del self._syncs[sync_id]
                elif sync.waiting_since is not None and now - sync.waiting_since > SCA_TIMEOUT:
                    status = self._finish(
                        sync, state="failed", reason="sca_timeout", text=TEXTS["sca_timeout"]
                    )
                    ended.append((sync, status))
        for sync, status in ended:
            self._cancel_adapter(sync)
            self._notify(sync, status)
        return [sync.handle.sync_id for sync, _ in ended]

    # -- intern -------------------------------------------------------------------------

    def _running(self, connection_id: int) -> bool:
        return any(
            sync.handle.connection_id == connection_id
            and (sync.busy or sync.status.state not in FINISHED)
            for sync in self._syncs.values()
        )

    def _run(self, sync: _Sync, call: Callable[[], SyncStep]) -> SyncStatus:
        """Der Schritt im Aufruf (ohne ``executor``) oder als Aufgabe im Hintergrund; dann gilt
        bis zu ihrem Ende der aktuelle Stand (der Abruf ist ``busy``)."""
        if self._executor is None:
            return self._step(sync, call)

        def work() -> None:
            try:
                self._step(sync, call)
            except Exception as error:  # nur der Typ, wie im Schritt selbst
                _log.warning(
                    "Abruf %s: Schritt scheitert mit %s", sync.handle.sync_id, type(error).__name__
                )

        try:
            self._executor(work)
        except Exception as error:
            # Keine Aufgabe moeglich (der Dienst endet): Der Abruf scheitert, der Adapter schliesst
            _log.warning("Abruf %s: keine Aufgabe (%s)", sync.handle.sync_id, type(error).__name__)
            with self._lock:
                sync.busy_since = None
                status = self._finish(
                    sync, state="failed", reason="bank_error", text=TEXTS["bank_error"]
                )
            self._cancel_adapter(sync)
            self._notify(sync, status)
            return status
        with self._lock:
            return sync.status

    def _own(self, sync_id: str, user_id: int) -> _Sync:
        sync = self._syncs.get(sync_id)
        if sync is None or sync.status.user_id != user_id:
            raise UnknownSync(sync_id)
        return sync

    def _step(self, sync: _Sync, call: Callable[[], SyncStep]) -> SyncStatus:
        """Ruft den Adapter genau einmal und uebernimmt seinen Schritt; nach einem Abbruch gar
        nicht mehr."""
        with self._lock:
            if sync.status.state in FINISHED:
                sync.busy_since = None
                return sync.status
        failed = False
        try:
            step = call()
        except Exception as error:
            # Nur der Typ: Der Text einer Ausnahme kann eine PIN oder Kontodaten enthalten
            _log.warning(
                "Abruf %s: Adapter %s scheitert mit %s",
                sync.handle.sync_id,
                sync.status.source_id,
                type(error).__name__,
            )
            step = SyncFailed(reason="bank_error", text=TEXTS["bank_error"])
            failed = True
        now = self._clock()
        with self._lock:
            sync.busy_since = None
            before = sync.status
            if before.state in FINISHED:  # inzwischen abgebrochen oder abgelaufen
                status = before
                close = failed or isinstance(step, Challenge)  # der Dialog ist noch offen
            elif isinstance(step, Challenge):
                close = False
                if not _same_approval(before.challenge, step) or sync.waiting_since is None:
                    sync.waiting_since = now
                status = replace(before, state="challenge", challenge=step, changed_at=now)
                sync.status = status
            elif isinstance(step, HoldingsResult):
                close = False
                status = self._finish(
                    sync,
                    state="done",
                    statements=step.statements,
                    connection_state=step.state,
                )
            else:
                close = failed
                status = self._finish(sync, state="failed", reason=step.reason, text=step.text)
        if close:
            self._cancel_adapter(sync)
        if (status.state, status.challenge) != (before.state, before.challenge):
            self._notify(sync, status)
        return status

    def _finish(
        self,
        sync: _Sync,
        *,
        state: SyncState,
        reason: FailReason | None = None,
        text: str | None = None,
        statements: tuple[HoldingsStatementV1, ...] = (),
        connection_state: bytes | None = None,
    ) -> SyncStatus:
        sync.waiting_since = None
        sync.status = replace(
            sync.status,
            state=state,
            changed_at=self._clock(),
            challenge=None,
            reason=reason,
            text=text,
            statements=statements,
            connection_state=connection_state,
        )
        return sync.status

    def _cancel_adapter(self, sync: _Sync) -> None:
        try:
            sync.source.cancel(sync.handle)
        except Exception as error:
            _log.warning(
                "Abruf %s: Abbrechen bei %s scheitert mit %s",
                sync.handle.sync_id,
                sync.status.source_id,
                type(error).__name__,
            )

    def _notify(self, sync: _Sync, status: SyncStatus) -> None:
        """Meldet ``status``, wenn er noch gilt: Ein ueberholter Zustand kommt nie nach einem
        neueren an."""
        if self._listener is None:
            return
        with self._notify_lock:
            with self._lock:
                if sync.status is not status:
                    return
            try:
                self._listener(status)
            except Exception as error:
                _log.warning(
                    "Abruf %s: Meldung scheitert mit %s", status.sync_id, type(error).__name__
                )
