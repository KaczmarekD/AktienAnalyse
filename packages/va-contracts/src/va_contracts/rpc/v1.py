"""Request/Reply v1: Vorschau und Profil-Befehle (P4.8), Profile und Reports lesen (P4.9).

Seit D2.1 Wertpapiere und seit F3.2b die Wertlinie bei market-data, seit D3.1 Depots bei
portfolio, seit D8.3 Dateien in fremdem Format bei depot-gateway (``rpc.va.bank.*``, nur mit
Signatur, ``va_platform.signing``), seit D9.1 dort auch die Bankverbindungen, seit D9.3a die
Abrufe (``bank.sync.*``, mit PIN und TAN).

Subjects ``rpc.va.<name>`` liegen auf Core-NATS, ausserhalb des Streams (events.md). Jede Antwort
traegt ein optionales ``error``: Fehler gehen als Antwort zurueck, nicht als Ausnahme im Transport.
Die Felder spiegeln die Ports des web-api (``va_web_api.ports``), damit die REST-API gleich bleibt.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import ConfigDict, Field, SecretStr, field_serializer, model_validator

from ..bank import (
    MAX_SECRET,
    BankAccountV1,
    BankConnectionExportV1,
    BankConnectionV1,
    BankSyncV1,
    ConnectionLabel,
    HoldingsStatementV1,
    LoginName,
    SourceId,
    SourceInfoV1,
    SyncId,
)
from ..base import Contract, PositiveId
from ..digest import DigestDepotV1, DigestMarketV1
from ..events.v1.payloads import MAX_FETCHED_ACCOUNTS
from ..events.v1.ranking import ValueTrapReason
from ..export import ExportCursorV1
from ..news import NewsKind
from ..portfolio import (
    MAX_BANK_IMPORTS,
    MAX_FILE_BYTES,
    MAX_HINT_KEY,
    MAX_LINES,
    MAX_NEWS,
    BankId,
    BankImportV1,
    CashLineV1,
    DepotAnalysisV1,
    DepotComparisonV1,
    DepotExportV1,
    DepotHintsV1,
    DepotKind,
    DepotName,
    DepotNewsV1,
    DepotSettingsV1,
    DepotV1,
    HintParamsV1,
    HintRuleV1,
    HistoryEntryV1,
    HoldingLineV1,
    HoldingsV1,
    ImportPreviewV1,
    SecurityNewsV1,
    TargetAllocationV1,
)
from ..portfolio import Text as DepotText
from ..profile import ProfileParamsV1
from ..reports import MAX_TIMEZONE, ReportModule
from ..securities import IsinStr, SecurityHitV1, SecurityV1
from ..value_history import ValueHistoryV1

# no_data: noch kein Bewertungslauf fuer die Vorschau; invalid: Anfrage passt nicht zum Modell;
# internal: Exception beim Antwortenden (Details nur im Log des Workers). Seit D3.1: not_found
# (kein Depot dieses Nutzers), archived (archiviertes Depot ist schreibgeschuetzt; seit D9.1 auch
# eine beendete Bankverbindung). Seit D9.3a: rate_limited (zu viele Abrufe einer
# Bankverbindung in der letzten Stunde)
RpcErrorCode = Literal[
    "no_data",
    "unknown_profile",
    "unknown_version",
    "conflict",
    "invalid",
    "internal",
    "not_found",
    "archived",
    "rate_limited",
]


class RpcErrorV1(Contract):
    code: RpcErrorCode
    message: str
    # bei conflict: die neueste Version (des Profils, seit D3.1 auch des Depotstands)
    newest: int | None = None


class RpcReplyV1(Contract):
    """Basis jeder Antwort: Ohne ``error`` ist sie ein Erfolg."""

    error: RpcErrorV1 | None = None


# -- scoring.factors ----------------------------------------------------------------------


class FactorsRequestV1(Contract):
    pass


class FactorV1(Contract):
    key: str
    group: Literal["value", "quality"]
    label: str
    better: Literal["low", "high"]
    hint: str


class FactorsReplyV1(RpcReplyV1):
    factors: list[FactorV1] = Field(default_factory=list)


# -- scoring.preview ----------------------------------------------------------------------


class PreviewRequestV1(Contract):
    params: ProfileParamsV1


class RankedTitleV1(Contract):
    """Ein Titel im Ranking der Vorschau; ohne Rang am Groessenfilter gescheitert oder ohne
    Composite."""

    symbol: str
    name: str | None
    index: str | None
    passed_filter: bool
    rank: int | None
    composite_score: float | None
    value_score: float | None
    quality_score: float | None
    value_trap_flag: bool | None
    # F2.3 (additiv): welche Regel das Flag gesetzt hat
    value_trap_reason: ValueTrapReason | None = None


class PreviewBasisV1(Contract):
    """Dieselben Daten zweimal bewertet: mit dem aktiven Profil und mit den neuen Parametern."""

    scoring_run_id: PositiveId
    fetch_run_id: PositiveId
    fetched_on: date | None
    active_profile_id: int | None
    active_name: str | None
    active_version: int | None
    current: list[RankedTitleV1]
    preview: list[RankedTitleV1]


class PreviewReplyV1(RpcReplyV1):
    basis: PreviewBasisV1 | None = None


# -- scoring.profiles.save / .activate ----------------------------------------------------


class SaveVersionRequestV1(Contract):
    profile_id: PositiveId
    params: ProfileParamsV1
    based_on: int = Field(ge=0)  # Version, auf der die Aenderung beruht
    comment: str | None = None


class SaveVersionReplyV1(RpcReplyV1):
    version: int | None = None


class ActivateRequestV1(Contract):
    profile_id: PositiveId
    version: int = Field(ge=1)


class ActivateReplyV1(RpcReplyV1):
    pass


# -- scoring.profiles.list / .get (P4.9) --------------------------------------------------


class ProfilesRequestV1(Contract):
    pass


class ProfileSummaryV1(Contract):
    id: PositiveId
    name: str
    created_at: datetime
    latest_version: int | None
    active_version: int | None  # leer, wenn ein anderes Profil aktiv ist


class ProfileVersionV1(Contract):
    version: int = Field(ge=1)
    params: ProfileParamsV1
    parent_version: int | None
    comment: str | None
    created_at: datetime
    active: bool


class ProfileDetailV1(ProfileSummaryV1):
    versions: list[ProfileVersionV1]  # neueste zuerst


class ProfilesReplyV1(RpcReplyV1):
    profiles: list[ProfileSummaryV1] = Field(default_factory=list)


class ProfileGetRequestV1(Contract):
    profile_id: PositiveId


class ProfileReplyV1(RpcReplyV1):
    profile: ProfileDetailV1 | None = None  # leer: unbekanntes Profil


# -- notification.report / .report.csv (P4.9) ---------------------------------------------


class ReportRequestV1(Contract):
    report_id: PositiveId


class ReportV1(Contract):
    id: PositiveId
    run_id: int | None
    scoring_run_id: int | None
    subject: str
    generated_at: datetime
    csv_filename: str
    html: str


class ReportReplyV1(RpcReplyV1):
    report: ReportV1 | None = None  # leer: unbekannter Report


class DigestPrepareRequestV1(Contract):
    """D7.6: die Bausteine eines Berichts fuer die Vorschau, ohne Slot und ohne Versand."""

    user_id: PositiveId
    depot_ids: list[PositiveId] = Field(default_factory=list, max_length=50)
    modules: list[ReportModule] = Field(min_length=1)
    period_from: datetime
    period_to: datetime


class DigestPrepareReplyV1(RpcReplyV1):
    """Ohne eigene aktive Depots ``not_found``."""

    depots: list[DigestDepotV1] = Field(default_factory=list)
    market: DigestMarketV1 | None = None


class DigestRenderRequestV1(Contract):
    """D7.6: der Bericht als HTML, wie die Mail, ohne Speichern und ohne Versand."""

    period_from: datetime
    period_to: datetime
    timezone: str = Field(max_length=MAX_TIMEZONE)
    depots: list[DigestDepotV1] = Field(min_length=1, max_length=50)
    market: DigestMarketV1 | None = None
    # Additiv (F05 der UI-Sichtung 12/2026): die Bausteine des Abos, wie im Event. Damit nennt
    # die Vorschau einen gewaehlten Baustein, der fehlt (Markt ohne Ranking); ohne sie wie bisher
    modules: list[ReportModule] | None = None


class DigestRenderReplyV1(RpcReplyV1):
    subject: str | None = None
    html: str | None = None


class DigestsRequestV1(Contract):
    """D7.5: die verschickten Berichte eines Nutzers, neueste zuerst."""

    user_id: PositiveId
    limit: int = Field(default=50, ge=1, le=100)


class DigestSummaryV1(Contract):
    id: PositiveId
    subscription_id: PositiveId
    slot_id: PositiveId
    period_from: datetime
    period_to: datetime
    subject: str
    created_at: datetime
    delivered: bool  # mindestens ein erfolgreicher Versand


class DigestsReplyV1(RpcReplyV1):
    digests: list[DigestSummaryV1] = Field(default_factory=list)


class DigestRequestV1(Contract):
    user_id: PositiveId
    digest_id: PositiveId


class DigestDocumentV1(DigestSummaryV1):
    html: str
    csv_filename: str | None = None


class DigestReplyV1(RpcReplyV1):
    digest: DigestDocumentV1 | None = None  # leer: unbekannt oder fremd


class ReportCsvReplyV1(RpcReplyV1):
    # Bytes im JSON als Base64; in Python bleiben es die rohen Bytes der Datei
    model_config = ConfigDict(ser_json_bytes="base64", val_json_bytes="base64")

    filename: str | None = None  # beides leer: unbekannter Report
    content: bytes | None = None  # die CSV-Datei mit BOM


# -- marketdata.securities.search / .resolve (D2.1) -------------------------------------


class SecuritySearchRequestV1(Contract):
    """ISIN, WKN, Name oder Symbol; unter drei Zeichen sucht market-data nicht."""

    query: str = Field(min_length=1, max_length=100)


class SecuritySearchReplyV1(RpcReplyV1):
    hits: list[SecurityHitV1] = Field(default_factory=list)


class SecurityResolveRequestV1(Contract):
    """``symbol``: ein vom Nutzer gewaehltes Listing statt Xetra oder Heimatboerse (WP-03)."""

    isin: IsinStr
    symbol: str | None = Field(default=None, max_length=40)


class SecurityResolveReplyV1(RpcReplyV1):
    security: SecurityV1 | None = None  # leer: unbekannte ISIN


# -- marketdata.value_history (F3.2b) ------------------------------------------------------


class ValueHistoryRequestV1(Contract):
    """Ein Titel ueber sein Yahoo-Symbol, z. B. ``SAP.DE``."""

    symbol: str = Field(min_length=1, max_length=40)


class ValueHistoryReplyV1(RpcReplyV1):
    history: ValueHistoryV1 | None = None  # leer: unbekannter Titel


# -- portfolio.depots.* / portfolio.holdings.* (D3.1) -----------------------------------
# Jede Anfrage nennt den Nutzer; ein Depot eines anderen ist ``not_found`` (wie unbekannt).


class DepotListRequestV1(Contract):
    user_id: PositiveId
    include_archived: bool = False


class DepotListReplyV1(RpcReplyV1):
    depots: list[DepotV1] = Field(default_factory=list)


class DepotCreateRequestV1(Contract):
    user_id: PositiveId
    kind: DepotKind = "depot"
    name: DepotName
    description: DepotText | None = None


class DepotRefRequestV1(Contract):
    """Ein Depot lesen, archivieren oder wiederherstellen."""

    user_id: PositiveId
    depot_id: PositiveId


class DepotUpdateRequestV1(Contract):
    user_id: PositiveId
    depot_id: PositiveId
    name: DepotName
    description: DepotText | None = None


class DepotReplyV1(RpcReplyV1):
    depot: DepotV1 | None = None


class BankLinkRequestV1(Contract):
    """D9.3b: das Depot mit einem Depotkonto verknuepfen (``connection_id`` und ``account_id``)
    oder loesen (beide leer). Den Besitz von Verbindung und Konto prueft das web-api vorher bei
    depot-gateway. ``cash_account_id`` (D9.3c, nur mit Depotkonto): das Verrechnungskonto
    derselben Verbindung, dessen Saldo die Kasse ersetzt; leer heisst aus."""

    user_id: PositiveId
    depot_id: PositiveId
    connection_id: BankId | None = None
    account_id: BankId | None = None
    cash_account_id: BankId | None = None

    @model_validator(mode="after")
    def _both_or_none(self) -> BankLinkRequestV1:
        if (self.connection_id is None) != (self.account_id is None):
            msg = "Verbindung und Depotkonto: beide oder keins"
            raise ValueError(msg)
        return self


class CashAccountsRequestV1(Contract):
    """D9.3c: die eingeschalteten Verrechnungskonten einer Bankverbindung (``cash_account_id``
    der aktiven Depots des Nutzers, die mit ihr verknuepft sind). Das web-api fragt vor dem
    Start eines Abrufs; nur fuer sie holt depot-gateway den Saldo."""

    user_id: PositiveId
    connection_id: BankId


class CashAccountsReplyV1(RpcReplyV1):
    account_ids: list[BankId] = Field(default_factory=list, max_length=MAX_FETCHED_ACCOUNTS)


class BankImportsRequestV1(Contract):
    """D9.6: was portfolio aus den Abrufen bei der Bank fuer ein Depot gemacht hat, das juengste
    zuerst; mit ``sync_id`` nur fuer diesen Abruf."""

    user_id: PositiveId
    depot_id: PositiveId
    sync_id: SyncId | None = None
    limit: int = Field(default=MAX_BANK_IMPORTS, ge=1, le=MAX_BANK_IMPORTS)


class BankImportsReplyV1(RpcReplyV1):
    imports: list[BankImportV1] = Field(default_factory=list, max_length=MAX_BANK_IMPORTS)


class ComparisonRequestV1(Contract):
    """D5.5: Pruefkandidaten zu einer Aktie des Depots (HIN-06)."""

    user_id: PositiveId
    depot_id: PositiveId
    isin: IsinStr


class DepotComparisonReplyV1(RpcReplyV1):
    """Ohne lesbare Marktdaten ohne Vergleich."""

    comparison: DepotComparisonV1 | None = None


class DepotNewsRequestV1(Contract):
    """D6.4: News zu den Positionen des neuesten Depotstands, neueste zuerst.

    ``isin``: nur zu diesem Wertpapier (es muss im Depot stehen, sonst ``not_found``); ``kinds``:
    nur diese Arten (leer: alle); ``since``: veroeffentlicht ab diesem Zeitpunkt.
    """

    user_id: PositiveId
    depot_id: PositiveId
    isin: IsinStr | None = None
    kinds: list[NewsKind] = Field(default_factory=list, max_length=5)
    since: datetime | None = None
    limit: int = Field(default=50, ge=1, le=MAX_NEWS)


class DepotNewsReplyV1(RpcReplyV1):
    """Ohne lesbare Kopien der News ohne ``news``."""

    news: DepotNewsV1 | None = None


class SecurityNewsRequestV1(Contract):
    """D6.5: News zu einem Wertpapier, nur wenn es in einem eigenen aktiven Depot steht (sonst
    ``not_found``)."""

    user_id: PositiveId
    isin: IsinStr
    kinds: list[NewsKind] = Field(default_factory=list, max_length=5)
    since: datetime | None = None
    limit: int = Field(default=50, ge=1, le=MAX_NEWS)


class SecurityNewsReplyV1(RpcReplyV1):
    news: SecurityNewsV1 | None = None


class NewsReadRequestV1(Contract):
    """D6.4: die Marke "gelesen bis" setzen; leer oder in der Zukunft: jetzt."""

    user_id: PositiveId
    depot_id: PositiveId
    read_until: datetime | None = None


class NewsReadReplyV1(RpcReplyV1):
    read_until: datetime | None = None


class HintCatalogRequestV1(Contract):
    """D5.4: der Katalog der Hinweise; ohne Nutzer, er ist fuer alle gleich."""


class HintCatalogReplyV1(RpcReplyV1):
    rules: list[HintRuleV1] = Field(default_factory=list)


class DepotHintsReplyV1(RpcReplyV1):
    """D5.2: die Hinweise des juengsten Laufs; ein fehlender Lauf wird vorher gerechnet."""

    hints: DepotHintsV1 | None = None


class DepotSettingsReplyV1(RpcReplyV1):
    """D5.3: Schwellen und Zielallokation; ``conflict`` nennt die neueste Version."""

    settings: DepotSettingsV1 | None = None


class HintParamsSaveRequestV1(Contract):
    """D5.3: neue Schwellen auf ``base_version``; ist die nicht mehr die neueste: ``conflict``."""

    user_id: PositiveId
    depot_id: PositiveId
    base_version: int = Field(ge=0)
    params: HintParamsV1


class TargetSaveRequestV1(Contract):
    """D5.3: neue Zielallokation auf ``base_version`` (leer: ohne Ziel)."""

    user_id: PositiveId
    depot_id: PositiveId
    base_version: int = Field(ge=0)
    target: TargetAllocationV1


class HintAckRequestV1(Contract):
    """D5.3: einen Hinweis des juengsten Laufs zur Kenntnis nehmen (HIN-05)."""

    user_id: PositiveId
    depot_id: PositiveId
    key: str = Field(min_length=1, max_length=MAX_HINT_KEY)


class DepotAnalysisReplyV1(RpcReplyV1):
    """D4.4: ``analysis`` leer, wenn portfolio keine Marktdaten lesen kann."""

    analysis: DepotAnalysisV1 | None = None


class HoldingsGetRequestV1(Contract):
    """``version`` leer: der aktuelle Depotstand."""

    user_id: PositiveId
    depot_id: PositiveId
    version: int | None = Field(default=None, ge=0)


class HoldingsSaveRequestV1(Contract):
    """Ein neuer Depotstand auf ``base_version``; ist die nicht mehr die neueste: ``conflict``."""

    user_id: PositiveId
    depot_id: PositiveId
    base_version: int = Field(ge=0)
    source: Literal["manual", "import"] = "manual"
    lines: list[HoldingLineV1] = Field(default_factory=list, max_length=MAX_LINES)
    cash: list[CashLineV1] = Field(default_factory=list, max_length=1)


class HoldingsReplyV1(RpcReplyV1):
    holdings: HoldingsV1 | None = None


class HistoryReplyV1(RpcReplyV1):
    entries: list[HistoryEntryV1] = Field(default_factory=list)  # neueste zuerst


class HoldingsFileRequestV1(Contract):
    """D3.5: eine Datei im eigenen Format fuer den Abgleich (nichts wird gespeichert)."""

    # Bytes im JSON als Base64, wie ``ReportCsvReplyV1``
    model_config = ConfigDict(ser_json_bytes="base64", val_json_bytes="base64")

    user_id: PositiveId
    depot_id: PositiveId
    content: bytes = Field(max_length=MAX_FILE_BYTES)


class HoldingsImportRequestV1(HoldingsFileRequestV1):
    """D3.5: die Datei als neuer Depotstand (Herkunft ``import``) auf ``base_version``; mit einer
    abgelehnten Zeile ``invalid``, auf eine alte Basis ``conflict``."""

    base_version: int = Field(ge=0)


class ImportPreviewReplyV1(RpcReplyV1):
    preview: ImportPreviewV1 | None = None


class HoldingsFileReplyV1(RpcReplyV1):
    """D3.5: die Positionen eines Depotstands im eigenen Format."""

    model_config = ConfigDict(ser_json_bytes="base64", val_json_bytes="base64")

    filename: str | None = None
    content: bytes | None = None  # UTF-8 mit BOM


class DepotExportRequestV1(Contract):
    """D3.2: alle Depots des Nutzers, auch archivierte, mit allen Depotstaenden (NUT-12).

    D10.3 (additiv): ``paged`` verlangt eine Seite, die erste oder die nach ``after``. Ohne
    ``paged`` kommt alles in einer Antwort: Wer ``next`` nicht kennt, haelt so nie still die erste
    Seite fuer den ganzen Export."""

    user_id: PositiveId
    paged: bool = False
    after: ExportCursorV1 | None = None


class DepotExportReplyV1(RpcReplyV1):
    """D10.3 (additiv): ``next`` fuer die naechste Seite, leer auf der letzten. Ein Depot, das
    nicht auf eine Seite passt, steht auf den folgenden noch einmal, mit den weiteren Zeilen."""

    depots: list[DepotExportV1] = Field(default_factory=list)
    next: ExportCursorV1 | None = None


class BankSourcesRequestV1(Contract):
    """D8.3: die Quellen von depot-gateway; gleich fuer alle, ohne Nutzer."""


class BankSourcesReplyV1(RpcReplyV1):
    sources: list[SourceInfoV1] = Field(default_factory=list)


class BankFileParseRequestV1(Contract):
    """D8.3: eine Datei in fremdem Format lesen (``source`` ist ein Datei-Adapter). Nichts wird
    gespeichert; unbekanntes Format ``not_found``, unlesbare Datei ``invalid`` mit Grund."""

    # Bytes im JSON als Base64, wie ``HoldingsFileRequestV1``
    model_config = ConfigDict(ser_json_bytes="base64", val_json_bytes="base64")

    source: SourceId
    content: bytes = Field(max_length=MAX_FILE_BYTES)


class BankFileParseReplyV1(RpcReplyV1):
    statement: HoldingsStatementV1 | None = None


class BankConnectionsRequestV1(Contract):
    """D9.1: die Bankverbindungen des Nutzers, auch beendete; depot-gateway prueft den Besitz."""

    user_id: PositiveId


class BankConnectionsReplyV1(RpcReplyV1):
    connections: list[BankConnectionV1] = Field(default_factory=list)


class BankConnectionCreateRequestV1(Contract):
    """D9.1: eine neue Verbindung zu einer Bank, die depot-gateway anbietet (``bank.sources``,
    Art ``bank``); sonst ``invalid``. Eine zweite aktive mit demselben Anmeldenamen bei derselben
    Bank ergibt ``conflict``."""

    user_id: PositiveId
    source: SourceId
    login_name: LoginName
    label: ConnectionLabel


class BankConnectionRefRequestV1(Contract):
    """D9.1: eine Verbindung beenden oder ihre Konten lesen; eine fremde ist ``not_found``."""

    user_id: PositiveId
    connection_id: PositiveId


class BankConnectionRenameRequestV1(BankConnectionRefRequestV1):
    """D9.1: neuer Name; eine beendete Verbindung ergibt ``archived``."""

    label: ConnectionLabel


class BankConnectionReplyV1(RpcReplyV1):
    connection: BankConnectionV1 | None = None


class BankAccountsReplyV1(RpcReplyV1):
    accounts: list[BankAccountV1] = Field(default_factory=list)


class BankExportRequestV1(Contract):
    """D9.1: alle Verbindungen des Nutzers mit allen Namen, Status und Konten (NUT-12). Seit
    D10.3 in Seiten wie ``DepotExportRequestV1``."""

    user_id: PositiveId
    paged: bool = False
    after: ExportCursorV1 | None = None


class BankExportReplyV1(RpcReplyV1):
    """D10.3 (additiv): ``next`` wie bei ``DepotExportReplyV1``."""

    connections: list[BankConnectionExportV1] = Field(default_factory=list)
    next: ExportCursorV1 | None = None


# D9.3a: PIN und TAN. ``SecretStr`` zeigt sich in ``repr`` und ``str`` als ``**********``; nur
# das JSON fuer NATS traegt den Wert (Core-NATS, nie gespeichert, signiert)
Secret = Annotated[SecretStr, Field(min_length=1, max_length=MAX_SECRET)]


class BankSyncStartRequestV1(Contract):
    """D9.3a: einen Abruf bei der Bank starten (BANK-06). Die PIN reist nur hier, ueber
    Core-NATS, und wird nie gespeichert (BANK-04). Eine fremde oder unbekannte Verbindung ist
    ``not_found``, eine beendete ``archived``, ein laufender Abruf derselben Verbindung
    ``conflict``, zu viele Abrufe in der letzten Stunde ``rate_limited``. Die Antwort kommt
    sofort, der Abruf laeuft im Hintergrund weiter. ``cash_account_ids`` (D9.3c): die
    Verrechnungskonten, deren Saldo der Abruf holt; eines, das kein Verrechnungskonto dieser
    Verbindung ist, ergibt ``invalid``."""

    user_id: PositiveId
    connection_id: PositiveId
    pin: Secret
    cash_account_ids: list[BankId] = Field(default_factory=list, max_length=MAX_FETCHED_ACCOUNTS)

    @field_serializer("pin", when_used="json")
    def _reveal(self, pin: SecretStr) -> str:
        return pin.get_secret_value()


class BankSyncAnswerRequestV1(Contract):
    """D9.3a: Antwort auf eine Freigabe: die TAN, ohne TAN „in der App freigegeben, bitte
    pruefen“. Wartet der Abruf gerade auf keine Antwort, ``conflict``."""

    user_id: PositiveId
    sync_id: SyncId
    tan: Secret | None = None

    @field_serializer("tan", when_used="json")
    def _reveal(self, tan: SecretStr | None) -> str | None:
        return None if tan is None else tan.get_secret_value()


class BankSyncRefRequestV1(Contract):
    """D9.3a: Stand eines Abrufs lesen oder ihn abbrechen; ein fremder ist ``not_found``."""

    user_id: PositiveId
    sync_id: SyncId


class BankSyncReplyV1(RpcReplyV1):
    sync: BankSyncV1 | None = None


class StatementPreviewRequestV1(Contract):
    """D8.4: ein normierter Bestand aus depot-gateway fuer den Abgleich mit dem Depotstand,
    wie eine Datei im eigenen Format; nichts wird gespeichert. portfolio kennt weder Datei noch
    Format, das web-api schickt nur die Felder, die portfolio braucht. Die Konten der Kasse
    (Nummer, Guthaben) bleiben im web-api, ``cash_accounts`` sagt nur, wie viele die Quelle
    nennt."""

    user_id: PositiveId
    depot_id: PositiveId
    statement: HoldingsStatementV1
    cash_accounts: int = Field(default=0, ge=0)


class StatementImportRequestV1(StatementPreviewRequestV1):
    """D8.4: der Bestand als neuer Depotstand (Herkunft ``import``) auf ``base_version``; mit
    einer abgelehnten Zeile ``invalid``, auf eine alte Basis ``conflict``. ``file_sha256``: der
    SHA-256 der Datei, aus der er stammt (wie beim eigenen Format)."""

    base_version: int = Field(ge=0)
    file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


# -- Katalog ------------------------------------------------------------------------------


@dataclass(frozen=True)
class RpcSpec[Q: Contract, R: RpcReplyV1]:
    """Ein Befehl: Name, Subject und die Modelle von Anfrage und Antwort."""

    name: str
    request: type[Q]
    reply: type[R]

    @property
    def subject(self) -> str:
        return f"rpc.va.{self.name}"


SCORING_FACTORS = RpcSpec("scoring.factors", FactorsRequestV1, FactorsReplyV1)
SCORING_PREVIEW = RpcSpec("scoring.preview", PreviewRequestV1, PreviewReplyV1)
PROFILE_SAVE = RpcSpec("scoring.profiles.save", SaveVersionRequestV1, SaveVersionReplyV1)
PROFILE_ACTIVATE = RpcSpec("scoring.profiles.activate", ActivateRequestV1, ActivateReplyV1)

PROFILE_LIST = RpcSpec("scoring.profiles.list", ProfilesRequestV1, ProfilesReplyV1)
PROFILE_GET = RpcSpec("scoring.profiles.get", ProfileGetRequestV1, ProfileReplyV1)
REPORT_GET = RpcSpec("notification.report", ReportRequestV1, ReportReplyV1)
REPORT_CSV = RpcSpec("notification.report.csv", ReportRequestV1, ReportCsvReplyV1)
# D7.5: Archiv der Depotberichte, je Nutzer
DIGESTS_LIST = RpcSpec("notification.digests.list", DigestsRequestV1, DigestsReplyV1)
DIGESTS_GET = RpcSpec("notification.digests.get", DigestRequestV1, DigestReplyV1)
# D7.6: Vorschau, die Bausteine bei portfolio, das HTML bei notification
DIGESTS_PREPARE = RpcSpec("portfolio.digests.prepare", DigestPrepareRequestV1, DigestPrepareReplyV1)
DIGESTS_RENDER = RpcSpec("notification.digests.render", DigestRenderRequestV1, DigestRenderReplyV1)
SECURITIES_SEARCH = RpcSpec(
    "marketdata.securities.search", SecuritySearchRequestV1, SecuritySearchReplyV1
)
SECURITIES_RESOLVE = RpcSpec(
    "marketdata.securities.resolve", SecurityResolveRequestV1, SecurityResolveReplyV1
)
# F3.2b: Wertlinie und Renditezerlegung eines Titels
VALUE_HISTORY = RpcSpec("marketdata.value_history", ValueHistoryRequestV1, ValueHistoryReplyV1)
# D3.1: Depots bei portfolio
DEPOTS_LIST = RpcSpec("portfolio.depots.list", DepotListRequestV1, DepotListReplyV1)
DEPOTS_CREATE = RpcSpec("portfolio.depots.create", DepotCreateRequestV1, DepotReplyV1)
DEPOTS_GET = RpcSpec("portfolio.depots.get", DepotRefRequestV1, DepotReplyV1)
DEPOTS_UPDATE = RpcSpec("portfolio.depots.update", DepotUpdateRequestV1, DepotReplyV1)
DEPOTS_ARCHIVE = RpcSpec("portfolio.depots.archive", DepotRefRequestV1, DepotReplyV1)
DEPOTS_RESTORE = RpcSpec("portfolio.depots.restore", DepotRefRequestV1, DepotReplyV1)
# D9.3b: Depot und Depotkonto der Bank
DEPOTS_BANK_LINK = RpcSpec("portfolio.depots.bank_link", BankLinkRequestV1, DepotReplyV1)
# D9.3c: die eingeschalteten Verrechnungskonten einer Verbindung, vor dem Start eines Abrufs
DEPOTS_CASH_ACCOUNTS = RpcSpec(
    "portfolio.depots.cash_accounts", CashAccountsRequestV1, CashAccountsReplyV1
)
# D9.6: Ergebnisse der Abrufe bei der Bank je Depot
DEPOTS_BANK_IMPORTS = RpcSpec(
    "portfolio.depots.bank_imports", BankImportsRequestV1, BankImportsReplyV1
)
HOLDINGS_GET = RpcSpec("portfolio.holdings.get", HoldingsGetRequestV1, HoldingsReplyV1)
HOLDINGS_SAVE = RpcSpec("portfolio.holdings.save", HoldingsSaveRequestV1, HoldingsReplyV1)
HOLDINGS_HISTORY = RpcSpec("portfolio.holdings.history", DepotRefRequestV1, HistoryReplyV1)
# D3.2: Datenexport (NUT-12)
DEPOTS_EXPORT = RpcSpec("portfolio.depots.export", DepotExportRequestV1, DepotExportReplyV1)
# D3.5: Datei im eigenen Format
HOLDINGS_IMPORT_PREVIEW = RpcSpec(
    "portfolio.holdings.import.preview", HoldingsFileRequestV1, ImportPreviewReplyV1
)
HOLDINGS_IMPORT = RpcSpec("portfolio.holdings.import", HoldingsImportRequestV1, HoldingsReplyV1)
HOLDINGS_FILE = RpcSpec("portfolio.holdings.file", HoldingsGetRequestV1, HoldingsFileReplyV1)
# D8.4: Bestand aus einer Datei in fremdem Format (gelesen von depot-gateway)
HOLDINGS_STATEMENT_PREVIEW = RpcSpec(
    "portfolio.holdings.statement.preview", StatementPreviewRequestV1, ImportPreviewReplyV1
)
HOLDINGS_STATEMENT_IMPORT = RpcSpec(
    "portfolio.holdings.statement.import", StatementImportRequestV1, HoldingsReplyV1
)
# D4.4: Analyse eines Depots
DEPOTS_ANALYSIS = RpcSpec("portfolio.depots.analysis", DepotRefRequestV1, DepotAnalysisReplyV1)
# D5.2: Hinweise des juengsten Laufs
DEPOTS_HINTS = RpcSpec("portfolio.depots.hints", DepotRefRequestV1, DepotHintsReplyV1)
# D5.3: Einstellungen und Kenntnisnahme
DEPOTS_SETTINGS = RpcSpec("portfolio.depots.settings", DepotRefRequestV1, DepotSettingsReplyV1)
HINT_PARAMS_SAVE = RpcSpec(
    "portfolio.depots.hint_params.save", HintParamsSaveRequestV1, DepotSettingsReplyV1
)
TARGET_SAVE = RpcSpec("portfolio.depots.target.save", TargetSaveRequestV1, DepotSettingsReplyV1)
HINT_ACK = RpcSpec("portfolio.depots.hints.ack", HintAckRequestV1, DepotHintsReplyV1)
# D5.4: Katalog der Hinweise fuer das UI
HINTS_CATALOG = RpcSpec("portfolio.hints.catalog", HintCatalogRequestV1, HintCatalogReplyV1)
# D5.5: Pruefkandidaten
DEPOTS_COMPARISON = RpcSpec(
    "portfolio.depots.comparison", ComparisonRequestV1, DepotComparisonReplyV1
)
# D6.4: News je Depot und die Marke "gelesen bis"
DEPOTS_NEWS = RpcSpec("portfolio.depots.news", DepotNewsRequestV1, DepotNewsReplyV1)
NEWS_READ = RpcSpec("portfolio.depots.news.read", NewsReadRequestV1, NewsReadReplyV1)
# D6.5: News eines Wertpapiers aus den eigenen Depots
SECURITY_NEWS = RpcSpec("portfolio.securities.news", SecurityNewsRequestV1, SecurityNewsReplyV1)
# D8.3: depot-gateway
BANK_SOURCES = RpcSpec("bank.sources", BankSourcesRequestV1, BankSourcesReplyV1)
BANK_FILE_PARSE = RpcSpec("bank.file.parse", BankFileParseRequestV1, BankFileParseReplyV1)
# D9.1: Bankverbindungen bei depot-gateway
BANK_CONNECTIONS_LIST = RpcSpec(
    "bank.connections.list", BankConnectionsRequestV1, BankConnectionsReplyV1
)
BANK_CONNECTIONS_CREATE = RpcSpec(
    "bank.connections.create", BankConnectionCreateRequestV1, BankConnectionReplyV1
)
BANK_CONNECTIONS_RENAME = RpcSpec(
    "bank.connections.rename", BankConnectionRenameRequestV1, BankConnectionReplyV1
)
BANK_CONNECTIONS_END = RpcSpec(
    "bank.connections.end", BankConnectionRefRequestV1, BankConnectionReplyV1
)
BANK_CONNECTIONS_ACCOUNTS = RpcSpec(
    "bank.connections.accounts", BankConnectionRefRequestV1, BankAccountsReplyV1
)
BANK_CONNECTIONS_EXPORT = RpcSpec("bank.connections.export", BankExportRequestV1, BankExportReplyV1)
# D9.3a: Abrufe bei der Bank
BANK_SYNC_START = RpcSpec("bank.sync.start", BankSyncStartRequestV1, BankSyncReplyV1)
BANK_SYNC_ANSWER = RpcSpec("bank.sync.answer", BankSyncAnswerRequestV1, BankSyncReplyV1)
BANK_SYNC_CANCEL = RpcSpec("bank.sync.cancel", BankSyncRefRequestV1, BankSyncReplyV1)
BANK_SYNC_STATUS = RpcSpec("bank.sync.status", BankSyncRefRequestV1, BankSyncReplyV1)

RPCS: dict[str, RpcSpec[Any, Any]] = {
    spec.name: spec
    for spec in (
        SCORING_FACTORS,
        SCORING_PREVIEW,
        PROFILE_SAVE,
        PROFILE_ACTIVATE,
        PROFILE_LIST,
        PROFILE_GET,
        REPORT_GET,
        REPORT_CSV,
        DIGESTS_LIST,
        DIGESTS_GET,
        DIGESTS_PREPARE,
        DIGESTS_RENDER,
        SECURITIES_SEARCH,
        SECURITIES_RESOLVE,
        VALUE_HISTORY,
        DEPOTS_LIST,
        DEPOTS_CREATE,
        DEPOTS_GET,
        DEPOTS_UPDATE,
        DEPOTS_ARCHIVE,
        DEPOTS_RESTORE,
        DEPOTS_BANK_LINK,
        DEPOTS_CASH_ACCOUNTS,
        DEPOTS_BANK_IMPORTS,
        HOLDINGS_GET,
        HOLDINGS_SAVE,
        HOLDINGS_HISTORY,
        DEPOTS_EXPORT,
        HOLDINGS_IMPORT_PREVIEW,
        HOLDINGS_IMPORT,
        HOLDINGS_FILE,
        HOLDINGS_STATEMENT_PREVIEW,
        HOLDINGS_STATEMENT_IMPORT,
        DEPOTS_ANALYSIS,
        DEPOTS_HINTS,
        DEPOTS_SETTINGS,
        HINT_PARAMS_SAVE,
        TARGET_SAVE,
        HINT_ACK,
        HINTS_CATALOG,
        DEPOTS_COMPARISON,
        DEPOTS_NEWS,
        NEWS_READ,
        SECURITY_NEWS,
        BANK_SOURCES,
        BANK_FILE_PARSE,
        BANK_CONNECTIONS_LIST,
        BANK_CONNECTIONS_CREATE,
        BANK_CONNECTIONS_RENAME,
        BANK_CONNECTIONS_END,
        BANK_CONNECTIONS_ACCOUNTS,
        BANK_CONNECTIONS_EXPORT,
        BANK_SYNC_START,
        BANK_SYNC_ANSWER,
        BANK_SYNC_CANCEL,
        BANK_SYNC_STATUS,
    )
}

__all__ = [
    "BANK_CONNECTIONS_ACCOUNTS",
    "BANK_CONNECTIONS_CREATE",
    "BANK_CONNECTIONS_END",
    "BANK_CONNECTIONS_EXPORT",
    "BANK_CONNECTIONS_LIST",
    "BANK_CONNECTIONS_RENAME",
    "BANK_FILE_PARSE",
    "BANK_SOURCES",
    "BANK_SYNC_ANSWER",
    "BANK_SYNC_CANCEL",
    "BANK_SYNC_START",
    "BANK_SYNC_STATUS",
    "DEPOTS_ANALYSIS",
    "DEPOTS_ARCHIVE",
    "DEPOTS_BANK_IMPORTS",
    "DEPOTS_BANK_LINK",
    "DEPOTS_CASH_ACCOUNTS",
    "DEPOTS_COMPARISON",
    "DEPOTS_CREATE",
    "DEPOTS_EXPORT",
    "DEPOTS_GET",
    "DEPOTS_HINTS",
    "DEPOTS_LIST",
    "DEPOTS_NEWS",
    "DEPOTS_RESTORE",
    "DEPOTS_SETTINGS",
    "DEPOTS_UPDATE",
    "DIGESTS_GET",
    "DIGESTS_LIST",
    "DIGESTS_PREPARE",
    "DIGESTS_RENDER",
    "HINTS_CATALOG",
    "HINT_ACK",
    "HINT_PARAMS_SAVE",
    "HOLDINGS_FILE",
    "HOLDINGS_GET",
    "HOLDINGS_HISTORY",
    "HOLDINGS_IMPORT",
    "HOLDINGS_IMPORT_PREVIEW",
    "HOLDINGS_SAVE",
    "HOLDINGS_STATEMENT_IMPORT",
    "HOLDINGS_STATEMENT_PREVIEW",
    "NEWS_READ",
    "PROFILE_ACTIVATE",
    "PROFILE_GET",
    "PROFILE_LIST",
    "PROFILE_SAVE",
    "REPORT_CSV",
    "REPORT_GET",
    "RPCS",
    "SCORING_FACTORS",
    "SCORING_PREVIEW",
    "SECURITIES_RESOLVE",
    "SECURITIES_SEARCH",
    "SECURITY_NEWS",
    "TARGET_SAVE",
    "VALUE_HISTORY",
    "ActivateReplyV1",
    "ActivateRequestV1",
    "BankAccountsReplyV1",
    "BankConnectionCreateRequestV1",
    "BankConnectionRefRequestV1",
    "BankConnectionRenameRequestV1",
    "BankConnectionReplyV1",
    "BankConnectionsReplyV1",
    "BankConnectionsRequestV1",
    "BankExportReplyV1",
    "BankExportRequestV1",
    "BankFileParseReplyV1",
    "BankFileParseRequestV1",
    "BankImportsReplyV1",
    "BankImportsRequestV1",
    "BankLinkRequestV1",
    "BankSourcesReplyV1",
    "BankSourcesRequestV1",
    "BankSyncAnswerRequestV1",
    "BankSyncRefRequestV1",
    "BankSyncReplyV1",
    "BankSyncStartRequestV1",
    "CashAccountsReplyV1",
    "CashAccountsRequestV1",
    "DepotCreateRequestV1",
    "DepotExportReplyV1",
    "DepotExportRequestV1",
    "DepotListReplyV1",
    "DepotListRequestV1",
    "DepotNewsReplyV1",
    "DepotNewsRequestV1",
    "DepotRefRequestV1",
    "DepotReplyV1",
    "DepotUpdateRequestV1",
    "DigestDocumentV1",
    "DigestPrepareReplyV1",
    "DigestPrepareRequestV1",
    "DigestRenderReplyV1",
    "DigestRenderRequestV1",
    "DigestReplyV1",
    "DigestRequestV1",
    "DigestSummaryV1",
    "DigestsReplyV1",
    "DigestsRequestV1",
    "FactorV1",
    "FactorsReplyV1",
    "FactorsRequestV1",
    "HistoryReplyV1",
    "HoldingsFileReplyV1",
    "HoldingsFileRequestV1",
    "HoldingsGetRequestV1",
    "HoldingsImportRequestV1",
    "HoldingsReplyV1",
    "HoldingsSaveRequestV1",
    "ImportPreviewReplyV1",
    "NewsReadReplyV1",
    "NewsReadRequestV1",
    "PreviewBasisV1",
    "PreviewReplyV1",
    "PreviewRequestV1",
    "ProfileDetailV1",
    "ProfileGetRequestV1",
    "ProfileReplyV1",
    "ProfileSummaryV1",
    "ProfileVersionV1",
    "ProfilesReplyV1",
    "ProfilesRequestV1",
    "RankedTitleV1",
    "ReportCsvReplyV1",
    "ReportReplyV1",
    "ReportRequestV1",
    "ReportV1",
    "RpcErrorCode",
    "RpcErrorV1",
    "RpcReplyV1",
    "RpcSpec",
    "SaveVersionReplyV1",
    "SaveVersionRequestV1",
    "SecurityNewsReplyV1",
    "SecurityNewsRequestV1",
    "SecurityResolveReplyV1",
    "SecurityResolveRequestV1",
    "SecuritySearchReplyV1",
    "SecuritySearchRequestV1",
    "StatementImportRequestV1",
    "StatementPreviewRequestV1",
    "ValueHistoryReplyV1",
    "ValueHistoryRequestV1",
]
