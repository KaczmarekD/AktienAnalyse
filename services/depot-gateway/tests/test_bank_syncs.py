"""Abrufe bei der Bank (D9.3a, BANK-04, 06, 07, 08, 14; ``application.bank_syncs``).

``BankSyncs`` mit der Testbank (``adapters.fake``) und dem Speicher im Speicher; die Schritte der
Adapter laufen erst, wenn der Test sie ausfuehrt (``Tasks``), wie im Dienst im Hintergrund:

- Start nur fuer eine aktive eigene Verbindung einer angebotenen Bank, hoechstens ein Abruf je
  Verbindung, hoechstens drei je Stunde (falsche PINs sperren den Zugang).
- Freigabe in der App: ``tick`` fragt im Takt der Bank nach; ohne Takt bestaetigt der Nutzer.
  chipTAN mit TAN. Ohne Freigabe endet der Abruf nach 5 Minuten.
- Am Ende Zustand und Konten gespeichert (HMAC, maskiert), der Bestand als
  ``HoldingsFetchedV1`` gesendet; scheitert das, ist der Abruf gescheitert.
- Jeder Zustand als ``sync_event`` und als Fortschritt an den Besitzer, ohne Bild und ohne PIN.
- PIN und TAN stehen nirgends: nicht im Log, nicht im Speicher, nicht in Events oder Texten.
- D9.3c: Girokonten kommen als Konten der Art ``cash`` in den Speicher. Den Saldo fragt der
  Adapter nur für die Verrechnungskonten, die der Start nennt; ein fremdes Konto oder eines
  anderer Art lehnt der Start ab. Im Event nur Salden dieser Konten, lesbar und je Konto einmal.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from cryptography.fernet import Fernet

from va_contracts.bank import SourceInfoV1
from va_contracts.events.v1 import BankSyncProgressedV1, FetchedBalanceV1, HoldingsFetchedV1
from va_contracts.rpc.v1 import BankExportRequestV1
from va_depot_gateway.adapters.fake import (
    BALANCE,
    DEPOTS,
    FAKE_BANK,
    FAKE_PIN,
    FAKE_TAN,
    GIRO,
    PENDING_POLLS,
    REJECTED,
    FakeBankSource,
)
from va_depot_gateway.adapters.memory import MemoryConnectionStore
from va_depot_gateway.adapters.state import StateCipher
from va_depot_gateway.application.bank_syncs import RATE_LIMIT, RATE_WINDOW, BankSyncs
from va_depot_gateway.application.connections import Connections
from va_depot_gateway.application.ports import (
    CashBalance,
    Challenge,
    ChallengeAnswer,
    HoldingsResult,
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
    UnknownSync,
)
from va_depot_gateway.domain.connections import (
    ConnectionEnded,
    ConnectionNotFound,
    ConnectionRejected,
    TooManySyncs,
)
from va_depot_gateway.domain.secrets import Secret
from va_depot_gateway.entrypoints.rpc import ConnectionRpc

T0 = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)
ANNA, BEN = 1, 2
KEY = Fernet.generate_key().decode()
CIPHER = StateCipher(KEY)
WRONG_PIN = "99999"
WRONG_TAN = "111111"


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: float) -> None:
        self.now += timedelta(**kwargs)


class Tasks:
    """Ein Executor, der erst arbeitet, wenn der Test es will."""

    def __init__(self) -> None:
        self.queue: list[Callable[[], None]] = []

    def __call__(self, work: Callable[[], None]) -> None:
        self.queue.append(work)

    def run(self) -> None:
        while self.queue:
            self.queue.pop(0)()


class Sent:
    """Was BankSyncs sendet; ``fail`` laesst das Senden des Bestands scheitern."""

    def __init__(self) -> None:
        self.progress: list[BankSyncProgressedV1] = []
        self.holdings: list[HoldingsFetchedV1] = []
        self.fail = False
        self.during_holdings: Callable[[], None] | None = None

    def on_progress(self, event: BankSyncProgressedV1) -> None:
        self.progress.append(event)

    def on_holdings(self, event: HoldingsFetchedV1) -> None:
        if self.during_holdings is not None:
            self.during_holdings()
        if self.fail:
            raise ConnectionError("NATS weg")
        self.holdings.append(event)

    def states(self) -> list[str]:
        return [event.sync.state for event in self.progress]


class World:
    def __init__(self, *, sources: list | None = None) -> None:
        self.clock = Clock()
        self.tasks = Tasks()
        self.sent = Sent()
        self.store = MemoryConnectionStore()
        self.bank = FakeBankSource(CIPHER, today=lambda: date(2026, 12, 6))
        self.syncs = BankSyncs(
            self.store,
            sources if sources is not None else [self.bank],
            account_keys=CIPHER.account_keys(),
            progress=self.sent.on_progress,
            holdings=self.sent.on_holdings,
            executor=self.tasks,
            clock=self.clock,
        )

    def connection(self, owner: int = ANNA, *, login: str = "anna", source: str = FAKE_BANK):
        return self.store.create(
            owner,
            source=source,
            login_name=login,
            label="Testbank",
            at=self.clock(),
            check=lambda _: None,
        )

    def start(self, connection_id: int, *, user: int = ANNA, pin: str = FAKE_PIN, cash: tuple = ()):
        return self.syncs.start(user, connection_id, pin=Secret(pin), cash_account_ids=cash)

    def poll_until_done(self, sync_id: str, *, user: int = ANNA):
        """Takt um Takt, bis der Abruf fertig ist."""
        for _ in range(20):
            self.tasks.run()
            status = self.syncs.status(user, sync_id)
            if status.state in ("done", "failed", "cancelled"):
                return status
            self.clock.advance(seconds=1)
            self.syncs.tick()
        raise AssertionError("kein Ende")


@pytest.fixture
def world() -> World:
    return World()


class TestStart:
    def test_from_the_pin_to_the_holdings(self, world):
        connection = world.connection()
        started = world.start(connection.id)
        assert (started.state, started.connection_id) == ("started", connection.id)
        assert world.sent.states() == ["started"]
        world.tasks.run()
        waiting = world.syncs.status(ANNA, started.sync_id)
        assert waiting.state == "challenge"
        assert waiting.challenge is not None
        assert (waiting.challenge.kind, waiting.challenge.polling) == ("decoupled", True)
        # Takt der Bank: 1 s; vorher fragt tick nicht nach
        world.syncs.tick()
        assert world.tasks.queue == []
        done = world.poll_until_done(started.sync_id)
        assert done.state == "done"
        assert [a.masked for a in done.accounts] == ["…7890", "…3210", "…6677"]
        assert world.sent.states() == ["started", "challenge", "done"]
        # gespeichert: Zustand (verschluesselt) und die Konten, beide nur einmal je Nummer;
        # das Girokonto als Verrechnungskonto (D9.3c), ohne Saldo
        assert CIPHER.open(world.store.state(connection.id) or b"") == b"fake-bank-state"
        stored = world.store.accounts(connection.id)
        assert [(a.masked, a.kind) for a in stored] == [
            ("…7890", "depot"),
            ("…3210", "depot"),
            ("…6677", "cash"),
        ]
        accounts = [a for a in stored if a.kind == "depot"]
        [event] = world.sent.holdings
        assert (event.sync_id, event.user_id, event.connection_id, event.source) == (
            started.sync_id,
            ANNA,
            connection.id,
            FAKE_BANK,
        )
        assert [a.account_id for a in event.accounts] == [a.id for a in accounts]
        assert [a.statement.account_ref for a in event.accounts] == ["…7890", "…3210"]
        assert [h.isin for h in event.accounts[0].statement.holdings] == [
            "DE0007164600",
            "DE0008404005",
        ]
        assert [e.state for e in world.store.events(started.sync_id)] == [
            "started",
            "challenge",
            "done",
        ]
        assert event.balances == []  # ohne Verrechnungskonto im Start kein Saldo

    @pytest.mark.parametrize("login", ["anna-rejected", "anna-rejected-manual"])
    def test_the_test_bank_with_a_rejected_row(self, world, login):
        """D9.6: Mit ``-rejected`` steht im ersten Depot eine Zeile, die der Adapter nicht lesen
        konnte; der Rest des Bestands kommt wie sonst."""
        connection = world.connection(login=login)
        started = world.start(connection.id)
        world.tasks.run()
        if login.endswith("-manual"):
            world.syncs.answer(ANNA, started.sync_id, tan=None)
            world.tasks.run()
            assert world.syncs.status(ANNA, started.sync_id).state == "done"
        else:
            world.poll_until_done(started.sync_id)
        [event] = world.sent.holdings
        first, second = (a.statement for a in event.accounts)
        assert first.rejected == [REJECTED]
        assert [h.isin for h in first.holdings] == ["DE0007164600", "DE0008404005"]
        assert second.rejected == []

    def test_the_next_sync_knows_its_accounts(self, world):
        connection = world.connection()
        first = world.start(connection.id)
        world.poll_until_done(first.sync_id)
        second = world.start(connection.id)
        done = world.poll_until_done(second.sync_id)
        assert [a.id for a in done.accounts] == [a.id for a in world.store.accounts(connection.id)]
        assert len(world.store.accounts(connection.id)) == len(DEPOTS) + 1
        ids = [[a.account_id for a in e.accounts] for e in world.sent.holdings]
        assert ids[0] == ids[1]

    def test_only_the_owner(self, world):
        connection = world.connection()
        with pytest.raises(ConnectionNotFound):
            world.start(connection.id, user=BEN)
        with pytest.raises(ConnectionNotFound):
            world.start(99)
        started = world.start(connection.id)
        for call in (
            lambda: world.syncs.status(BEN, started.sync_id),
            lambda: world.syncs.cancel(BEN, started.sync_id),
            lambda: world.syncs.answer(BEN, started.sync_id, tan=None),
        ):
            with pytest.raises(UnknownSync):
                call()

    def test_not_for_an_ended_connection(self, world):
        connection = world.connection()
        world.store.end(connection.id, at=world.clock())
        with pytest.raises(ConnectionEnded):
            world.start(connection.id)

    def test_only_a_bank_the_service_offers(self, world):
        connection = world.connection(source="dkb-fints")
        with pytest.raises(ConnectionRejected):
            world.start(connection.id)

    def test_one_sync_per_connection(self, world):
        connection = world.connection()
        first = world.start(connection.id)
        with pytest.raises(AlreadyRunning):
            world.start(connection.id)
        world.poll_until_done(first.sync_id)
        world.start(connection.id)  # danach wieder

    def test_at_most_three_per_hour(self, world):
        connection = world.connection()
        for _ in range(RATE_LIMIT):
            started = world.start(connection.id, pin=WRONG_PIN)
            world.tasks.run()
            assert world.syncs.status(ANNA, started.sync_id).state == "failed"
            world.clock.advance(minutes=1)
        with pytest.raises(TooManySyncs):
            world.start(connection.id)
        # eine andere Verbindung zaehlt fuer sich
        other = world.connection(login="anna2")
        world.start(other.id)
        world.clock.now = T0 + RATE_WINDOW + timedelta(seconds=1)
        world.start(connection.id)

    def test_an_aborted_start_does_not_count(self, world, monkeypatch):
        """Scheitert der Start, bevor der Abruf angelegt ist (Zustand nicht lesbar), zaehlt er
        nicht gegen RATE_LIMIT."""
        connection = world.connection()

        def broken(connection_id: int) -> bytes | None:
            raise RuntimeError("Datenbank weg")

        monkeypatch.setattr(world.store, "state", broken)
        for _ in range(RATE_LIMIT + 1):
            with pytest.raises(RuntimeError):
                world.start(connection.id)
        monkeypatch.undo()
        started = world.start(connection.id)
        assert world.poll_until_done(started.sync_id).state == "done"

    def test_a_tick_during_a_start_keeps_the_sync(self, world, monkeypatch):
        """Der Takt raeumt nicht auf, waehrend ein Start den Abruf anlegt: Er wartet auf ihn."""
        connection = world.connection()
        runner = world.syncs._runner
        original = runner.start
        blocked: list[bool] = []
        tickers: list[threading.Thread] = []

        def start(**kwargs):
            ticker = threading.Thread(target=world.syncs.tick)
            ticker.start()
            ticker.join(0.2)
            blocked.append(ticker.is_alive())
            tickers.append(ticker)
            return original(**kwargs)

        monkeypatch.setattr(runner, "start", start)
        started = world.start(connection.id)
        tickers[0].join(5)
        assert blocked == [True]
        assert world.poll_until_done(started.sync_id).state == "done"
        assert len(world.sent.holdings) == 1

    def test_without_account_keys_no_bank(self):
        with pytest.raises(ValueError, match="Ohne Schlüssel der Konten"):
            BankSyncs(
                MemoryConnectionStore(),
                [FakeBankSource(CIPHER)],
                account_keys=None,
                progress=lambda _: None,
                holdings=lambda _: None,
                executor=Tasks(),
            )


class TestRelease:
    def test_a_wrong_pin_fails_once(self, world):
        """BANK-14: kein zweiter Versuch, der Nutzer startet neu."""
        connection = world.connection()
        started = world.start(connection.id, pin=WRONG_PIN)
        world.tasks.run()
        failed = world.syncs.status(ANNA, started.sync_id)
        assert (failed.state, failed.reason) == ("failed", "auth")
        assert failed.text
        assert [(e.state, e.reason) for e in world.store.events(started.sync_id)] == [
            ("started", None),
            ("failed", "auth"),
        ]
        assert world.sent.holdings == []
        assert world.store.accounts(connection.id) == []

    def test_chiptan(self, world):
        connection = world.connection(login="anna-tan")
        started = world.start(connection.id)
        world.tasks.run()
        waiting = world.syncs.status(ANNA, started.sync_id)
        assert waiting.challenge is not None
        assert (waiting.challenge.kind, waiting.challenge.polling) == ("tan", False)
        world.clock.advance(seconds=30)
        world.syncs.tick()
        assert world.tasks.queue == []  # bei einer TAN fragt niemand nach
        world.syncs.answer(ANNA, started.sync_id, tan=Secret(FAKE_TAN))
        with pytest.raises(NotWaiting):  # der Adapter arbeitet noch
            world.syncs.answer(ANNA, started.sync_id, tan=Secret(FAKE_TAN))
        world.tasks.run()
        assert world.syncs.status(ANNA, started.sync_id).state == "done"

    def test_a_wrong_tan(self, world):
        connection = world.connection(login="anna-tan")
        started = world.start(connection.id)
        world.tasks.run()
        world.syncs.answer(ANNA, started.sync_id, tan=Secret(WRONG_TAN))
        world.tasks.run()
        failed = world.syncs.status(ANNA, started.sync_id)
        assert (failed.state, failed.reason) == ("failed", "auth")

    def test_without_the_pace_of_the_bank_the_user_confirms(self, world):
        connection = world.connection(login="anna-manual")
        started = world.start(connection.id)
        world.tasks.run()
        waiting = world.syncs.status(ANNA, started.sync_id)
        assert waiting.challenge is not None
        assert (waiting.challenge.kind, waiting.challenge.polling) == ("decoupled", False)
        world.clock.advance(seconds=10)
        world.syncs.tick()
        assert world.tasks.queue == []
        world.syncs.answer(ANNA, started.sync_id, tan=None)
        world.tasks.run()
        assert world.syncs.status(ANNA, started.sync_id).state == "done"

    def test_no_release_within_five_minutes(self, world):
        """BANK-07: Der Takt beendet den Abruf, der Adapter schliesst seinen Dialog."""
        connection = world.connection(login="anna-manual")
        started = world.start(connection.id)
        world.tasks.run()
        world.clock.now += SCA_TIMEOUT + timedelta(seconds=1)
        world.syncs.tick()
        failed = world.syncs.status(ANNA, started.sync_id)
        assert (failed.state, failed.reason) == ("failed", "sca_timeout")
        assert world.sent.states()[-1] == "failed"

    def test_the_pace_keeps_asking_while_the_app_waits(self, world):
        connection = world.connection()
        started = world.start(connection.id)
        world.tasks.run()
        for _ in range(PENDING_POLLS):
            world.clock.advance(seconds=1)
            world.syncs.tick()
            assert len(world.tasks.queue) == 1
            world.tasks.run()
            assert world.syncs.status(ANNA, started.sync_id).state == "challenge"
        # eine unveraenderte Challenge meldet sich nicht erneut
        assert world.sent.states() == ["started", "challenge"]
        world.clock.advance(seconds=1)
        world.syncs.tick()
        world.tasks.run()
        assert world.syncs.status(ANNA, started.sync_id).state == "done"

    def test_the_pace_of_one_approval_may_change(self):
        """Takt der Bank: erste Nachfrage nach 5 s, dann alle 2 s, zuletzt bestaetigt der Nutzer.
        Die Frist der Freigabe gilt weiter ab ihrem Beginn."""
        source = _Paced()
        world = World(sources=[source])
        connection = world.connection(source="paced-bank")
        started = world.start(connection.id)
        world.tasks.run()
        resumes = []
        for _ in range(8):
            world.clock.advance(seconds=1)
            world.syncs.tick()
            world.tasks.run()
            resumes.append(source.resumes)
        # nach 5 s, nach weiteren 2 s, dann nicht mehr
        assert resumes == [0, 0, 0, 0, 1, 1, 2, 2]
        status = world.syncs.status(ANNA, started.sync_id)
        assert status.challenge is not None
        assert status.challenge.polling is False  # jetzt bestaetigt der Nutzer
        world.clock.now = T0 + SCA_TIMEOUT + timedelta(seconds=1)
        world.syncs.tick()
        assert world.syncs.status(ANNA, started.sync_id).reason == "sca_timeout"

    def test_a_chiptan_image_only_in_the_status(self):
        image = b"\x89PNG-qr"

        class ImageBank(FakeBankSource):
            def start(self, handle: SyncHandle, request: SyncRequest) -> SyncStep:
                step = super().start(handle, request)
                if isinstance(step, Challenge):
                    return Challenge(kind="tan", text="QR scannen", image=image)
                return step

        world = World(sources=[ImageBank(CIPHER)])
        connection = world.connection(login="anna-tan")
        started = world.start(connection.id)
        world.tasks.run()
        status = world.syncs.status(ANNA, started.sync_id)
        assert status.challenge is not None
        assert (status.challenge.has_image, status.challenge.image) == (True, image)
        progress = world.sent.progress[-1].sync.challenge
        assert progress is not None
        assert (progress.has_image, progress.image) == (True, None)


class TestCancel:
    def test_before_the_bank_answers(self, world):
        connection = world.connection()
        started = world.start(connection.id)
        cancelled = world.syncs.cancel(ANNA, started.sync_id)
        assert cancelled.state == "cancelled"
        world.tasks.run()  # der Adapter arbeitet nicht mehr
        assert world.syncs.status(ANNA, started.sync_id).state == "cancelled"
        assert world.sent.holdings == []

    def test_while_the_bank_delivers(self, world):
        """Kommt der Abbruch, waehrend der Bestand uebergeben wird, endet der Abruf mit done:
        Der Bestand ist schon gesendet."""
        connection = world.connection(login="anna-manual")
        started = world.start(connection.id)
        world.tasks.run()
        entered, release = threading.Event(), threading.Event()

        def hold() -> None:
            entered.set()
            assert release.wait(5)

        world.sent.during_holdings = hold
        results: list[str] = []
        world.syncs.answer(ANNA, started.sync_id, tan=None)  # der letzte Schritt
        assert len(world.tasks.queue) == 1
        worker = threading.Thread(target=world.tasks.run)
        worker.start()
        assert entered.wait(5)
        canceller = threading.Thread(
            target=lambda: results.append(world.syncs.cancel(ANNA, started.sync_id).state)
        )
        canceller.start()
        canceller.join(0.2)
        assert canceller.is_alive()  # wartet auf die Uebergabe
        release.set()
        worker.join(5)
        canceller.join(5)
        assert results == ["done"]  # die Antwort sagt es gleich
        assert world.syncs.status(ANNA, started.sync_id).state == "done"
        assert len(world.sent.holdings) == 1

    def test_a_cancel_after_the_end_changes_nothing(self, world):
        connection = world.connection()
        started = world.start(connection.id)
        world.poll_until_done(started.sync_id)
        assert world.syncs.cancel(ANNA, started.sync_id).state == "done"


class TestDelivery:
    def test_if_sending_fails_the_sync_fails(self, world):
        connection = world.connection()
        world.sent.fail = True
        started = world.start(connection.id)
        failed = world.poll_until_done(started.sync_id)
        assert (failed.state, failed.reason) == ("failed", "bank_error")
        assert (
            failed.text == "Der Bestand ließ sich nicht übernehmen. Bitte später erneut versuchen."
        )
        assert failed.accounts == []

    def test_the_deadline_spares_a_delivery(self, world):
        """Dauert die Uebergabe laenger als CALL_TIMEOUT, beendet der Takt den Abruf nicht: Der
        Bestand ist gesendet, der Abruf endet mit done."""
        connection = world.connection(login="anna-manual")
        started = world.start(connection.id)
        world.tasks.run()

        def slow() -> None:
            world.clock.advance(seconds=CALL_TIMEOUT.total_seconds() + 1)
            world.syncs.tick()

        world.sent.during_holdings = slow
        world.syncs.answer(ANNA, started.sync_id, tan=None)
        world.tasks.run()
        assert world.syncs.status(ANNA, started.sync_id).state == "done"
        assert len(world.sent.holdings) == 1
        assert world.sent.states() == ["started", "challenge", "done"]

    def test_two_deliveries_at_once(self, world):
        """Die Uebergabe sperrt nur ihren eigenen Abruf: Haengt eine, laeuft die andere durch."""
        first = world.start(world.connection(login="anna-manual").id)
        second = world.start(world.connection(login="anna2-manual").id)
        world.tasks.run()
        entered, release = threading.Event(), threading.Event()

        def hold_the_first() -> None:
            if not entered.is_set():
                entered.set()
                assert release.wait(5)

        world.sent.during_holdings = hold_the_first
        world.syncs.answer(ANNA, first.sync_id, tan=None)
        world.syncs.answer(ANNA, second.sync_id, tan=None)
        work_first, work_second = world.tasks.queue
        world.tasks.queue.clear()
        slow = threading.Thread(target=work_first)
        slow.start()
        try:
            assert entered.wait(5)
            fast = threading.Thread(target=work_second)
            fast.start()
            fast.join(5)
            assert not fast.is_alive()
            assert world.syncs.status(ANNA, second.sync_id).state == "done"
        finally:
            release.set()
            slow.join(5)
        assert world.syncs.status(ANNA, first.sync_id).state == "done"

    def test_an_ended_connection_takes_nothing(self, world):
        connection = world.connection()
        started = world.start(connection.id)
        world.tasks.run()
        world.store.end(connection.id, at=world.clock())
        failed = world.poll_until_done(started.sync_id)
        assert (failed.state, failed.text) == ("failed", "Die Bankverbindung wurde beendet.")
        assert world.sent.holdings == []
        assert world.store.accounts(connection.id) == []

    @pytest.mark.parametrize(
        ("result", "reason"),
        [
            (HoldingsResult(), "unsupported"),  # kein Depot
            (HoldingsResult(statements=(), account_numbers=("1",)), "unsupported"),
        ],
    )
    def test_without_a_depot(self, result, reason):
        world = World(sources=[_Fixed(result)])
        connection = world.connection(source="fixed-bank")
        started = world.start(connection.id)
        world.tasks.run()
        assert world.syncs.status(ANNA, started.sync_id).reason == reason
        assert world.sent.holdings == []

    def test_numbers_must_match_the_statements(self):
        statement = FakeBankSource(CIPHER)._result().statements[0]
        for numbers in ((), ("1",), ("1", "2", "3")):
            result = HoldingsResult(statements=(statement, statement), account_numbers=numbers)
            world = World(sources=[_Fixed(result)])
            connection = world.connection(source="fixed-bank")
            started = world.start(connection.id)
            world.tasks.run()
            assert world.syncs.status(ANNA, started.sync_id).state == "failed"
            assert world.sent.holdings == []

    def test_two_statements_for_one_number(self):
        statement = FakeBankSource(CIPHER)._result().statements[0]
        result = HoldingsResult(statements=(statement, statement), account_numbers=("1", "0001"))
        world = World(sources=[_Fixed(result)])
        connection = world.connection(source="fixed-bank")
        started = world.start(connection.id)
        world.tasks.run()
        assert world.syncs.status(ANNA, started.sync_id).state == "done"
        result = HoldingsResult(statements=(statement, statement), account_numbers=("12", "1-2"))
        world = World(sources=[_Fixed(result)])
        connection = world.connection(source="fixed-bank")
        started = world.start(connection.id)
        world.tasks.run()
        assert world.syncs.status(ANNA, started.sync_id).state == "failed"


class TestHousekeeping:
    def test_a_failing_store_does_not_stop_the_sync(self, world, caplog, monkeypatch):
        def broken(*args, **kwargs):
            raise RuntimeError(f"INSERT ... {FAKE_PIN}")

        monkeypatch.setattr(world.store, "record_event", broken)
        connection = world.connection()
        started = world.start(connection.id)
        assert world.poll_until_done(started.sync_id).state == "done"
        assert "RuntimeError" in caplog.text
        assert FAKE_PIN not in caplog.text

    def test_forgotten_syncs_leave_nothing_behind(self, world):
        connection = world.connection()
        started = world.start(connection.id)
        world.poll_until_done(started.sync_id)
        world.clock.now += KEEP_FINISHED + timedelta(seconds=1)
        world.syncs.tick()
        with pytest.raises(UnknownSync):
            world.syncs.status(ANNA, started.sync_id)
        assert world.syncs._meta == {}
        assert world.syncs._polls == {}


class TestSecrets:
    def test_pin_and_tan_nowhere(self, world, caplog):
        """BANK-04: weder im Log noch im Speicher, in Events oder Texten; auch nicht bei einer
        falschen PIN oder TAN."""
        caplog.set_level(logging.DEBUG)
        pins = (FAKE_PIN, WRONG_PIN, FAKE_TAN, WRONG_TAN)
        for login, pin, tan in (
            ("anna", FAKE_PIN, None),
            ("anna-tan", FAKE_PIN, FAKE_TAN),
            ("anna-tan2-tan", FAKE_PIN, WRONG_TAN),
            ("anna-wrong", WRONG_PIN, None),
        ):
            connection = world.connection(login=login)
            started = world.start(connection.id, pin=pin)
            world.tasks.run()
            if tan is not None:
                world.syncs.answer(ANNA, started.sync_id, tan=Secret(tan))
            world.poll_until_done(started.sync_id)
        texts = [caplog.text]
        texts += [event.model_dump_json() for event in world.sent.progress]
        texts += [event.model_dump_json() for event in world.sent.holdings]
        exported = ConnectionRpc(Connections(world.store, [])).export(
            BankExportRequestV1(user_id=ANNA)
        )
        assert len(exported.connections) == 4
        texts += [exported.model_dump_json()]
        texts += [repr(world.syncs), repr(world.store.__dict__)]
        for text in texts:
            for secret in pins:
                assert secret not in text
            assert DEPOTS[0] not in text  # nur maskiert
            assert GIRO not in text


class TestCash:
    """D9.3c: Verrechnungskonten und ihr Saldo."""

    @staticmethod
    def _cash(world: World, connection_id: int) -> int:
        """Das Verrechnungskonto nach einem ersten Abruf (der noch keine Konten kennt)."""
        started = world.start(connection_id)
        assert world.poll_until_done(started.sync_id).state == "done"
        [cash] = [a for a in world.store.accounts(connection_id) if a.kind == "cash"]
        return cash.id

    def test_the_balance_only_for_the_named_account(self, world):
        connection = world.connection()
        cash = self._cash(world, connection.id)
        started = world.start(connection.id, cash=(cash,))
        assert world.poll_until_done(started.sync_id).state == "done"
        first, second = world.sent.holdings
        assert first.balances == []
        assert second.balances == [
            FetchedBalanceV1(account_id=cash, currency="EUR", amount=BALANCE)
        ]
        # die Depots wie immer, das Verrechnungskonto ist kein Bestand
        assert [a.statement.account_ref for a in second.accounts] == ["…7890", "…3210"]
        assert len(world.store.accounts(connection.id)) == len(DEPOTS) + 1

    @pytest.mark.parametrize("which", ["depot", "unknown", "other_connection"])
    def test_only_a_cash_account_of_this_connection(self, world, which):
        connection = world.connection()
        cash = self._cash(world, connection.id)
        other = world.connection(login="anna2")
        other_cash = self._cash(world, other.id)
        account_id = {
            "depot": world.store.accounts(connection.id)[0].id,
            "unknown": 999,
            "other_connection": other_cash,
        }[which]
        with pytest.raises(ConnectionRejected, match="Verrechnungskonto"):
            world.start(connection.id, cash=(cash, account_id))
        # abgelehnt, bevor der Abruf angelegt ist: zaehlt nicht gegen RATE_LIMIT
        for _ in range(RATE_LIMIT - 1):
            started = world.start(connection.id, cash=(cash,))
            assert world.poll_until_done(started.sync_id).state == "done"

    def test_twice_the_same_account_asks_once(self, world):
        connection = world.connection()
        cash = self._cash(world, connection.id)
        started = world.start(connection.id, cash=(cash, cash))
        world.poll_until_done(started.sync_id)
        assert len(world.sent.holdings[-1].balances) == 1

    def test_the_adapter_learns_only_the_wanted_numbers(self):
        wanted: list[bool] = []

        def asked(request: SyncRequest) -> None:
            wants = request.balance_for
            numbers = ("111", "222", DEPOTS[0])
            wanted.extend([False] if wants is None else [wants(n) for n in numbers])

        source = _Fixed(
            HoldingsResult(
                statements=FakeBankSource(CIPHER)._result().statements[:1],
                account_numbers=DEPOTS[:1],
                cash_numbers=("111", "222"),
            ),
            asked=asked,
        )
        world = World(sources=[source])
        connection = world.connection(source="fixed-bank")
        started = world.start(connection.id)
        world.tasks.run()
        assert world.syncs.status(ANNA, started.sync_id).state == "done"
        assert wanted == [False]  # ohne Verrechnungskonto keine Frage
        ids = {a.masked: a.id for a in world.store.accounts(connection.id) if a.kind == "cash"}
        assert set(ids) == {"…111", "…222"}
        world.start(connection.id, cash=(ids["…222"],))
        world.tasks.run()
        assert wanted == [False, False, True, False]
        assert "111" not in repr(source)

    def test_balances_only_for_what_was_asked(self):
        """Liefert ein Adapter mehr Salden, als der Start wollte, gehen nur diese hinaus;
        unlesbare (Waehrung, Betrag) fehlen, der Abruf nicht."""
        balances = (
            CashBalance("111", "EUR", Decimal("10.5")),
            CashBalance("222", "EUR", Decimal(7)),
            CashBalance("333", "eur", Decimal(1)),
            CashBalance("444", "EUR", Decimal("NaN")),
        )
        source = _Fixed(
            HoldingsResult(
                statements=FakeBankSource(CIPHER)._result().statements[:1],
                account_numbers=DEPOTS[:1],
                cash_numbers=("111", "222", "333", "444"),
                balances=balances,
            )
        )
        world = World(sources=[source])
        connection = world.connection(source="fixed-bank")
        started = world.start(connection.id)
        world.tasks.run()
        assert world.syncs.status(ANNA, started.sync_id).state == "done"
        assert world.sent.holdings[0].balances == []
        ids = {a.masked: a.id for a in world.store.accounts(connection.id) if a.kind == "cash"}
        world.start(connection.id, cash=(ids["…111"], ids["…333"], ids["…444"]))
        world.tasks.run()
        assert world.sent.holdings[1].balances == [
            FetchedBalanceV1(account_id=ids["…111"], currency="EUR", amount=Decimal("10.5"))
        ]

    def test_a_cash_number_that_is_also_a_depot(self):
        """Nennt die Bank dieselbe Nummer als Depot und Girokonto, bleibt es das Depot."""
        source = _Fixed(
            HoldingsResult(
                statements=FakeBankSource(CIPHER)._result().statements[:1],
                account_numbers=DEPOTS[:1],
                cash_numbers=(DEPOTS[0], "222", "222"),
            )
        )
        world = World(sources=[source])
        connection = world.connection(source="fixed-bank")
        started = world.start(connection.id)
        world.tasks.run()
        assert world.syncs.status(ANNA, started.sync_id).state == "done"
        accounts = world.store.accounts(connection.id)
        assert [(a.masked, a.kind) for a in accounts] == [("…7890", "depot"), ("…222", "cash")]


class _Paced:
    """Eine Bank, deren Freigabe in der App ihren Takt aendert: zuerst 5 s, dann 2 s, dann
    bestaetigt der Nutzer (dieselbe Freigabe, dieselbe Nummer)."""

    def __init__(self) -> None:
        self.info = SourceInfoV1(
            id="paced-bank", name="Takt", kind="bank", auth="pin_tan", capabilities=["holdings"]
        )
        self.resumes = 0

    @staticmethod
    def _challenge(seconds: int | None) -> Challenge:
        poll = None if seconds is None else timedelta(seconds=seconds)
        return Challenge(kind="decoupled", text="In der App freigeben", poll=poll)

    def start(self, handle: SyncHandle, request: SyncRequest) -> SyncStep:
        return self._challenge(5)

    def resume(self, handle: SyncHandle, answer: ChallengeAnswer | None) -> SyncStep:
        self.resumes += 1
        return self._challenge(2 if self.resumes == 1 else None)

    def cancel(self, handle: SyncHandle) -> None:
        pass


class _Fixed:
    """Eine Bank, die ohne Freigabe sofort ``result`` liefert; ``asked`` sieht die Anfrage."""

    def __init__(
        self, result: HoldingsResult, *, asked: Callable[[SyncRequest], object] | None = None
    ) -> None:
        self.info = SourceInfoV1(
            id="fixed-bank", name="Fix", kind="bank", auth="pin_tan", capabilities=["holdings"]
        )
        self._result = result
        self._asked = asked

    def start(self, handle: SyncHandle, request: SyncRequest) -> SyncStep:
        if self._asked is not None:
            self._asked(request)
        return self._result

    def resume(self, handle: SyncHandle, answer: ChallengeAnswer | None) -> SyncStep:
        return self._result

    def cancel(self, handle: SyncHandle) -> None:
        pass
