"""Ports des web-api: Code von scoring (P3.3), Run-Verwaltung (P4.7), Lesemodell (P4.9).

Phase 3: umgesetzt im selben Prozess (Composition Root ``src.web``), weil das web-api
``va_scoring`` nicht importieren darf. Ab Phase 4 per Request/Reply ueber NATS (P4.8). Die
REST-API bleibt dabei gleich.

``RunStarter`` setzt ``va_web_api.runs.RunManager`` um; die API-Tests nehmen einen Fake.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from datetime import date, datetime

    from pydantic import SecretStr

    from va_contracts.bank import (
        BankAccountV1,
        BankConnectionExportV1,
        BankConnectionV1,
        BankSyncV1,
        HoldingsStatementV1,
        SourceInfoV1,
    )
    from va_contracts.events.v1 import RunOptionsV1
    from va_contracts.events.v1.ranking import ValueTrapReason
    from va_contracts.portfolio import (
        BankImportV1,
        CashLineV1,
        DepotAnalysisV1,
        DepotComparisonV1,
        DepotExportV1,
        DepotHintsV1,
        DepotKind,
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
    from va_contracts.profile import ProfileParamsV1
    from va_contracts.securities import SecurityHitV1, SecurityV1
    from va_contracts.value_history import ValueHistoryV1

    from .models import (
        Factor,
        Instrument,
        ProfileDetail,
        ProfileSummary,
        Ranking,
        Report,
        RunDetail,
        RunSummary,
    )


@dataclass(frozen=True)
class RankedTitle:
    """Ein Titel in einem Ranking der Vorschau; ohne Rang, wenn er am Groessenfilter scheitert
    oder keinen Composite hat."""

    symbol: str
    name: str | None
    index: str | None
    passed_filter: bool
    rank: int | None
    composite_score: float | None
    value_score: float | None
    quality_score: float | None
    value_trap_flag: bool | None
    value_trap_reason: ValueTrapReason | None = None  # F2.3


@dataclass(frozen=True)
class PreviewBasis:
    """Dieselben Daten zweimal bewertet: mit dem aktiven Profil und mit den neuen params."""

    scoring_run_id: int  # juengster Bewertungslauf, sein Abruf ist die Grundlage
    fetch_run_id: int
    fetched_on: date | None
    active_profile_id: int | None  # alle drei leer, wenn noch kein Profil aktiv ist
    active_name: str | None
    active_version: int | None
    current: list[RankedTitle]  # Rangfolge
    preview: list[RankedTitle]  # Rangfolge


class NoPreviewData(LookupError):
    """Noch kein Bewertungslauf, auf dessen Daten sich vergleichen liesse."""


class UnknownProfile(LookupError):
    pass


class UnknownVersion(LookupError):
    pass


class RemoteUnavailable(Exception):
    """Ein anderer Service antwortet nicht: keine NATS-Verbindung oder kein Worker (503)."""

    service = "Service"

    def __init__(self, what: str = "") -> None:
        super().__init__(what or self.service)


class ScoringUnavailable(RemoteUnavailable):
    """Vorschau und Profile (P4.8, P4.9)."""

    service = "Scoring"


class NotificationUnavailable(RemoteUnavailable):
    """Reports (P4.9)."""

    service = "Notification"


class MarketDataUnavailable(RemoteUnavailable):
    """Wertpapiere suchen und aufloesen (D2.1), Wertlinie eines Titels (F3.2b)."""

    service = "market-data"


class SecurityDirectory(Protocol):
    """Wertpapiere bei market-data (D2.1). Wirft ``MarketDataUnavailable``."""

    def search(self, query: str) -> list[SecurityHitV1]: ...

    def resolve(self, isin: str, symbol: str | None = None) -> SecurityV1 | None:
        """Stammdaten und Listings; ``None`` fuer eine unbekannte ISIN."""
        ...


class ValueHistories(Protocol):
    """Wertlinie und Renditezerlegung eines Titels bei market-data (F3.2b). Wirft
    ``MarketDataUnavailable``."""

    def value_history(self, symbol: str) -> ValueHistoryV1 | None:
        """``None`` fuer einen unbekannten Titel."""
        ...


class PortfolioUnavailable(RemoteUnavailable):
    """Depots (D3.2)."""

    service = "portfolio"


class DepotNotFound(LookupError):
    """Kein Depot dieses Nutzers (oder keine solche Version): 404 wie unbekannt."""


class DepotArchived(Exception):
    """Ein archiviertes Depot aendert sich erst nach dem Wiederherstellen (409)."""


class DepotConflict(Exception):
    """Der Depotstand ist nicht mehr der aus ``If-Match`` (409); ``newest`` ist der neueste."""

    def __init__(self, newest: int | None, message: str = "") -> None:
        super().__init__(f"neuester Depotstand: {newest}")
        self.newest = newest
        self.message = message  # D9.3c: der Grund laut portfolio


class DepotInvalid(ValueError):
    """Eine Eingabe passt nicht (422), etwa eine ISIN doppelt oder ohne Menge."""


class DepotAccountLinked(Exception):
    """D9.3b: Das Depotkonto haengt schon an einem anderen Depot des Nutzers (409), seit D9.3c
    ebenso das Verrechnungskonto als Kasse; der Text sagt, welches."""


class DepotDirectory(Protocol):
    """Depots bei portfolio (D3.2), immer fuer einen Nutzer. Wirft ``PortfolioUnavailable``,
    ``DepotNotFound``, ``DepotArchived``, ``DepotConflict``, ``DepotInvalid``."""

    def list(self, user_id: int, *, include_archived: bool) -> list[DepotV1]: ...

    def create(
        self, user_id: int, *, kind: DepotKind, name: str, description: str | None
    ) -> DepotV1: ...

    def get(self, user_id: int, depot_id: int) -> DepotV1: ...

    def update(
        self, user_id: int, depot_id: int, *, name: str, description: str | None
    ) -> DepotV1: ...

    def archive(self, user_id: int, depot_id: int) -> DepotV1: ...

    def restore(self, user_id: int, depot_id: int) -> DepotV1: ...

    def holdings(self, user_id: int, depot_id: int, version: int | None) -> HoldingsV1: ...

    def save(
        self,
        user_id: int,
        depot_id: int,
        *,
        base_version: int,
        lines: list[HoldingLineV1],
        cash: list[CashLineV1],
    ) -> HoldingsV1: ...

    def history(self, user_id: int, depot_id: int) -> list[HistoryEntryV1]: ...

    def export(self, user_id: int) -> Iterator[DepotExportV1]:
        """D10.3: Stueck fuer Stueck, gelesen erst beim Durchlaufen. Aufeinanderfolgende Stuecke
        mit demselben Kopf sind ein Depot; ihre Zeilen schliessen aneinander an."""
        ...

    # D3.5: Datei im eigenen Format (portfolio liest und schreibt sie)
    def preview_import(self, user_id: int, depot_id: int, content: bytes) -> ImportPreviewV1: ...

    def import_file(
        self, user_id: int, depot_id: int, *, base_version: int, content: bytes
    ) -> HoldingsV1: ...

    def holdings_file(
        self, user_id: int, depot_id: int, version: int | None
    ) -> tuple[str, bytes]: ...

    # D9.3b: mit einem Depotkonto verknuepfen oder (ohne IDs) loesen; ``DepotAccountLinked``
    def link_bank(
        self,
        user_id: int,
        depot_id: int,
        *,
        connection_id: int | None,
        account_id: int | None,
        cash_account_id: int | None,
    ) -> DepotV1: ...

    # D9.3c: die Verrechnungskonten der Verbindung, die ein aktives Depot als Kasse eingeschaltet
    # hat (vor dem Start eines Abrufs)
    def cash_accounts(self, user_id: int, connection_id: int) -> list[int]: ...

    # D9.6: was aus den Abrufen bei der Bank fuer das Depot wurde, das juengste zuerst
    def bank_imports(
        self, user_id: int, depot_id: int, *, sync_id: str | None, limit: int
    ) -> list[BankImportV1]: ...

    # D8.4: Bestand aus einer Datei in fremdem Format (gelesen von depot-gateway)
    def preview_statement(
        self, user_id: int, depot_id: int, statement: HoldingsStatementV1
    ) -> ImportPreviewV1: ...

    def import_statement(
        self,
        user_id: int,
        depot_id: int,
        *,
        base_version: int,
        statement: HoldingsStatementV1,
        file_sha256: str,
    ) -> HoldingsV1: ...

    # D4.4: Analyse des neuesten Depotstands; ``None``, wenn portfolio keine Marktdaten hat
    def analysis(self, user_id: int, depot_id: int) -> DepotAnalysisV1 | None: ...

    # D5.2: Hinweise des juengsten Laufs; ``None``, wenn portfolio nicht antwortet wie erwartet
    def hints(self, user_id: int, depot_id: int) -> DepotHintsV1 | None: ...

    # D5.3: Schwellen, Zielallokation (je auf eine Basisversion, sonst ``DepotConflict``),
    # Kenntnisnahme eines Hinweises
    def settings(self, user_id: int, depot_id: int) -> DepotSettingsV1: ...

    def save_hint_params(
        self, user_id: int, depot_id: int, *, base_version: int, params: HintParamsV1
    ) -> DepotSettingsV1: ...

    def save_target(
        self, user_id: int, depot_id: int, *, base_version: int, target: TargetAllocationV1
    ) -> DepotSettingsV1: ...

    def acknowledge(self, user_id: int, depot_id: int, key: str) -> DepotHintsV1 | None: ...

    # D5.4: Katalog der Hinweise, fuer alle gleich
    def catalog(self) -> list[HintRuleV1]: ...

    # D5.5: Pruefkandidaten zu einer Aktie des Depots; ``None`` ohne Marktdaten
    def comparison(self, user_id: int, depot_id: int, isin: str) -> DepotComparisonV1 | None: ...

    # D6.5: News eines Depots und eines Wertpapiers; ``None`` ohne lesbare Kopien
    def news(
        self,
        user_id: int,
        depot_id: int,
        *,
        isin: str | None,
        kinds: Sequence[str],
        since: datetime | None,
        limit: int,
    ) -> DepotNewsV1 | None: ...

    def security_news(
        self,
        user_id: int,
        isin: str,
        *,
        kinds: Sequence[str],
        since: datetime | None,
        limit: int,
    ) -> SecurityNewsV1 | None: ...

    def mark_read(self, user_id: int, depot_id: int, read_until: datetime | None) -> datetime: ...


class BankUnavailable(RemoteUnavailable):
    """depot-gateway (D8.4): keine Verbindung, kein Schluessel oder keine Antwort. Eine Anfrage
    ohne gueltige Signatur beantwortet er nicht; fuer das web-api sieht das gleich aus."""

    service = "depot-gateway"


class UnknownSource(LookupError):
    """Kein Datei-Adapter mit dieser ID (422)."""


class BankFileInvalid(ValueError):
    """Die Datei ist nicht lesbar (422); die Meldung ist der Grund des Adapters."""


class BankFailed(Exception):
    """Der Adapter ist gescheitert (502); die Meldung ist ein fester Text von depot-gateway."""


class BankConnectionNotFound(LookupError):
    """D9.1: keine Bankverbindung dieses Nutzers (404 wie unbekannt)."""


class BankConnectionEnded(Exception):
    """D9.1: Eine beendete Bankverbindung aendert sich nicht mehr (409)."""


class BankConnectionConflict(Exception):
    """D9.1: Fuer den Anmeldenamen besteht bei der Bank schon eine aktive Verbindung (409)."""


class BankConnectionInvalid(ValueError):
    """D9.1: Bank nicht angeboten oder zu viele Verbindungen (422); die Meldung ist der Grund."""


class BankSyncNotFound(LookupError):
    """D9.3a: kein Abruf dieses Nutzers (404 wie unbekannt); depot-gateway vergisst einen Abruf
    nach dem Ende oder einem Neustart."""


class BankSyncConflict(Exception):
    """D9.3a: Fuer die Verbindung laeuft schon ein Abruf, oder der Abruf wartet auf keine Antwort
    (409); die Meldung ist der Grund."""


class BankSyncLimited(Exception):
    """D9.3a: zu viele Abrufe der Verbindung in der letzten Stunde (429, BANK-14)."""


class BankGateway(Protocol):
    """depot-gateway (D8.4, ADR-0014): Depotquellen und Dateien in fremdem Format, nichts wird
    gespeichert. Wirft ``BankUnavailable``, ``UnknownSource``, ``BankFileInvalid`` und
    ``BankFailed``.

    Seit D9.1 die Bankverbindungen, immer fuer einen Nutzer; depot-gateway prueft den Besitz
    selbst. Wirft dazu ``BankConnectionNotFound``, ``BankConnectionEnded``,
    ``BankConnectionConflict`` und ``BankConnectionInvalid``.

    Seit D9.3a die Abrufe: ``start_sync`` mit der PIN (nur als ``SecretStr``, nie gespeichert),
    ``sync`` (Stand mit Bild der Freigabe), ``answer_sync`` (TAN oder „freigegeben“) und
    ``cancel_sync``. Wirft dazu ``BankSyncNotFound``, ``BankSyncConflict`` und
    ``BankSyncLimited``. Seit D9.3c nennt ``start_sync`` die Verrechnungskonten, deren Saldo der
    Abruf holen soll."""

    def sources(self) -> list[SourceInfoV1]: ...

    def parse_file(self, source: str, content: bytes) -> HoldingsStatementV1: ...

    def connections(self, user_id: int) -> list[BankConnectionV1]: ...

    def create_connection(
        self, user_id: int, *, source: str, login_name: str, label: str
    ) -> BankConnectionV1: ...

    def rename_connection(
        self, user_id: int, connection_id: int, *, label: str
    ) -> BankConnectionV1: ...

    def end_connection(self, user_id: int, connection_id: int) -> BankConnectionV1: ...

    def accounts(self, user_id: int, connection_id: int) -> list[BankAccountV1]: ...

    def export(self, user_id: int) -> Iterator[BankConnectionExportV1]:
        """D10.3: Stueck fuer Stueck, gelesen erst beim Durchlaufen. Aufeinanderfolgende Stuecke
        mit demselben Kopf sind eine Verbindung; ihre Zeilen schliessen aneinander an."""
        ...

    def start_sync(
        self,
        user_id: int,
        connection_id: int,
        *,
        pin: SecretStr,
        cash_account_ids: Sequence[int] = (),
    ) -> BankSyncV1: ...

    def sync(self, user_id: int, sync_id: str) -> BankSyncV1: ...

    def answer_sync(self, user_id: int, sync_id: str, *, tan: SecretStr | None) -> BankSyncV1: ...

    def cancel_sync(self, user_id: int, sync_id: str) -> BankSyncV1: ...


class ProfileConflict(Exception):
    """Die Version, auf der die Aenderung beruht, ist nicht mehr die neueste."""

    def __init__(self, newest: int) -> None:
        super().__init__(newest)
        self.newest = newest


class ScoringPreview(Protocol):
    """Der lesende Teil von scoring: Faktor-Katalog und Vorschau, ohne zu speichern."""

    def factors(self) -> list[Factor]: ...

    def preview(self, params: ProfileParamsV1) -> PreviewBasis: ...


class ProfileCommands(Protocol):
    """Der schreibende Teil: neue Version, Aktivierung (Rolle ``va_profiles``)."""

    def save_version(
        self, profile_id: int, params: ProfileParamsV1, *, based_on: int, comment: str | None
    ) -> int:
        """Legt die Version nach ``based_on`` an und liefert ihre Nummer.

        Wirft ``ProfileConflict``, wenn ``based_on`` nicht mehr die neueste Version ist.
        """
        ...

    def activate(self, profile_id: int, version: int) -> None: ...


class RunActive(Exception):
    """Ein Run laeuft noch; ein manueller Start wartet, bis er fertig ist (P4.7)."""

    def __init__(self, run_id: int) -> None:
        super().__init__(run_id)
        self.run_id = run_id


class RunStarter(Protocol):
    def start(self, options: RunOptionsV1) -> int:
        """Legt einen manuellen Run an und gibt seine ID zurueck; ``RunActive``, wenn einer laeuft."""
        ...


class ReadModel(Protocol):
    """Was die lesenden REST-Endpunkte brauchen (P4.9). ``None``: nicht gefunden (404).

    Umgesetzt aus den Tabellen (``read_models.TableReadModel``, Rolle ``va_read``) und aus den
    Projektionen mit Request/Reply (``read_models.ProjectionReadModel``, Rolle ``va_web``).
    """

    def list_runs(self, *, limit: int, offset: int) -> list[RunSummary]: ...

    def get_run(self, run_id: int) -> RunDetail | None: ...

    def latest_scoring_run_id(self) -> int | None: ...

    def get_ranking(self, scoring_run_id: int) -> Ranking | None: ...

    def get_instrument(self, symbol: str) -> Instrument | None: ...

    def get_report(self, report_id: int) -> Report | None: ...

    def get_report_csv(self, report_id: int) -> tuple[str, bytes] | None: ...

    def list_profiles(self) -> list[ProfileSummary]: ...

    def get_profile(self, profile_id: int) -> ProfileDetail | None: ...
