"""Pruefung der Antworten des Schluessels (D11.1, ``Fido2Verifier``) mit ``SoftAuthenticator``.

Jeder Fall, den ein Angreifer oder ein kaputter Browser erzeugen koennte, endet als
``WebAuthnRejected`` ohne Daten aus der Antwort; nur Antworten des eigenen Schluessels von einer
erlaubten Origin mit der richtigen Challenge gelten.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest
from softauthn import ORIGIN, RP_ID, SoftAuthenticator, b64url, unb64url

from va_web_api.adapters.webauthn import Fido2Verifier
from va_web_api.identity.second_factor import new_challenge, new_user_handle
from va_web_api.identity.second_factor_ports import NewKey, WebAuthnKey, WebAuthnRejected

if TYPE_CHECKING:
    from typing import Any

ORIGINS = (ORIGIN, "http://127.0.0.1:8080")
T0 = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)


@pytest.fixture
def verifier() -> Fido2Verifier:
    return Fido2Verifier(rp_id=RP_ID, rp_name="Value-Analyzer", origins=ORIGINS)


def _register(verifier: Fido2Verifier, authenticator: SoftAuthenticator, **kwargs: Any) -> NewKey:
    challenge = new_challenge()
    options = verifier.registration_options(
        user_handle=new_user_handle(),
        username="anna",
        display_name="Anna",
        exclude=[],
        challenge=challenge,
    )
    return verifier.verify_registration(
        challenge=challenge, response=authenticator.create(options, **kwargs)
    )


def _stored(key: NewKey, *, key_id: int = 1, revoked: bool = False) -> WebAuthnKey:
    return WebAuthnKey(
        id=key_id,
        user_id=7,
        credential_id=key.credential_id,
        public_key=key.public_key,
        algorithm=key.algorithm,
        transports=key.transports,
        aaguid=key.aaguid,
        label="YubiKey",
        created_at=T0,
        sign_count=key.sign_count,
        last_used_at=None,
        revoked=revoked,
    )


def _authenticate(
    verifier: Fido2Verifier,
    authenticator: SoftAuthenticator,
    keys: list[WebAuthnKey],
    **kwargs: Any,
):
    challenge = new_challenge()
    options = verifier.authentication_options(allow=keys, challenge=challenge)
    return verifier.verify_authentication(
        challenge=challenge, keys=keys, response=authenticator.get(options, **kwargs)
    )


class TestSetup:
    def test_needs_an_origin_with_the_rp_id(self):
        with pytest.raises(ValueError, match="Origin"):
            Fido2Verifier(rp_id="nas.fritz.box", rp_name="VA", origins=["https://nas:8443"])

    def test_subdomain_or_suffix_is_not_the_rp_id(self):
        for origin in (
            "https://ui.nas.fritz.box",
            "https://evilnas.fritz.box",
            "https://fritz.box",
        ):
            with pytest.raises(ValueError, match="Origin"):
                Fido2Verifier(rp_id="nas.fritz.box", rp_name="VA", origins=[origin])

    def test_fido2_does_not_log_credential_ids(self):
        # fido2 schreibt Credential-IDs mit INFO ins Log (MFA-10)
        assert logging.getLogger("fido2").getEffectiveLevel() >= logging.ERROR


class TestRegistrationOptions:
    def test_security_key_without_pin_and_attestation(self, verifier):
        challenge = new_challenge()
        handle = new_user_handle()
        old = _stored(_register(verifier, SoftAuthenticator()))
        options = verifier.registration_options(
            user_handle=handle,
            username="anna",
            display_name="Anna A.",
            exclude=[old],
            challenge=challenge,
        )
        assert options["rp"] == {"id": RP_ID, "name": "Value-Analyzer"}
        assert options["user"] == {"id": b64url(handle), "name": "anna", "displayName": "Anna A."}
        assert options["challenge"] == b64url(challenge)
        assert [p["alg"] for p in options["pubKeyCredParams"]] == [-7, -8]
        assert options["timeout"] == 120_000
        assert options["attestation"] == "none"
        assert options["hints"] == ["security-key"]
        assert options["authenticatorSelection"] == {
            "authenticatorAttachment": "cross-platform",
            "residentKey": "discouraged",
            "requireResidentKey": False,
            "userVerification": "discouraged",
        }
        assert options["excludeCredentials"] == [
            {"type": "public-key", "id": b64url(old.credential_id), "transports": ["usb", "nfc"]}
        ]


class TestRegistration:
    @pytest.mark.parametrize("algorithm", [-7, -8])
    def test_valid(self, verifier, algorithm):
        authenticator = SoftAuthenticator(algorithm=algorithm, counter=3)
        key = _register(verifier, authenticator)
        assert key.credential_id == authenticator.credential_id
        assert key.algorithm == algorithm
        assert key.sign_count == 3
        assert key.transports == ("usb", "nfc")

    def test_aaguid_as_uuid(self, verifier):
        key = _register(verifier, SoftAuthenticator())
        assert key.aaguid == "ee882879-721c-4913-9775-3dfcce97072a"

    def test_zero_aaguid_is_unknown(self, verifier):
        assert _register(verifier, SoftAuthenticator(aaguid=bytes(16))).aaguid is None

    def test_allowed_origin_with_another_host(self, verifier):
        # 127.0.0.1 darf schreiben (WEB_API_ALLOWED_ORIGINS), der Schluessel gilt nur fuer die
        # Origins, deren Host die RP-ID ist
        with pytest.raises(WebAuthnRejected):
            _register(verifier, SoftAuthenticator(origin="http://127.0.0.1:8080"))

    def test_unknown_transports_are_dropped(self, verifier):
        key = _register(
            verifier, SoftAuthenticator(), transports=["usb", "usb", "carrier-pigeon", 7, "nfc"]
        )
        assert key.transports == ("usb", "nfc")

    @pytest.mark.parametrize(
        "change",
        [
            {"origin": "http://localhost:8081"},
            {"origin": "https://evil.example"},
            {"origin": "http://localhost.evil.example:8080"},
            {"rp_id": "evil.example"},
            {"kind": "webauthn.get"},
            {"challenge": b"\x00" * 32},
            {"present": False},
            {"cross_origin": True},
            {"top_origin": "https://evil.example"},
        ],
        ids=lambda change: next(iter(change)),
    )
    def test_rejected(self, verifier, change):
        with pytest.raises(WebAuthnRejected) as raised:
            _register(verifier, SoftAuthenticator(), **change)
        assert raised.value.reason == "registration_invalid"

    def test_algorithm_not_allowed(self, verifier):
        with pytest.raises(WebAuthnRejected):
            _register(verifier, SoftAuthenticator(algorithm=-35))

    @pytest.mark.parametrize(
        "response",
        [
            {},
            {"id": "x", "rawId": "x", "type": "public-key", "response": {}},
            {"id": "@@", "rawId": "@@", "type": "public-key", "response": {"clientDataJSON": 1}},
        ],
    )
    def test_garbage_is_rejected_without_other_errors(self, verifier, response):
        with pytest.raises(WebAuthnRejected):
            verifier.verify_registration(challenge=new_challenge(), response=response)

    def test_id_must_match_raw_id(self, verifier):
        challenge = new_challenge()
        options = verifier.registration_options(
            user_handle=new_user_handle(),
            username="anna",
            display_name="Anna",
            exclude=[],
            challenge=challenge,
        )
        response = SoftAuthenticator().create(options)
        response["id"] = b64url(b"other")
        with pytest.raises(WebAuthnRejected):
            verifier.verify_registration(challenge=challenge, response=response)

    def test_rejection_carries_no_response_data(self, verifier):
        authenticator = SoftAuthenticator()
        with pytest.raises(WebAuthnRejected) as raised:
            _register(verifier, authenticator, origin="https://evil.example")
        assert str(raised.value) == "registration_invalid"
        assert "evil" not in repr(raised.value)

    def test_no_credential_ids_in_the_log(self, verifier, caplog):
        caplog.set_level(logging.DEBUG)
        authenticator = SoftAuthenticator()
        key = _register(verifier, authenticator)
        _authenticate(verifier, authenticator, [_stored(key)])
        assert authenticator.credential_id.hex() not in caplog.text
        assert b64url(authenticator.credential_id) not in caplog.text


class TestAuthenticationOptions:
    def test_only_the_given_keys(self, verifier):
        key = _stored(_register(verifier, SoftAuthenticator()))
        challenge = new_challenge()
        options = verifier.authentication_options(allow=[key], challenge=challenge)
        assert options["rpId"] == RP_ID
        assert options["challenge"] == b64url(challenge)
        assert options["userVerification"] == "discouraged"
        assert options["hints"] == ["security-key"]
        assert options["timeout"] == 120_000
        assert options["allowCredentials"] == [
            {"type": "public-key", "id": b64url(key.credential_id), "transports": ["usb", "nfc"]}
        ]


class TestAuthentication:
    @pytest.mark.parametrize("algorithm", [-7, -8])
    def test_valid(self, verifier, algorithm):
        authenticator = SoftAuthenticator(algorithm=algorithm, counter=5)
        key = _stored(_register(verifier, authenticator))
        assertion = _authenticate(verifier, authenticator, [key])
        assert assertion.credential_id == authenticator.credential_id
        assert assertion.sign_count == 6

    def test_without_counter(self, verifier):
        authenticator = SoftAuthenticator(step=0)
        key = _stored(_register(verifier, authenticator))
        assert _authenticate(verifier, authenticator, [key]).sign_count == 0

    def test_counter_back_is_reported_not_judged(self, verifier):
        # Den Rueckschritt bewertet der Service gegen den Speicher (MFA-11)
        authenticator = SoftAuthenticator(counter=10)
        key = _stored(_register(verifier, authenticator))
        assert _authenticate(verifier, authenticator, [key], counter=4).sign_count == 4

    def test_second_key_of_the_account(self, verifier):
        first, second = SoftAuthenticator(), SoftAuthenticator(algorithm=-8)
        keys = [
            _stored(_register(verifier, first), key_id=1),
            _stored(_register(verifier, second), key_id=2),
        ]
        assert _authenticate(verifier, second, keys).credential_id == second.credential_id

    @pytest.mark.parametrize(
        "change",
        [
            {"origin": "http://localhost:8081"},
            {"origin": "https://evil.example"},
            {"rp_id": "evil.example"},
            {"kind": "webauthn.create"},
            {"challenge": b"\x00" * 32},
            {"present": False},
            {"cross_origin": True},
            {"top_origin": "https://evil.example"},
        ],
        ids=lambda change: next(iter(change)),
    )
    def test_rejected(self, verifier, change):
        authenticator = SoftAuthenticator()
        key = _stored(_register(verifier, authenticator))
        with pytest.raises(WebAuthnRejected) as raised:
            _authenticate(verifier, authenticator, [key], **change)
        assert raised.value.reason == "assertion_invalid"

    def test_replayed_challenge_of_another_attempt(self, verifier):
        authenticator = SoftAuthenticator()
        key = _stored(_register(verifier, authenticator))
        options = verifier.authentication_options(allow=[key], challenge=new_challenge())
        old_response = authenticator.get(options)
        with pytest.raises(WebAuthnRejected):
            verifier.verify_authentication(
                challenge=new_challenge(), keys=[key], response=old_response
            )

    def test_foreign_key(self, verifier):
        mine, foreign = SoftAuthenticator(), SoftAuthenticator()
        my_key = _stored(_register(verifier, mine))
        _register(verifier, foreign)
        with pytest.raises(WebAuthnRejected):
            _authenticate(verifier, foreign, [my_key])

    def test_revoked_key(self, verifier):
        authenticator = SoftAuthenticator()
        key = _stored(_register(verifier, authenticator), revoked=True)
        with pytest.raises(WebAuthnRejected):
            _authenticate(verifier, authenticator, [key])

    def test_no_keys(self, verifier):
        authenticator = SoftAuthenticator()
        _register(verifier, authenticator)
        with pytest.raises(WebAuthnRejected):
            _authenticate(verifier, authenticator, [])

    def test_same_credential_id_with_another_key_pair(self, verifier):
        # Ein Angreifer kennt die Credential-ID, nicht den privaten Schluessel
        authenticator = SoftAuthenticator()
        key = _stored(_register(verifier, authenticator))
        impostor = SoftAuthenticator(credential_id=authenticator.credential_id)
        with pytest.raises(WebAuthnRejected):
            _authenticate(verifier, impostor, [key])

    def test_tampered_signature(self, verifier):
        authenticator = SoftAuthenticator()
        key = _stored(_register(verifier, authenticator))
        challenge = new_challenge()
        options = verifier.authentication_options(allow=[key], challenge=challenge)
        response = authenticator.get(options)
        signature = bytearray(unb64url(response["response"]["signature"]))
        signature[-1] ^= 1
        response["response"]["signature"] = b64url(bytes(signature))
        with pytest.raises(WebAuthnRejected):
            verifier.verify_authentication(challenge=challenge, keys=[key], response=response)

    def test_broken_stored_key(self, verifier):
        authenticator = SoftAuthenticator()
        key = _stored(_register(verifier, authenticator))
        broken = WebAuthnKey(**{**key.__dict__, "public_key": b"\x01"})
        with pytest.raises(WebAuthnRejected):
            _authenticate(verifier, authenticator, [broken])
