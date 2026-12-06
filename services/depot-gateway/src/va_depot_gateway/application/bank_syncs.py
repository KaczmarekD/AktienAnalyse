"""Abrufe bei der Bank (D9.3a, BANK-04, 06, 07, 08, 14; depot/bankanbindung.md, Ablauf eines
Abrufs).

``BankSyncs`` fuehrt die Abrufe der Bankverbindungen ueber den ``SyncRunner``:

- **Start** nur fuer eine aktive eigene Verbindung einer angebotenen Bank; fremd ist
  ``ConnectionNotFound``. Hoechstens ein Abruf je Verbindung (``AlreadyRunning``) und
  ``RATE_LIMIT`` je Verbindung in ``RATE_WINDOW`` (``TooManySyncs``): Falsche PINs sperren den
  Zugang bei der Bank. Der Speicher prueft das in der Transaktion, in der er den Abruf anlegt
  (``sync_run``). Der Adapter bekommt Anmeldename, PIN und den gespeicherten Zustand und
  arbeitet im Hintergrund; der Start antwortet sofort.
- **Freigabe in der App:** Erlaubt die Bank das Nachfragen (``Challenge.poll``), fragt ``tick``
  in ihrem Takt nach, bis die Freigabe da ist oder ``SCA_TIMEOUT`` verstrichen ist. Sonst
  bestaetigt der Nutzer (``answer`` ohne TAN). Bei chipTAN schickt er die TAN.
- **Jeder Zustand** kommt als ``sync_event`` in die Datenbank (ohne Text, nur Zustand und Grund)
  und als ``BankSyncProgressedV1`` an den Besitzer (ohne Bild, ``has_image``).
- **Am Ende** (``_deliver``, noch im Schritt des Adapters): Zustand der Verbindung und Konten
  speichern (Schluessel als HMAC der Depotnummer, ``AccountKeys``), dann
  ``HoldingsFetchedV1`` direkt senden. Scheitert eins davon oder wurde die Verbindung inzwischen
  beendet, ist der Abruf gescheitert (``bank_error``), der Nutzer startet neu. Die Bestaende
  bleiben nicht im Speicher, nur die Konten fuer den Stand des Abrufs. Waehrend der Uebergabe
  und danach beendet der Takt den Abruf nicht (``SyncRunner.expire(spare=...)``), auch wenn der
  Schritt laenger als ``CALL_TIMEOUT`` dauert: Der Bestand ist dann womoeglich schon gesendet.
- **Abbrechen** wartet eine laufende Uebergabe ab (eine Sperre je Abruf). Danach geht es nicht
  mehr: Der Bestand ist schon gesendet, der Abruf endet mit ``done``, und das sagt auch die
  Antwort auf den Abbruch.

PIN und TAN reichen nur bis zum Adapter (BANK-04). Im Log stehen nur IDs und Typen von
Ausnahmen; ein Fehler beim Speichern oder Senden aendert den Abruf, nie den Text, den der Nutzer
sieht.
"""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Literal, Protocol

from va_contracts.bank import BankAccountV1, BankChallengeV1, BankSyncV1
from va_contracts.events.v1 import (
    MAX_FETCHED_ACCOUNTS,
    BankSyncProgressedV1,
    FetchedAccountV1,
    HoldingsFetchedV1,
)
from va_depot_gateway.application.connections import UNKNOWN_BANK
from va_depot_gateway.application.ports import (
    ChallengeAnswer,
    DepotSource,
    HoldingsResult,
    SyncFailed,
    SyncHandle,
    SyncRequest,
    SyncStep,
)
from va_depot_gateway.application.syncs import (
    AlreadyRunning,
    NotWaiting,
    SyncRunner,
    SyncStatus,
    UnknownSync,
)
from va_depot_gateway.domain.accounts import mask_account
from va_depot_gateway.domain.connections import (
    ConnectionEnded,
    ConnectionNotFound,
    ConnectionRejected,
    TooManySyncs,
)

