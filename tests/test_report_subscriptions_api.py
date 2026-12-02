"""``/api/v1/report-subscriptions`` (D7.2): Abos der Depotberichte über die API.

Echt bis auf den Speicher: Anmeldung, portfolio (``RemoteDepots`` mit ``LocalCaller``) und Abos
im Speicher, wie in ``test_depots_api.py``.
- Anlegen (201), Liste, einzeln mit ``ETag``; ein fremdes Abo ist 404.
- Ändern mit ``If-Match`` (409 auf eine alte Version, 428 ohne); pausieren, fortsetzen, beenden;
  ein beendetes Abo ändert sich nicht mehr (409).
- Nur eigene Depots (422), bekannte Bausteine (422), ohne Mail-Adresse kein aktives Abo (409).
- Ohne Datenbank für ``identity`` 503, ohne portfolio 503, sobald Depots genannt sind.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from va_platform.service import LocalCaller
from va_portfolio.adapters.memory import MemoryDepotStore
from va_portfolio.application.depots import DepotService
from va_portfolio.entrypoints.rpc import handlers
from va_web_api.identity.domain import PasswordHasher
from va_web_api.identity.memory import MemoryIdentityStore
from va_web_api.identity.service import IdentityService
from va_web_api.main import create_app
from va_web_api.reports.memory import MemorySubscriptionStore
from va_web_api.reports.subscriptions import ReportSubscriptions
from va_web_api.rpc import RemoteDepots
from va_web_api.settings import WebApiSettings

SETTINGS = WebApiSettings(database_url=SecretStr("postgresql+psycopg://x:x@127.0.0.1:1/none"))
PASSWORD = "Kiefer-Wolke-Rhein-42"
ORIGIN = "https://testserver"
URL = "/api/v1/report-subscriptions"
WEEKLY = {"kind": "weekly", "weekday": 0, "at": "07:00:00"}


@pytest.fixture
def identity() -> IdentityService:
    service = IdentityService(MemoryIdentityStore(), hasher=PasswordHasher(n=2**10))
    service.create_user("anna", PASSWORD, email="anna@example.org")
    service.create_user("ben", PASSWORD, email="ben@example.org")
    service.create_user("cleo", PASSWORD)
    return service


@pytest.fixture
def stores() -> tuple[MemoryDepotStore, MemorySubscriptionStore]:
    return MemoryDepotStore(), MemorySubscriptionStore()


def _client(
    identity: IdentityService,
    stores: tuple[MemoryDepotStore, MemorySubscriptionStore] | None,
    user: str,
    *,
    portfolio: bool = True,
) -> TestClient:
    client = TestClient(create_app(SETTINGS), base_url="https://testserver")
    client.__enter__()
    state = client.app.state  # type: ignore[attr-defined]
    state.identity = identity
    depot_store, subscription_store = stores if stores else (None, None)
    state.depots = (
        RemoteDepots(lambda: LocalCaller(handlers(DepotService(depot_store))))
        if portfolio and depot_store is not None
        else None
    )
    state.report_subscriptions = (
        None if subscription_store is None else ReportSubscriptions(subscription_store)
    )
    response = client.post(
        "/api/v1/auth/login",
        json={"username": user, "password": PASSWORD},
        headers={"Origin": ORIGIN},
    )
    assert response.status_code == 204
    return client


@pytest.fixture
def anna(identity, stores) -> Iterator[TestClient]:
    client = _client(identity, stores, "anna")
    yield client
    client.__exit__(None, None, None)


@pytest.fixture
def ben(identity, stores) -> Iterator[TestClient]:
    client = _client(identity, stores, "ben")
    yield client
    client.__exit__(None, None, None)


def _write(client: TestClient, method: str, path: str, **kwargs):
    headers = {"Origin": ORIGIN, **kwargs.pop("headers", {})}
    return client.request(method, path, headers=headers, **kwargs)


def _depot(client: TestClient) -> int:
    response = _write(client, "POST", "/api/v1/depots", json={"name": "DKB"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _create(client: TestClient, **changes) -> dict:
    body = {"depot_ids": [], "schedule": WEEKLY, "modules": ["overview", "hints"], **changes}
    response = _write(client, "POST", URL, json=body)
    assert response.status_code == 201, response.text
    return response.json()


class TestSubscriptions:
    def test_create_list_get(self, anna):
        depot_id = _depot(anna)
        created = _create(anna, depot_ids=[depot_id], alerts=True)
        assert (created["version"], created["status"], created["depot_ids"]) == (
            1,
            "active",
            [depot_id],
        )
        assert created["recipient"] == "anna@example.org"
        assert created["schedule"]["kind"] == "weekly"
        assert created["next_due"] is not None
        assert [s["id"] for s in anna.get(URL).json()] == [created["id"]]
        one = anna.get(f"{URL}/{created['id']}")
        assert one.headers["ETag"] == '"1"'
        assert one.json() == created

    def test_a_foreign_subscription_is_404(self, anna, ben):
        sub = _create(anna)["id"]
        assert ben.get(URL).json() == []
        for method, path in (
            ("GET", f"{URL}/{sub}"),
            ("POST", f"{URL}/{sub}/pause"),
            ("POST", f"{URL}/{sub}/resume"),
            ("POST", f"{URL}/{sub}/end"),
        ):
            assert _write(ben, method, path, json={}).status_code == 404, (method, path)
        response = _write(
            ben,
            "PUT",
            f"{URL}/{sub}",
            json={"schedule": WEEKLY, "modules": ["news"]},
            headers={"If-Match": '"1"'},
        )
        assert response.status_code == 404

    def test_only_own_depots(self, anna, ben):
        bens = _depot(ben)
        body = {"depot_ids": [bens], "schedule": WEEKLY, "modules": ["overview"]}
        response = _write(anna, "POST", URL, json=body)
        assert response.status_code == 422
        assert "Kein eigenes Depot" in response.json()["detail"]

    @pytest.mark.parametrize(
        "body",
        [
            {"schedule": WEEKLY, "modules": []},
            {"schedule": WEEKLY, "modules": ["gossip"]},
            {"schedule": {"kind": "weekly"}, "modules": ["news"]},
            {"schedule": WEEKLY, "modules": ["news"], "extra": 1},
        ],
    )
    def test_invalid_input(self, anna, body):
        assert _write(anna, "POST", URL, json=body).status_code == 422

    def test_change_with_if_match(self, anna):
        sub = _create(anna)
        path = f"{URL}/{sub['id']}"
        body = {"schedule": {"kind": "daily", "at": "18:00:00"}, "modules": ["news"]}
        assert _write(anna, "PUT", path, json=body).status_code == 428
        changed = _write(anna, "PUT", path, json=body, headers={"If-Match": '"1"'})
        assert changed.status_code == 200, changed.text
        assert (changed.json()["version"], changed.headers["ETag"]) == (2, '"2"')
        assert changed.json()["modules"] == ["news"]
        stale = _write(anna, "PUT", path, json=body, headers={"If-Match": '"1"'})
        assert stale.status_code == 409
        assert "aktuell: 2" in stale.json()["detail"]

    def test_pause_resume_end(self, anna):
        sub = _create(anna)
        path = f"{URL}/{sub['id']}"
        paused = _write(anna, "POST", f"{path}/pause", json={}).json()
        assert (paused["status"], paused["next_due"]) == ("paused", None)
        assert _write(anna, "POST", f"{path}/resume", json={}).json()["status"] == "active"
        assert _write(anna, "POST", f"{path}/end", json={}).json()["status"] == "ended"
        assert _write(anna, "POST", f"{path}/resume", json={}).status_code == 409
        response = _write(
            anna,
            "PUT",
            path,
            json={"schedule": WEEKLY, "modules": ["news"]},
            headers={"If-Match": '"4"'},
        )
        assert response.status_code == 409

    def test_without_an_address_no_active_subscription(self, identity, stores):
        cleo = _client(identity, stores, "cleo")
        try:
            body = {"schedule": WEEKLY, "modules": ["overview"]}
            response = _write(cleo, "POST", URL, json=body)
            assert response.status_code == 409
            assert "Mail-Adresse" in response.json()["detail"]
        finally:
            cleo.__exit__(None, None, None)

    def test_a_foreign_origin_is_refused(self, anna):
        body = {"schedule": WEEKLY, "modules": ["overview"]}
        response = anna.post(URL, json=body, headers={"Origin": "http://boese.example"})
        assert response.status_code == 403


class TestUnavailable:
    def test_without_identity_database(self, identity):
        client = _client(identity, None, "anna")
        try:
            assert client.get(URL).status_code == 503
        finally:
            client.__exit__(None, None, None)

    def test_without_portfolio_only_when_depots_are_named(self, identity, stores):
        client = _client(identity, stores, "anna", portfolio=False)
        try:
            body = {"depot_ids": [1], "schedule": WEEKLY, "modules": ["overview"]}
            assert _write(client, "POST", URL, json=body).status_code == 503
            body["depot_ids"] = []
            assert _write(client, "POST", URL, json=body).status_code == 201
        finally:
            client.__exit__(None, None, None)
