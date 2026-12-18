"""IDs im Pfad ausserhalb von 1 bis 2^63-1 (S05, UI-Sichtung 12/2026).

Vorher endeten sie mit 500: ``bigint out of range`` in Postgres oder ein Contract, der nur
positive IDs annimmt. Eine solche ID kann es nicht geben, also ``404``, ohne Interna, und erst
nach der Anmeldung (``api.deps.path_ids``). Die API-Beschreibung bleibt gleich: Grenzen im Schema
wuerden die Clients nicht schuetzen und den Vertrag aendern.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from va_web_api.api.deps import MAX_ID
from va_web_api.identity.domain import PasswordHasher
from va_web_api.identity.memory import MemoryIdentityStore
from va_web_api.identity.service import IdentityService
from va_web_api.main import create_app
from va_web_api.settings import WebApiSettings

NO_DB = "postgresql+psycopg://x:x@127.0.0.1:1/none"
SETTINGS = WebApiSettings(database_url=SecretStr(NO_DB))
PASSWORD = "Kiefer-Wolke-Rhein-42"
ORIGIN = "https://testserver"
OUT_OF_RANGE = ("0", "-1", "-0", str(MAX_ID + 1), "1" + "0" * 30, "9" * 5000)
WRITES = {"POST", "PUT", "PATCH", "DELETE"}


def _int_routes() -> list[tuple[str, str, str]]:
    """(Methode, Pfad, Parameter) fuer jeden ganzzahligen Pfadparameter der API."""
    paths = create_app(SETTINGS).openapi()["paths"]
    found = sorted(
        (method.upper(), path, parameter["name"])
        for path, operations in paths.items()
        for method, operation in operations.items()
        for parameter in operation.get("parameters", [])
        if parameter["in"] == "path" and parameter["schema"].get("type") == "integer"
    )
    assert found, "keine ganzzahligen Pfadparameter gefunden"
    return found


ROUTES = _int_routes()


def _concrete(path: str, name: str, value: str) -> str:
    """Den geprueften Parameter mit ``value``, alle anderen mit gueltigen Werten."""
    path = path.replace("{" + name + "}", value)
    return path.replace("{sync_id}", "0" * 32).replace("{symbol}", "SAP.DE")


@pytest.fixture
def client() -> Iterator[TestClient]:
    identity = IdentityService(MemoryIdentityStore(), hasher=PasswordHasher(n=2**10))
    identity.create_user("dennis", PASSWORD, role="admin")
    with TestClient(create_app(SETTINGS), base_url="https://testserver") as c:
        c.app.state.identity = identity  # type: ignore[attr-defined]
        yield c


def _login(client: TestClient) -> None:
    response = client.post(
        "/api/v1/auth/login",
        json={"username": "dennis", "password": PASSWORD},
        headers={"Origin": ORIGIN},
    )
    assert response.status_code == 204, response.text


def _call(client: TestClient, method: str, path: str):
    if method not in WRITES:
        return client.request(method, path)
    # Wie das UI: schreibend immer JSON (JsonOnlyMiddleware) mit eigener Herkunft
    return client.request(method, path, json={}, headers={"Origin": ORIGIN})


def test_every_id_of_the_api_is_covered():
    """Die Liste waechst mit der API: Kommt ein Parameter dazu, prueft ihn der Test mit."""
    names = {name for _, _, name in ROUTES}
    assert {"run_id", "report_id", "profile_id", "user_id", "depot_id"} <= names
    assert {"subscription_id", "digest_id", "connection_id"} <= names


@pytest.mark.parametrize(("method", "path", "name"), ROUTES)
@pytest.mark.parametrize("value", OUT_OF_RANGE)
def test_an_impossible_id_is_not_found(client, method, path, name, value):
    _login(client)
    response = _call(client, method, _concrete(path, name, value))
    assert response.status_code == 404, response.text
    assert response.json() == {"detail": "Nicht gefunden"}


@pytest.mark.parametrize(("method", "path", "name"), ROUTES)
def test_without_a_session_first_401(client, method, path, name):
    """Erst die Anmeldung, dann die ID: ohne Sitzung verraet auch eine unmoegliche ID nichts."""
    response = _call(client, method, _concrete(path, name, "-1"))
    assert response.status_code == 401, response.text


@pytest.mark.parametrize("value", ["1", str(MAX_ID)])
def test_the_bounds_themselves_pass(client, value):
    """1 und 2^63-1 gehen weiter an den Besitzer; ohne portfolio antwortet er mit 503."""
    _login(client)
    response = client.get(f"/api/v1/depots/{value}")
    assert response.status_code == 503, response.text


def test_no_number_stays_a_validation_error(client):
    _login(client)
    response = _call(client, "POST", "/api/v1/admin/users/abc/disable")
    assert response.status_code == 422