if TYPE_CHECKING:
    from va_contracts.bank import SyncState
    from va_depot_gateway.application.ports import FailReason
    from va_depot_gateway.domain.accounts import AccountKeys
    from va_depot_gateway.domain.connections import Account, Connection
    from va_depot_gateway.domain.secrets import Secret

_log = logging.getLogger(__name__)

RATE_LIMIT = 3  # Abrufe je Verbindung ...
RATE_WINDOW = timedelta(hours=1)  # ... in dieser Zeit (bankanbindung.md, API)

TEXTS = {
    "cancelled": "Der Abruf wurde abgebrochen.",
    "ended": "Die Bankverbindung wurde beendet.",
    "no_depot": "Die Bank meldet für diesen Zugang kein Depot.",
    "too_many": "Die Bank meldet mehr Depots, als ein Abruf übernehmen kann.",
    "not_delivered": "Der Bestand ließ sich nicht übernehmen. Bitte später erneut versuchen.",
}

SyncOpening = Literal["opened", "ended", "limited"]


class SyncStore(Protocol):
    """Schema ``bank`` (``PostgresConnectionStore``) oder im Speicher fuer Tests."""

    def connection(self, connection_id: int) -> Connection | None: ...

    def open_sync(
        self,
        sync_id: str,
        *,
        connection_id: int,
        user_id: int,
        at: datetime,
        since: datetime,
        limit: int,
    ) -> SyncOpening:
        """Legt den Abruf an (``sync_run``), wenn die Verbindung aktiv ist (sonst ``ended``) und
        seit ``since`` weniger als ``limit`` Abrufe hatte (sonst ``limited``); zwei
        gleichzeitige Anfragen fuer dieselbe Verbindung laufen nacheinander."""
        ...

    def record_event(
        self, sync_id: str, *, state: SyncState, reason: FailReason | None, at: datetime
    ) -> None: ...

    def state(self, connection_id: int) -> bytes | None:
        """Der juengste Zustand der Bank-Sitzung, verschluesselt; ``None``: keiner."""
        ...

    def save_result(
        self,
        connection_id: int,
        *,
        state: bytes | None,
        accounts: Sequence[tuple[str, str]],
        at: datetime,
    ) -> list[Account] | None:
        """Speichert den neuen Zustand (verschluesselt, falls einer) und die Depotkonten
        (Schluessel, maskiert; ein bekanntes bleibt, wie es ist) in einer Transaktion und
        liefert die Konten in der Reihenfolge von ``accounts``; ``None`` und nichts gespeichert,
        wenn die Verbindung inzwischen beendet ist."""
        ...


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass
class _Poll:
    user_id: int
    every: timedelta
    due: datetime


@dataclass
class _Meta:
    """Was BankSyncs zu einem Abruf weiss; ohne Geheimnisse. ``lock``: Uebergabe oder Abbruch
    dieses Abrufs, nie beides; die Flaggen stehen unter der Sperre von ``BankSyncs``."""

    user_id: int
    connection_id: int
    source: str
    accounts: list[BankAccountV1] = field(default_factory=list)
    handing_over: bool = False  # das Ergebnis wird gerade uebergeben
    delivered: bool = False
    closed: bool = False  # abgebrochen oder gescheitert: nichts mehr uebergeben
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)


class _Delivering:
    """Ein Adapter, dessen Ergebnis ``BankSyncs`` uebernimmt, bevor der Runner es sieht."""

    def __init__(
        self, source: DepotSource, deliver: Callable[[SyncHandle, HoldingsResult], SyncStep]
    ) -> None:
        self.info = source.info
        self._source = source
        self._deliver = deliver

    def __repr__(self) -> str:
        return f"_Delivering({self.info.id})"

    def start(self, handle: SyncHandle, request: SyncRequest) -> SyncStep:
        return self._after(handle, self._source.start(handle, request))

    def resume(self, handle: SyncHandle, answer: ChallengeAnswer | None) -> SyncStep:
        return self._after(handle, self._source.resume(handle, answer))

    def cancel(self, handle: SyncHandle) -> None:
        self._source.cancel(handle)

    def _after(self, handle: SyncHandle, step: SyncStep) -> SyncStep:
        return self._deliver(handle, step) if isinstance(step, HoldingsResult) else step


