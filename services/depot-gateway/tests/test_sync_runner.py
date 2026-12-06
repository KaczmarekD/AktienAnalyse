"""Zustandsmaschine eines Abrufs (D8.1, BANK-04, 07, 14; depot/bankanbindung.md, Der Port).

Ein Fake-Adapter treibt ``SyncRunner`` durch alle Wege:

- Eine Datei liefert beim ersten Schritt sofort den Bestand.
- Eine Bank verlangt die Freigabe in der App oder eine TAN, danach kommt der Bestand.
- Ein Fehler wird nicht wiederholt (BANK-14), eine Ausnahme verraet nichts.
- Ohne Freigabe bricht der Abruf nach 5 Minuten ab (BANK-07), der Nutzer kann abbrechen.
- Hoechstens ein Abruf je Verbindung; nur der Nutzer, der ihn startete, sieht ihn.
- Waehrend ein Adapter arbeitet: kein zweiter Abruf auf der Verbindung, keine Frist, die eine
  laufende Antwort abschneidet, ein nach dem Abbruch geoeffneter Dialog wird geschlossen, und
  der ``listener`` hoert die Zustaende in ihrer Reihenfolge.
- PIN und TAN stehen in keinem Log, keinem Zustand und keiner Meldung (BANK-04); ein
  fertiger Abruf bleibt nur kurz im Speicher.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from va_contracts.bank import HoldingsStatementV1, SourceInfoV1, StatementHoldingV1
from va_depot_gateway.application.ports import (
    Challenge,
    ChallengeAnswer,
    HoldingsResult,
    SyncFailed,
    SyncHandle,
    SyncRequest,
    SyncStep,
)
from va_depot_gateway.application.syncs import (
    CALL_TIMEOUT,
    KEEP_FINISHED,
    SCA_TIMEOUT,
    AlreadyRunning,
    NotWaiting,
    SyncRunner,
    SyncStatus,
    UnknownSource,
    UnknownSync,
)
from va_depot_gateway.domain.secrets import Secret

T0 = datetime(2026, 12, 4, 9, 0, tzinfo=UTC)
PIN = "918273"
TAN = "564738"
ANNA, BEN = 1, 2
STATEMENT = HoldingsStatementV1(
    source="fake-bank",
    account_ref="…4711",
    holdings=[StatementHoldingV1(isin="DE0007164600", quantity=Decimal(40))],
)
APP = Challenge(kind="decoupled", text="Bitte in der App freigeben")
TAN_NEEDED = Challenge(kind="tan", text="TAN eingeben")


@dataclass
class Scripted:
    """Ein Adapter mit festem Ablauf; merkt sich Aufrufe und was er gesehen hat (PIN und TAN
    nur fuer die Pruefung, nicht im ``repr``)."""

    info: SourceInfoV1
    first: SyncStep | Exception
    then: list[SyncStep] = field(default_factory=list)
    starts: list[SyncHandle] = field(default_factory=list)
    resumes: list[tuple[SyncHandle, str | None]] = field(default_factory=list, repr=False)
    cancels: list[SyncHandle] = field(default_factory=list)
    pins: list[str | None] = field(default_factory=list, repr=False)
    # Was waehrend eines Aufrufs geschieht (ein zweiter Nutzer, die Uhr, ``expire``)
    on_start: Callable[[SyncHandle], object] | None = field(default=None, repr=False)
    on_resume: Callable[[SyncHandle], object] | None = field(default=None, repr=False)

    def start(self, handle: SyncHandle, request: SyncRequest) -> SyncStep:
        self.starts.append(handle)
        self.pins.append(None if request.pin is None else request.pin.reveal())
        if self.on_start is not None:
            self.on_start(handle)
        if isinstance(self.first, Exception):
            raise self.first
        return self.first

    def resume(self, handle: SyncHandle, answer: ChallengeAnswer | None) -> SyncStep:
        tan = None if answer is None or answer.tan is None else answer.tan.reveal()
        self.resumes.append((handle, tan))
        if self.on_resume is not None:
            self.on_resume(handle)
        return self.then.pop(0)

    def cancel(self, handle: SyncHandle) -> None:
        self.cancels.append(handle)


def _info(source_id: str, kind: str = "bank") -> SourceInfoV1:
    return SourceInfoV1(
        id=source_id,
        name=source_id,
        kind=kind,  # type: ignore[arg-type]
        auth="none" if kind == "file" else "pin_tan",
        capabilities=["holdings"],
    )


def _bank(first: SyncStep | Exception, *then: SyncStep) -> Scripted:
    return Scripted(_info("fake-bank"), first, list(then))


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def seen() -> list[SyncStatus]:
    return []


def _runner(source: Scripted, clock: Clock, seen: list[SyncStatus]) -> SyncRunner:
    return SyncRunner({source.info.id: source}, clock=clock, listener=seen.append)


def _start(runner: SyncRunner, connection_id: int | None = 7, user_id: int = ANNA) -> SyncStatus:
    request = SyncRequest(login_name="anna", pin=Secret(PIN))
    return runner.start(
        user_id=user_id, connection_id=connection_id, source_id="fake-bank", request=request
    )


class TestPaths:
    def test_a_file_gives_its_result_at_once(self, clock, seen):
        source = Scripted(_info("fake-file", "file"), HoldingsResult(statements=(STATEMENT,)))
        runner = _runner(source, clock, seen)
        status = runner.start(
            user_id=ANNA,
            connection_id=None,
            source_id="fake-file",
            request=SyncRequest(content=b"isin;menge", filename="d.csv"),
        )
        assert status.state == "done"
        assert status.statements == (STATEMENT,)
        assert [s.state for s in seen] == ["started", "done"]
        assert source.pins == [None]

    def test_approval_in_the_app_then_the_holdings(self, clock, seen):
        source = _bank(APP, HoldingsResult(statements=(STATEMENT,), state=b"neu"))
        runner = _runner(source, clock, seen)
        status = _start(runner)
        assert (status.state, status.challenge) == ("challenge", APP)
        assert source.pins == [PIN]
        clock.now += timedelta(seconds=20)
        done = runner.resume(status.sync_id, user_id=ANNA, answer=None)
        assert (done.state, done.statements, done.connection_state) == (
            "done",
            (STATEMENT,),
            b"neu",
        )
        assert source.resumes == [(source.starts[0], None)]
        assert [s.state for s in seen] == ["started", "challenge", "done"]

    def test_a_tan(self, clock, seen):
        source = _bank(TAN_NEEDED, HoldingsResult(statements=(STATEMENT,)))
        runner = _runner(source, clock, seen)
        status = _start(runner)
        done = runner.resume(status.sync_id, user_id=ANNA, answer=ChallengeAnswer(tan=Secret(TAN)))
        assert done.state == "done"
        assert source.resumes[0][1] == TAN

    def test_still_waiting_for_the_app(self, clock, seen):
        source = _bank(APP, APP, HoldingsResult(statements=(STATEMENT,)))
        runner = _runner(source, clock, seen)
        status = _start(runner)
        assert runner.resume(status.sync_id, user_id=ANNA, answer=None).state == "challenge"
        assert runner.resume(status.sync_id, user_id=ANNA, answer=None).state == "done"

    def test_a_failure_is_not_repeated(self, clock, seen):
        source = _bank(SyncFailed(reason="auth", text="Anmeldung abgelehnt"))
        runner = _runner(source, clock, seen)
        status = _start(runner)
        assert (status.state, status.reason, status.text) == (
            "failed",
            "auth",
            "Anmeldung abgelehnt",
        )
        assert len(source.starts) == 1
        assert source.cancels == []

    def test_an_exception_reveals_nothing(self, clock, seen, caplog):
        caplog.set_level(logging.DEBUG)
        source = _bank(RuntimeError(f"PIN {PIN} abgelehnt"))
        runner = _runner(source, clock, seen)
        status = _start(runner)
        assert (status.state, status.reason) == ("failed", "bank_error")
        assert PIN not in (status.text or "")
        assert PIN not in caplog.text
        assert "RuntimeError" in caplog.text


class TestLimits:
    def test_the_approval_expires_after_five_minutes(self, clock, seen):
        source = _bank(APP)
        runner = _runner(source, clock, seen)
        status = _start(runner)
        clock.now += SCA_TIMEOUT - timedelta(seconds=1)
        assert runner.expire() == []
        clock.now += timedelta(seconds=2)
        assert runner.expire() == [status.sync_id]
        expired = runner.status(status.sync_id, user_id=ANNA)
        assert (expired.state, expired.reason) == ("failed", "sca_timeout")
        assert source.cancels == source.starts

    def test_the_user_cancels(self, clock, seen):
        source = _bank(APP)
        runner = _runner(source, clock, seen)
        status = _start(runner)
        assert runner.cancel(status.sync_id, user_id=ANNA).state == "cancelled"
        assert source.cancels == source.starts
        assert runner.cancel(status.sync_id, user_id=ANNA).state == "cancelled"
        assert len(source.cancels) == 1  # ein fertiger Abruf wird nicht noch einmal abgebrochen

    def test_one_sync_per_connection(self, clock, seen):
        source = _bank(APP)
        runner = _runner(source, clock, seen)
        first = _start(runner, connection_id=7)
        with pytest.raises(AlreadyRunning):
            _start(runner, connection_id=7)
        assert _start(runner, connection_id=8).state == "challenge"
        runner.cancel(first.sync_id, user_id=ANNA)
        assert _start(runner, connection_id=7).state == "challenge"

    def test_files_have_no_connection(self, clock, seen):
        source = Scripted(_info("fake-file", "file"), HoldingsResult(statements=(STATEMENT,)))
        runner = _runner(source, clock, seen)
        for _ in range(2):
            status = runner.start(
                user_id=ANNA,
                connection_id=None,
                source_id="fake-file",
                request=SyncRequest(content=b"x"),
            )
            assert status.state == "done"

    def test_only_the_user_who_started_it(self, clock, seen):
        runner = _runner(_bank(APP), clock, seen)
        status = _start(runner)
        with pytest.raises(UnknownSync):
            runner.status(status.sync_id, user_id=BEN)
        with pytest.raises(UnknownSync):
            runner.resume(status.sync_id, user_id=BEN, answer=None)
        with pytest.raises(UnknownSync):
            runner.cancel(status.sync_id, user_id=BEN)
        assert runner.status(status.sync_id, user_id=ANNA).state == "challenge"

    def test_unknown_source_and_sync(self, clock, seen):
        runner = _runner(_bank(APP), clock, seen)
        with pytest.raises(UnknownSource):
            runner.start(user_id=ANNA, connection_id=None, source_id="nope", request=SyncRequest())
        with pytest.raises(UnknownSync):
            runner.status("0" * 32, user_id=ANNA)

    def test_resume_only_while_waiting(self, clock, seen):
        source = _bank(SyncFailed(reason="auth", text="nein"))
        runner = _runner(source, clock, seen)
        status = _start(runner)
        with pytest.raises(NotWaiting):
            runner.resume(status.sync_id, user_id=ANNA, answer=None)

    def test_finished_syncs_are_forgotten(self, clock, seen):
        source = _bank(APP, HoldingsResult(statements=(STATEMENT,)))
        runner = _runner(source, clock, seen)
        status = _start(runner)
        runner.resume(status.sync_id, user_id=ANNA, answer=None)
        clock.now += KEEP_FINISHED + timedelta(seconds=1)
        runner.expire()
        with pytest.raises(UnknownSync):
            runner.status(status.sync_id, user_id=ANNA)

    def test_the_sync_id_is_unguessable(self, clock, seen):
        runner = _runner(_bank(APP), clock, seen)
        first, second = _start(runner, 7), _start(runner, 8)
        assert len(first.sync_id) >= 32
        assert first.sync_id != second.sync_id

    def test_a_failing_listener_does_not_stop_the_sync(self, clock):
        def broken(status: SyncStatus) -> None:
            raise RuntimeError("WebSocket weg")

        source = _bank(APP, HoldingsResult(statements=(STATEMENT,)))
        runner = SyncRunner({"fake-bank": source}, clock=clock, listener=broken)
        status = _start(runner)
        assert runner.resume(status.sync_id, user_id=ANNA, answer=None).state == "done"


class TestWhileTheAdapterWorks:
    def test_no_second_sync_on_the_connection(self, clock, seen):
        source = _bank(APP)
        runner = _runner(source, clock, seen)
        inside: list[str] = []

        def meanwhile(handle: SyncHandle) -> None:
            source.on_start = None
            runner.cancel(handle.sync_id, user_id=ANNA)
            with pytest.raises(AlreadyRunning):
                _start(runner, connection_id=7)
            clock.now += KEEP_FINISHED + timedelta(seconds=1)
            runner.expire()  # vergisst ihn nicht, solange der Adapter arbeitet
            inside.append(runner.status(handle.sync_id, user_id=ANNA).state)

        source.on_start = meanwhile
        assert _start(runner, connection_id=7).state == "cancelled"
        assert inside == ["cancelled"]
        assert _start(runner, connection_id=7).state == "challenge"

    def test_a_dialog_opened_after_cancel_is_closed(self, clock, seen):
        source = _bank(APP)
        runner = _runner(source, clock, seen)
        source.on_start = lambda handle: runner.cancel(handle.sync_id, user_id=ANNA)
        assert _start(runner).state == "cancelled"
        assert source.cancels == [source.starts[0]] * 2

    def test_a_result_after_cancel_needs_no_second_cancel(self, clock, seen):
        source = _bank(HoldingsResult(statements=(STATEMENT,)))
        runner = _runner(source, clock, seen)
        source.on_start = lambda handle: runner.cancel(handle.sync_id, user_id=ANNA)
        status = _start(runner)
        assert (status.state, status.statements) == ("cancelled", ())
        assert source.cancels == source.starts

    def test_the_deadline_waits_for_a_running_answer(self, clock, seen):
        source = _bank(APP, HoldingsResult(statements=(STATEMENT,)))
        runner = _runner(source, clock, seen)
        status = _start(runner)
        clock.now += SCA_TIMEOUT - timedelta(seconds=5)
        expired: list[list[str]] = []

        def slow(handle: SyncHandle) -> None:
            clock.now += timedelta(seconds=10)
            expired.append(runner.expire())

        source.on_resume = slow
        assert runner.resume(status.sync_id, user_id=ANNA, answer=None).state == "done"
        assert expired == [[]]
        assert source.cancels == []

    def test_a_hanging_adapter_ends(self, clock, seen):
        source = _bank(APP)
        runner = _runner(source, clock, seen)
        expired: list[list[str]] = []

        def hang(handle: SyncHandle) -> None:
            clock.now += CALL_TIMEOUT + timedelta(seconds=1)
            expired.append(runner.expire())

        source.on_start = hang
        status = _start(runner)
        assert expired == [[status.sync_id]]
        assert (status.state, status.reason) == ("failed", "bank_error")
        assert source.cancels == [source.starts[0]] * 2  # beim Ablauf und nach der Challenge

    def test_a_spared_sync_does_not_expire(self, clock, seen):
        """D9.3a: Uebergibt BankSyncs gerade das Ergebnis, laeuft ``CALL_TIMEOUT`` nicht ab."""
        source = _bank(HoldingsResult(statements=(STATEMENT,)))
        runner = _runner(source, clock, seen)
        expired: list[list[str]] = []

        def slow(handle: SyncHandle) -> None:
            clock.now += CALL_TIMEOUT + timedelta(seconds=1)
            expired.append(runner.expire(spare=lambda sync_id: sync_id == handle.sync_id))

        source.on_start = slow
        status = _start(runner)
        assert expired == [[]]
        assert status.state == "done"

    @pytest.mark.parametrize(
        ("change", "expires"),
        [
            ({"poll": timedelta(seconds=2)}, True),  # nur der Takt: dieselbe Freigabe
            ({"number": 2}, False),  # eine neue Freigabe
        ],
    )
    def test_the_same_approval_keeps_its_deadline(self, clock, seen, change, expires):
        """D9.3a: Aendert der Adapter nur den Takt einer Freigabe, bleibt ihre Frist; eine neue
        Freigabe (neue Nummer) bekommt eine neue."""
        paced = Challenge(kind="decoupled", text="App", poll=timedelta(seconds=5))
        runner = _runner(_bank(paced, replace(paced, **change)), clock, seen)
        status = _start(runner)
        clock.now += SCA_TIMEOUT - timedelta(seconds=10)
        assert runner.resume(status.sync_id, user_id=ANNA, answer=None).state == "challenge"
        clock.now += timedelta(seconds=11)
        assert runner.expire() == ([status.sync_id] if expires else [])

    def test_an_answer_after_the_deadline(self, clock, seen):
        source = _bank(APP, HoldingsResult(statements=(STATEMENT,)))
        runner = _runner(source, clock, seen)
        status = _start(runner)
        clock.now += SCA_TIMEOUT + timedelta(seconds=1)
        late = runner.resume(status.sync_id, user_id=ANNA, answer=None)
        assert (late.state, late.reason) == ("failed", "sca_timeout")
        assert source.resumes == []
        assert source.cancels == source.starts

    def test_the_listener_hears_the_states_in_order(self, clock):
        heard: list[str] = []
        started, release = threading.Event(), threading.Event()
        sync_ids: list[str] = []

        def listener(status: SyncStatus) -> None:
            if status.state == "started":
                sync_ids.append(status.sync_id)
                started.set()
                release.wait(timeout=5)
            heard.append(status.state)

        source = _bank(APP)
        runner = SyncRunner({"fake-bank": source}, clock=clock, listener=listener)
        starter = threading.Thread(target=_start, args=(runner,))
        starter.start()
        assert started.wait(timeout=5)
        canceller = threading.Thread(
            target=runner.cancel, args=(sync_ids[0],), kwargs={"user_id": ANNA}
        )
        canceller.start()
        canceller.join(timeout=0.2)  # wartet, bis die Meldung "started" durch ist
        release.set()
        starter.join(timeout=5)
        canceller.join(timeout=5)
        assert heard == ["started", "cancelled"]
        assert source.starts == []  # nach dem Abbruch bekommt der Adapter keine PIN mehr


class TestNoSecrets:
    def test_pin_and_tan_appear_nowhere(self, clock, seen, caplog):
        caplog.set_level(logging.DEBUG)
        source = _bank(TAN_NEEDED, HoldingsResult(statements=(STATEMENT,)))
        runner = _runner(source, clock, seen)
        status = _start(runner)
        done = runner.resume(status.sync_id, user_id=ANNA, answer=ChallengeAnswer(tan=Secret(TAN)))
        texts = [caplog.text, repr(done), repr(vars(runner)), *(repr(s) for s in seen)]
        for text in texts:
            assert PIN not in text
            assert TAN not in text
        assert not any(isinstance(value, Secret) for value in vars(done).values())


class TestInTheBackground:
    """D9.3a: Mit ``executor`` ruft eine Aufgabe den Adapter, ``start`` und ``resume`` antworten
    sofort mit dem aktuellen Stand."""

    @staticmethod
    def _runner(source, clock, seen, tasks):
        return SyncRunner(
            {source.info.id: source}, clock=clock, listener=seen.append, executor=tasks.append
        )

    def test_start_answers_before_the_adapter_works(self, clock, seen):
        tasks: list = []
        source = _bank(APP, HoldingsResult(statements=(STATEMENT,)))
        runner = self._runner(source, clock, seen, tasks)
        status = _start(runner)
        assert status.state == "started"
        assert source.starts == []
        assert runner.running(7)
        with pytest.raises(AlreadyRunning):
            _start(runner)
        tasks.pop()()
        assert runner.status(status.sync_id, user_id=ANNA).state == "challenge"
        waiting = runner.resume(status.sync_id, user_id=ANNA, answer=None)
        assert waiting.state == "challenge"  # der Adapter arbeitet noch
        with pytest.raises(NotWaiting):
            runner.resume(status.sync_id, user_id=ANNA, answer=None)
        assert not runner.finished(status.sync_id)
        tasks.pop()()
        assert runner.status(status.sync_id, user_id=ANNA).state == "done"
        assert runner.finished(status.sync_id)
        assert not runner.running(7)
        assert [s.state for s in seen] == ["started", "challenge", "done"]

    def test_without_a_task_the_sync_fails(self, clock, seen):
        def refuse(work):
            raise RuntimeError("Pool geschlossen")

        source = _bank(APP)
        runner = SyncRunner(
            {"fake-bank": source}, clock=clock, listener=seen.append, executor=refuse
        )
        status = _start(runner)
        assert (status.state, status.reason) == ("failed", "bank_error")
        assert source.cancels  # der Adapter schliesst
        assert not runner.running(7)

    def test_a_given_sync_id(self, clock, seen):
        source = _bank(APP)
        runner = _runner(source, clock, seen)
        status = runner.start(
            user_id=ANNA,
            connection_id=7,
            source_id="fake-bank",
            request=SyncRequest(login_name="anna", pin=Secret(PIN)),
            sync_id="ab" * 16,
        )
        assert status.sync_id == "ab" * 16
        assert runner.ids() == {"ab" * 16}
        with pytest.raises(AlreadyRunning):
            runner.start(
                user_id=ANNA,
                connection_id=8,
                source_id="fake-bank",
                request=SyncRequest(login_name="anna", pin=Secret(PIN)),
                sync_id="ab" * 16,
            )

    def test_an_unknown_sync_counts_as_finished(self, clock, seen):
        runner = _runner(_bank(APP), clock, seen)
        assert runner.finished("cd" * 16)
