"""Bankverbindungen (D9.1, BANK-08, docs/architecture/depot/bankanbindung.md#datenmodell-schema-bank).

Eine Verbindung gehoert einem Nutzer: Quelle (``dkb-fints``, …), Anmeldename bei der Bank und ein
Name, den der Nutzer ihr gibt. Sie ist aktiv oder beendet; eine beendete bleibt beendet. Ihre
Konten kennt depot-gateway erst nach einem Abruf (D9.3), nur maskiert und als HMAC der Nummer.

Reine Daten und Fehler, ohne Datenbank. Der Anmeldename steht in keiner Meldung dieser Fehler.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime

    from va_contracts.bank import AccountKind, ConnectionStatus, SyncFailReason, SyncState

# Aktive Verbindungen je Nutzer; mehr braucht niemand, und jede kann einen Abruf mit PIN starten
MAX_ACTIVE = 20


@dataclass(frozen=True)
class Connection:
    id: int
    owner_user_id: int
    source: str
    login_name: str
    label: str
    status: ConnectionStatus
    created_at: datetime
    status_at: datetime

    @property
    def ended(self) -> bool:
        return self.status == "ended"


@dataclass(frozen=True)
class Account:
    """Ein Konto, nur maskiert (``…4711``); ``account_key`` bleibt in depot-gateway."""

    id: int
    connection_id: int
    masked: str
    kind: AccountKind
    first_seen_at: datetime


@dataclass(frozen=True)
class Label:
    label: str
    at: datetime


@dataclass(frozen=True)
class StatusChange:
    status: ConnectionStatus
    at: datetime


@dataclass(frozen=True)
class SyncEvent:
    """D9.3a: ein Zustand eines Abrufs, ohne Geheimnisse."""

    state: SyncState
    reason: SyncFailReason | None
    at: datetime


@dataclass(frozen=True)
class SyncLog:
    """D9.3a: ein Abruf mit seinen Zustaenden, aelteste zuerst."""

    sync_id: str
    started_at: datetime
    events: tuple[SyncEvent, ...] = ()


@dataclass(frozen=True)
class ConnectionHistory:
    """Eine Verbindung mit allen Namen, Status und Konten, seit D9.3a mit ihren Abrufen, aelteste
    zuerst (Datenexport)."""

    connection: Connection
    labels: tuple[Label, ...]
    statuses: tuple[StatusChange, ...]
    accounts: tuple[Account, ...]
    syncs: tuple[SyncLog, ...] = ()


class ConnectionNotFound(LookupError):
    """Keine Verbindung dieses Nutzers; eine fremde sieht genauso aus."""


class ConnectionEnded(Exception):
    """Eine beendete Verbindung aendert sich nicht mehr."""


class DuplicateConnection(Exception):
    """Fuer diesen Anmeldenamen besteht bei dieser Bank schon eine aktive Verbindung."""


class ConnectionRejected(ValueError):
    """Die Verbindung laesst sich nicht anlegen; die Meldung ist der Grund fuer den Nutzer."""


class TooManySyncs(Exception):
    """D9.3a: zu viele Abrufe dieser Verbindung in der letzten Stunde (falsche PINs sperren den
    Zugang bei der Bank)."""


def same_login(a: str, b: str) -> bool:
    """Zwei Anmeldenamen sind derselbe, wenn sie sich nur in Gross- und Kleinschreibung
    unterscheiden: Zwei Verbindungen auf einen Zugang verdoppelten die Abrufe mit PIN."""
    return a.casefold() == b.casefold()