class BankSyncs:
    """Die Abrufe der Bankverbindungen; ``sources`` sind die Banken, die der Dienst anbietet.

    ``progress`` und ``holdings`` senden die Events (im Dienst ueber NATS), ``executor`` fuehrt
    die Schritte der Adapter im Hintergrund aus. ``account_keys`` braucht es, sobald es eine Bank
    gibt."""

    def __init__(
        self,
        store: SyncStore,
        sources: Iterable[DepotSource],
        *,
        account_keys: AccountKeys | None,
        progress: Callable[[BankSyncProgressedV1], None],
        holdings: Callable[[HoldingsFetchedV1], None],
        executor: Callable[[Callable[[], None]], object],
        clock: Callable[[], datetime] = _now,
    ) -> None:
        banks = [source for source in sources if source.info.kind == "bank"]
        if banks and account_keys is None:
            msg = "Ohne Schlüssel der Konten keine Bank"
            raise ValueError(msg)
        self._store = store
        self._banks = frozenset(source.info.id for source in banks)
        self._account_keys = account_keys
        self._progress = progress
        self._holdings = holdings
        self._clock = clock
        self._runner = SyncRunner(
            {source.info.id: _Delivering(source, self._deliver) for source in banks},
            clock=clock,
            listener=self._heard,
            executor=executor,
        )
        self._meta: dict[str, _Meta] = {}
        self._polls: dict[str, _Poll] = {}
        # Reihenfolge der Sperren: _start_lock, _Meta.lock, die des Runners, zuletzt _lock
        self._lock = threading.Lock()  # _meta, _polls und die Flaggen in _Meta
        self._start_lock = threading.Lock()  # ein Start nach dem anderen

    # --- Befehle -------------------------------------------------------------------------
    def start(self, user_id: int, connection_id: int, *, pin: Secret) -> BankSyncV1:
        connection = self._store.connection(connection_id)
        if connection is None or connection.owner_user_id != user_id:
            raise ConnectionNotFound
        if connection.ended:
            raise ConnectionEnded
        with self._start_lock:
            if self._runner.running(connection_id):
                raise AlreadyRunning(connection_id)
            if connection.source not in self._banks:
                raise ConnectionRejected(UNKNOWN_BANK)
            # vor dem Anlegen: Scheitert das Lesen, zaehlt der Abruf nicht gegen RATE_LIMIT
            state = self._store.state(connection_id)
            now = self._clock()
            sync_id = uuid.uuid4().hex
            opened = self._store.open_sync(
                sync_id,
                connection_id=connection_id,
                user_id=user_id,
                at=now,
                since=now - RATE_WINDOW,
                limit=RATE_LIMIT,
            )
            if opened == "ended":
                raise ConnectionEnded
            if opened == "limited":
                raise TooManySyncs
            with self._lock:
                self._meta[sync_id] = _Meta(user_id, connection_id, connection.source)
            request = SyncRequest(login_name=connection.login_name, pin=pin, state=state)
            status = self._runner.start(
                user_id=user_id,
                connection_id=connection_id,
                source_id=connection.source,
                request=request,
                sync_id=sync_id,
            )
        return self._view(status, image=False)

    def answer(self, user_id: int, sync_id: str, *, tan: Secret | None) -> BankSyncV1:
        """Die TAN oder ohne TAN „in der App freigegeben“. ``NotWaiting``, solange der Adapter
        arbeitet oder der Abruf auf keine Antwort wartet."""
        status = self._runner.resume(sync_id, user_id=user_id, answer=ChallengeAnswer(tan=tan))
        return self._view(status, image=False)

    def cancel(self, user_id: int, sync_id: str) -> BankSyncV1:
        """Bricht ab. Eine laufende Uebergabe wartet er ab; war der Bestand schon gesendet,
        endet der Abruf mit ``done``, und das sagt auch die Antwort."""
        self._runner.status(sync_id, user_id=user_id)  # fremd oder unbekannt: UnknownSync
        with self._lock:
            meta = self._meta.get(sync_id)
        if meta is not None:
            with meta.lock, self._lock:
                delivered = meta.delivered
                if not delivered:
                    meta.closed = True
            if delivered:
                status = self._runner.status(sync_id, user_id=user_id)
                if status.state != "done":  # der Runner uebernimmt das Ergebnis gleich
                    status = replace(status, state="done", challenge=None, changed_at=self._clock())
                return self._view(status, image=False)
        return self._view(self._runner.cancel(sync_id, user_id=user_id), image=False)

    def status(self, user_id: int, sync_id: str) -> BankSyncV1:
        return self._view(self._runner.status(sync_id, user_id=user_id), image=True)

    def tick(self) -> None:
        """Im Takt des Dienstes (etwa jede Sekunde): Fristen pruefen, bei der Bank nachfragen,
        Vergessenes aufraeumen."""
        self._runner.expire(spare=self._spared)
        now = self._clock()
        with self._lock:
            due = [(sync_id, poll) for sync_id, poll in self._polls.items() if poll.due <= now]
            for _, poll in due:
                poll.due = now + poll.every
        for sync_id, poll in due:
            try:
                self._runner.resume(sync_id, user_id=poll.user_id, answer=None)
            except NotWaiting:
                pass  # der Adapter arbeitet noch: beim naechsten Mal
            except UnknownSync:
                with self._lock:
                    self._polls.pop(sync_id, None)
        # Ein Start legt _meta vor dem Abruf im Runner an: nicht dazwischen aufraeumen
        with self._start_lock:
            known = self._runner.ids()
            with self._lock:
                for sync_id in [s for s in self._meta if s not in known]:
                    del self._meta[sync_id]
                    self._polls.pop(sync_id, None)

    # --- intern --------------------------------------------------------------------------
    def _spared(self, sync_id: str) -> bool:
        """Fuer ``SyncRunner.expire``: Das Ergebnis wird gerade uebergeben oder ist es schon."""
        with self._lock:
            meta = self._meta.get(sync_id)
            return meta is not None and (meta.handing_over or meta.delivered)

    def _heard(self, status: SyncStatus) -> None:
        """Jeder neue Zustand: speichern, Nachfragen planen, an den Besitzer melden."""
        try:
            self._store.record_event(
                status.sync_id, state=status.state, reason=status.reason, at=status.changed_at
            )
        except Exception as error:
            _log.warning("Abruf %s: Zustand nicht gespeichert (%s)", status.sync_id, _name(error))
        challenge = status.challenge
        with self._lock:
            meta = self._meta.get(status.sync_id)
            if status.state in ("failed", "cancelled") and meta is not None:
                meta.closed = True
            if (
                status.state == "challenge"
                and challenge is not None
                and challenge.kind == "decoupled"
                and challenge.poll is not None
            ):
                self._polls[status.sync_id] = _Poll(
                    status.user_id, challenge.poll, self._clock() + challenge.poll
                )
            else:
                self._polls.pop(status.sync_id, None)
        try:
            self._progress(
                BankSyncProgressedV1(user_id=status.user_id, sync=self._view(status, image=False))
            )
        except Exception as error:
            _log.warning("Abruf %s: Fortschritt nicht gesendet (%s)", status.sync_id, _name(error))

    def _deliver(self, handle: SyncHandle, result: HoldingsResult) -> SyncStep:
        """Das Ergebnis eines Adapters uebernehmen: Zustand und Konten speichern, Bestand
        senden. Der Runner bekommt nur noch ein leeres Ergebnis (oder den Fehlschlag)."""
        sync_id = handle.sync_id
        with self._lock:
            meta = self._meta.get(sync_id)
        if meta is None:
            return SyncFailed(reason="bank_error", text=TEXTS["cancelled"])
        with meta.lock:  # Uebergabe oder Abbruch, nie beides
            with self._lock:
                if meta.closed:
                    return SyncFailed(reason="bank_error", text=TEXTS["cancelled"])
                # ab hier laesst expire den Abruf in Ruhe; vorher abgelaufen sieht finished
                meta.handing_over = True
            try:
                if self._runner.finished(sync_id):
                    return SyncFailed(reason="bank_error", text=TEXTS["cancelled"])
                failure = _check(result)
                if failure is not None:
                    return failure
                try:
                    step = self._save_and_send(sync_id, meta, result)
                except Exception as error:
                    _log.warning("Abruf %s: nicht übergeben (%s)", sync_id, _name(error))
                    return SyncFailed(reason="bank_error", text=TEXTS["not_delivered"])
                if isinstance(step, HoldingsResult):
                    with self._lock:
                        meta.delivered = True
                return step
            finally:
                with self._lock:
                    meta.handing_over = False

    def _save_and_send(self, sync_id: str, meta: _Meta, result: HoldingsResult) -> SyncStep:
        assert self._account_keys is not None
        keys = [
            (self._account_keys.key(number), mask_account(number))
            for number in result.account_numbers
        ]
        if len({key for key, _ in keys}) != len(keys):
            return SyncFailed(reason="bank_error", text=TEXTS["not_delivered"])
        now = self._clock()
        accounts = self._store.save_result(
            meta.connection_id, state=result.state, accounts=keys, at=now
        )
        if accounts is None:
            return SyncFailed(reason="bank_error", text=TEXTS["ended"])
        fetched = [
            FetchedAccountV1(
                account_id=account.id,
                statement=statement.model_copy(update={"account_ref": account.masked}),
            )
            for account, statement in zip(accounts, result.statements, strict=True)
        ]
        self._holdings(
            HoldingsFetchedV1(
                sync_id=sync_id,
                user_id=meta.user_id,
                connection_id=meta.connection_id,
                source=meta.source,
                fetched_at=now,
                accounts=fetched,
            )
        )
        with self._lock:
            meta.accounts = [_account(account) for account in accounts]
        return HoldingsResult()

    def _view(self, status: SyncStatus, *, image: bool) -> BankSyncV1:
        challenge = status.challenge
        assert status.connection_id is not None  # ein Abruf bei der Bank hat immer eine
        with self._lock:
            meta = self._meta.get(status.sync_id)
            accounts = list(meta.accounts) if meta is not None and status.state == "done" else []
        return BankSyncV1(
            sync_id=status.sync_id,
            connection_id=status.connection_id,
            state=status.state,
            changed_at=status.changed_at,
            challenge=None
            if challenge is None
            else BankChallengeV1(
                kind=challenge.kind,
                text=challenge.text,
                deadline=challenge.deadline,
                number=challenge.number,
                polling=challenge.kind == "decoupled" and challenge.poll is not None,
                has_image=challenge.image is not None,
                image=challenge.image if image else None,
            ),
            reason=status.reason,
            text=status.text,
            accounts=accounts,
        )


def _check(result: HoldingsResult) -> SyncFailed | None:
    """Passt das Ergebnis zu dem, was ein Abruf uebernehmen kann?"""
    if not result.statements:
        return SyncFailed(reason="unsupported", text=TEXTS["no_depot"])
    if len(result.statements) > MAX_FETCHED_ACCOUNTS:
        return SyncFailed(reason="unsupported", text=TEXTS["too_many"])
    if len(result.account_numbers) != len(result.statements):
        return SyncFailed(reason="bank_error", text=TEXTS["not_delivered"])
    return None


def _account(account: Account) -> BankAccountV1:
    return BankAccountV1(
        id=account.id, masked=account.masked, kind=account.kind, first_seen_at=account.first_seen_at
    )


def _name(error: Exception) -> str:
    """Nur der Typ: Der Text einer Ausnahme kann Parameter der Datenbank oder Daten nennen."""
    return type(error).__name__
