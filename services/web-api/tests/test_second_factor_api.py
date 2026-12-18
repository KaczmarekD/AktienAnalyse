"""Zweiter Faktor ueber die API (D11.2, ADR-0015): Anmelden in zwei Schritten, Schluessel und Codes
am eigenen Konto, Sperre, Pflicht und „Einrichtung noetig“.

Ohne Datenbank: ``MemoryIdentityStore`` und ``MemorySecondFactorStore`` mit steuerbarer Uhr, dazu
die echte Pruefung (``Fido2Verifier``) und ein nachgebildeter Schluessel (``SoftAuthenticator``).
Dass die Postgres-Speicher dieselben Regeln erfuellen, pruefen die Tests unter ``tests/db``.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from softauthn import SoftAuthenticator
from starlette.websockets import WebSocketDisconnect

from va_web_api.adapters.webauthn import Fido2Verifier
from va_web_api.identity.domain import PasswordHasher
from va_web_api.identity.memory import MemoryIdentityStore
from va_web_api.identity.second_factor import (
    SecondFactorMode,
    SecondFactorPolicy,
    format_recovery_code,
    new_recovery_codes,
)
from va_web_api.identity.second_factor_memory import MemorySecondFactorStore
from va_web_api.identity.service import IdentityService
from va_web_api.main import create_app
from va_web_api.settings import WebApiSettings

RP_ID = "testserver"
ORIGIN = "https://testserver"
H = {"Origin": ORIGIN}
SETTINGS = WebApiSettings(
    database_url=SecretStr("postgresql+psycopg://x:x@127.0.0.1:1/none"),
    webauthn_rp_id=RP_ID,
    allowed_origins=ORIGIN,
)
PASSWORD = "Kiefer-Wolke-Rhein-42"
SESSION = "__Host-va_session"
TICKET = "__Host-va_login"
VERIFIER = Fido2Verifier(rp_id=RP_ID, rp_name="Value-Analyzer", origins=[ORIGIN])


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def store() -> MemoryIdentityStore:
    return MemoryIdentityStore()


@pytest.fixture
def second(store: MemoryIdentityStore) -> MemorySecondFactorStore:
    return MemorySecondFactorStore(store)


def _service(
    store,
    second,
    clock,
    *,
    mode: SecondFactorMode = "optional",
    verifier: Fido2Verifier | None = VERIFIER,
) -> IdentityService:
    return IdentityService(
        store,
        hasher=PasswordHasher(n=2**10),
        clock=clock,
        second_factor=second,
        verifier=verifier,
        second_factor_policy=SecondFactorPolicy(mode=mode, rp_id=RP_ID),
    )


@pytest.fixture
def identity(store, second, clock) -> IdentityService:
    service = _service(store, second, clock)
    service.create_user("dennis", PASSWORD, role="admin", email="dennis@example.com")
    service.create_user("anna", PASSWORD)
    return service


@pytest.fixture
def clients(identity):
    opened: list[TestClient] = []

    def make(service: IdentityService | None = None) -> TestClient:
        client = TestClient(create_app(SETTINGS), base_url=ORIGIN)
        client.__enter__()
        client.app.state.identity = service or identity  # type: ignore[attr-defined]
        opened.append(client)
        return client

    yield make
    for client in opened:
        client.__exit__(None, None, None)


@pytest.fixture
def client(clients) -> TestClient:
    return clients()


def _key(**kwargs) -> SoftAuthenticator:
    return SoftAuthenticator(origin=ORIGIN, rp_id=RP_ID, **kwargs)


def _login(client: TestClient, username: str = "dennis", password: str = PASSWORD):
    return client.post(
        "/api/v1/auth/login", json={"username": username, "password": password}, headers=H
    )


def _register(client, key, *, password: str | None = PASSWORD, label="YubiKey blau"):
    options = client.post(
        "/api/v1/me/second-factor/keys/options",
        json={} if password is None else {"password": password},
        headers=H,
    )
    assert options.status_code == 200, options.text
    body = options.json()
    return client.post(
        "/api/v1/me/second-factor/keys",
        json={
            "challenge_id": body["challenge_id"],
            "label": label,
            "credential": key.create(body["public_key"]),
        },
        headers=H,
    )


def _answer(client, payload):
    return client.post("/api/v1/auth/login/second-factor", json=payload, headers=H)


def _with_key(client, key, *, username="dennis", **kwargs):
    pending = _login(client, username)
    assert pending.status_code == 200, pending.text
    return _answer(client, {"credential": key.get(pending.json()["public_key"], **kwargs)})


def _confirm(client, key):
    options = client.post("/api/v1/me/second-factor/confirm/options", json={}, headers=H)
    assert options.status_code == 200, options.text
    body = options.json()
    return client.post(
        "/api/v1/me/second-factor/confirm",
        json={"challenge_id": body["challenge_id"], "credential": key.get(body["public_key"])},
        headers=H,
    )


def _codes() -> list[str]:
    return [format_recovery_code(c) for c in new_recovery_codes()]


def _set_codes(client, codes):
    return client.post("/api/v1/me/second-factor/recovery-codes", json={"codes": codes}, headers=H)


@pytest.fixture
def enrolled(client):
    """dennis mit einem Schluessel; die Sitzung ist bestaetigt."""
    assert _login(client).status_code == 204
    key = _key()
    assert _register(client, key).status_code == 201
    return key


def _reasons(store: MemoryIdentityStore) -> list[str]:
    return [e.reason for e in store.login_events()]


class TestWithoutKey:
    def test_the_password_alone_opens_the_session(self, client):
        assert _login(client).status_code == 204
        sessions = client.get("/api/v1/me/sessions").json()
        assert [s["method"] for s in sessions] == ["password"]

    def test_the_state_shows_what_is_possible(self, client):
        _login(client)
        state = client.get("/api/v1/me/second-factor").json()
        assert state["available"] is True
        assert state["required"] is False
        assert state["keys"] == []
        assert state["recovery_codes_left"] == 0
        # Die Anmeldung mit Passwort ist keine Bestaetigung mit Schluessel oder Code
        assert state["confirmed_until"] is None


class TestRegister:
    def test_the_first_key_needs_the_password(self, client, store):
        _login(client)
        missing = client.post("/api/v1/me/second-factor/keys/options", json={}, headers=H)
        assert missing.status_code == 400
        wrong = client.post(
            "/api/v1/me/second-factor/keys/options",
            json={"password": "Falsch-Falsch-Falsch-1"},
            headers=H,
        )
        assert wrong.status_code == 400
        assert _reasons(store)[-1] == "wrong_password"
        options = client.post(
            "/api/v1/me/second-factor/keys/options", json={"password": PASSWORD}, headers=H
        ).json()["public_key"]
        assert options["rp"] == {"id": RP_ID, "name": "Value-Analyzer"}
        assert [p["alg"] for p in options["pubKeyCredParams"]] == [-7, -8]
        assert options["attestation"] == "none"
        assert options["authenticatorSelection"]["userVerification"] == "discouraged"
        assert options["excludeCredentials"] == []

    def test_register_a_key(self, client):
        _login(client)
        response = _register(client, _key())
        assert response.status_code == 201
        assert response.json()["label"] == "YubiKey blau"
        assert "credential_id" not in response.json()
        state = client.get("/api/v1/me/second-factor").json()
        assert [k["label"] for k in state["keys"]] == ["YubiKey blau"]
        assert [e["action"] for e in state["events"]] == ["key_added"]
        # MFA-05: diese Sitzung gilt nach dem ersten Schluessel als bestaetigt
        assert state["confirmed_until"] is not None

    def test_options_never_carry_null(self, client, clients):
        """WebAuthn Level 3: Der Browser liest die Optionen mit ``parse...OptionsFromJSON``, und
        ``null`` statt eines fehlenden Felds ist dort ein TypeError. Ein Schluessel ohne Transporte
        hat in den Optionen keine."""

        def nulls(value) -> bool:
            if isinstance(value, dict):
                return any(v is None or nulls(v) for v in value.values())
            if isinstance(value, list):
                return any(v is None or nulls(v) for v in value)
            return False

        _login(client)
        options = client.post(
            "/api/v1/me/second-factor/keys/options", json={"password": PASSWORD}, headers=H
        ).json()
        assert not nulls(options)
        key = _key()
        body = {
            "challenge_id": options["challenge_id"],
            "label": "Ohne Transporte",
            "credential": key.create(options["public_key"], transports=[]),
        }
        assert client.post("/api/v1/me/second-factor/keys", json=body, headers=H).status_code == 201
        pending = _login(clients()).json()
        assert not nulls(pending)
        assert "transports" not in pending["public_key"]["allowCredentials"][0]
        again = client.post("/api/v1/me/second-factor/keys/options", json={}, headers=H).json()
        assert not nulls(again)
        confirm = client.post("/api/v1/me/second-factor/confirm/options", json={}, headers=H)
        assert not nulls(confirm.json())

    def test_eddsa_works_too(self, client):
        _login(client)
        assert _register(client, _key(algorithm=-8)).status_code == 201

    def test_the_first_key_ends_the_other_sessions(self, client, clients):
        other = clients()
        assert _login(other).status_code == 204
        _login(client)
        assert _register(client, _key()).status_code == 201
        assert other.get("/api/v1/me").status_code == 401
        assert client.get("/api/v1/me").status_code == 200

    def test_another_key_needs_a_fresh_confirmation(self, client, enrolled, clock):
        clock.now += timedelta(minutes=11)
        stale = client.post("/api/v1/me/second-factor/keys/options", json={}, headers=H)
        assert stale.status_code == 428
        assert _confirm(client, enrolled).status_code == 200
        options = client.post("/api/v1/me/second-factor/keys/options", json={}, headers=H)
        assert options.status_code == 200
        assert len(options.json()["public_key"]["excludeCredentials"]) == 1
        assert _register(client, _key(), password=None, label="Ersatz").status_code == 201

    def test_the_same_key_only_once(self, client, enrolled):
        response = _register(client, enrolled, password=None)
        assert response.status_code == 409

    def test_the_challenge_belongs_to_this_session(self, client, clients, enrolled):
        options = client.post("/api/v1/me/second-factor/keys/options", json={}, headers=H).json()
        other = clients()
        _with_key(other, enrolled)
        response = other.post(
            "/api/v1/me/second-factor/keys",
            json={
                "challenge_id": options["challenge_id"],
                "label": "Fremd",
                "credential": _key().create(options["public_key"]),
            },
            headers=H,
        )
        assert response.status_code == 400

    def test_the_challenge_counts_once(self, client):
        _login(client)
        options = client.post(
            "/api/v1/me/second-factor/keys/options", json={"password": PASSWORD}, headers=H
        ).json()
        body = {
            "challenge_id": options["challenge_id"],
            "label": "YubiKey",
            "credential": _key().create(options["public_key"]),
        }
        assert client.post("/api/v1/me/second-factor/keys", json=body, headers=H).status_code == 201
        body["credential"] = _key().create(options["public_key"])
        assert client.post("/api/v1/me/second-factor/keys", json=body, headers=H).status_code == 400

    def test_an_answer_from_another_origin_is_rejected(self, client):
        _login(client)
        response = _register(client, SoftAuthenticator(origin="https://evil.example", rp_id=RP_ID))
        assert response.status_code == 400

    def test_a_label_without_text_is_rejected(self, client):
        _login(client)
        assert _register(client, _key(), label="   ").status_code == 422


class TestLogin:
    def test_the_password_gives_a_challenge_not_a_session(self, clients, enrolled):
        fresh = clients()
        response = _login(fresh)
        assert response.status_code == 200
        body = response.json()
        assert body["methods"] == ["webauthn"]
        assert len(body["public_key"]["allowCredentials"]) == 1
        assert body["public_key"]["rpId"] == RP_ID
        cookie = response.headers["set-cookie"]
        assert cookie.startswith(f"{TICKET}=")
        attributes = {part.strip().lower() for part in cookie.split(";")}
        assert {"httponly", "secure", "samesite=strict", "path=/", "max-age=300"} <= attributes
        assert SESSION not in fresh.cookies
        assert fresh.get("/api/v1/me").status_code == 401
        # Das Ticket steht nur im Cookie
        assert fresh.cookies[TICKET] not in response.text

    def test_the_key_opens_the_session(self, clients, enrolled, store):
        fresh = clients()
        response = _with_key(fresh, enrolled)
        assert response.status_code == 204
        assert SESSION in fresh.cookies
        assert TICKET not in fresh.cookies
        assert fresh.get("/api/v1/me").status_code == 200
        current = [s for s in fresh.get("/api/v1/me/sessions").json() if s["current"]]
        assert current[0]["method"] == "webauthn"
        assert _reasons(store)[-2:] == ["second_factor_pending", "ok"]

    def test_another_key_is_rejected_and_uses_up_the_ticket(self, clients, enrolled, store):
        fresh = clients()
        pending = _login(fresh).json()
        ticket = fresh.cookies[TICKET]
        wrong = _answer(fresh, {"credential": _key().get(pending["public_key"])})
        assert wrong.status_code == 401
        assert "nicht akzeptiert" in wrong.json()["detail"]
        assert _reasons(store)[-1] == "wrong_second_factor"
        fresh.cookies.set(TICKET, ticket, domain=RP_ID)
        again = _answer(fresh, {"credential": enrolled.get(pending["public_key"])})
        assert again.status_code == 401
        assert "abgelaufen" in again.json()["detail"]

    def test_the_ticket_expires_without_a_failed_attempt(self, clients, enrolled, clock, store):
        fresh = clients()
        pending = _login(fresh).json()
        clock.now += timedelta(minutes=6)
        response = _answer(fresh, {"credential": enrolled.get(pending["public_key"])})
        assert response.status_code == 401
        assert _reasons(store)[-1] == "second_factor_pending"

    def test_a_ticket_counts_once(self, clients, enrolled):
        fresh = clients()
        pending = _login(fresh).json()
        ticket = fresh.cookies[TICKET]
        assert (
            _answer(fresh, {"credential": enrolled.get(pending["public_key"])}).status_code == 204
        )
        replay = clients()
        replay.cookies.set(TICKET, ticket, domain=RP_ID)
        response = _answer(replay, {"credential": enrolled.get(pending["public_key"])})
        assert response.status_code == 401

    @pytest.mark.parametrize("ticket", ["", "1", "1.falsch", "x.y", "99999.abc", "\u00b2.abc"])
    def test_a_made_up_ticket(self, clients, enrolled, ticket):
        fresh = clients()
        pending = _login(fresh).json()
        fresh.cookies.clear()
        fresh.cookies.set(TICKET, ticket, domain=RP_ID)
        response = _answer(fresh, {"credential": enrolled.get(pending["public_key"])})
        assert response.status_code == 401

    def test_without_ticket(self, clients, enrolled):
        fresh = clients()
        response = _answer(fresh, {"recovery_code": "AAAA-BBBB-CCCC-DDDD"})
        assert response.status_code == 401

    def test_exactly_one_answer(self, clients, enrolled):
        fresh = clients()
        _login(fresh)
        assert _answer(fresh, {}).status_code == 422
        both = {"credential": None, "recovery_code": None}
        assert _answer(fresh, both).status_code == 422

    def test_failures_lock_the_account(self, clients, enrolled):
        fresh = clients()
        for _ in range(5):
            assert _with_key(fresh, _key()).status_code == 401
        assert _login(fresh).status_code == 429

    def test_the_right_password_does_not_reset_the_count(self, clients, enrolled, store):
        fresh = clients()
        for _ in range(4):
            _with_key(fresh, _key())
        # Das Passwort stimmt, der zweite Schritt fehlt: kein Erfolg
        assert _login(fresh).status_code == 200
        assert _answer(fresh, {"recovery_code": "AAAA-BBBB-CCCC-DDDD"}).status_code == 401
        assert _login(fresh).status_code == 429

    def test_the_lock_applies_in_the_second_step(self, clients, enrolled, identity):
        fresh = clients()
        pending = _login(fresh).json()
        other = clients()
        for _ in range(5):
            _login(other, password="Falsch-Falsch-Falsch-1")
        response = _answer(fresh, {"credential": enrolled.get(pending["public_key"])})
        assert response.status_code == 429

    def test_a_disabled_account_gets_no_session(self, clients, enrolled, identity, store):
        fresh = clients()
        pending = _login(fresh).json()
        store.set_status(1, "disabled", reason="admin", at=identity.now())
        response = _answer(fresh, {"credential": enrolled.get(pending["public_key"])})
        assert response.status_code == 401

    def test_fail_closed_without_rp_id(self, clients, enrolled, store, second, clock):
        fresh = clients(_service(store, second, clock, verifier=None))
        assert _login(fresh).status_code == 503
        assert SESSION not in fresh.cookies

    def test_another_account_without_key_logs_in_as_before(self, clients, enrolled):
        assert _login(clients(), "anna").status_code == 204


class TestSignCount:
    def test_a_lagging_counter_is_rejected_but_the_only_key_stays(self, clients, second):
        client = clients()
        _login(client)
        key = _key(counter=10)
        assert _register(client, key).status_code == 201
        fresh = clients()
        assert _with_key(fresh, key, counter=5).status_code == 401
        assert len(second.keys(1)) == 1
        events = [e.action for e in second.events(1)]
        assert events[0] == "sign_count_regression"
        assert _with_key(clients(), key).status_code == 204

    def test_with_two_keys_the_suspect_is_revoked(self, clients, second):
        client = clients()
        _login(client)
        first, spare = _key(counter=10), _key()
        assert _register(client, first).status_code == 201
        assert _register(client, spare, password=None, label="Ersatz").status_code == 201
        assert _with_key(clients(), first, counter=3).status_code == 401
        assert [k.label for k in second.keys(1)] == ["Ersatz"]
        assert _with_key(clients(), spare).status_code == 204

    def test_a_key_without_counter_is_fine(self, clients):
        client = clients()
        _login(client)
        key = _key(counter=0, step=0)
        assert _register(client, key).status_code == 201
        assert _with_key(clients(), key).status_code == 204
        assert _with_key(clients(), key).status_code == 204


class TestRecoveryCodes:
    def test_codes_after_the_first_key(self, client, enrolled):
        assert _set_codes(client, _codes()).status_code == 204
        state = client.get("/api/v1/me/second-factor").json()
        assert state["recovery_codes_left"] == 10
        assert state["events"][0]["action"] == "recovery_codes_created"

    def test_log_in_with_a_code_once(self, client, clients, enrolled, caplog):
        codes = _codes()
        _set_codes(client, codes)
        fresh = clients()
        pending = _login(fresh)
        assert pending.json()["methods"] == ["webauthn", "recovery_code"]
        typed = codes[3].replace("-", "").lower()  # aus der Datei, ohne Bindestriche
        with caplog.at_level(logging.DEBUG):
            assert _answer(fresh, {"recovery_code": typed}).status_code == 204
        assert codes[3] not in caplog.text
        assert typed not in caplog.text
        current = [s for s in fresh.get("/api/v1/me/sessions").json() if s["current"]]
        assert current[0]["method"] == "recovery_code"
        again = clients()
        _login(again)
        assert _answer(again, {"recovery_code": codes[3]}).status_code == 401
        assert client.get("/api/v1/me/second-factor").json()["recovery_codes_left"] == 9

    def test_a_code_sent_twice_is_no_failure(self, clients, client, enrolled, store):
        """Doppelt geschickt (Klick, Wiederholung): die zweite Anfrage verliert am Ticket, ohne
        Fehlversuch und ohne zweiten Code."""
        codes = _codes()
        _set_codes(client, codes)
        fresh = clients()
        _login(fresh)
        ticket = fresh.cookies[TICKET]
        assert _answer(fresh, {"recovery_code": codes[0]}).status_code == 204
        replay = clients()
        replay.cookies.set(TICKET, ticket, domain=RP_ID)
        assert _answer(replay, {"recovery_code": codes[1]}).status_code == 401
        assert _reasons(store).count("wrong_recovery_code") == 0
        assert client.get("/api/v1/me/second-factor").json()["recovery_codes_left"] == 9

    def test_a_wrong_code_counts_as_failure(self, clients, client, enrolled, store):
        _set_codes(client, _codes())
        fresh = clients()
        _login(fresh)
        assert _answer(fresh, {"recovery_code": "AAAA-BBBB-CCCC-DDDD"}).status_code == 401
        assert _reasons(store)[-1] == "wrong_recovery_code"

    @pytest.mark.parametrize(
        "codes",
        [
            _codes()[:9],
            [*_codes()[:9], "kein-code"],
            [_codes()[0]] * 10,
        ],
    )
    def test_an_invalid_set_is_rejected(self, client, enrolled, codes):
        assert _set_codes(client, codes).status_code == 422

    def test_the_same_set_twice(self, client, enrolled):
        codes = _codes()
        assert _set_codes(client, codes).status_code == 204
        again = _set_codes(client, codes)
        assert again.status_code == 422
        assert "neuen Satz" in again.json()["detail"][0]

    def test_without_key_no_codes(self, client):
        _login(client)
        assert _set_codes(client, _codes()).status_code == 409

    def test_new_codes_need_a_fresh_confirmation(self, client, enrolled, clock):
        clock.now += timedelta(minutes=11)
        assert _set_codes(client, _codes()).status_code == 428

    def test_a_new_set_replaces_the_old(self, client, clients, enrolled):
        old = _codes()
        _set_codes(client, old)
        _set_codes(client, _codes())
        fresh = clients()
        _login(fresh)
        assert _answer(fresh, {"recovery_code": old[0]}).status_code == 401


class TestConfirm:
    def test_confirm_with_the_key(self, client, enrolled, clock):
        clock.now += timedelta(minutes=11)
        response = _confirm(client, enrolled)
        assert response.status_code == 200
        until = datetime.fromisoformat(response.json()["confirmed_until"])
        assert until == clock.now + timedelta(minutes=10)

    def test_confirm_with_a_code_uses_it(self, client, enrolled, clock):
        codes = _codes()
        _set_codes(client, codes)
        clock.now += timedelta(minutes=11)
        response = client.post(
            "/api/v1/me/second-factor/confirm", json={"recovery_code": codes[0]}, headers=H
        )
        assert response.status_code == 200
        assert client.get("/api/v1/me/second-factor").json()["recovery_codes_left"] == 9

    def test_a_wrong_answer_is_400_and_counts(self, client, enrolled, store):
        response = client.post(
            "/api/v1/me/second-factor/confirm",
            json={"recovery_code": "AAAA-BBBB-CCCC-DDDD"},
            headers=H,
        )
        assert response.status_code == 400  # nie 401: das UI liest das als abgelaufene Sitzung
        assert _reasons(store)[-1] == "wrong_recovery_code"

    def test_the_key_needs_the_challenge_id(self, client, enrolled):
        options = client.post("/api/v1/me/second-factor/confirm/options", json={}, headers=H).json()
        response = client.post(
            "/api/v1/me/second-factor/confirm",
            json={"credential": enrolled.get(options["public_key"])},
            headers=H,
        )
        assert response.status_code == 422

    def test_without_key_nothing_to_confirm(self, client):
        _login(client)
        response = client.post("/api/v1/me/second-factor/confirm/options", json={}, headers=H)
        assert response.status_code == 409

    def test_too_many_challenges(self, client, enrolled):
        for _ in range(19):
            client.post("/api/v1/me/second-factor/confirm/options", json={}, headers=H)
        response = client.post("/api/v1/me/second-factor/confirm/options", json={}, headers=H)
        assert response.status_code == 429


class TestManageKeys:
    def test_rename(self, client, enrolled):
        key_id = client.get("/api/v1/me/second-factor").json()["keys"][0]["id"]
        response = client.put(
            f"/api/v1/me/second-factor/keys/{key_id}", json={"label": "Schwarz"}, headers=H
        )
        assert response.status_code == 200
        assert response.json()["label"] == "Schwarz"

    def test_a_foreign_key_is_404(self, client, clients, enrolled):
        key_id = client.get("/api/v1/me/second-factor").json()["keys"][0]["id"]
        anna = clients()
        _login(anna, "anna")
        assert (
            anna.put(
                f"/api/v1/me/second-factor/keys/{key_id}", json={"label": "Meins"}, headers=H
            ).status_code
            == 404
        )
        _register(anna, _key())
        revoke = anna.post(f"/api/v1/me/second-factor/keys/{key_id}/revoke", json={}, headers=H)
        assert revoke.status_code == 404

    def test_revoke_needs_a_fresh_confirmation(self, client, enrolled, clock):
        key_id = client.get("/api/v1/me/second-factor").json()["keys"][0]["id"]
        clock.now += timedelta(minutes=11)
        path = f"/api/v1/me/second-factor/keys/{key_id}/revoke"
        assert client.post(path, json={}, headers=H).status_code == 428
        _confirm(client, enrolled)
        assert client.post(path, json={}, headers=H).status_code == 204

    def test_logins_do_not_count_toward_the_limit(self, client, clients, enrolled):
        for _ in range(25):
            assert _login(clients()).status_code == 200
        response = client.post("/api/v1/me/second-factor/confirm/options", json={}, headers=H)
        assert response.status_code == 200

    def test_revoking_the_last_key_turns_it_off(self, client, clients, enrolled):
        _set_codes(client, _codes())
        other = clients()
        _with_key(other, enrolled)
        key_id = client.get("/api/v1/me/second-factor").json()["keys"][0]["id"]
        response = client.post(f"/api/v1/me/second-factor/keys/{key_id}/revoke", json={}, headers=H)
        assert response.status_code == 204
        assert other.get("/api/v1/me").status_code == 401  # MFA-13
        state = client.get("/api/v1/me/second-factor").json()
        assert state["keys"] == []
        assert state["recovery_codes_left"] == 0
        assert _login(clients()).status_code == 204


class TestRequired:
    @pytest.fixture
    def admins(self, clock, clients):
        store = MemoryIdentityStore()
        service = _service(store, MemorySecondFactorStore(store), clock, mode="admins")
        service.create_user("dennis", PASSWORD, role="admin")
        service.create_user("anna", PASSWORD)
        return lambda: clients(service)

    def test_an_admin_without_key_must_enroll(self, admins):
        client = admins()
        assert _login(client).status_code == 204
        me = client.get("/api/v1/me").json()
        assert me["second_factor_required"] is True
        assert me["must_enroll_second_factor"] is True
        response = client.get("/api/v1/runs")
        assert response.status_code == 403
        assert "Sicherheitsschluessel" in response.json()["detail"]
        assert client.get("/api/v1/me/sessions").status_code == 200
        assert client.get("/api/v1/admin/users").status_code == 403

    def test_no_websocket_until_enrolled(self, admins):
        client = admins()
        _login(client)
        headers = {"origin": ORIGIN, "cookie": f"{SESSION}={client.cookies[SESSION]}"}
        with (
            pytest.raises(WebSocketDisconnect),
            client.websocket_connect("/ws", subprotocols=["va.v1"], headers=headers) as ws,
        ):
            ws.receive_json()

    def test_after_the_key_everything_is_open(self, admins):
        client = admins()
        _login(client)
        assert _register(client, _key()).status_code == 201
        assert client.get("/api/v1/me").json()["must_enroll_second_factor"] is False
        assert client.get("/api/v1/admin/users").status_code == 200

    def test_the_last_key_stays(self, admins):
        client = admins()
        _login(client)
        _register(client, _key())
        key_id = client.get("/api/v1/me/second-factor").json()["keys"][0]["id"]
        response = client.post(f"/api/v1/me/second-factor/keys/{key_id}/revoke", json={}, headers=H)
        assert response.status_code == 409

    def test_a_user_may_but_need_not(self, admins):
        client = admins()
        _login(client, "anna")
        assert client.get("/api/v1/me").json()["second_factor_required"] is False
        assert client.get("/api/v1/runs").status_code != 403

    def test_first_the_one_time_password(self, clock, clients):
        store = MemoryIdentityStore()
        service = _service(store, MemorySecondFactorStore(store), clock, mode="admins")
        service.create_user("lena", PASSWORD, role="admin", must_change=True)
        client = clients(service)
        _login(client, "lena")
        response = client.post(
            "/api/v1/me/second-factor/keys/options", json={"password": PASSWORD}, headers=H
        )
        assert response.status_code == 403
        assert "Einmal-Passwort" in response.json()["detail"]


class TestWithoutRpId:
    @pytest.fixture
    def plain(self, clock, clients):
        store = MemoryIdentityStore()
        service = _service(store, MemorySecondFactorStore(store), clock, verifier=None)
        service.create_user("dennis", PASSWORD, role="admin")
        return clients(service)

    def test_the_state_says_unavailable(self, plain):
        _login(plain)
        response = plain.get("/api/v1/me/second-factor")
        assert response.status_code == 200
        assert response.json()["available"] is False

    @pytest.mark.parametrize(
        "path",
        ["/api/v1/me/second-factor/keys/options", "/api/v1/me/second-factor/confirm/options"],
    )
    def test_everything_else_is_503(self, plain, path):
        _login(plain)
        assert plain.post(path, json={"password": PASSWORD}, headers=H).status_code == 503


class TestExport:
    def test_the_export_has_no_secrets(self, client, enrolled):
        _set_codes(client, _codes())
        data = client.get("/api/v1/me/export").json()["second_factor"]
        assert data
        flat = repr(data)
        for secret in ("credential_id", "public_key", "code_hash", "challenge"):
            assert secret not in flat
        assert "YubiKey blau" in flat
