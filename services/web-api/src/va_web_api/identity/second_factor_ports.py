"""Ports des zweiten Faktors (D11.1, ADR-0015): Speicher und Pruefer fuer WebAuthn.

- ``SecondFactorStore``: Schluessel, Challenges, Wiederherstellungscodes, Bestaetigungen und das
  Pruefprotokoll im Schema ``identity``. Umgesetzt von ``MemorySecondFactorStore`` (Tests) und
  ``PostgresSecondFactorStore``; dieselben Tests pruefen beide. Nur anfuegen: Ein Widerruf, eine
  Nutzung, eine Bezeichnung ist eine neue Zeile.
- ``WebAuthnVerifier``: baut die Optionen fuer den Browser und prueft dessen Antworten. Umgesetzt
  von ``Fido2Verifier`` (``va_web_api.adapters.webauthn``); Domaene und Service kennen die
  Bibliothek nicht.

Alle Zeitpunkte kommen vom Aufrufer. Getrennt von ``ports.py``, damit der zweite Faktor die
Anmeldung nur dort beruehrt, wo er sie braucht.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from .second_factor import MAX_ACTIVE_KEYS

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import datetime


class CredentialExists(Exception):
    """Diese Credential-ID ist schon registriert, bei welchem Konto auch immer."""


class UnknownKey(LookupError):
    """Diesen Schluessel gibt es nicht."""


class LastKey(Exception):
    """Der letzte aktive Schluessel bleibt (``revoke_key(..., keep_last=True)``)."""


class CodeExists(ValueError):
    """Ein Code des neuen Satzes ist schon vergeben (in diesem oder einem frueheren Satz)."""


class TooManyKeys(Exception):
    """Das Konto hat schon ``MAX_ACTIVE_KEYS`` aktive Schluessel."""


class WebAuthnRejected(Exception):
    """Der Pruefer lehnt eine Antwort des Browsers ab. ``reason`` nennt nur die Art, nie Daten aus
    der Antwort: Er darf ins Log."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class WebAuthnKey:
    """Ein registrierter Schluessel mit seinem Zustand."""

    id: int
    user_id: int
    credential_id: bytes
    public_key: bytes  # COSE, wie vom Schluessel geliefert
    algorithm: int
    transports: tuple[str, ...]
    aaguid: str | None  # nur zur Anzeige
    label: str  # juengste Bezeichnung
    created_at: datetime
    sign_count: int  # hoechster gesehener Zaehler (Registrierung und Anmeldungen)
    last_used_at: datetime | None
    revoked: bool


@dataclass(frozen=True)
class ChallengeRecord:
    id: int
    purpose: str  # CHALLENGE_PURPOSES
    user_id: int
    binding_hash: str  # SHA-256 des Tickets (login) oder der Sitzung (register, confirm)
    challenge: bytes
    expires_at: datetime
    created_at: datetime
    used: bool


@dataclass(frozen=True)
class Verification:
    """Womit eine Sitzung zuletzt bestaetigt wurde (Anmeldung oder frische Bestaetigung)."""

    method: str  # VERIFY_METHODS
    key_id: int | None
    at: datetime


@dataclass(frozen=True)
class SecondFactorEventRecord:
    id: int
    user_id: int
    action: str  # EVENT_ACTIONS
    key_id: int | None
    actor_user_id: int | None
    actor_name: str | None  # beim Kommando: ``--by``
    via: str  # EVENT_VIA
    at: datetime


@dataclass(frozen=True)
class EventActor:
    """Wer eine Aenderung macht: das Konto selbst, ein Admin im UI oder das Kommando."""

    via: str  # EVENT_VIA
    user_id: int | None = None
    name: str | None = None


@dataclass(frozen=True)
class NewKey:
    """Was der Pruefer aus einer gueltigen Registrierung liest."""

    credential_id: bytes
    public_key: bytes
    algorithm: int
    sign_count: int
    aaguid: str | None
    transports: tuple[str, ...]


@dataclass(frozen=True)
class Assertion:
    """Was der Pruefer aus einer gueltigen Anmeldung liest."""

    credential_id: bytes
    sign_count: int


@dataclass(frozen=True)
class ResetResult:
    keys_revoked: int
    codes_revoked: bool
    sessions: list[str]  # Hashes der widerrufenen Sitzungen, fuer den Hub


