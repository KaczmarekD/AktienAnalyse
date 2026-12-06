"""Port ``DepotSource`` und die Schritte eines Abrufs (D8.1, depot/bankanbindung.md, Der Port).

Ein Adapter liest Bestaende aus einer Quelle und hat bewusst keine schreibende Operation
(BANK-01): keine Auftraege, keine Ueberweisungen, nichts, was bei der Bank etwas aendert.

Ein Abruf ist eine kleine Zustandsmaschine, die ``SyncRunner`` fuehrt. ``start`` und ``resume``
liefern je einen Schritt: ``HoldingsResult`` (fertig), ``Challenge`` (Freigabe noetig) oder
``SyncFailed``. Ein Datei-Adapter liefert sofort ``HoldingsResult``, eine Bank erst eine
``Challenge``. Den ``SyncHandle`` vergibt der Runner, der Adapter merkt sich daran seinen Dialog.

Keiner der Schritte zeigt in ``repr`` Geheimnisse, Dateiinhalte, Bestaende oder den Zustand der
Verbindung: Sie landen sonst ueber eine Ausnahme oder ein Debug-Log im Protokoll.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol

from va_contracts.bank import HoldingsStatementV1, SourceInfoV1
from va_depot_gateway.domain.secrets import Secret

ChallengeKind = Literal["decoupled", "tan"]  # in der App freigeben, TAN eingeben
FailReason = Literal["auth", "sca_timeout", "unsupported", "bank_error", "parse_error"]


@dataclass(frozen=True, slots=True)
class SyncHandle:
    """Ein Abruf, wie der Adapter ihn sieht: ID und Verbindung (bei Dateien keine)."""

    sync_id: str
    connection_id: int | None = None


@dataclass(frozen=True, slots=True)
class SyncRequest:
    """Was ein Abruf braucht: bei einer Bank Anmeldename, gespeicherter Zustand der Verbindung
    und PIN (nur bei Bedarf), bei einer Datei der Inhalt."""

    login_name: str | None = field(default=None, repr=False)
    pin: Secret | None = field(default=None, repr=False)
    state: bytes | None = field(default=None, repr=False)
    content: bytes | None = field(default=None, repr=False)
    filename: str | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class Challenge:
    """Die Bank verlangt eine Freigabe: in der App (``decoupled``) oder per TAN, bei chipTAN QR
    mit Bild. ``deadline``: Frist laut Bank, falls sie eine nennt. ``number``: die wievielte
    Freigabe des Abrufs (D9.2); wiederholt der Adapter dieselbe (warten auf die App), bleibt sie
    gleich, eine neue Freigabe ist so von der vorigen verschieden und bekommt im SyncRunner eine
    neue Frist."""

    kind: ChallengeKind
    text: str = ""
    image: bytes | None = field(default=None, repr=False)
    deadline: datetime | None = None
    number: int = 1


@dataclass(frozen=True, slots=True)
class ChallengeAnswer:
    """Antwort auf eine ``Challenge``; ohne TAN heisst: in der App freigegeben, bitte pruefen."""

    tan: Secret | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class HoldingsResult:
    """Fertig: die Bestaende je Depot und der neue Zustand der Verbindung (bei FinTS System-ID,
    Bankparameter, TAN-Verfahren)."""

    statements: tuple[HoldingsStatementV1, ...] = field(default=(), repr=False)
    state: bytes | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class SyncFailed:
    """Gescheitert, mit Grund und einem Text ohne Geheimnisse."""

    reason: FailReason
    text: str = ""


SyncStep = Challenge | HoldingsResult | SyncFailed


class DepotSource(Protocol):
    """Liest Depotbestaende aus einer Quelle. Hat bewusst keine schreibenden Methoden.

    ``cancel`` kann waehrend ``start`` oder ``resume`` aus einem anderen Thread kommen, auch
    mehrfach und fuer einen Abruf, den der Adapter (noch) nicht kennt: Es schliesst einen
    offenen Dialog und verwirft alles, was der Adapter zu diesem Abruf haelt, PIN eingeschlossen.
    """

    info: SourceInfoV1

    def start(self, handle: SyncHandle, request: SyncRequest) -> SyncStep: ...

    def resume(self, handle: SyncHandle, answer: ChallengeAnswer | None) -> SyncStep: ...

    def cancel(self, handle: SyncHandle) -> None: ...
