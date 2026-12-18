"""``WebAuthnVerifier`` mit python-fido2 von Yubico (D11.1, ADR-0015).

Nur dieses Modul importiert ``fido2`` (import-linter). Es baut die Optionen fuer den Browser und
prueft dessen Antworten mit ``Fido2Server``:

- Herkunft: nur genau die erlaubten Origins (``WEB_API_ALLOWED_ORIGINS``), deren Host die RP-ID
  ist; Antworten aus einem fremden Frame (``crossOrigin``, ``topOrigin``) nie.
- Challenge, Hash der RP-ID, Flag „anwesend“, Typ ``webauthn.create`` bzw. ``webauthn.get``,
  Algorithmus (nur ES256 und EdDSA) und Signatur prueft ``fido2``; den Zaehler (MFA-11) prueft
  der Service gegen den Speicher.
- Sicherheitsschluessel, ohne PIN, nicht auffindbar, ohne Attestierung (ADR-0015).

Fehler werden zu ``WebAuthnRejected`` mit einer Art, nie mit Daten aus der Antwort. ``fido2``
schreibt Credential-IDs ins Log (INFO) und warnt mit Daten; sein Logger steht deshalb auf ERROR
(MFA-10).
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from fido2 import cbor
from fido2.cose import CoseKey
from fido2.server import Fido2Server, reject_cross_origin
from fido2.utils import websafe_encode
from fido2.webauthn import (
    Aaguid,
    AttestationConveyancePreference,
    AttestedCredentialData,
    AuthenticationResponse,
    AuthenticatorAttachment,
    AuthenticatorTransport,
    PublicKeyCredentialDescriptor,
    PublicKeyCredentialHint,
    PublicKeyCredentialRpEntity,
    PublicKeyCredentialType,
    PublicKeyCredentialUserEntity,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from ..identity.second_factor import ALGORITHMS, BROWSER_TIMEOUT, matching_origins
from ..identity.second_factor_ports import Assertion, NewKey, WebAuthnRejected

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from ..identity.second_factor_ports import WebAuthnKey

logging.getLogger("fido2").setLevel(logging.ERROR)

TRANSPORTS = frozenset(t.value for t in AuthenticatorTransport)
_MAX_TRANSPORTS = 8
# Groesser kommt von keinem Schluessel; schuetzt vor Antworten, die den Speicher fuellen
MAX_CREDENTIAL_ID = 1023
_UV = UserVerificationRequirement.DISCOURAGED


def _descriptor(key: WebAuthnKey) -> PublicKeyCredentialDescriptor:
    transports = [AuthenticatorTransport(t) for t in key.transports if t in TRANSPORTS]
    return PublicKeyCredentialDescriptor(
        type=PublicKeyCredentialType.PUBLIC_KEY,
        id=key.credential_id,
        transports=transports or None,
    )


def _cose(public_key: bytes) -> CoseKey:
    """Der gespeicherte oeffentliche Schluessel (COSE als CBOR) fuer die Pruefung."""
    decoded = cbor.decode(public_key)
    if not isinstance(decoded, dict):
        msg = "kein COSE-Schluessel"
        raise TypeError(msg)
    return CoseKey.parse(decoded)


def _transports(response: Mapping[str, Any]) -> tuple[str, ...]:
    """Die Transportwege aus der Antwort (``fido2`` liest sie nicht); nur bekannte Werte."""
    inner = response.get("response")
    raw = inner.get("transports") if isinstance(inner, dict) else None
    if not isinstance(raw, list):
        return ()
    known = [t for t in raw if isinstance(t, str) and t in TRANSPORTS]
    return tuple(dict.fromkeys(known))[:_MAX_TRANSPORTS]


class Fido2Verifier:
    """Prueft fuer genau eine RP-ID; ohne passende Origin gibt es ihn nicht (MFA-09)."""

    def __init__(self, *, rp_id: str, rp_name: str, origins: Iterable[str]) -> None:
        self._rp_id = rp_id
        self._origins = matching_origins(rp_id, origins)
        if not self._origins:
            msg = "Keine erlaubte Origin passt zur RP-ID"
            raise ValueError(msg)
        self._server = Fido2Server(
            PublicKeyCredentialRpEntity(id=rp_id, name=rp_name),
            attestation=AttestationConveyancePreference.NONE,
            verify_origin=self._origins.__contains__,
            verify_top_origin=reject_cross_origin,
            timeout=int(BROWSER_TIMEOUT.total_seconds() * 1000),
            allowed_algorithms=ALGORITHMS,
        )

    @property
    def rp_id(self) -> str:
        return self._rp_id

    def registration_options(
        self,
        *,
        user_handle: bytes,
        username: str,
        display_name: str,
        exclude: Sequence[WebAuthnKey],
        challenge: bytes,
    ) -> dict[str, Any]:
        options, _ = self._server.register_begin(
            PublicKeyCredentialUserEntity(id=user_handle, name=username, display_name=display_name),
            credentials=[_descriptor(k) for k in exclude],
            resident_key_requirement=ResidentKeyRequirement.DISCOURAGED,
            user_verification=_UV,
            authenticator_attachment=AuthenticatorAttachment.CROSS_PLATFORM,
            challenge=challenge,
            hints=[PublicKeyCredentialHint.SECURITY_KEY],
        )
        return dict(options.public_key)

    def verify_registration(self, *, challenge: bytes, response: Mapping[str, Any]) -> NewKey:
        state = {
            "challenge": websafe_encode(challenge),
            "user_verification": _UV,
            "allowed_algorithms": list(ALGORITHMS),
        }
        try:
            auth_data = self._server.register_complete(state, dict(response))
        except Exception as exc:  # Bibliothek, CBOR, Base64: alles ist eine ungueltige Antwort
            raise WebAuthnRejected("registration_invalid") from exc
        data = auth_data.credential_data
        if data is None or not 0 < len(data.credential_id) <= MAX_CREDENTIAL_ID:
            raise WebAuthnRejected("registration_invalid")
        aaguid = None if data.aaguid == Aaguid.NONE else str(data.aaguid)
        return NewKey(
            credential_id=bytes(data.credential_id),
            public_key=cbor.encode(dict(data.public_key)),
            algorithm=int(data.public_key[3]),
            sign_count=int(auth_data.counter),
            aaguid=aaguid,
            transports=_transports(response),
        )

    def authentication_options(
        self, *, allow: Sequence[WebAuthnKey], challenge: bytes
    ) -> dict[str, Any]:
        options, _ = self._server.authenticate_begin(
            [_descriptor(k) for k in allow],
            user_verification=_UV,
            challenge=challenge,
            hints=[PublicKeyCredentialHint.SECURITY_KEY],
        )
        return dict(options.public_key)

    def verify_authentication(
        self, *, challenge: bytes, keys: Sequence[WebAuthnKey], response: Mapping[str, Any]
    ) -> Assertion:
        state = {"challenge": websafe_encode(challenge), "user_verification": _UV}
        try:
            credentials = [
                AttestedCredentialData.create(Aaguid.NONE, k.credential_id, _cose(k.public_key))
                for k in keys
                if not k.revoked
            ]
            parsed = AuthenticationResponse.from_dict(dict(response))
            self._server.authenticate_complete(state, credentials, parsed)
        except Exception as exc:  # falsche Signatur, fremder Schluessel, kaputte Antwort
            raise WebAuthnRejected("assertion_invalid") from exc
        return Assertion(
            credential_id=bytes(parsed.raw_id),
            sign_count=int(parsed.response.authenticator_data.counter),
        )
