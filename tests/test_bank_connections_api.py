"""``/api/v1/bank/connections``: Bankverbindungen ueber depot-gateway (D9.1, BANK-08, NUT-03).

Die Kette ist echt bis auf Transport und Speicher: ``RemoteBank`` im web-api, ``LocalCaller`` mit
Signatur statt NATS, ``ConnectionRpc`` und ``Connections`` aus depot-gateway mit
``MemoryConnectionStore`` statt des Schemas ``bank``.

- Nur mit echter Sitzung; eine fremde Verbindung ist 404 wie eine unbekannte (depot-gateway prueft
  den Besitz selbst), die eigene bleibt dabei unveraendert.
- Anlegen nur fuer eine angebotene Bank (422 sonst), ein Zugang nur einmal aktiv (409). Eine PIN
  nimmt der Endpunkt nicht an (422, unbekanntes Feld).
- Eine beendete Verbindung bleibt beendet: Umbenennen 409, Beenden ein zweites Mal aendert nichts.
- Ohne depot-gateway 503, ein Fehler dort 502 ohne Einzelheiten.
- ``/me/export`` enthaelt die eigenen Verbindungen mit allen Namen, Status und Konten.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from va_contracts.bank import SourceInfoV1
from va_contracts.rpc.v1 import (
    BANK_CONNECTIONS_ACCOUNTS,
    BANK_CONNECTIONS_CREATE,
    BANK_CONNECTIONS_END,
    BANK_CONNECTIONS_EXPORT,
    BANK_CONNECTIONS_LIST,
    BANK_CONNECTIONS_RENAME,
)
from va_depot_gateway.adapters.files import INFO as PORTFOLIO_PERFORMANCE
from va_depot_gateway.adapters.memory import MemoryConnectionStore
from va_depot_gateway.application.connections import TOO_MANY, UNKNOWN_BANK, Connections
from va_depot_gateway.domain.connections import MAX_ACTIVE
from va_depot_gateway.entrypoints.rpc import ConnectionRpc
from va_platform.service import LocalCaller
from va_platform.signing import RpcKey
from va_web_api.export import ExportAborted
from va_web_api.identity.domain import PasswordHasher
from va_web_api.identity.memory import MemoryIdentityStore
from va_web_api.identity.service import IdentityService
from va_web_api.main import create_app
from va_web_api.rpc import RemoteBank
from va_web_api.settings import WebApiSettings

SETTINGS = WebApiSettings(database_url=SecretStr("postgresql+psycopg://x:x@127.0.0.1:1/none"))
PASSWORD = "Kiefer-Wolke-Rhein-42"
ORIGIN = "https://testserver"
BANK_SECRET = "d9-1-web-api-und-depot-gateway-im-selben-prozess"
BANK = SourceInfoV1(
    id="fake-bank", name="Testbank", kind="bank", auth="pin_tan", capabilities=["holdings"]
)
LOGIN = "anna-bei-der-bank"
CONNECTIONS = "/api/v1/bank/connections"


def _gateway(store: MemoryConnectionStore) -> RemoteBank:
    rpc = ConnectionRpc(Connections(store, [BANK, PORTFOLIO_PERFORMANCE]))
    handlers: dict[Any, Callable[[Any], Any]] = {
        BANK_CONNECTIONS_LIST: rpc.list,
        BANK_CONNECTIONS_CREATE: rpc.create,
        BANK_CONNECTIONS_RENAME: rpc.rename,
        BANK_CONNECTIONS_END: rpc.end,
        BANK_CONNECTIONS_ACCOUNTS: rpc.accounts,
        BANK_CONNECTIONS_EXPORT: rpc.export,
    }
    caller = LocalCaller(handlers, key=RpcKey(BANK_SECRET))
    return RemoteBank(lambda: caller, RpcKey(BANK_SECRET))


@pytest.fixture
def identity() -> IdentityService:
    service = IdentityService(MemoryIdentityStore(), hasher=PasswordHasher(n=2**10))
    service.create_user("anna", PASSWORD)
    service.create_user("ben", PASSWORD)
    return service


@pytest.fixture
def store() -> MemoryConnectionStore:
    return MemoryConnectionStore()


def _client(identity: IdentityService, user: str, bank: RemoteBank | None) -> TestClient:
    client = TestClient(create_app(SETTINGS), base_url="https://testserver")
    client.__enter__()
    client.app.state.identity = identity  # type: ignore[attr-defined]
    client.app.state.depots = None  # type: ignore[attr-defined]
    client.app.state.bank = bank  # type: ignore[attr-defined]
    response = client.post(
        "/api/v1/auth/login",
        json={"username": user, "password": PASSWORD},
        headers={"Origin": ORIGIN},
    )
    assert response.status_code == 204
    return client


@pytest.fixture
def anna(identity, store) -> Iterator[TestClient]:
    client = _client(identity, "anna", _gateway(store))
    yield client
    client.__exit__(None, None, None)


@pytest.fixture
def ben(identity, store) -> Iterator[TestClient]:
    client = _client(identity, "ben", _gateway(store))
    yield client
    client.__exit__(None, None, None)


def _write(client: TestClient, method: str, path: str, **kwargs: Any):
    return client.request(method, path, headers={"Origin": ORIGIN}, **kwargs)


def _create(client: TestClient, login: str = LOGIN, **changes: Any) -> dict[str, Any]:
    body = {"source": "fake-bank", "login_name": login, "label": "DKB", **changes}
    response = _write(client, "POST", CONNECTIONS, json=body)
    assert response.status_code == 201, response.text
    return response.json()


class TestConnections:
    def test_create_and_list(self, anna, ben):
        created = _create(anna)
        assert {k: created[k] for k in ("source", "login_name", "label", "status")} == {
            "source": "fake-bank",
            "login_name": LOGIN,
            "label": "DKB",
            "status": "active",
        }
        assert set(created) == {
            "id",
            "source",
            "login_name",
            "label",
            "status",
            "created_at",
            "status_at",
        }
        assert anna.get(CONNECTIONS).json() == [created]
        assert ben.get(CONNECTIONS).json() == []

    def test_rename_and_end(self, anna):
        connection_id = _create(anna)["id"]
        path = f"{CONNECTIONS}/{connection_id}"
        renamed = _write(anna, "PUT", path, json={"label": "DKB Depot"})
        assert renamed.status_code == 200
        assert renamed.json()["label"] == "DKB Depot"
        ended = _write(anna, "POST", f"{path}/end", json={})
        assert ended.status_code == 200
        assert ended.json()["status"] == "ended"
        again = _write(anna, "POST", f"{path}/end", json={})
        assert again.json() == ended.json()
        late = _write(anna, "PUT", path, json={"label": "Wieder"})
        assert late.status_code == 409
        assert late.json()["detail"] == "Die Bankverbindung ist beendet"
        assert anna.get(f"{path}/accounts").json() == []

    def test_accounts_only_masked(self, anna, store):
        connection_id = _create(anna)["id"]
        store.add_account(
            connection_id, masked="…4711", kind="depot", at=datetime(2026, 12, 6, tzinfo=UTC)
        )
        [account] = anna.get(f"{CONNECTIONS}/{connection_id}/accounts").json()
        assert (account["masked"], account["kind"]) == ("…4711", "depot")
        assert set(account) == {"id", "masked", "kind", "first_seen_at"}

    @pytest.mark.parametrize(
        ("method", "suffix", "body"),
        [
            ("PUT", "", {"label": "fremd"}),
            ("POST", "/end", {}),
            ("GET", "/accounts", None),
        ],
    )
    def test_a_foreign_connection_is_not_found(self, anna, ben, method, suffix, body):
        own = _create(anna)
        path = f"{CONNECTIONS}/{own['id']}{suffix}"
        response = _write(ben, method, path, json=body)
        assert response.status_code == 404
        assert response.json()["detail"] == "Bankverbindung nicht gefunden"
        assert LOGIN not in response.text
        assert anna.get(CONNECTIONS).json() == [own]

    def test_an_unknown_connection(self, anna):
        assert _write(anna, "POST", f"{CONNECTIONS}/99/end", json={}).status_code == 404
        # S05 (UI-Sichtung 12/2026): eine unmoegliche ID ist 404 wie ueberall (api.deps.path_ids)
        assert anna.get(f"{CONNECTIONS}/0/accounts").status_code == 404
        assert anna.get(f"{CONNECTIONS}/{2**63}/accounts").status_code == 404


class TestCreateRules:
    @pytest.mark.parametrize("source", [PORTFOLIO_PERFORMANCE.id, "dkb-fints"])
    def test_only_an_offered_bank(self, anna, source):
        response = _write(
            anna, "POST", CONNECTIONS, json={"source": source, "login_name": LOGIN, "label": "x"}
        )
        assert response.status_code == 422
        assert response.json()["detail"] == UNKNOWN_BANK

    def test_a_login_only_once(self, anna):
        _create(anna)
        response = _write(
            anna,
            "POST",
            CONNECTIONS,
            json={"source": "fake-bank", "login_name": LOGIN.upper(), "label": "x"},
        )
        assert response.status_code == 409

    def test_at_most_max_active(self, anna):
        for n in range(MAX_ACTIVE):
            _create(anna, login=f"login-{n}")
        response = _write(
            anna,
            "POST",
            CONNECTIONS,
            json={"source": "fake-bank", "login_name": "noch-einer", "label": "x"},
        )
        assert (response.status_code, response.json()["detail"]) == (422, TOO_MANY)

    @pytest.mark.parametrize(
        "changes",
        [
            {"pin": "12345"},  # die PIN kommt erst mit dem Abruf (D9.3)
            {"login_name": " anna"},
            {"login_name": "x" * 65},
            {"label": ""},
            {"source": "Keine ID"},
        ],
    )
    def test_invalid_input(self, anna, changes):
        body = {"source": "fake-bank", "login_name": LOGIN, "label": "DKB", **changes}
        response = _write(anna, "POST", CONNECTIONS, json=body)
        assert response.status_code == 422
        assert "12345" not in response.text
        assert anna.get(CONNECTIONS).json() == []


class TestGateway:
    def test_without_depot_gateway_503(self, identity):
        client = _client(identity, "anna", None)
        try:
            for method, path in (
                ("GET", CONNECTIONS),
                ("POST", CONNECTIONS),
                ("PUT", f"{CONNECTIONS}/1"),
                ("POST", f"{CONNECTIONS}/1/end"),
                ("GET", f"{CONNECTIONS}/1/accounts"),
            ):
                body = {"source": "fake-bank", "login_name": LOGIN, "label": "DKB"}
                response = _write(client, method, path, json=None if method == "GET" else body)
                assert response.status_code == 503, (method, path)
                assert response.json()["detail"] == "depot-gateway nicht erreichbar"
            # Der Export geht ohne eingerichtetes depot-gateway, nur ohne Bankverbindungen
            assert client.get("/api/v1/me/export").json()["bank_connections"] == []
        finally:
            client.__exit__(None, None, None)

    def test_a_failure_in_depot_gateway_is_502(self, identity):
        class Broken(MemoryConnectionStore):
            def connections(self, owner_user_id: int):
                raise RuntimeError(LOGIN)

        class BrokenExport(MemoryConnectionStore):
            def connections(self, owner_user_id: int):
                raise RuntimeError(LOGIN)

        client = _client(identity, "anna", _gateway(Broken()))
        export = _client(identity, "anna", _gateway(BrokenExport()))
        try:
            response = client.get(CONNECTIONS)
            assert response.status_code == 502
            assert LOGIN not in response.text
            # Kein halber Export: ohne Bankverbindungen gar keiner
            response = export.get("/api/v1/me/export")
            assert response.status_code == 502
            assert LOGIN not in response.text
        finally:
            export.__exit__(None, None, None)
            client.__exit__(None, None, None)


class TestExport:
    def test_in_pages_and_a_later_failure_aborts(self, identity, store, monkeypatch, caplog):
        """D10.3: Schon der Anfang ist geschickt, also kein 502 mehr: Die Antwort bricht ab."""
        client = _client(identity, "anna", _gateway(store))
        try:
            for n in range(3):
                _create(client, login=f"{LOGIN}-{n}")
            whole = client.get("/api/v1/me/export").json()["bank_connections"]
            assert len(whole) == 3
            monkeypatch.setattr("va_depot_gateway.entrypoints.rpc.MAX_PAGE_BYTES", 300)
            assert client.get("/api/v1/me/export").json()["bank_connections"] == whole

            def broken(connection_id: int, section: str, *, offset: int, limit: int):
                if connection_id == 3:
                    raise RuntimeError(LOGIN)
                return read(connection_id, section, offset=offset, limit=limit)

            read = store.export_rows
            monkeypatch.setattr(store, "export_rows", broken)
            with pytest.raises(ExportAborted):
                client.get("/api/v1/me/export")
            assert "BankFailed" in caplog.text
            assert LOGIN not in caplog.text
        finally:
            client.__exit__(None, None, None)

    def test_the_export_contains_the_own_connections(self, anna, ben):
        connection_id = _create(anna)["id"]
        _write(anna, "PUT", f"{CONNECTIONS}/{connection_id}", json={"label": "Neu"})
        _write(anna, "POST", f"{CONNECTIONS}/{connection_id}/end", json={})
        _create(ben, login="ben-bei-der-bank")
        export = anna.get("/api/v1/me/export").json()
        [connection] = export["bank_connections"]
        assert connection["connection"]["login_name"] == LOGIN
        assert [label["label"] for label in connection["labels"]] == ["DKB", "Neu"]
        assert [status["status"] for status in connection["statuses"]] == ["active", "ended"]
        assert connection["accounts"] == []
        assert "ben-bei-der-bank" not in anna.get("/api/v1/me/export").text
        assert LOGIN not in ben.get("/api/v1/me/export").text
