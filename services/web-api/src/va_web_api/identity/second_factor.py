"""Fachregeln des zweiten Faktors (D11.1, ADR-0015, docs/architecture/depot/zweiter-faktor.md).

Rein, ohne Ein-/Ausgabe und ohne Bibliothek fuer WebAuthn: Die Pruefung der Antworten des
Schluessels macht der Adapter ``va_web_api.adapters.webauthn`` hinter dem Port
``WebAuthnVerifier``. Hier stehen Pflicht je Rolle, Grenzen, Fristen, die Wiederherstellungscodes
und die Regel fuer den Signaturzaehler.

- Schluessel (MFA-01): WebAuthn mit Sicherheitsschluessel, hoechstens ``MAX_ACTIVE_KEYS`` aktive
  je Konto, aktiv heisst ohne Widerruf.
- Codes (MFA-04): zehn je Satz, je 16 Zeichen Base32 (80 Bit), angezeigt als
  ``XXXX-XXXX-XXXX-XXXX``. Sie entstehen im Browser; der Server speichert nur ihren SHA-256. Beim
  Anmelden zaehlen Bindestriche, Leerzeichen und Gross- oder Kleinschreibung nicht.
- Zaehler (MFA-11): Meldet ein Schluessel einen Zaehler ueber 0, der nicht groesser ist als der
  hoechste bisher gesehene, gilt er als moeglicherweise kopiert.
"""

from __future__ import annotations

import hashlib
import ipaddress
import re
import secrets
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Literal, get_args
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence
    from datetime import datetime

SecondFactorMode = Literal["optional", "admins", "all"]
MODES: tuple[str, ...] = get_args(SecondFactorMode)

# Wofuer eine Challenge gilt: Anmeldung (am Ticket), Registrieren und Bestaetigen (an der Sitzung)
CHALLENGE_PURPOSES = ("login", "register", "confirm")
ASSERTION_PURPOSES = ("login", "confirm")
KEY_REVOKE_REASONS = ("user", "admin", "cli", "clone_suspected")
CODE_SET_REVOKE_REASONS = ("replaced", "last_key_removed", "admin", "cli")
VERIFY_METHODS = ("password", "webauthn", "recovery_code")
EVENT_ACTIONS = (
    "key_added",
    "key_renamed",
    "key_revoked",
    "recovery_codes_created",
    "recovery_code_used",
    "reset",
    "sign_count_regression",
)
EVENT_VIA = ("self", "admin", "cli")

MAX_ACTIVE_KEYS = 10
LABEL_MAX_LENGTH = 64
TICKET_VALIDITY = timedelta(minutes=5)
CHALLENGE_VALIDITY = timedelta(minutes=5)
CHALLENGE_LIMIT = 20  # je Konto und CHALLENGE_LIMIT_WINDOW (429)
CHALLENGE_LIMIT_WINDOW = timedelta(hours=1)
CONFIRM_WINDOW = timedelta(minutes=10)
BROWSER_TIMEOUT = timedelta(seconds=120)
# Nur ES256 und EdDSA: Was YubiKeys koennen, ohne RSA-Schluessel mit ihrem Platzbedarf
ALGORITHMS = (-7, -8)

RECOVERY_CODE_COUNT = 10
RECOVERY_CODE_LENGTH = 16
RECOVERY_CODE_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"  # Base32 nach RFC 4648
_CODE_PATTERN = re.compile(rf"[{RECOVERY_CODE_ALPHABET}]{{{RECOVERY_CODE_LENGTH}}}")
_CODE_SEPARATORS = re.compile(r"[\s-]+")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
# Ein Domainname aus Labels mit Buchstaben, Ziffern und Bindestrich, klein geschrieben
_RP_ID = re.compile(
    r"(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*"
)


class InvalidLabel(ValueError):
    """Die Bezeichnung eines Schluessels ist leer, zu lang oder enthaelt Steuerzeichen."""


@dataclass(frozen=True)
class SecondFactorPolicy:
    """Wer einen zweiten Faktor braucht (MFA-03): ``optional`` niemand, ``admins`` die Admins,
    ``all`` jedes Konto. Ohne RP-ID gibt es keinen zweiten Faktor; eine Pflicht ohne RP-ID
    verhindert den Start des web-api (MFA-09, ``WebApiSettings``)."""

    mode: SecondFactorMode = "optional"
    rp_id: str | None = None

    @property
    def enabled(self) -> bool:
        return bool(self.rp_id)

    def required(self, role: str) -> bool:
        if not self.enabled:
            return False
        return self.mode == "all" or (self.mode == "admins" and role == "admin")

    def needs_enrollment(self, *, role: str, active_keys: int) -> bool:
        """Das Konto braucht einen Schluessel und hat noch keinen: „Einrichtung noetig“."""
        return self.required(role) and active_keys == 0