class SecondFactorStore(Protocol):
    # --- Schluessel ---

    def user_handle(self, user_id: int, *, create: bytes | None, at: datetime) -> bytes | None:
        """Die Kennung des Kontos beim Schluessel; legt ``create`` an, wenn es noch keine gibt
        (einmal je Konto), und gibt die gespeicherte zurueck."""
        ...

    def add_key(
        self,
        user_id: int,
        key: NewKey,
        *,
        label: str,
        actor: EventActor,
        at: datetime,
        max_active: int = MAX_ACTIVE_KEYS,
    ) -> int:
        """Schluessel, erste Bezeichnung und Ereignis ``key_added`` in einer Transaktion, unter
        einer Sperre je Konto; wirft ``CredentialExists`` oder ``TooManyKeys``."""
        ...

    def keys(self, user_id: int, *, include_revoked: bool = False) -> list[WebAuthnKey]:
        """Die Schluessel eines Kontos in der Reihenfolge der Registrierung."""
        ...

    def find_key(self, credential_id: bytes) -> WebAuthnKey | None: ...

    def rename_key(self, key_id: int, label: str, *, actor: EventActor, at: datetime) -> None: ...

    def revoke_key(
        self,
        key_id: int,
        *,
        reason: str,
        actor: EventActor,
        at: datetime,
        action: str,
        keep_last: bool = False,
    ) -> bool:
        """Widerruf und Ereignis ``action``; ``False``, wenn er schon widerrufen war. War es der
        letzte aktive Schluessel, endet auch der Satz Codes (``last_key_removed``). Mit
        ``keep_last`` wirft es ``LastKey``, statt den letzten aktiven zu widerrufen (unter der
        Sperre des Kontos, auch bei gleichzeitigen Anfragen)."""
        ...

    def record_assertion(
        self, key_id: int, *, sign_count: int, purpose: str, at: datetime
    ) -> None: ...

    # --- Challenges ---

    def add_challenge(
        self,
        *,
        purpose: str,
        user_id: int,
        binding_hash: str,
        challenge: bytes,
        expires_at: datetime,
        at: datetime,
    ) -> int: ...

    def challenge(self, challenge_id: int) -> ChallengeRecord | None: ...

    def use_challenge(self, challenge_id: int, *, ok: bool, at: datetime) -> bool:
        """Verbraucht die Challenge; ``False``, wenn sie schon verbraucht war (auch bei
        gleichzeitigen Anfragen genau einmal ``True``)."""
        ...

    def count_challenges(
        self, user_id: int, *, since: datetime, purposes: Sequence[str] | None = None
    ) -> int:
        """Challenges des Kontos seit ``since``, auf Wunsch nur dieser Zwecke."""
        ...

    # --- Wiederherstellungscodes ---

    def replace_recovery_codes(
        self, user_id: int, code_hashes: Sequence[str], *, actor: EventActor, at: datetime
    ) -> int:
        """Neuer Satz: der alte endet (``replaced``), Codes und Ereignis in einer Transaktion."""
        ...

    def recovery_codes_left(self, user_id: int) -> int:
        """Unbenutzte Codes im gueltigen Satz; 0 ohne Satz."""
        ...

    def recovery_code_usable(self, user_id: int, code_hash: str) -> bool:
        """Steht der Code unbenutzt im gueltigen Satz? Verbraucht nichts."""
        ...

    def use_recovery_code(self, user_id: int, code_hash: str, *, at: datetime) -> bool:
        """Verbraucht den Code im gueltigen Satz und schreibt ``recovery_code_used``; ``False``,
        wenn es ihn dort nicht gibt oder er schon benutzt wurde."""
        ...

    # --- Sitzungen und Protokoll ---

    def add_verification(
        self, id_hash: str, *, method: str, key_id: int | None, at: datetime
    ) -> None: ...

    def last_verification(self, id_hash: str) -> Verification | None: ...

    def session_methods(self, id_hashes: Sequence[str]) -> dict[str, str]:
        """Je Sitzung die Methode ihrer ersten Bestaetigung, also der Anmeldung (D11.2)."""
        ...

    def record_event(
        self, user_id: int, *, action: str, key_id: int | None, actor: EventActor, at: datetime
    ) -> None: ...

    def events(self, user_id: int, *, limit: int = 50) -> list[SecondFactorEventRecord]:
        """Die juengsten Ereignisse zuerst."""
        ...

    def reset(self, user_id: int, *, actor: EventActor, at: datetime) -> ResetResult:
        """MFA-07: alle Schluessel und den Satz Codes widerrufen, alle Sitzungen beenden, Ereignis
        ``reset``; alles in einer Transaktion."""
        ...

    def export(self, user_id: int) -> dict[str, list[dict[str, Any]]]:
        """Die Zeilen des Kontos ohne oeffentliche Schluessel, Credential-IDs, Hashes und
        Challenges (MFA-10)."""
        ...


class WebAuthnVerifier(Protocol):
    @property
    def rp_id(self) -> str: ...

    def registration_options(
        self,
        *,
        user_handle: bytes,
        username: str,
        display_name: str,
        exclude: Sequence[WebAuthnKey],
        challenge: bytes,
    ) -> dict[str, Any]:
        """``publicKey`` fuer ``navigator.credentials.create`` als JSON (Base64url)."""
        ...

    def verify_registration(self, *, challenge: bytes, response: Mapping[str, Any]) -> NewKey:
        """Wirft ``WebAuthnRejected``."""
        ...

    def authentication_options(
        self, *, allow: Sequence[WebAuthnKey], challenge: bytes
    ) -> dict[str, Any]:
        """``publicKey`` fuer ``navigator.credentials.get`` als JSON (Base64url)."""
        ...

    def verify_authentication(
        self, *, challenge: bytes, keys: Sequence[WebAuthnKey], response: Mapping[str, Any]
    ) -> Assertion:
        """Nur gegen ``keys`` (aktive Schluessel dieses Kontos); wirft ``WebAuthnRejected``."""
        ...
