"""Normierter Bestand einer Depotquelle (D8.1, docs/architecture/depot/bankanbindung.md).

Alle Adapter von depot-gateway liefern ``HoldingsStatementV1``, ob Datei oder Bank: portfolio
kennt keine Bank und kein Dateiformat. Die Konto- bzw. Depotnummer steht nur maskiert darin
(``…4711``, hoechstens die letzten vier Zeichen), nie im Klartext. Mengen und Betraege sind
``Decimal`` wie beim Depotstand (``va_contracts.portfolio``), Waehrungen ISO 4217 wie die Bank
sie nennt; umgerechnet wird erst in portfolio.

Ein Bestand enthaelt Mengen und Werte: Er reist nur per Request/Reply (``rpc.va.bank.*``, ab
D8.3) und spaeter im privaten Stream, nie in ``VA_EVENTS``.

Seit D9.1 die Bankverbindungen (``BankConnectionV1``, Schema ``bank`` in depot-gateway, BANK-08):
Sie gehoeren einem Nutzer, ihre Konten stehen nur maskiert darin (``BankAccountV1``). Der
Anmeldename bei der Bank ist kein Geheimnis wie PIN und TAN, aber persoenlich: Er erscheint nur
beim Besitzer und in keinem Log.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import ConfigDict, Field

from .base import Contract, PositiveId
from .portfolio import (
    MAX_LINES,
    MAX_NAME,
    MAX_TEXT,
    SYNC_ID_PATTERN,
    Amount,
    HoldingUnit,
    Quantity,
)
from .securities import IsinStr

SourceKind = Literal["file", "bank"]
SourceAuth = Literal["none", "pin_tan"]  # Datei ohne Anmeldung, Bank mit PIN und TAN
SourceCapability = Literal["holdings", "cost_basis", "cash", "transactions"]

# Adapter-ID wie ``file-portfolio-performance`` oder ``dkb-fints``
SOURCE_ID_PATTERN = r"^[a-z0-9][a-z0-9-]{0,62}$"
SourceId = Annotated[str, Field(pattern=SOURCE_ID_PATTERN)]
# Nur die Ellipse und hoechstens die letzten vier Zeichen (BANK-03)
MASKED_ACCOUNT_PATTERN = r"^…[A-Za-z0-9]{0,4}$"
MaskedAccount = Annotated[str, Field(pattern=MASKED_ACCOUNT_PATTERN)]
CurrencyCode = Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
WknStr = Annotated[str, Field(pattern=r"^[A-Z0-9]{6}$")]
NonNegative = Annotated[Amount, Field(ge=0)]
MAX_CASH = 50  # Verrechnungskonten je Bestand
MAX_WARNINGS = 50

# D9.1: Bankverbindungen
ConnectionStatus = Literal["active", "ended"]
AccountKind = Literal["depot", "cash"]  # Depotkonto oder Verrechnungskonto
MAX_LOGIN = 64
# Anmeldename: druckbar, ohne Steuerzeichen, ohne Leerraum am Anfang und Ende
LOGIN_NAME_PATTERN = r"^[^\x00-\x20\x7f](?:[^\x00-\x1f\x7f]*[^\x00-\x20\x7f])?$"
LoginName = Annotated[str, Field(min_length=1, max_length=MAX_LOGIN, pattern=LOGIN_NAME_PATTERN)]
ConnectionLabel = Annotated[str, Field(min_length=1, max_length=MAX_NAME)]

# D9.3a: Abrufe
SyncState = Literal["started", "challenge", "done", "failed", "cancelled"]
SyncFailReason = Literal["auth", "sca_timeout", "unsupported", "bank_error", "parse_error"]
ChallengeKind = Literal["decoupled", "tan"]  # in der App freigeben, TAN eingeben
SyncId = Annotated[str, Field(pattern=SYNC_ID_PATTERN)]
MAX_CHALLENGE_IMAGE = 256 * 1024  # chipTAN QR als PNG
MAX_SECRET = 64  # PIN und TAN


class SourceInfoV1(Contract):
    """Ein Adapter: ID, Name fuer das UI, Art, Anmeldeart und was er liefern kann."""

    id: SourceId
    name: Annotated[str, Field(min_length=1, max_length=MAX_NAME)]
    kind: SourceKind
    auth: SourceAuth
    capabilities: list[SourceCapability] = Field(default_factory=list)


class BankConnectionV1(Contract):
    """D9.1: eine Bankverbindung (BANK-08). ``label`` ist der Name, den der Nutzer ihr gibt,
    ``status_at`` der Zeitpunkt des Status. Eine beendete Verbindung bleibt beendet."""

    id: PositiveId
    source: SourceId
    login_name: LoginName
    label: ConnectionLabel
    status: ConnectionStatus
    created_at: datetime
    status_at: datetime


class BankAccountV1(Contract):
    """D9.1: ein Konto einer Bankverbindung, nur maskiert (BANK-03)."""

    id: PositiveId
    masked: MaskedAccount
    kind: AccountKind
    first_seen_at: datetime


class BankLabelV1(Contract):
    """D9.1: ein Name der Verbindung ab ``at`` (Datenexport)."""

    label: ConnectionLabel
    at: datetime


class BankStatusV1(Contract):
    """D9.1: ein Status der Verbindung ab ``at`` (Datenexport)."""

    status: ConnectionStatus
    at: datetime


class BankSyncEventV1(Contract):
    """D9.3a: ein Zustand eines Abrufs ab ``at`` (Datenexport), ohne Geheimnisse."""

    state: SyncState
    reason: SyncFailReason | None = None
    at: datetime


class BankSyncLogV1(Contract):
    """D9.3a: ein Abruf einer Verbindung mit seinen Zustaenden, aelteste zuerst (Datenexport)."""

    sync_id: SyncId
    started_at: datetime
    events: list[BankSyncEventV1] = Field(default_factory=list)


class BankConnectionExportV1(Contract):
    """D9.1: eine Verbindung mit allen Namen, Status und Konten, aelteste zuerst (NUT-12).
    Ohne den Zustand der Bank-Sitzung: Er ist verschluesselt und ohne Schluessel nicht lesbar.
    Seit D9.3a mit den Abrufen (``syncs``)."""

    connection: BankConnectionV1
    labels: list[BankLabelV1] = Field(default_factory=list)
    statuses: list[BankStatusV1] = Field(default_factory=list)
    accounts: list[BankAccountV1] = Field(default_factory=list)
    syncs: list[BankSyncLogV1] = Field(default_factory=list)


class BankChallengeV1(Contract):
    """D9.3a: Die Bank verlangt eine Freigabe, in der App (``decoupled``) oder per TAN.

    ``number``: die wievielte Freigabe des Abrufs; eine neue hat eine neue Frist. ``deadline``:
    Frist laut Bank, falls sie eine nennt. ``polling``: depot-gateway fragt selbst bei der Bank
    nach, ob freigegeben ist; sonst bestaetigt der Nutzer die Freigabe. ``image``: bei chipTAN
    QR das Bild (PNG, Base64), nur in der Antwort auf ``bank.sync.status``; ``has_image`` sagt,
    ob es eines gibt (der Fortschritt traegt es nicht)."""

    model_config = ConfigDict(ser_json_bytes="base64", val_json_bytes="base64")

    kind: ChallengeKind
    text: Annotated[str, Field(max_length=MAX_TEXT)] = ""
    deadline: datetime | None = None
    number: int = Field(default=1, ge=1)
    polling: bool = False
    has_image: bool = False
    image: bytes | None = Field(default=None, max_length=MAX_CHALLENGE_IMAGE)


class BankSyncV1(Contract):
    """D9.3a: Stand eines Abrufs (BANK-07), ohne Geheimnisse.

    ``challenge`` nur im Zustand ``challenge``, ``reason`` und ``text`` nur bei ``failed``,
    ``accounts`` (die Konten des Abrufs, nur maskiert: die Depots, seit D9.3c auch die
    Verrechnungskonten) nur bei ``done``."""

    sync_id: SyncId
    connection_id: PositiveId
    state: SyncState
    changed_at: datetime
    challenge: BankChallengeV1 | None = None
    reason: SyncFailReason | None = None
    text: Annotated[str, Field(max_length=MAX_TEXT)] | None = None
    accounts: list[BankAccountV1] = Field(default_factory=list)


class StatementLotV1(Contract):
    """Ein Kaufposten einer Position, falls die Quelle sie kennt."""

    quantity: Quantity
    bought_on: date | None = None
    price: NonNegative | None = None
    price_currency: CurrencyCode | None = None


class StatementHoldingV1(Contract):
    """Eine Position, wie die Quelle sie nennt. ``line``: Zeile in der Datei, falls es eine gibt.

    Ohne ISIN keine Position: Der Adapter lehnt solche Zeilen ab (``StatementRejectV1``).
    ``cost_basis``: Einstandswert der ganzen Position.
    """

    line: int | None = Field(default=None, ge=1)
    isin: IsinStr
    wkn: WknStr | None = None
    name: Annotated[str, Field(max_length=MAX_TEXT)] | None = None
    quantity: Quantity
    unit: HoldingUnit = "pieces"
    price: NonNegative | None = None
    price_currency: CurrencyCode | None = None
    price_date: date | None = None
    market_value: NonNegative | None = None
    market_value_currency: CurrencyCode | None = None
    cost_basis: NonNegative | None = None
    cost_basis_currency: CurrencyCode | None = None
    lots: list[StatementLotV1] = Field(default_factory=list, max_length=MAX_LINES)


class StatementCashV1(Contract):
    """Guthaben auf einem Verrechnungskonto; die Nummer nur maskiert."""

    account_ref: MaskedAccount | None = None
    currency: CurrencyCode
    amount: Amount


class StatementRejectV1(Contract):
    """Eine Zeile, die der Adapter nicht lesen konnte, mit kurzem Grund."""

    line: int = Field(ge=1)
    reason: Annotated[str, Field(min_length=1, max_length=MAX_TEXT)]


class HoldingsStatementV1(Contract):
    """Der Bestand eines Depots aus einer Quelle, normiert (BANK-02).

    ``as_of``: Stand laut Quelle. ``warnings``: Hinweise wie „Einstand für 2 Posten nicht
    lesbar“. Hoechstens ``MAX_LINES`` Positionen und abgelehnte Zeilen wie beim eigenen Format.

    ``bond_nominal_per_piece``: Fuehrt die Quelle Anleihen in Stueck statt im Nennwert, der
    Nennwert je Stueck (Portfolio Performance: 100, Kurs in Prozent). Welche Position eine
    Anleihe ist, weiss die Quelle nicht immer; portfolio rechnet sie mit seinen Stammdaten um.
    """

    source: SourceId
    account_ref: MaskedAccount | None = None
    as_of: date | None = None
    holdings: list[StatementHoldingV1] = Field(default_factory=list, max_length=MAX_LINES)
    cash: list[StatementCashV1] = Field(default_factory=list, max_length=MAX_CASH)
    warnings: list[Annotated[str, Field(max_length=MAX_TEXT)]] = Field(
        default_factory=list, max_length=MAX_WARNINGS
    )
    rejected: list[StatementRejectV1] = Field(default_factory=list, max_length=MAX_LINES)
    bond_nominal_per_piece: Quantity | None = None


__all__ = [
    "LOGIN_NAME_PATTERN",
    "MASKED_ACCOUNT_PATTERN",
    "MAX_CHALLENGE_IMAGE",
    "MAX_LOGIN",
    "MAX_SECRET",
    "SOURCE_ID_PATTERN",
    "SYNC_ID_PATTERN",
    "AccountKind",
    "BankAccountV1",
    "BankChallengeV1",
    "BankConnectionExportV1",
    "BankConnectionV1",
    "BankLabelV1",
    "BankStatusV1",
    "BankSyncEventV1",
    "BankSyncLogV1",
    "BankSyncV1",
    "ChallengeKind",
    "ConnectionLabel",
    "ConnectionStatus",
    "CurrencyCode",
    "HoldingsStatementV1",
    "LoginName",
    "MaskedAccount",
    "SourceAuth",
    "SourceCapability",
    "SourceId",
    "SourceInfoV1",
    "SourceKind",
    "StatementCashV1",
    "StatementHoldingV1",
    "StatementLotV1",
    "StatementRejectV1",
    "SyncFailReason",
    "SyncId",
    "SyncState",
]
