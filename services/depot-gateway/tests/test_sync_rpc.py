"""Anfragen ``bank.sync.*`` (D9.3a, ``va_depot_gateway.entrypoints.rpc.SyncRpc``).

- Jede Anfrage nennt den Nutzer; fremde Verbindungen und Abrufe sind ``not_found``.
- Fehler als Code: ``archived`` (beendet), ``conflict`` (laeuft schon, wartet auf nichts),
  ``rate_limited`` (drei je Stunde), ``invalid`` (keine angebotene Bank), ``internal`` mit
  festem Text und im Log nur dem Typ der Ausnahme.
- PIN und TAN kommen als ``SecretStr``, gehen als ``Secret`` weiter und stehen in keiner Antwort.
- D9.3c: Der Start nennt die Verrechnungskonten, deren Saldo er holt; ein fremdes Konto oder eines
  anderer Art ist ``invalid``.
"""

from __future__ import annotations

import logging
from datetime import date

import pytest
from cryptography.fernet import Fernet

from va_contracts.rpc.v1 import (
    BankSyncAnswerRequestV1,
    BankSyncRefRequestV1,
    BankSyncStartRequestV1,
)
from va_depot_gateway.adapters.fake import FAKE_BANK, FAKE_PIN, FAKE_TAN, FakeBankSource
from va_depot_gateway.adapters.memory import MemoryConnectionStore
from va_depot_gateway.adapters.state import StateCipher
from va_depot_gateway.application.bank_syncs import RATE_LIMIT, BankSyncs
from va_depot_gateway.entrypoints.rpc import SyncRpc

ANNA, BEN = 1, 2
CIPHER = StateCipher(Fernet.generate_key().decode())


class World:
    def __init__(self) -> None:
        self.tasks: list = []
        self.store = MemoryConnectionStore()
        self.syncs = BankSyncs(
            self.store,
            [FakeBankSource(CIPHER, today=lambda: date(2026, 12, 6))],
            account_keys=CIPHER.account_keys(),
            progress=lambda _: None,
            holdings=lambda _: None,
            executor=self.tasks.append,
        )
        self.rpc = SyncRpc(self.syncs)

    def connection(self, *, login: str = "anna", source: str = FAKE_BANK) -> int:
        return self.store.create(
            ANNA,
            source=source,
            login_name=login,
            label="Test",
            at=date(2026, 12, 6),  # type: ignore[arg-type]
            check=lambda _: None,
        ).id

    def run(self) -> None:
        while self.tasks:
            self.tasks.pop(0)()

    def start(
        self,
        connection_id: int,
        *,
        user: int = ANNA,
        pin: str = FAKE_PIN,
        cash: list[int] | None = None,
    ):
        request = BankSyncStartRequestV1(
            user_id=user,
            connection_id=connection_id,
            pin=pin,  # pyright: ignore[reportArgumentType]
            cash_account_ids=cash or [],
        )
        return self.rpc.start(request)


@pytest.fixture
def world() -> World:
    return World()


def test_a_whole_sync_with_tan(world):
    connection_id = world.connection(login="anna-tan")
    reply = world.start(connection_id)
    assert reply.error is None
    assert reply.sync is not None
    sync_id = reply.sync.sync_id
    world.run()
    status = world.rpc.status(BankSyncRefRequestV1(user_id=ANNA, sync_id=sync_id))
    assert status.sync is not None
    assert status.sync.state == "challenge"
    answer = BankSyncAnswerRequestV1(user_id=ANNA, sync_id=sync_id, tan=FAKE_TAN)  # pyright: ignore[reportArgumentType]
    assert world.rpc.answer(answer).error is None
    world.run()
    done = world.rpc.status(BankSyncRefRequestV1(user_id=ANNA, sync_id=sync_id))
    assert done.sync is not None
    assert done.sync.state == "done"
    assert [(a.masked, a.kind) for a in done.sync.accounts] == [
        ("…7890", "depot"),
        ("…3210", "depot"),
        ("…6677", "cash"),
    ]
    for text in (reply.model_dump_json(), status.model_dump_json(), done.model_dump_json()):
        assert FAKE_PIN not in text
        assert FAKE_TAN not in text


