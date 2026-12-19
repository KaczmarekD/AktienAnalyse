"""Abrufe im Schema bank (D9.3a, Migration 0042) mit der Rolle ``va_bank``.

- ``sync_run`` beim Start, unter der Sperre der Verbindung: nach dem Beenden keiner mehr, und
  hoechstens ``limit`` seit ``since`` (zwei gleichzeitige Starts zaehlen beide).
- ``sync_event`` nur mit bekanntem Zustand, ``reason`` nur bei ``failed``; nie aendern.
- Ergebnis: Zustand (nur mit seinem Schluessel) und Konten in einer Transaktion; ein bekanntes
  Konto bleibt, wie es ist (auch seine Art); nach dem Beenden nichts. Seit D9.3c auch
  Verrechnungskonten (Art ``cash``); ``cash_keys`` nennt ihre Schluessel nur fuer diese Verbindung.
- Der Export enthaelt die Abrufe mit ihren Zustaenden; ein Abruf mit der Testbank geht durch.
"""

from __future__ import annotations

import threading
from datetime import UTC, date, datetime, timedelta

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from va_contracts.bank import SourceInfoV1
from va_depot_gateway.adapters.fake import FAKE_PIN, GIRO, FakeBankSource
from va_depot_gateway.adapters.postgres.store import PostgresConnectionStore
from va_depot_gateway.adapters.state import StateCipher
from va_depot_gateway.application.bank_syncs import BankSyncs
from va_depot_gateway.application.connections import Connections
from va_depot_gateway.domain.connections import SyncLog
from va_depot_gateway.domain.secrets import Secret

T0 = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)
ANNA = 1
BANK = SourceInfoV1(id="fake-bank", name="Testbank", kind="bank", auth="pin_tan", capabilities=[])
CIPHER = StateCipher(Fernet.generate_key().decode())
KEY_A, KEY_B = "a" * 64, "b" * 64


def _sync_id(n: int) -> str:
    return f"{n:032x}"


def _connection(bank_engine: Engine) -> int:
    service = Connections(PostgresConnectionStore(bank_engine), [BANK], now=lambda: T0)
    return service.create(ANNA, source="fake-bank", login_name="anna", label="Test").id


def _open(store: PostgresConnectionStore, connection_id: int, n: int, *, at: datetime = T0):
    return store.open_sync(
        _sync_id(n),
        connection_id=connection_id,
        user_id=ANNA,
        at=at,
        since=at - timedelta(hours=1),
        limit=3,
    )


