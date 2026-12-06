"""Konto- und Depotnummern nur maskiert (BANK-03): ``…`` und die letzten vier Zeichen.

Seit D9.3a der Schluessel eines Kontos (``AccountKeys``): ein HMAC-SHA256 der Nummer. Er
erkennt ein Konto beim naechsten Abruf wieder, ohne dass die Nummer gespeichert wird.
"""

from __future__ import annotations

import hashlib
import hmac

ELLIPSIS = "…"
VISIBLE = 4
MIN_KEY_BYTES = 32


def _plain(number: str) -> str:
    return "".join(ch for ch in number if ch.isascii() and ch.isalnum())


def mask_account(number: str) -> str:
    """``DE12 5001 0517 0648 4898 90`` → ``…9890``. Leerzeichen und Trenner zaehlen nicht."""
    return ELLIPSIS + _plain(number)[-VISIBLE:]


class AccountKeys:
    """Schluessel der Konten: HMAC-SHA256 der Nummer (ohne Trenner, Gross- und Kleinschreibung
    gleich) mit einem geheimen Schluessel. Ein anderer Schluessel ergibt andere Konten."""

    __slots__ = ("_secret",)

    def __init__(self, secret: bytes) -> None:
        if len(secret) < MIN_KEY_BYTES:
            msg = f"Der Schluessel der Konten braucht mindestens {MIN_KEY_BYTES} Byte"
            raise ValueError(msg)
        self._secret = secret

    def key(self, number: str) -> str:
        plain = _plain(number).upper()
        if not plain:
            msg = "Eine Kontonummer ohne Ziffern und Buchstaben"
            raise ValueError(msg)
        return hmac.new(self._secret, plain.encode("ascii"), hashlib.sha256).hexdigest()

    def __repr__(self) -> str:
        return "AccountKeys(***)"