def rp_id_problem(rp_id: str) -> str | None:
    """Warum ``rp_id`` keine RP-ID ist, oder ``None``: nur ein Domainname in Kleinbuchstaben, ohne
    Schema, Port und Pfad, nie eine IP-Adresse (WebAuthn verlangt eine Domain)."""
    try:
        ipaddress.ip_address(rp_id.strip("[]"))
    except ValueError:
        pass
    else:
        return "eine IP-Adresse; noetig ist der Name, unter dem das UI erreichbar ist"
    # Die letzte Stelle nur aus Ziffern ist keine Domain, sondern eine verkuerzte IP-Adresse
    if not _RP_ID.fullmatch(rp_id) or rp_id.rsplit(".", 1)[-1].isdigit():
        return "kein Domainname (klein geschrieben, ohne Schema, Port und Pfad)"
    return None


def origin_problem(origin: str) -> str | None:
    """Warum der Browser ``origin`` so nie schickt, oder ``None``: ohne Pfad, ohne den
    Standard-Port (443, 80), HTTPS ausser fuer ``localhost`` (sonst kein sicherer Kontext)."""
    parts = urlsplit(origin)
    if parts.path or parts.query or parts.fragment:
        return "mit Pfad"
    try:
        port = parts.port
    except ValueError:
        return "mit ungueltigem Port"
    if (parts.scheme, port) in {("https", 443), ("http", 80)}:
        return "mit dem Standard-Port (der Browser laesst ihn weg)"
    if parts.scheme != "https" and parts.hostname != "localhost":
        return "ohne HTTPS (Schluessel gehen nur ueber HTTPS oder localhost)"
    return None


def matching_origins(rp_id: str, origins: Iterable[str]) -> frozenset[str]:
    """Die erlaubten Origins, deren Host genau die RP-ID ist (MFA-09). Nur diese nimmt die
    Pruefung der Antworten an; eine Subdomain oder ein anderer Name genuegt nicht."""
    return frozenset(o for o in origins if urlsplit(o).hostname == rp_id)


def clean_label(raw: str) -> str:
    """Die Bezeichnung eines Schluessels ohne Rand; wirft ``InvalidLabel``."""
    label = raw.strip()
    if not label or len(label) > LABEL_MAX_LENGTH or _CONTROL.search(label):
        msg = f"Bezeichnung: 1 bis {LABEL_MAX_LENGTH} Zeichen, ohne Steuerzeichen"
        raise InvalidLabel(msg)
    return label


def normalize_recovery_code(raw: str) -> str | None:
    """Der Code ohne Bindestriche und Leerzeichen, gross geschrieben; ``None``, wenn er nicht
    das Format hat. So passt ein Code aus der CSV-Datei auch ohne Bindestriche."""
    code = _CODE_SEPARATORS.sub("", raw).upper()
    return code if _CODE_PATTERN.fullmatch(code) else None


def format_recovery_code(code: str) -> str:
    """Anzeige in Vierergruppen: ``XXXX-XXXX-XXXX-XXXX``."""
    return "-".join(code[i : i + 4] for i in range(0, len(code), 4))


def recovery_code_hash(code: str) -> str:
    """Was der Server von einem (normierten) Code speichert."""
    return hashlib.sha256(code.encode("ascii")).hexdigest()


def new_recovery_codes(count: int = RECOVERY_CODE_COUNT) -> list[str]:
    """Zehn verschiedene Codes; im Betrieb entstehen sie im Browser, hier fuer Tests und
    Werkzeuge."""
    codes: set[str] = set()
    while len(codes) < count:
        codes.add(
            "".join(secrets.choice(RECOVERY_CODE_ALPHABET) for _ in range(RECOVERY_CODE_LENGTH))
        )
    return sorted(codes)


def recovery_code_set_problems(codes: Sequence[str]) -> list[str]:
    """Was gegen einen neuen Satz spricht; leer, wenn er gilt. Die Codes kommen normiert."""
    problems: list[str] = []
    if len(codes) != RECOVERY_CODE_COUNT:
        problems.append(f"genau {RECOVERY_CODE_COUNT} Codes")
    if any(normalize_recovery_code(code) != code for code in codes):
        problems.append(f"je {RECOVERY_CODE_LENGTH} Zeichen aus A-Z und 2-7")
    if len(set(codes)) != len(codes):
        problems.append("jeder Code nur einmal")
    return problems


def new_user_handle() -> bytes:
    """Kennung des Kontos beim Schluessel (``user.id`` in WebAuthn): zufaellig, ohne Bezug zur
    Nutzer-ID oder zum Namen."""
    return secrets.token_bytes(32)


def new_challenge() -> bytes:
    return secrets.token_bytes(32)


def sign_count_regressed(previous: int, current: int) -> bool:
    """MFA-11: Ein Zaehler ueber 0, der nicht groesser ist als der hoechste bisher gesehene.
    Schluessel ohne Zaehler melden immer 0; das ist kein Rueckschritt."""
    return current > 0 and current <= previous


def verification_fresh(verified_at: datetime | None, now: datetime) -> bool:
    """Die frische Bestaetigung (MFA-05) gilt ``CONFIRM_WINDOW`` lang."""
    return verified_at is not None and now - verified_at < CONFIRM_WINDOW
