"""Signierte Anfragen (D8.3, ADR-0014, depot/bankanbindung.md): HMAC-SHA256 ueber Subject,
Zeitpunkt, Nonce und Inhalt.

NATS prueft nicht, wer eine Anfrage schickt: Ein Dienst kann JetStream eine Nachricht an ein
beliebiges Subject zustellen lassen (Push-Consumer mit ``deliver_subject``, offen aus D1.5). Ein
Dienst, der nur dem web-api antworten darf (depot-gateway), nimmt deshalb nur Anfragen mit
gueltiger Signatur an. Den Schluessel haben nur Absender und Empfaenger.

- Die Signatur steht in den Headern der Nachricht (``SIGNATURE``, ``SIGNED_AT`` in Millisekunden,
  ``NONCE``), der Inhalt bleibt unveraendert.
- Hoechstens ``MAX_AGE`` Sekunden alt, auch nicht aus der Zukunft; jede Nonce gilt einmal. Eine
  Nonce merkt sich der Empfaenger nur nach gueltiger Signatur und nur bis zum Ende des Fensters,
  danach faengt schon der Zeitpunkt die Wiederholung.
- ``verify`` wirft nie: Fehlt etwas oder passt etwas nicht, ist das Ergebnis ``False``.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import threading
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

SIGNATURE = "Va-Signature"
SIGNED_AT = "Va-Signed-At"
NONCE = "Va-Nonce"
MAX_AGE = 60.0  # Sekunden, in beide Richtungen
MIN_KEY_LENGTH = 32

_DOMAIN = b"va-rpc-v1"  # eine Signatur fuer etwas anderes passt nie
_MILLIS = re.compile(r"[0-9]{1,15}")
_NONCE = re.compile(r"[0-9a-f]{32}")
_MAC = re.compile(r"[0-9a-f]{64}")


class RpcKey:
    """Der gemeinsame Schluessel: ``sign`` beim Absender, ``verify`` beim Empfaenger.

    Zeigt sich nie (``repr``), laesst sich nicht kopieren oder speichern wie ``Secret`` in
    depot-gateway; die Nonces haelt jede Instanz fuer sich.
    """

    __slots__ = ("_clock", "_key", "_lock", "_max_age", "_seen")

    def __init__(
        self, secret: str, *, max_age: float = MAX_AGE, clock: Callable[[], float] = time.time
    ) -> None:
        if len(secret) < MIN_KEY_LENGTH:
            msg = f"Der Schluessel braucht mindestens {MIN_KEY_LENGTH} Zeichen"
            raise ValueError(msg)
        self._key = secret.encode()
        self._max_age = max_age
        self._clock = clock
        self._lock = threading.Lock()
        self._seen: dict[str, float] = {}  # Nonce -> Ende ihres Fensters

    def __repr__(self) -> str:
        return "RpcKey(***)"

    def __reduce__(self) -> tuple[object, ...]:
        msg = "Ein RpcKey wird nicht gespeichert"
        raise TypeError(msg)

    def __copy__(self) -> RpcKey:
        msg = "Ein RpcKey wird nicht kopiert"
        raise TypeError(msg)

    def __deepcopy__(self, memo: object) -> RpcKey:
        return self.__copy__()

    @property
    def remembered(self) -> int:
        """Wie viele Nonces der Empfaenger gerade kennt (fuer Tests und Diagnose)."""
        with self._lock:
            return len(self._seen)

    def sign(self, subject: str, payload: bytes) -> dict[str, str]:
        """Die Header einer Anfrage an ``subject`` mit genau diesem Inhalt."""
        signed_at = str(int(self._clock() * 1000))
        nonce = secrets.token_hex(16)
        return {
            SIGNED_AT: signed_at,
            NONCE: nonce,
            SIGNATURE: self._mac(subject, signed_at, nonce, payload),
        }

    def verify(self, subject: str, payload: bytes, headers: Mapping[str, str] | None) -> bool:
        """``True`` nur fuer eine gueltige, frische und noch nicht gesehene Signatur."""
        signed = self._authentic(subject, payload, headers)
        if signed is None:
            return False
        sent, nonce = signed
        now = self._clock()
        if abs(now - sent) > self._max_age:
            return False
        with self._lock:
            self._seen = {n: end for n, end in self._seen.items() if end >= now}
            if nonce in self._seen:
                return False
            self._seen[nonce] = sent + self._max_age
        return True

    def _authentic(
        self, subject: str, payload: bytes, headers: Mapping[str, str] | None
    ) -> tuple[float, str] | None:
        """Zeitpunkt (Sekunden) und Nonce, wenn die Signatur zu Subject und Inhalt passt."""
        if not headers:
            return None
        signed_at, nonce, mac = headers.get(SIGNED_AT), headers.get(NONCE), headers.get(SIGNATURE)
        if signed_at is None or nonce is None or mac is None:
            return None
        if not (_MILLIS.fullmatch(signed_at) and _NONCE.fullmatch(nonce) and _MAC.fullmatch(mac)):
            return None
        if not hmac.compare_digest(self._mac(subject, signed_at, nonce, payload), mac):
            return None
        return int(signed_at) / 1000, nonce

    def _mac(self, subject: str, signed_at: str, nonce: str, payload: bytes) -> str:
        head = b"\n".join((_DOMAIN, subject.encode(), signed_at.encode(), nonce.encode()))
        return hmac.new(self._key, head + b"\n" + payload, hashlib.sha256).hexdigest()


__all__ = ["MAX_AGE", "MIN_KEY_LENGTH", "NONCE", "SIGNATURE", "SIGNED_AT", "RpcKey"]