class TestOpen:
    def test_at_most_three_an_hour(self, bank_engine):
        store, connection_id = PostgresConnectionStore(bank_engine), _connection(bank_engine)
        assert [_open(store, connection_id, n) for n in range(4)] == [
            "opened",
            "opened",
            "opened",
            "limited",
        ]
        assert _open(store, connection_id, 5, at=T0 + timedelta(hours=1)) == "opened"

    def test_two_at_once_count_both(self, db_url, bank_engine):
        store, connection_id = PostgresConnectionStore(bank_engine), _connection(bank_engine)
        _open(store, connection_id, 1)
        results: list[str] = []
        barrier = threading.Barrier(3)

        def start(n: int) -> None:
            barrier.wait()
            results.append(_open(store, connection_id, n))

        threads = [threading.Thread(target=start, args=(n,)) for n in (2, 3, 4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        assert sorted(results) == ["limited", "opened", "opened"]

    def test_not_after_the_end(self, bank_engine):
        store, connection_id = PostgresConnectionStore(bank_engine), _connection(bank_engine)
        store.end(connection_id, at=T0)
        assert _open(store, connection_id, 1) == "ended"


class TestEvents:
    def test_the_export_in_pages(self, bank_engine):
        """D10.3: Abrufe nach Beginn, jeder mit seinen eigenen Zustaenden, auch ueber Seiten."""
        store, connection_id = PostgresConnectionStore(bank_engine), _connection(bank_engine)
        other = Connections(PostgresConnectionStore(bank_engine), [BANK], now=lambda: T0).create(
            ANNA, source="fake-bank", login_name="anna2", label="Andere"
        )
        started = {3: T0, 2: T0 + timedelta(hours=2), 1: T0 + timedelta(hours=4)}
        for n, at in started.items():  # die ID steigt nicht mit der Zeit
            assert _open(store, connection_id, n, at=at) == "opened"
            assert _open(store, other.id, n + 10, at=at) == "opened"
        minutes = {n: T0 + timedelta(minutes=n) for n in started}
        for n, at in minutes.items():  # erst alle offen, dann alle zu Ende: verschraenkt
            store.record_event(_sync_id(n), state="started", reason=None, at=at)
        for n, at in minutes.items():
            store.record_event(_sync_id(n), state="failed", reason="auth", at=at)
        pages = [
            store.export_rows(connection_id, "syncs", offset=offset, limit=2)
            for offset in (0, 2, 4)
        ]
        assert [len(page) for page in pages] == [2, 1, 0]
        logs = [log for page in pages for log in page if isinstance(log, SyncLog)]
        assert [(log.sync_id, log.started_at) for log in logs] == [
            (_sync_id(n), at) for n, at in started.items()
        ]
        assert [[(e.state, e.at) for e in log.events] for log in logs] == [
            [("started", at), ("failed", at)] for at in minutes.values()
        ]

    def test_only_known_states_and_reasons(self, bank_engine):
        store, connection_id = PostgresConnectionStore(bank_engine), _connection(bank_engine)
        _open(store, connection_id, 1)
        store.record_event(_sync_id(1), state="started", reason=None, at=T0)
        store.record_event(_sync_id(1), state="failed", reason="auth", at=T0)
        for state, reason in (("waiting", None), ("failed", None), ("done", "auth")):
            with pytest.raises(DBAPIError):
                store.record_event(_sync_id(1), state=state, reason=reason, at=T0)  # type: ignore[arg-type]
        with pytest.raises(DBAPIError):
            store.record_event(_sync_id(9), state="started", reason=None, at=T0)

    def test_a_sync_id_like_the_contract(self, bank_engine):
        connection_id = _connection(bank_engine)
        with pytest.raises(DBAPIError), bank_engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO bank.sync_run (id, connection_id, user_id, started_at)"
                    " VALUES ('kein-hex', :id, 1, now())"
                ),
                {"id": connection_id},
            )

    @pytest.mark.parametrize(
        "statement",
        [
            "UPDATE bank.sync_event SET state = 'done'",
            "DELETE FROM bank.sync_event",
            "UPDATE bank.sync_run SET user_id = 2",
            "DELETE FROM bank.sync_run",
        ],
    )
    def test_never_changed(self, bank_engine, statement):
        store, connection_id = PostgresConnectionStore(bank_engine), _connection(bank_engine)
        _open(store, connection_id, 1)
        store.record_event(_sync_id(1), state="started", reason=None, at=T0)
        with pytest.raises(DBAPIError), bank_engine.begin() as conn:
            conn.execute(text(statement))


