"""Nachgebildeter Sicherheitsschluessel fuer die Tests des zweiten Faktors (D11.1).

``SoftAuthenticator`` antwortet wie ein Browser mit YubiKey auf ``navigator.credentials.create``
und ``.get``: Er erzeugt einen Schluessel (P-256 fuer ES256 oder Ed25519 fuer EdDSA), baut
``authenticatorData`` mit Flags und Zaehler, ``attestationObject`` im Format ``none`` und
``clientDataJSON``, signiert und gibt alles als JSON mit Base64url zurueck. Jede Abweichung, die
ein Angreifer oder ein kaputter Browser erzeugen koennte, laesst sich je Aufruf einstellen.
"""

from __future__ import annotations

import hashlib
import os
from base64 import urlsafe_b64decode, urlsafe_b64encode
from typing import Any

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
from fido2.cose import CoseKey
from fido2.webauthn import (
    AttestationObject,
    AttestedCredentialData,
    AuthenticatorData,
    CollectedClientData,
)

ORIGIN = "http://localhost:8080"
RP_ID = "localhost"
FLAG = AuthenticatorData.FLAG
YUBIKEY_AAGUID = bytes.fromhex("ee882879721c491397753dfcce97072a")  # YubiKey 5 (NFC)


def b64url(data: bytes) -> str:
    return urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64url(text: str) -> bytes:
    return urlsafe_b64decode(text + "=" * (-len(text) % 4))


class SoftAuthenticator:
    """Ein Schluessel mit einem Credential; ``counter`` zaehlt je Signatur um ``step`` hoch
    (0 heisst: Zaehler wird nicht gefuehrt, wie bei manchen Schluesseln)."""

    def __init__(
        self,
        *,
        algorithm: int = -7,
        origin: str = ORIGIN,
        rp_id: str = RP_ID,
        counter: int = 0,
        step: int = 1,
        aaguid: bytes = YUBIKEY_AAGUID,
        credential_id: bytes | None = None,
    ) -> None:
        self.algorithm = algorithm
        self.origin = origin
        self.rp_id = rp_id
        self.counter = counter
        self.step = step
        self.aaguid = aaguid
        self.credential_id = credential_id or os.urandom(16)
        if algorithm == -7:
            self._private: Any = ec.generate_private_key(ec.SECP256R1())
        elif algorithm == -35:  # ES384: nicht erlaubt, fuer die Gegenprobe
            self._private = ec.generate_private_key(ec.SECP384R1())
        elif algorithm == -8:
            self._private = ed25519.Ed25519PrivateKey.generate()
        else:
            msg = f"Algorithmus {algorithm} kennt der nachgebildete Schluessel nicht"
            raise ValueError(msg)

    @property
    def cose(self) -> CoseKey:
        return CoseKey.for_alg(self.algorithm).from_cryptography_key(self._private.public_key())

    def _sign(self, data: bytes) -> bytes:
        if self.algorithm == -7:
            return self._private.sign(data, ec.ECDSA(hashes.SHA256()))
        if self.algorithm == -35:
            return self._private.sign(data, ec.ECDSA(hashes.SHA384()))
        return self._private.sign(data)

    def _next_counter(self) -> int:
        if self.step:
            self.counter += self.step
        return self.counter

    def _client_data(
        self,
        kind: str,
        options: dict[str, Any],
        *,
        origin: str | None,
        challenge: bytes | None,
        cross_origin: bool,
        top_origin: str | None,
    ) -> bytes:
        return bytes(
            CollectedClientData.create(
                type=kind,
                challenge=challenge if challenge is not None else unb64url(options["challenge"]),
                origin=origin or self.origin,
                cross_origin=cross_origin,
                top_origin=top_origin,
            )
        )

    def create(
        self,
        options: dict[str, Any],
        *,
        origin: str | None = None,
        rp_id: str | None = None,
        kind: str = "webauthn.create",
        challenge: bytes | None = None,
        present: bool = True,
        cross_origin: bool = False,
        top_origin: str | None = None,
        fmt: str = "none",
        transports: list[str] | None = None,
    ) -> dict[str, Any]:
        """Antwort auf ``navigator.credentials.create({publicKey: options})``."""
        flags = FLAG.AT | (FLAG.UP if present else FLAG(0))
        auth_data = AuthenticatorData.create(
            hashlib.sha256((rp_id or self.rp_id).encode()).digest(),
            flags,
            self.counter,
            bytes(AttestedCredentialData.create(self.aaguid, self.credential_id, self.cose)),
        )
        client_data = self._client_data(
            kind,
            options,
            origin=origin,
            challenge=challenge,
            cross_origin=cross_origin,
            top_origin=top_origin,
        )
        attestation = AttestationObject.create(fmt, auth_data, {})
        return {
            "id": b64url(self.credential_id),
            "rawId": b64url(self.credential_id),
            "type": "public-key",
            "authenticatorAttachment": "cross-platform",
            "clientExtensionResults": {},
            "response": {
                "clientDataJSON": b64url(client_data),
                "attestationObject": b64url(bytes(attestation)),
                "transports": ["usb", "nfc"] if transports is None else transports,
            },
        }

    def get(
        self,
        options: dict[str, Any],
        *,
        origin: str | None = None,
        rp_id: str | None = None,
        kind: str = "webauthn.get",
        challenge: bytes | None = None,
        present: bool = True,
        cross_origin: bool = False,
        top_origin: str | None = None,
        counter: int | None = None,
    ) -> dict[str, Any]:
        """Antwort auf ``navigator.credentials.get({publicKey: options})``."""
        auth_data = bytes(
            AuthenticatorData.create(
                hashlib.sha256((rp_id or self.rp_id).encode()).digest(),
                FLAG.UP if present else FLAG(0),
                self._next_counter() if counter is None else counter,
            )
        )
        client_data = self._client_data(
            kind,
            options,
            origin=origin,
            challenge=challenge,
            cross_origin=cross_origin,
            top_origin=top_origin,
        )
        signature = self._sign(auth_data + hashlib.sha256(client_data).digest())
        return {
            "id": b64url(self.credential_id),
            "rawId": b64url(self.credential_id),
            "type": "public-key",
            "authenticatorAttachment": "cross-platform",
            "clientExtensionResults": {},
            "response": {
                "clientDataJSON": b64url(client_data),
                "authenticatorData": b64url(auth_data),
                "signature": b64url(signature),
            },
        }