def test_foreign_and_unknown(world):
    connection_id = world.connection()
    assert world.start(connection_id, user=BEN).error.code == "not_found"  # type: ignore[union-attr]
    reply = world.start(connection_id)
    assert reply.sync is not None
    for call in (world.rpc.status, world.rpc.cancel):
        error = call(BankSyncRefRequestV1(user_id=BEN, sync_id=reply.sync.sync_id)).error
        assert error is not None
        assert (error.code, error.message) == ("not_found", "Abruf nicht gefunden")
    error = world.rpc.answer(BankSyncAnswerRequestV1(user_id=ANNA, sync_id="0" * 32)).error
    assert error is not None
    assert error.code == "not_found"


def test_errors_as_codes(world):
    connection_id = world.connection()
    reply = world.start(connection_id)
    assert reply.sync is not None
    error = world.start(connection_id).error
    assert error is not None
    assert error.code == "conflict"
    error = world.rpc.answer(
        BankSyncAnswerRequestV1(user_id=ANNA, sync_id=reply.sync.sync_id)
    ).error  # der Adapter arbeitet noch
    assert error is not None
    assert (error.code, error.message) == ("conflict", "Der Abruf wartet gerade auf keine Antwort")
    cancelled = world.rpc.cancel(BankSyncRefRequestV1(user_id=ANNA, sync_id=reply.sync.sync_id))
    assert cancelled.sync is not None
    assert cancelled.sync.state == "cancelled"
    assert world.start(connection_id).error.code == "conflict"  # type: ignore[union-attr]
    world.run()  # erst wenn der Adapter fertig ist, ist die Verbindung frei
    for _ in range(RATE_LIMIT - 1):
        started = world.start(connection_id)
        assert started.sync is not None
        world.run()
        world.rpc.cancel(BankSyncRefRequestV1(user_id=ANNA, sync_id=started.sync.sync_id))
    error = world.start(connection_id).error
    assert error is not None
    assert (error.code, error.message) == (
        "rate_limited",
        "Höchstens 3 Abrufe je Bankverbindung und Stunde",
    )


def test_ended_and_unknown_bank(world):
    ended = world.connection()
    world.store.end(ended, at=date(2026, 12, 6))  # type: ignore[arg-type]
    assert world.start(ended).error.code == "archived"  # type: ignore[union-attr]
    other = world.connection(login="anna2", source="dkb-fints")
    error = world.start(other).error
    assert error is not None
    assert (error.code, error.message) == ("invalid", "Diese Bank bietet depot-gateway nicht an")


def test_an_internal_error_names_only_its_type(world, caplog, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError(f"INSERT INTO bank.sync_run ... pin={FAKE_PIN}")

    monkeypatch.setattr(world.store, "open_sync", broken)
    connection_id = world.connection()
    with caplog.at_level(logging.DEBUG):
        reply = world.start(connection_id)
    assert reply.error is not None
    assert (reply.error.code, reply.error.message) == (
        "internal",
        "Der Abruf ist gerade nicht möglich",
    )
    assert "RuntimeError" in caplog.text
    assert FAKE_PIN not in caplog.text
    assert "INSERT" not in caplog.text


def test_only_cash_accounts_of_the_connection(world):
    """D9.3c: Den Saldo nur fuer ein Verrechnungskonto dieser Verbindung."""
    connection_id = world.connection(login="anna-manual")
    first = world.start(connection_id)
    assert first.sync is not None
    world.run()
    world.rpc.answer(BankSyncAnswerRequestV1(user_id=ANNA, sync_id=first.sync.sync_id))
    world.run()
    accounts = {a.kind: a.id for a in world.store.accounts(connection_id)}
    error = world.start(connection_id, cash=[accounts["depot"]]).error
    assert error is not None
    assert (error.code, error.message) == (
        "invalid",
        "Kein Verrechnungskonto dieser Bankverbindung",
    )
    reply = world.start(connection_id, cash=[accounts["cash"]])
    assert reply.error is None
