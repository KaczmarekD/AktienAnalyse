"""``/api/v1/bank/…/syncs``: Abrufe bei der Bank über depot-gateway (D9.3a, BANK-04, 06, 07, 14).

Die Kette ist echt bis auf Transport und Speicher: ``RemoteBank`` im web-api, ``LocalCaller`` mit
Signatur statt NATS, ``SyncRpc``, ``BankSyncs`` und die Testbank aus depot-gateway mit
``MemoryConnectionStore``. Die Schritte des Adapters laufen, wenn der Test sie anstößt (``run``).

- Start mit PIN (202), Stand mit Freigabe, TAN oder „freigegeben“, Abbrechen, am Ende die
  Depotkonten maskiert.
- Nur mit echter Sitzung; eine fremde Verbindung und ein fremder Abruf sind 404.
- Ein laufender Abruf 409, mehr als drei je Stunde 429, eine beendete Verbindung 409.
- Ohne HTTPS (``WEB_API_COOKIE_SECURE=false``) nur die Testbank, sonst 403.
- PIN und TAN stehen in keiner Antwort, auch nicht in einem 422, und in keinem Log.
- ``/me/export`` enthält die Abrufe mit ihren Zuständen.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime
from typing import Any

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pydantic import SecretStr

from va_contracts.rpc.v1 import (
    BANK_CONNECTIONS_ACCOUNTS,
    BANK_CONNECTIONS_CREATE,
    BANK_CONNECTIONS_END,
    BANK_CONNECTIONS_EXPORT,
    BANK_CONNECTIONS_LIST,
    BANK_CONNECTIONS_RENAME,
    BANK_SYNC_ANSWER,
    BANK_SYNC_CANCEL,
    BANK_SYNC_START,
    BANK_SYNC_STATUS,
)
from va_depot_gateway.adapters.fake import FAKE_BANK, FAKE_PIN, FAKE_TAN, FakeBankSource
from va_depot_gateway.adapters.memory import MemoryConnectionStore
from va_depot_gateway.adapters.state import StateCipher
from va_depot_gateway.application.bank_syncs import BankSyncs
from va_depot_gateway.application.connections import Connections
from va_depot_gateway.entrypoints.rpc import ConnectionRpc, SyncRpc
from va_platform.service import LocalCaller
from va_platform.signing import RpcKey
from va_web_api.identity.domain import PasswordHasher
from va_web_api.identity.memory import MemoryIdentityStore
from va_web_api.identity.service import IdentityService
from va_web_api.main import create_app
from va_web_api.rpc import RemoteBank
from va_web_api.settings import WebApiSettings

SETTINGS = WebApiSettings(database_url=SecretStr("postgresql+psycopg://x:x@127.0.0.1:1/none"))
PLAIN_HTTP = SETTINGS.model_copy(update={"cookie_secure": False})
PASSWORD = "Kiefer-Wolke-Rhein-42"
BANK_SECRET = "d9-3a-web-api-und-depot-gateway-im-selben-prozess"
CIPHER = StateCipher(Fernet.generate_key().decode())
CONNECTIONS = "/api/v1/bank/connections"
SYNCS = "/api/v1/bank/syncs"
NOWHERE = "0" * 32


class World:
    """depot-gateway im selben Prozess; ``run`` führt die Schritte des Adapters aus."""

    def __init__(self) -> None:
        self.store = MemoryConnectionStore()
        self.tasks: list[Callable[[], None]] = []
        self.fetched: list[Any] = []
        source = FakeBankSource(CIPHER, today=lambda: date(2026, 12, 6))
        self.syncs = BankSyncs(
            self.store,
            [source],
            account_keys=CIPHER.account_keys(),
            progress=lambda _: None,
            holdings=self.fetched.append,
            executor=self.tasks.append,
        )
        connections = ConnectionRpc(Connections(self.store, [source.info]))
        syncs = SyncRpc(self.syncs)
        handlers: dict[Any, Callable[[Any], Any]] = {
            BANK_CONNECTIONS_LIST: connections.list,
            BANK_CONNECTIONS_CREATE: connections.create,
            BANK_CONNECTIONS_RENAME: connections.rename,
            BANK_CONNECTIONS_END: connections.end,
            BANK_CONNECTIONS_ACCOUNTS: connections.accounts,
            BANK_CONNECTIONS_EXPORT: connections.export,
            BANK_SYNC_START: syncs.start,
            BANK_SYNC_ANSWER: syncs.answer,
            BANK_SYNC_CANCEL: syncs.cancel,
            BANK_SYNC_STATUS: syncs.status,
        }
        caller = LocalCaller(handlers, key=RpcKey(BANK_SECRET))
        self.gateway = RemoteBank(lambda: caller, RpcKey(BANK_SECRET))

    def run(self) -> None:
        while self.tasks:
            self.tasks.pop(0)()


@pytest.fixture
def identity() -> IdentityService:
    service = IdentityService(MemoryIdentityStore(), hasher=PasswordHasher(n=2**10))
    service.create_user("anna", PASSWORD)
    service.create_user("ben", PASSWORD)
    return service


@pytest.fixture
def world() -> World:
    return World()


class Client:
    def __init__(self, client: TestClient, origin: str) -> None:
        self.http = client
        self.origin = origin

    def get(self, path: str):
        return self.http.get(path)

    def post(self, path: str, body: Any = None):
        return self.http.post(path, json={} if body is None else body, headers=self._origin())

    def _origin(self) -> dict[str, str]:
        return {"Origin": self.origin}

    def connection(self, login: str = "anna-tan") -> int:
        body = {"source": FAKE_BANK, "login_name": login, "label": "Testdepot"}
        response = self.post(CONNECTIONS, body)
        assert response.status_code == 201, response.text
        return response.json()["id"]

    def start(self, connection_id: int, pin: str = FAKE_PIN):
        return self.post(f"{CONNECTIONS}/{connection_id}/syncs", {"pin": pin})


def _open(
    identity: IdentityService, user: str, bank: RemoteBank | None, settings=SETTINGS
) -> Client:
    scheme = "https" if settings.cookie_secure else "http"
    client = TestClient(create_app(settings), base_url=f"{scheme}://testserver")
    client.__enter__()
    client.app.state.identity = identity  # type: ignore[attr-defined]
    client.app.state.depots = None  # type: ignore[attr-defined]
    client.app.state.bank = bank  # type: ignore[attr-defined]
    origin = f"{scheme}://testserver"
    response = client.post(
        "/api/v1/auth/login",
        json={"username": user, "password": PASSWORD},
        headers={"Origin": origin},
    )
    assert response.status_code == 204
    return Client(client, origin)


@pytest.fixture
def anna(identity, world) -> Iterator[Client]:
    client = _open(identity, "anna", world.gateway)
    yield client
    client.http.__exit__(None, None, None)


@pytest.fixture
def ben(identity, world) -> Iterator[Client]:
    client = _open(identity, "ben", world.gateway)
    yield client
    client.http.__exit__(None, None, None)


class TestSync:
    def test_a_whole_sync_with_tan(self, anna, world, caplog):
        connection_id = anna.connection()
        with caplog.at_level(logging.DEBUG):
            started = anna.start(connection_id)
            assert started.status_code == 202, started.text
            sync = started.json()
            assert (sync["state"], sync["connection_id"]) == ("started", connection_id)
            path = f"{SYNCS}/{sync['sync_id']}"
            world.run()
            challenged = anna.get(path).json()
            assert challenged["state"] == "challenge"
            assert challenged["challenge"]["kind"] == "tan"
            answered = anna.post(f"{path}/tan", {"tan": FAKE_TAN})
            assert answered.status_code == 200, answered.text
            world.run()
            done = anna.get(path).json()
        assert done["state"] == "done"
        assert [(a["masked"], a["kind"]) for a in done["accounts"]] == [
            ("…7890", "depot"),
            ("…3210", "depot"),
            ("…6677", "cash"),  # D9.3c: das Girokonto der Testbank
        ]
        assert set(done) == {
            "sync_id",
            "connection_id",
            "state",
            "changed_at",
            "challenge",
            "reason",
            "text",
            "accounts",
        }
        assert anna.get(f"{CONNECTIONS}/{connection_id}/accounts").json() == done["accounts"]
        [event] = world.fetched
        assert event.user_id == 1
        everything = (
            " ".join(r.text for r in (started, answered))
            + str(challenged)
            + str(done)
            + caplog.text
        )
        assert FAKE_PIN not in everything
        assert FAKE_TAN not in everything

    def test_release_in_the_app_confirmed_by_the_user(self, anna, world):
        """Ohne Nachfragen der Bank (``-manual``) bestätigt der Nutzer die Freigabe."""
        sync = anna.start(anna.connection("anna-manual")).json()
        path = f"{SYNCS}/{sync['sync_id']}"
        world.run()
        challenge = anna.get(path).json()["challenge"]
        assert (challenge["kind"], challenge["polling"]) == ("decoupled", False)
        assert challenge["image"] is None
        confirmed = anna.post(f"{path}/tan", {"tan": None})
        assert confirmed.status_code == 200
        world.run()
        assert anna.get(path).json()["state"] == "done"

    def test_a_wrong_pin_fails_without_retry(self, anna, world):
        sync = anna.start(anna.connection(), pin="99999").json()
        world.run()
        failed = anna.get(f"{SYNCS}/{sync['sync_id']}").json()
        assert (failed["state"], failed["reason"]) == ("failed", "auth")
        assert len(world.tasks) == 0
        assert world.fetched == []

    def test_cancel(self, anna, world):
        sync = anna.start(anna.connection()).json()
        path = f"{SYNCS}/{sync['sync_id']}"
        world.run()
        cancelled = anna.post(f"{path}/cancel")
        assert cancelled.status_code == 200
        assert cancelled.json()["state"] == "cancelled"
        world.run()
        assert world.fetched == []


class TestRules:
    def test_one_at_a_time_and_three_an_hour(self, anna, world):
        connection_id = anna.connection()
        first = anna.start(connection_id).json()
        second = anna.start(connection_id)
        assert second.status_code == 409
        assert second.json()["detail"] == "Für diese Bankverbindung läuft schon ein Abruf"
        world.run()
        anna.post(f"{SYNCS}/{first['sync_id']}/cancel")
        for _ in range(2):
            sync = anna.start(connection_id).json()
            world.run()
            anna.post(f"{SYNCS}/{sync['sync_id']}/cancel")
        limited = anna.start(connection_id)
        assert limited.status_code == 429
        assert limited.json()["detail"] == "Höchstens 3 Abrufe je Bankverbindung und Stunde"

    def test_no_answer_while_nothing_waits(self, anna):
        sync = anna.start(anna.connection()).json()
        response = anna.post(f"{SYNCS}/{sync['sync_id']}/tan", {"tan": FAKE_TAN})
        assert response.status_code == 409
        assert response.json()["detail"] == "Der Abruf wartet gerade auf keine Antwort"

    def test_an_ended_connection(self, anna):
        connection_id = anna.connection()
        anna.post(f"{CONNECTIONS}/{connection_id}/end")
        response = anna.start(connection_id)
        assert response.status_code == 409

    def test_foreign_and_unknown(self, anna, ben, world):
        connection_id = anna.connection()
        foreign = ben.start(connection_id)
        assert foreign.status_code == 404
        assert foreign.json()["detail"] == "Bankverbindung nicht gefunden"
        sync = anna.start(connection_id).json()
        path = f"{SYNCS}/{sync['sync_id']}"
        world.run()
        for response in (
            ben.get(path),
            ben.post(f"{path}/tan", {"tan": FAKE_TAN}),
            ben.post(f"{path}/cancel"),
            anna.get(f"{SYNCS}/{NOWHERE}"),
        ):
            assert response.status_code == 404
            assert response.json()["detail"] == "Abruf nicht gefunden"
        assert anna.get(path).json()["state"] == "challenge"  # unverändert
        assert anna.get(f"{SYNCS}/kein-abruf").status_code == 422

    @pytest.mark.parametrize(
        "body",
        [
            {},
            {"pin": ""},
            {"pin": FAKE_PIN + "x" * 64},
            {"pin": FAKE_PIN, "tan": FAKE_TAN},
            {"pin": 12345},
        ],
    )
    def test_invalid_input_repeats_nothing(self, anna, world, body):
        response = anna.post(f"{CONNECTIONS}/{anna.connection()}/syncs", body)
        assert response.status_code == 422
        assert FAKE_PIN not in response.text
        assert FAKE_TAN not in response.text
        assert "12345" not in response.text
        assert world.tasks == []

    def test_a_tan_too_long_is_not_repeated(self, anna, world):
        sync = anna.start(anna.connection()).json()
        world.run()
        tan = FAKE_TAN + "9" * 64
        response = anna.post(f"{SYNCS}/{sync['sync_id']}/tan", {"tan": tan})
        assert response.status_code == 422
        assert FAKE_TAN not in response.text


class TestHttps:
    """NUT-07: Eine echte Bank nur über HTTPS. Ohne ``WEB_API_COOKIE_SECURE`` (Cookie ohne
    ``Secure``) gilt die Anfrage als unverschlüsselt; dann nur die Testbank."""

    def test_without_https_only_the_fake_bank(self, identity, world):
        client = _open(identity, "anna", world.gateway, PLAIN_HTTP)
        try:
            fake = client.connection()
            assert client.start(fake).status_code == 202
            real = world.store.create(
                1,
                source="dkb-fints",
                login_name="anna-echt",
                label="DKB",
                at=datetime(2026, 12, 6, tzinfo=UTC),
                check=lambda _: None,
            ).id
            response = client.start(real)
            assert response.status_code == 403
            assert response.json()["detail"] == "Abrufe bei einer Bank nur über HTTPS"
            assert client.start(9999).status_code == 404
        finally:
            client.http.__exit__(None, None, None)

    def test_with_https_depot_gateway_decides(self, anna, world):
        real = world.store.create(
            1,
            source="dkb-fints",
            login_name="anna-echt",
            label="DKB",
            at=datetime(2026, 12, 6, tzinfo=UTC),
            check=lambda _: None,
        ).id
        response = anna.start(real)
        assert response.status_code == 422  # hier nicht angeboten
        assert response.json()["detail"] == "Diese Bank bietet depot-gateway nicht an"


class TestGateway:
    def test_without_depot_gateway_503(self, identity):
        client = _open(identity, "anna", None)
        try:
            assert client.start(1).status_code == 503
            assert client.get(f"{SYNCS}/{NOWHERE}").status_code == 503
            assert client.post(f"{SYNCS}/{NOWHERE}/tan", {"tan": None}).status_code == 503
            assert client.post(f"{SYNCS}/{NOWHERE}/cancel").status_code == 503
        finally:
            client.http.__exit__(None, None, None)

    def test_a_failure_in_depot_gateway_is_502(self, anna, world, monkeypatch, caplog):
        def broken(*args: Any, **kwargs: Any) -> Any:
            raise RuntimeError(f"pin={FAKE_PIN}")

        monkeypatch.setattr(world.store, "open_sync", broken)
        with caplog.at_level(logging.DEBUG):
            response = anna.start(anna.connection())
        assert response.status_code == 502
        assert response.json()["detail"] == "Der Abruf ist gerade nicht möglich"
        assert FAKE_PIN not in caplog.text


def test_the_export_contains_the_syncs(anna, ben, world):
    sync = anna.start(anna.connection(), pin="99999").json()
    world.run()
    export = anna.get("/api/v1/me/export").json()
    [connection] = export["bank_connections"]
    [log] = connection["syncs"]
    assert log["sync_id"] == sync["sync_id"]
    assert [(e["state"], e["reason"]) for e in log["events"]] == [
        ("started", None),
        ("failed", "auth"),
    ]
    assert ben.get("/api/v1/me/export").json()["bank_connections"] == []