class TestResult:
    def test_state_and_accounts(self, bank_engine):
        store, connection_id = PostgresConnectionStore(bank_engine), _connection(bank_engine)
        sealed = CIPHER.seal(b"zustand")
        first = store.save_result(
            connection_id,
            state=sealed,
            accounts=[(KEY_A, "…7890", "depot"), (KEY_B, "…3210", "cash")],
            at=T0,
        )
        assert first is not None
        assert [(a.masked, a.kind) for a in first] == [("…7890", "depot"), ("…3210", "cash")]
        assert store.state(connection_id) == sealed
        # ein bekanntes Konto bleibt (auch mit seinem ersten Datum), die Reihenfolge folgt der Anfrage
        later = T0 + timedelta(days=1)
        second = store.save_result(
            connection_id,
            state=None,
            accounts=[(KEY_B, "…3210", "depot"), (KEY_A, "…7890", "depot")],
            at=later,
        )
        assert second == [first[1], first[0]]  # auch die Art bleibt
        assert store.state(connection_id) == sealed  # ohne neuen Zustand bleibt der alte
        assert store.accounts(connection_id) == first

    def test_the_keys_of_cash_accounts(self, bank_engine):
        store, connection_id = PostgresConnectionStore(bank_engine), _connection(bank_engine)
        other = Connections(PostgresConnectionStore(bank_engine), [BANK], now=lambda: T0).create(
            ANNA, source="fake-bank", login_name="anna2", label="Zweite"
        )
        depot, cash = store.save_result(
            connection_id,
            state=None,
            accounts=[(KEY_A, "…7890", "depot"), (KEY_B, "…3210", "cash")],
            at=T0,
        ) or [None, None]
        [foreign] = store.save_result(
            other.id, state=None, accounts=[("c" * 64, "…1111", "cash")], at=T0
        ) or [None]
        assert depot is not None and cash is not None and foreign is not None
        assert store.cash_keys(connection_id, [cash.id]) == {cash.id: KEY_B}
        # ein Depotkonto, ein fremdes oder unbekanntes fehlt
        assert store.cash_keys(connection_id, [depot.id, foreign.id, 999]) == {}
        assert store.cash_keys(connection_id, []) == {}

    def test_a_state_without_key_is_not_stored(self, bank_engine):
        store, connection_id = PostgresConnectionStore(bank_engine), _connection(bank_engine)
        assert store.save_result(connection_id, state=b"roh", accounts=[], at=T0) == []
        assert store.state(connection_id) is None

    def test_nothing_after_the_end(self, bank_engine):
        store, connection_id = PostgresConnectionStore(bank_engine), _connection(bank_engine)
        store.end(connection_id, at=T0)
        sealed = CIPHER.seal(b"zustand")
        assert (
            store.save_result(connection_id, state=sealed, accounts=[(KEY_A, "…1", "depot")], at=T0)
            is None
        )
        assert store.accounts(connection_id) == []
        assert store.state(connection_id) is None


def test_a_sync_with_the_fake_bank_and_the_export(bank_engine):
    store, connection_id = PostgresConnectionStore(bank_engine), _connection(bank_engine)
    tasks: list = []
    sent: list = []
    syncs = BankSyncs(
        store,
        [FakeBankSource(CIPHER, today=lambda: date(2026, 12, 6))],
        account_keys=CIPHER.account_keys(),
        progress=lambda _: None,
        holdings=sent.append,
        executor=tasks.append,
    )
    # Anmeldename "anna" ohne Endung: Freigabe in der App mit Nachfragen
    started = syncs.start(ANNA, connection_id, pin=Secret(FAKE_PIN))
    for _ in range(10):
        while tasks:
            tasks.pop(0)()
        if syncs.status(ANNA, started.sync_id).state == "done":
            break
        syncs.answer(ANNA, started.sync_id, tan=None)
    assert syncs.status(ANNA, started.sync_id).state == "done"
    [event] = sent
    depots = [a.id for a in store.accounts(connection_id) if a.kind == "depot"]
    assert [a.account_id for a in event.accounts] == depots
    [log] = store.export_rows(connection_id, "syncs", offset=0, limit=10)
    assert isinstance(log, SyncLog)
    assert log.sync_id == started.sync_id
    assert [e.state for e in log.events] == ["started", "challenge", "done"]
    with bank_engine.connect() as conn:
        dump = " ".join(
            str(row)
            for table in ("sync_run", "sync_event", "account", "connection_state", "connection")
            for row in conn.execute(text(f"SELECT * FROM bank.{table}"))
        )
    assert FAKE_PIN not in dump
    assert "1234567890" not in dump  # die Depotnummer nur als HMAC und maskiert
    assert GIRO not in dump  # D9.3c: die Kontonummer ebenso
