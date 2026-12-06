"""Zustand einer Bankverbindung verschlüsselt (D9.2, bankanbindung.md, Dienst depot-gateway).

Der Zustand von python-fints (System-ID, Bankparameter, gewähltes TAN-Verfahren) ist ohne PIN
nutzlos und enthält keine Konten. Gespeichert wird er trotzdem nur verschlüsselt: Fernet
(AES-128-CBC mit HMAC-SHA256, ``cryptography``) mit ``DEPOT_GATEWAY_STATE_KEY``.

Verschlüsselt sieht er so aus: ``<key_id>.<Fernet-Token>``. Die ``key_id`` ist aus dem Schlüssel
abgeleitet (HMAC, verrät ihn nicht) und sagt, mit welchem Schlüssel er verschlüsselt ist. Mit
einem anderen Schlüssel, verändert oder kaputt ist er nicht lesbar (``StateUnreadable``); der
Abruf beginnt dann ohne ihn, die Bank vergibt eine neue System-ID.

Seit D9.3a leitet derselbe Schlüssel auch den der Konten ab (``account_keys``).

Einen Schlüssel erzeugt
``python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"``.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac

from cryptography.fernet import Fernet, InvalidToken

from va_depot_gateway.domain.accounts import AccountKeys

__all__ = ["StateCipher", "StateUnreadable", "valid_state_key"]

KEY_BYTES = 32
KEY_ID_LENGTH = 16
_SEPARATOR = b"."


class StateUnreadable(ValueError):
    """Der Zustand ist mit diesem Schlüssel nicht lesbar."""


def valid_state_key(key: str) -> bool:
    """Ein Fernet-Schlüssel: 32 Byte, Base64 für URLs."""
    try:
        return len(base64.urlsafe_b64decode(key.encode("ascii"))) == KEY_BYTES
    except binascii.Error, UnicodeEncodeError, ValueError:
        return False


class StateCipher:
    """Ver- und entschlüsselt den Zustand; ``key_id`` kennzeichnet den Schlüssel."""

    __slots__ = ("_accounts", "_fernet", "key_id")

    def __init__(self, key: str) -> None:
        if not valid_state_key(key):
            msg = "Schlüssel für den Zustand ungültig (Fernet, 32 Byte Base64)"
            raise ValueError(msg)
        raw = key.encode("ascii")
        self._fernet = Fernet(raw)
        self.key_id = hmac.new(raw, b"va-depot-gateway/state", hashlib.sha256).hexdigest()[
            :KEY_ID_LENGTH
        ]
        self._accounts = hmac.new(raw, b"va-depot-gateway/account", hashlib.sha256).digest()

    def seal(self, state: bytes) -> bytes:
        return self.key_id.encode("ascii") + _SEPARATOR + self._fernet.encrypt(state)

    def open(self, sealed: bytes) -> bytes:
        key_id, separator, token = sealed.partition(_SEPARATOR)
        if not separator or key_id != self.key_id.encode("ascii"):
            raise StateUnreadable
        try:
            return self._fernet.decrypt(token)
        except InvalidToken:
            raise StateUnreadable from None

    def account_keys(self) -> AccountKeys:
        """D9.3a: Schlüssel der Konten, aus demselben Schlüssel abgeleitet (HMAC, ein eigener
        Zweck). Ein neuer Schlüssel ergibt neue Konten; die Depots werden neu verknüpft."""
        return AccountKeys(self._accounts)

    @staticmethod
    def key_id_of(sealed: bytes) -> str | None:
        """Mit welchem Schlüssel ``sealed`` verschlüsselt ist, ohne ihn zu öffnen."""
        key_id, separator, _ = sealed.partition(_SEPARATOR)
        if not separator or len(key_id) != KEY_ID_LENGTH:
            return None
        try:
            text = key_id.decode("ascii")
        except UnicodeDecodeError:
            return None
        return text if all(ch in "0123456789abcdef" for ch in text) else None

    def __repr__(self) -> str:
        return f"StateCipher(key_id={self.key_id})"
