"""Anwendungsfall Depots (D3.1, DEP-01, 03, 06, 09; docs/architecture/depot/depots.md).

- Jede Anfrage nennt den Nutzer. Ein Depot eines anderen ist wie ein unbekanntes
  (``DepotNotFound``): Das web-api prueft den Besitz, portfolio prueft ihn noch einmal.
- Jede Aenderung schreibt Daten und ``portfolio.depot.changed`` in einer Transaktion (Outbox,
  im Speicher); danach leert ``flush`` die Outbox. Scheitert das, bleibt das Event liegen und geht
  mit der naechsten Aenderung oder dem Takt des Dienstes raus.
- Archivierte Depots sind schreibgeschuetzt, bis sie wiederhergestellt sind (DEP-06).
- Abdeckung (D3.3, WP-09): Aendert eine Speicherung, Archivierung oder Wiederherstellung die
  Menge der gehaltenen ISINs (aller Nutzer), geht ``portfolio.coverage.changed`` mit der ganzen
  Menge raus, ohne Nutzer und Mengen; dazu beim Start und taeglich (``announce_coverage``).
  Das Event entsteht in einer eigenen Transaktion nach der Aenderung. Geht es dazwischen
  verloren, holt es die naechste Meldung nach.
- Bewertung (D3.4, DEP-07, DEP-13): Mit ``market`` (Kopien der Marktdaten) tragen Liste und
  Depot ihren Wert aus dem neuesten Depotstand (``value_depot``). Sind die Kopien nicht lesbar,
  fehlt nur die Bewertung, nicht das Depot.
- News (D6.4): ``news`` liest die Meldungen zu den Positionen des neuesten Depotstands aus den
  Kopien, ``mark_read`` setzt die Marke "gelesen bis" (je Nutzer und Depot, nie in der Zukunft),
  ``news_matched`` ergibt je Depot mit Neuem ``portfolio.news.matched`` an den Besitzer.
- Datei im eigenen Format (D3.5, DEP-05): ``preview_import`` gleicht ab und speichert nichts;
  ``import_file`` uebernimmt nur eine Datei ohne abgelehnte Zeilen (sonst entfielen deren
  Positionen still), als Depotstand mit Herkunft ``import`` und dem SHA-256 der Datei. Die
  Kasse bleibt, die Datei kennt keine. Fehlt die Einheit, gilt die bisherige der ISIN, sonst
  ``nominal`` fuer Anleihen (Stammdaten), sonst ``pieces``. ``export_file``: dasselbe Format.
- Depotkonto der Bank (D9.3b, BANK-08): ``link_bank`` verknuepft ein Depot mit einem Depotkonto
  (je Konto ein Depot des Nutzers) oder loest es. ``bank_fetched`` macht aus einem Abruf je
  verknuepftem aktivem Depot einen Depotstand mit Herkunft ``bank`` (abgeglichen wie eine Datei,
  die Kasse bleibt), aber nur ohne abgelehnte Zeilen und je Abruf einmal. HIN-D02 rechnet ab dem
  letzten Stand von der Bank, ohne einen seit dem Verknuepfen ab dem Verknuepfen.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from functools import partial
from typing import TYPE_CHECKING, Any, Protocol

from va_contracts import new_envelope
from va_contracts.events.v1 import (
    ALERT_RAISED,
    ANALYSIS_COMPLETED,
    COVERAGE_CHANGED,
    DEPOT_CHANGED,
    MAX_FETCHED_ACCOUNTS,
    NEWS_MATCHED,
    AlertRaisedV1,
    AnalysisCompletedV1,
    CoverageChangedV1,
    DepotChange,
    DepotChangedV1,
    NewsMatchedV1,
)
from va_contracts.portfolio import (
    MAX_BANK_IMPORTS,
    DepotAnalysisV1,
    HintParamsV1,
    TargetAllocationV1,
)
from va_platform.paging import walk

from ..domain.analysis import DepotAnalysis, analyze
from ..domain.candidates import candidates
from ..domain.depots import (
    BankImport,
    BankLink,
    CashLine,
    Depot,
    DepotError,
    Diff,
    HoldingLine,
    Snapshot,
    VersionConflict,
    bank_import,
    check_bank_link,
    check_holdings,
    check_name,
    diff,
    next_version,
)
from ..domain.hints import (
    NEWS_KINDS,
    AlertReasons,
    Hint,
    HintInput,
    TrackedHint,
    alert_reasons,
    evaluate,
    news_window,
    still_acknowledged,
    track,
)
from ..domain.holdings_file import (
    FileError,
    FileLine,
    ImportEntry,
    RejectedRow,
    compare,
    parse_holdings,
    write_holdings,
)
from ..domain.news import DepotNews, SecurityNews, group, matched
from ..domain.statement import Statement, StatementLines, statement_lines
from ..domain.valuation import DepotValue, Score, display_name, value_depot
from .analysis import analysis_input, fund_isins, fund_sizes, securities

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping
    from decimal import Decimal

    from va_contracts import Envelope
    from va_contracts.export import ExportCursorV1
    from va_contracts.portfolio import (
        BankImportOutcome,
        DepotKind,
        DepotState,
        HoldingUnit,
        SnapshotSource,
    )

    from ..domain.hints import Ack, SettingsVersion, StoredRun, StoredSettings
    from ..domain.news import NewsMention, ReadMarker
    from .market import MarketReader

log = logging.getLogger(__name__)

SOURCE = "va/portfolio"

# D9.3b: Versuche, den Stand der Bank zu speichern, wenn gleichzeitig jemand speichert
BANK_ATTEMPTS = 3
# D9.6: Meldung im Ergebnis, wenn alle Versuche an gleichzeitigen Speicherungen scheitern
BANK_CONFLICT = (
    "Der Depotstand wurde während der Übernahme mehrmals geändert; bitte den Abruf wiederholen"
)

EventFactory = Callable[[int], "Envelope[Any]"]  # Depot-ID -> Event
CoverageFactory = Callable[[list[str]], "Envelope[Any]"]  # ISINs -> Event


class DepotNotFound(LookupError):
    """Kein Depot dieses Nutzers (oder keine solche Version)."""


class ArchivedDepot(Exception):
    """Ein archiviertes Depot aendert sich erst nach dem Wiederherstellen."""


# D10.3: die Listen eines Depots im Datenexport, in der Reihenfolge von ``DepotExportV1``
EXPORT_SECTIONS = (
    "versions",
    "hint_params",
    "targets",
    "acks",
    "news_read",
    "bank_links",
    "bank_imports",
)
# So viele Zeilen liest der Export auf einmal; ein Depotstand hat bis zu 1000 Positionen
EXPORT_SNAPSHOTS = 25
EXPORT_ROWS = 500
type ExportItem = Snapshot | SettingsVersion | Ack | ReadMarker | BankLink | BankImport


class DepotStore(Protocol):
    """Depots im Schema ``portfolio``; jedes Schreiben mit seinem Event in einer Transaktion."""

    def create_depot(
        self,
        *,
        owner_user_id: int,
        kind: DepotKind,
        name: str,
        description: str | None,
        at: datetime,
        changed: EventFactory,
    ) -> Depot: ...

    def depots(self, owner_user_id: int, *, include_archived: bool) -> list[Depot]: ...

    def depot(self, depot_id: int) -> Depot | None: ...

    def rename(
        self,
        depot_id: int,
        *,
        name: str,
        description: str | None,
        at: datetime,
        event: Envelope[Any],
    ) -> None: ...

    def set_status(
        self, depot_id: int, status: DepotState, *, at: datetime, event: Envelope[Any]
    ) -> None: ...

    def newest_version(self, depot_id: int) -> int:
        """0 ohne gespeicherten Depotstand."""
        ...

    def summary(self, depot_id: int) -> tuple[int, int]:
        """(neueste Version, Zahl ihrer Positionen), ohne die Positionen zu laden; (0, 0) leer."""
        ...

    def held_isins(self) -> list[str]:
        """D3.3: die ISINs der neuesten Depotstaende aktiver Depots, aller Nutzer, sortiert."""
        ...

    def add_coverage(self, make: CoverageFactory, *, unless: list[str] | None = None) -> bool:
        """D3.3: liest ``held_isins`` und legt ``make(isins)`` in die Outbox, ausser die Menge ist
        gleich ``unless``. Nacheinander (eine Sperre), damit das juengste Event die juengste Menge
        nennt; ``False``, wenn nichts in die Outbox kam."""
        ...

    def snapshot(self, depot_id: int, version: int | None = None) -> Snapshot | None:
        """Der Depotstand ``version``, ohne Angabe der neueste; ``None``, wenn es ihn nicht gibt."""
        ...

    def snapshots(self, depot_id: int) -> list[Snapshot]:
        """Alle Depotstaende, aelteste zuerst."""
        ...

    def save_snapshot(
        self, snapshot: Snapshot, *, event: Envelope[Any], bank_import: BankImport | None = None
    ) -> None:
        """Wirft ``VersionConflict``, wenn die Version schon vergeben ist (gleichzeitig gespeichert)."""
        ...

    # --- D5.2: Laeufe der Analyse mit Hinweisen ---

    def active_depots(self) -> list[Depot]:
        """Alle aktiven Depots und Beobachtungslisten, aller Nutzer."""
        ...

    def latest_run(self, depot_id: int) -> StoredRun | None: ...

    def run_at(self, depot_id: int, at: datetime) -> StoredRun | None:
        """D7.4: der Lauf, der zum Zeitpunkt ``at`` galt."""
        ...

    def runs_between(self, depot_id: int, since: datetime, until: datetime) -> list[StoredRun]:
        """D7.4: die Laeufe nach ``since`` bis ``until``, aelteste zuerst."""
        ...

    # --- D5.3: Einstellungen und Kenntnisnahme ---

    def settings(self, depot_id: int) -> StoredSettings: ...

    def save_hint_params(
        self, depot_id: int, *, version: int, params: dict[str, Any], by: int, at: datetime
    ) -> None:
        """Wirft ``VersionConflict``, wenn die Version schon vergeben ist."""
        ...

    def save_target(
        self, depot_id: int, *, version: int, shares: dict[str, float], by: int, at: datetime
    ) -> None:
        """Wirft ``VersionConflict``, wenn die Version schon vergeben ist."""
        ...

    def acks(self, depot_id: int) -> dict[str, Ack]:
        """Je Schluessel die juengste Kenntnisnahme."""
        ...

    def save_ack(
        self,
        depot_id: int,
        *,
        key: str,
        user_id: int,
        run_id: int,
        measured: float | None,
        severity: str,
        at: datetime,
    ) -> None: ...

    def since_new(self, depot_id: int) -> dict[str, int]:
        """Je Schluessel der juengste Lauf, in dem der Hinweis neu war."""
        ...

    def export_rows(
        self, depot_id: int, section: str, *, offset: int, limit: int
    ) -> Sequence[ExportItem]:
        """D10.3: hoechstens ``limit`` Zeilen einer Liste des Datenexports (``EXPORT_SECTIONS``)
        ab der ``offset``-ten, in der Reihenfolge des Anfuegens; leer am Ende."""
        ...

    def save_run(
        self,
        depot_id: int,
        *,
        version: int,
        trigger: str,
        fingerprint: str,
        result: dict[str, Any],
        hints: Sequence[TrackedHint],
        at: datetime,
        events: Callable[[int], Sequence[Envelope[Any]]],
    ) -> int:
        """Lauf, Hinweise und Events (mit der ID des Laufs) in einer Transaktion."""
        ...

    # --- D6.4: Marke "gelesen bis" der News ---

    def read_until(self, depot_id: int, user_id: int) -> datetime | None:
        """Die juengste Marke des Nutzers fuer das Depot; ``None`` ohne."""
        ...

    def save_read_marker(
        self, depot_id: int, *, user_id: int, read_until: datetime, at: datetime
    ) -> None: ...

    # --- D9.3b: Depotkonto der Bank ---

    def bank_link(self, depot_id: int) -> BankLink | None:
        """Die juengste Zeile der Verknuepfung, auch eine geloeste; ``None`` ohne."""
        ...

    def bank_links(self, depot_ids: Collection[int]) -> dict[int, BankLink]:
        """Je Depot die juengste Zeile der Verknuepfung (Depots ohne fehlen)."""
        ...

    def linked_depots(self, owner_user_id: int, connection_id: int, account_id: int) -> list[int]:
        """Die Depots des Nutzers (auch archivierte), deren juengste Verknuepfung das Konto nennt."""
        ...

    def save_bank_link(self, link: BankLink, *, owner_user_id: int, event: Envelope[Any]) -> bool:
        """Zeile und Event in einer Transaktion; ``AccountLinked``, wenn ein anderes Depot des
        Nutzers das Konto haelt (seit D9.3c ebenso das Verrechnungskonto als Kasse). ``False``
        ohne Zeile, wenn die juengste Zeile des Depots schon dasselbe sagt (unter der Sperre
        geprueft, auch beim Loesen ohne Verknuepfung)."""
        ...

    def has_snapshot(self, depot_id: int, *, source: str, source_ref: str) -> bool:
        """Ob es einen Depotstand dieser Herkunft und Referenz gibt (ein Abruf einmal)."""
        ...

    def save_bank_import(self, item: BankImport) -> bool:
        """D9.6: ein Ergebnis ohne Depotstand; ``False``, wenn Depot und Abruf dieses Ergebnis
        schon haben (dieselbe Zustellung noch einmal)."""
        ...

    def bank_imports(
        self, depot_id: int, *, sync_id: str | None = None, limit: int | None = None
    ) -> list[BankImport]:
        """D9.6: die Ergebnisse der Abrufe, das juengste zuerst; ohne ``limit`` alle."""
        ...

    def last_bank_state(self, depot_id: int) -> datetime | None:
        """Zeitpunkt des juengsten Stands von der Bank; ``None`` ohne."""
        ...


@dataclass(frozen=True)
class Comparison:
    """D5.5: Pruefkandidaten zu einer Aktie; ``enabled`` falsch, solange sie aus sind."""

    isin: str
    enabled: bool
    sector: str | None = None
    scoring_run_id: int | None = None
    as_of: date | None = None
    candidates: list[Score] = field(default_factory=list)


@dataclass(frozen=True)
class DepotSummary:
    depot: Depot
    version: int  # 0: noch kein Depotstand
    positions: int
    valuation: DepotValue | None = None  # D3.4: ohne Marktdaten keine
    bank_link: BankLink | None = None  # D9.3b: nur verknuepft, geloest ist leer


@dataclass(frozen=True)
class ExportRow:
    """D10.3: eine Zeile des Datenexports; ohne ``item`` nur das Depot selbst."""

    summary: DepotSummary
    at: ExportCursorV1
    item: ExportItem | None


@dataclass(frozen=True)
class ImportPreview:
    base_version: int
    entries: list[ImportEntry]
    rejected: tuple[RejectedRow, ...]
    pending: frozenset[str]  # ISINs ohne Stammdaten; leer ohne Marktdaten
    # D8.4: nur bei einem Bestand aus depot-gateway
    as_of: date | None = None
    warnings: tuple[str, ...] = ()
    # F27: Anzeigename je ISIN, soweit bekannt
    names: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class HistoryEntry:
    version: int
    source: SnapshotSource
    created_at: datetime
    created_by: int | None
    positions: int
    diff: Diff


@dataclass(frozen=True)
class Evaluated:
    """D5.2: Analyse und Hinweise eines Depotstands, vor dem Speichern."""

    version: int
    analysis: DepotAnalysis
    hints: list[Hint]


def _fingerprint(version: int, result: dict[str, Any], hints: Sequence[Hint]) -> str:
    """Gleich, wenn sich weder Depotstand noch Analyse noch Hinweise geaendert haben."""
    payload = {"version": version, "analysis": result, "hints": [asdict(h) for h in hints]}
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


def _analysis_completed(depot: Depot, run_id: int, tracked: Sequence[TrackedHint]) -> Envelope[Any]:
    """D5.2: nur IDs und Zahlen; erledigte Hinweise zaehlen nicht."""
    active = [t for t in tracked if t.status != "resolved"]

    def count(severity: str) -> int:
        return sum(t.hint.severity == severity for t in active)

    return new_envelope(
        ANALYSIS_COMPLETED,
        AnalysisCompletedV1(
            depot_id=depot.id,
            owner_user_id=depot.owner_user_id,
            analysis_run_id=run_id,
            critical=count("critical"),
            warning=count("warning"),
            info=count("info"),
            new=sum(t.status == "new" for t in active),
        ),
        source=SOURCE,
    )


def _run_events(
    depot: Depot, run_id: int, tracked: Sequence[TrackedHint], reasons: AlertReasons
) -> list[Envelope[Any]]:
    """D5.2 das Ergebnis des Laufs, D7.7 (BER-10) dazu der Anlass einer Sofortmeldung."""
    events = [_analysis_completed(depot, run_id, tracked)]
    if reasons:
        alert = AlertRaisedV1(
            depot_id=depot.id,
            owner_user_id=depot.owner_user_id,
            analysis_run_id=run_id,
            critical=reasons.critical,
            adhoc=reasons.adhoc,
        )
        events.append(new_envelope(ALERT_RAISED, alert, source=SOURCE))
    return events


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _aware(moment: datetime) -> datetime:
    """Ein Zeitpunkt ohne Zone gilt als UTC (das web-api nimmt nur Zeitpunkte mit Zone an)."""
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _bank_cash(
    depot_id: int, cash_account_id: int | None, balances: Mapping[int, tuple[str, Decimal]]
) -> tuple[CashLine, ...] | None:
    """D9.3c: die Kasse aus dem Saldo des Verrechnungskontos; ``None``: Die Kasse bleibt. Ohne
    Schalter still, sonst bei Minus, fremder Waehrung oder fehlendem Saldo eine Warnung (nur die
    ID des Depots, nie der Betrag)."""
    if cash_account_id is None:
        return None
    balance = balances.get(cash_account_id)
    if balance is None:
        log.warning("Depot %s: Saldo des Verrechnungskontos fehlt - Kasse bleibt", depot_id)
        return None
    currency, amount = balance
    if currency != "EUR":
        log.warning(
            "Depot %s: Saldo des Verrechnungskontos in fremder Währung - Kasse bleibt", depot_id
        )
        return None
    if amount < 0:
        log.warning("Depot %s: Verrechnungskonto im Minus - Kasse bleibt", depot_id)
        return None
    return (CashLine(amount),)


def _coverage(isins: list[str]) -> Envelope[Any]:
    return new_envelope(COVERAGE_CHANGED, CoverageChangedV1(isins=isins), source=SOURCE)


def _changed(depot_id: int, owner: int, change: DepotChange, version: int) -> Envelope[Any]:
    data = DepotChangedV1(depot_id=depot_id, owner_user_id=owner, change=change, version=version)
    return new_envelope(DEPOT_CHANGED, data, source=SOURCE)


class DepotService:
    def __init__(
        self,
        store: DepotStore,
        *,
        clock: Callable[[], datetime] = _utcnow,
        flush: Callable[[], object] | None = None,
        market: MarketReader | None = None,
    ) -> None:
        self._store = store
        self._clock = clock
        self._flush = flush
        self._market = market

    # --- Depots -----------------------------------------------------------------------

    def list(self, user_id: int, *, include_archived: bool = False) -> list[DepotSummary]:
        return self._summaries(self._store.depots(user_id, include_archived=include_archived))

    def create(
        self, user_id: int, kind: DepotKind, name: str, description: str | None
    ) -> DepotSummary:
        clean, text = check_name(name, description)
        depot = self._store.create_depot(
            owner_user_id=user_id,
            kind=kind,
            name=clean,
            description=text,
            at=self._clock(),
            changed=lambda depot_id: _changed(depot_id, user_id, "created", 0),
        )
        self._after_write()
        return DepotSummary(depot, 0, 0)  # neu: ohne Depotstand und ohne Depotkonto

    def get(self, user_id: int, depot_id: int) -> DepotSummary:
        return self._summaries([self._owned(user_id, depot_id)])[0]

    def update(
        self, user_id: int, depot_id: int, name: str, description: str | None
    ) -> DepotSummary:
        depot = self._writable(user_id, depot_id)
        clean, text = check_name(name, description)
        version = self._store.newest_version(depot.id)
        self._store.rename(
            depot.id,
            name=clean,
            description=text,
            at=self._clock(),
            event=_changed(depot.id, user_id, "renamed", version),
        )
        self._after_write()
        return self.get(user_id, depot_id)

    def archive(self, user_id: int, depot_id: int) -> DepotSummary:
        return self._set_status(user_id, depot_id, "archived")

    def restore(self, user_id: int, depot_id: int) -> DepotSummary:
        return self._set_status(user_id, depot_id, "active")

    def _set_status(self, user_id: int, depot_id: int, status: DepotState) -> DepotSummary:
        depot = self._owned(user_id, depot_id)
        if depot.status != status:
            change: DepotChange = "archived" if status == "archived" else "restored"
            before = self._held()
            self._store.set_status(
                depot.id,
                status,
                at=self._clock(),
                event=_changed(depot.id, user_id, change, self._store.newest_version(depot.id)),
            )
            self._coverage_since(before)
            self._after_write()
        return self.get(user_id, depot_id)

    # --- Depotstaende -------------------------------------------------------------------

    def holdings(self, user_id: int, depot_id: int, version: int | None = None) -> Snapshot:
        """Der Depotstand ``version`` (ohne Angabe der neueste); Version 0 ist leer."""
        depot = self._owned(user_id, depot_id)
        if version == 0:
            return Snapshot(depot.id, 0)
        found = self._store.snapshot(depot.id, version)
        if found is not None:
            return found
        if version is None:
            return Snapshot(depot.id, 0)
        msg = f"Depot {depot_id} hat keine Version {version}"
        raise DepotNotFound(msg)

    def save(
        self,
        user_id: int,
        depot_id: int,
        base_version: int,
        lines: Sequence[HoldingLine],
        cash: Sequence[CashLine],
        *,
        source: SnapshotSource = "manual",
        source_ref: str | None = None,
    ) -> Snapshot:
        """Ein neuer Depotstand; wirft ``VersionConflict`` auf eine veraltete Basis."""
        depot = self._writable(user_id, depot_id)
        checked, cash_lines = check_holdings(depot.kind, lines, cash)
        version = next_version(newest=self._store.newest_version(depot.id), base=base_version)
        snapshot = Snapshot(
            depot_id=depot.id,
            version=version,
            source=source,
            created_at=self._clock(),
            created_by=user_id,
            lines=checked,
            cash=cash_lines,
            source_ref=source_ref,
        )
        before = self._held()
        self._store.save_snapshot(snapshot, event=_changed(depot.id, user_id, "holdings", version))
        self._coverage_since(before)
        # D5.2: der neue Depotstand bekommt gleich seine Analyse; ein Fehler kostet nur sie
        try:
            self._refresh(depot, "holdings")
        except Exception:
            log.warning("Analyse von Depot %s nicht gespeichert", depot.id, exc_info=True)
        self._after_write()
        return snapshot

    def history(self, user_id: int, depot_id: int) -> list[HistoryEntry]:
        """Alle Depotstaende, neueste zuerst, mit dem Unterschied zum vorherigen."""
        depot = self._owned(user_id, depot_id)
        entries: list[HistoryEntry] = []
        previous: tuple[HoldingLine, ...] = ()
        for snap in self._store.snapshots(depot.id):
            # Gespeicherte Staende haben immer Herkunft und Zeitpunkt (nur Version 0 nicht)
            assert snap.source is not None
            assert snap.created_at is not None
            entries.append(
                HistoryEntry(
                    version=snap.version,
                    source=snap.source,
                    created_at=snap.created_at,
                    created_by=snap.created_by,
                    positions=len(snap.lines),
                    diff=diff(previous, snap.lines),
                )
            )
            previous = snap.lines
        return entries[::-1]

    def export(self, user_id: int, after: ExportCursorV1 | None = None) -> Iterator[ExportRow]:
        """D3.2 (NUT-12): alle Depots des Nutzers, auch archivierte, mit allen Depotstaenden,
        Einstellungen, Kenntnisnahmen, Marken "gelesen bis", Verknuepfungen und Ergebnissen der
        Abrufe (``EXPORT_SECTIONS``). Seit D10.3 Zeile fuer Zeile, ab der hinter ``after``;
        gelesen wird erst beim Durchlaufen. Nur eigene Depots, gleich was ``after`` nennt."""
        for depot in self._store.depots(user_id, include_archived=True):
            if after is not None and depot.id < after.id:
                continue
            summary = self._summary(depot)  # ohne Bewertung: nur, was der Nutzer erfasst hat
            read = partial(self._export_rows, depot.id)
            for at, item in walk(depot.id, EXPORT_SECTIONS, read, after):
                yield ExportRow(summary, at, item)

    def _export_rows(self, depot_id: int, section: str, offset: int) -> Sequence[ExportItem]:
        limit = EXPORT_SNAPSHOTS if section == "versions" else EXPORT_ROWS
        return self._store.export_rows(depot_id, section, offset=offset, limit=limit)

    # --- Depotkonto der Bank (D9.3b) --------------------------------------------------

    def link_bank(
        self,
        user_id: int,
        depot_id: int,
        *,
        connection_id: int | None,
        account_id: int | None,
        cash_account_id: int | None = None,
    ) -> DepotSummary:
        """Das Depot mit einem Depotkonto verknuepfen oder ohne IDs loesen (BANK-08). Den Besitz
        von Verbindung und Konto hat das web-api bei depot-gateway geprueft. Dieselbe Verknuepfung
        noch einmal aendert nichts; ``AccountLinked``, wenn ein anderes Depot des Nutzers das Konto
        haelt (auch ein archiviertes). ``cash_account_id`` (D9.3c): Der Saldo dieses
        Verrechnungskontos ersetzt bei jedem Abruf die Kasse; leer heisst aus."""
        depot = self._writable(user_id, depot_id)
        check_bank_link(depot.kind, connection_id, account_id, cash_account_id)
        link = BankLink(
            depot_id=depot.id,
            connection_id=connection_id,
            account_id=account_id,
            cash_account_id=cash_account_id,
            at=self._clock(),
            created_by=user_id,
        )
        version = self._store.newest_version(depot.id)
        written = self._store.save_bank_link(
            link,
            owner_user_id=user_id,
            event=_changed(depot.id, user_id, "bank_link", version),
        )
        if written:
            # HIN-D02 haengt an der Verknuepfung; ein Fehler kostet nur die Analyse
            try:
                self._refresh(depot, "settings")
            except Exception:
                log.warning("Analyse von Depot %s nicht gespeichert", depot.id, exc_info=True)
            self._after_write()
        return self.get(user_id, depot_id)

    def cash_accounts(self, user_id: int, connection_id: int) -> list[int]:
        """D9.3c: die Verrechnungskonten der Verbindung, die ein aktives Depot des Nutzers als
        Kasse eingeschaltet hat, je Konto einmal. Nur fuer diese fragt depot-gateway den Saldo,
        hoechstens fuer ``MAX_FETCHED_ACCOUNTS`` (die kleinsten IDs); die uebrigen Depots
        behalten ihre Kasse."""
        active = [d.id for d in self._store.depots(user_id, include_archived=False)]
        ids = sorted(
            {
                link.cash_account_id
                for link in self._store.bank_links(active).values()
                if link.connection_id == connection_id and link.cash_account_id is not None
            }
        )
        return ids[:MAX_FETCHED_ACCOUNTS]

    def bank_fetched(
        self,
        user_id: int,
        connection_id: int,
        *,
        sync_id: str,
        fetched_at: datetime,
        accounts: Sequence[tuple[int, Statement]],
        balances: Mapping[int, tuple[str, Decimal]] | None = None,
    ) -> list[int]:
        """Ein Abruf bei der Bank (``priv.va.bank.holdings.fetched``): je Depotkonto, das ein
        aktives Depot des Nutzers verknuepft, ein Depotstand mit Herkunft ``bank``. Gibt die
        Depots mit neuem Stand zurueck. Ein Abruf, der aelter ist als der juengste Stand von der
        Bank, aendert nichts (erneute Zustellung). Wirft nicht fuer ein einzelnes Depot; im Log
        nur IDs und Zahlen (Gruende und Warnungen zitieren die Quelle). ``balances`` (D9.3c):
        Waehrung und Saldo je Verrechnungskonto; mit Schalter ersetzt er die Kasse."""
        saved: list[int] = []
        for account_id, statement in accounts:
            for depot_id in self._store.linked_depots(user_id, connection_id, account_id):
                depot = self._store.depot(depot_id)
                if depot is None or depot.owner_user_id != user_id or depot.status != "active":
                    continue
                if self._store.has_snapshot(depot.id, source="bank", source_ref=sync_id):
                    continue  # derselbe Abruf noch einmal
                last = self._store.last_bank_state(depot.id)
                if last is not None and _aware(fetched_at) < _aware(last):
                    # erneut zugestellt, nachdem ein neuerer Abruf schon gespeichert war
                    log.info(
                        "Depot %s: Abruf %s älter als der Stand von der Bank", depot.id, sync_id
                    )
                    self._record(depot.id, sync_id, fetched_at, "outdated")
                    continue
                link = self._store.bank_link(depot.id)
                cash = _bank_cash(
                    depot.id, None if link is None else link.cash_account_id, balances or {}
                )
                if self._save_bank_state(
                    depot, statement, sync_id=sync_id, at=fetched_at, cash=cash
                ):
                    saved.append(depot.id)
        return saved

    def _save_bank_state(
        self,
        depot: Depot,
        statement: Statement,
        *,
        sync_id: str,
        at: datetime,
        cash: tuple[CashLine, ...] | None = None,
    ) -> bool:
        """Der Bestand als neuer Depotstand auf den neuesten; speichert gleichzeitig jemand,
        noch einmal auf dessen Stand (hoechstens ``BANK_ATTEMPTS`` Mal). Notiz und Einstand
        kommen aus dem juengsten Stand mit Positionen: Ein leerer Abruf dazwischen loescht sie
        nicht. Die Kasse bleibt, ausser ``cash`` ersetzt sie (D9.3c). Seit D9.6 mit Ergebnis
        (``BankImport``): gespeichert in derselben Transaktion wie der Depotstand, sonst einzeln.
        Hat eine zweite Zustellung desselben Abrufs inzwischen gespeichert, endet der Versuch."""
        for attempt in range(BANK_ATTEMPTS):
            if attempt and self._store.has_snapshot(depot.id, source="bank", source_ref=sync_id):
                return False  # dieselbe Zustellung gleichzeitig, ihr Ergebnis gilt
            current = self._store.snapshot(depot.id) or Snapshot(depot.id, 0)
            known = current if current.lines else self._last_with_lines(depot.id, current)
            result: StatementLines | None = None
            try:
                result, _ = self._statement_lines(depot, statement, known, allow_empty=True)
                if result.rejected:
                    log.warning(
                        "Depot %s: %d Zeilen vom Abruf nicht erkannt - kein Depotstand",
                        depot.id,
                        len(result.rejected),
                    )
                    self._record(
                        depot.id,
                        sync_id,
                        at,
                        "rejected",
                        rejected=result.rejected,
                        warnings=result.warnings,
                    )
                    return False
                lines, checked_cash = check_holdings(
                    depot.kind, result.lines, current.cash if cash is None else cash
                )
            except (DepotError, FileError) as error:
                log.warning(
                    "Depot %s: Bestand vom Abruf nicht übernommen (%s)",
                    depot.id,
                    type(error).__name__,
                )
                warnings = () if result is None else result.warnings
                self._record(depot.id, sync_id, at, "failed", warnings=warnings, message=str(error))
                return False
            version = current.version + 1
            snapshot = Snapshot(
                depot_id=depot.id,
                version=version,
                source="bank",
                created_at=self._clock(),
                lines=lines,
                cash=checked_cash,
                source_ref=sync_id,
                as_of=at,
            )
            before = self._held()
            outcome = bank_import(
                depot.id,
                sync_id,
                fetched_at=at,
                created_at=snapshot.created_at or self._clock(),
                outcome="saved",
                version=version,
                warnings=result.warnings,
            )
            try:
                self._store.save_snapshot(
                    snapshot,
                    event=_changed(depot.id, depot.owner_user_id, "holdings", version),
                    bank_import=outcome,
                )
            except VersionConflict:
                continue
            self._coverage_since(before)
            try:
                self._refresh(depot, "holdings")
            except Exception:
                log.warning("Analyse von Depot %s nicht gespeichert", depot.id, exc_info=True)
            self._after_write()
            return True
        log.warning(
            "Depot %s: Stand vom Abruf nach %d Versuchen nicht gespeichert", depot.id, BANK_ATTEMPTS
        )
        self._record(depot.id, sync_id, at, "failed", message=BANK_CONFLICT)
        return False

    def _record(
        self,
        depot_id: int,
        sync_id: str,
        fetched_at: datetime,
        outcome: BankImportOutcome,
        *,
        rejected: Sequence[RejectedRow] = (),
        warnings: Sequence[str] = (),
        message: str | None = None,
    ) -> None:
        """D9.6: ein Ergebnis ohne Depotstand; dieselbe Zustellung noch einmal ergibt keine
        zweite Zeile. Scheitert das Speichern, bleibt es beim Log (nur der Typ: Gruende und
        Meldung zitieren die Bank, die Ausnahme der Datenbank nennt sie in den Parametern)."""
        item = bank_import(
            depot_id,
            sync_id,
            fetched_at=fetched_at,
            created_at=self._clock(),
            outcome=outcome,
            rejected=rejected,
            warnings=warnings,
            message=message,
        )
        try:
            self._store.save_bank_import(item)
        except Exception as error:
            log.warning(
                "Depot %s: Ergebnis des Abrufs nicht gespeichert (%s)",
                depot_id,
                type(error).__name__,
            )

    def bank_imports(
        self,
        user_id: int,
        depot_id: int,
        *,
        sync_id: str | None = None,
        limit: int = MAX_BANK_IMPORTS,
    ) -> list[BankImport]:
        """D9.6: was aus den Abrufen bei der Bank fuer das Depot wurde, das juengste zuerst;
        mit ``sync_id`` nur fuer diesen Abruf. Auch fuer archivierte Depots."""
        depot = self._owned(user_id, depot_id)
        return self._store.bank_imports(depot.id, sync_id=sync_id, limit=limit)

    def _last_with_lines(self, depot_id: int, current: Snapshot) -> Snapshot:
        """Der juengste Depotstand mit Positionen, ohne einen ``current``."""
        if current.version == 0:
            return current
        return next((s for s in reversed(self._store.snapshots(depot_id)) if s.lines), current)

    # --- Datei im eigenen Format (D3.5) ------------------------------------------------

    def preview_import(self, user_id: int, depot_id: int, content: bytes) -> ImportPreview:
        """Abgleich der Datei mit dem aktuellen Depotstand; speichert nichts."""
        depot = self._writable(user_id, depot_id)
        parsed = parse_holdings(content, depot.kind)
        current = self._store.snapshot(depot.id) or Snapshot(depot.id, 0)
        lines, securities = self._with_units(parsed.lines, current.lines)
        pending = (
            frozenset()
            if securities is None
            else frozenset(line.isin for line in lines if line.isin not in securities)
        )
        entries = compare(current.lines, lines)
        return ImportPreview(
            current.version,
            entries,
            parsed.rejected,
            pending,
            names=self.names(entry.isin for entry in entries),
        )

    def import_file(
        self, user_id: int, depot_id: int, base_version: int, content: bytes
    ) -> Snapshot:
        """Die Datei als neuer Depotstand; ``DepotError``, wenn eine Zeile nicht erkannt ist."""
        depot = self._writable(user_id, depot_id)
        parsed = parse_holdings(content, depot.kind)
        if parsed.rejected:
            first = parsed.rejected[0]
            msg = (
                f"{len(parsed.rejected)} Zeilen der Datei sind nicht erkannt"
                f" (Zeile {first.line}: {first.reason})"
            )
            raise DepotError(msg)
        current = self._store.snapshot(depot.id) or Snapshot(depot.id, 0)
        lines, _ = self._with_units(parsed.lines, current.lines)
        return self.save(
            user_id,
            depot_id,
            base_version,
            lines,
            current.cash,
            source="import",
            source_ref=hashlib.sha256(content).hexdigest(),
        )

    # --- Bestand aus depot-gateway (D8.4) ----------------------------------------------

    def preview_statement(self, user_id: int, depot_id: int, statement: Statement) -> ImportPreview:
        """Abgleich eines normierten Bestands (Datei in fremdem Format) mit dem aktuellen
        Depotstand, wie eine Datei im eigenen Format; speichert nichts."""
        depot = self._writable(user_id, depot_id)
        current = self._store.snapshot(depot.id) or Snapshot(depot.id, 0)
        result, classes = self._statement_lines(depot, statement, current)
        pending = (
            frozenset()
            if classes is None
            else frozenset(line.isin for line in result.lines if line.isin not in classes)
        )
        entries = compare(current.lines, result.lines)
        return ImportPreview(
            current.version,
            entries,
            result.rejected,
            pending,
            as_of=statement.as_of,
            warnings=result.warnings,
            names=self.names(entry.isin for entry in entries),
        )

    def import_statement(
        self,
        user_id: int,
        depot_id: int,
        base_version: int,
        statement: Statement,
        *,
        file_sha256: str,
    ) -> Snapshot:
        """Der Bestand als neuer Depotstand (Herkunft ``import``, ``source_ref`` der SHA-256 der
        Datei); ``DepotError``, wenn eine Zeile nicht erkannt ist. Die Kasse bleibt."""
        depot = self._writable(user_id, depot_id)
        current = self._store.snapshot(depot.id) or Snapshot(depot.id, 0)
        result, _ = self._statement_lines(depot, statement, current)
        if result.rejected:
            first = result.rejected[0]
            msg = (
                f"{len(result.rejected)} Zeilen der Datei sind nicht erkannt"
                f" (Zeile {first.line}: {first.reason})"
            )
            raise DepotError(msg)
        return self.save(
            user_id,
            depot_id,
            base_version,
            result.lines,
            current.cash,
            source="import",
            source_ref=file_sha256,
        )

    def _statement_lines(
        self, depot: Depot, statement: Statement, current: Snapshot, *, allow_empty: bool = False
    ) -> tuple[StatementLines, dict[str, str] | None]:
        """Die Positionen des Bestands und die Anlageklassen laut Stammdaten (``None`` ohne)."""
        if depot.kind == "watchlist":
            msg = "Eine Beobachtungsliste übernimmt keinen Bestand mit Mengen"
            raise DepotError(msg)
        classes = self._asset_classes({row.isin for row in statement.rows})
        known = {line.isin: line for line in current.lines}
        isins = {row.isin for row in statement.rows}
        if classes is None:  # ohne Marktdaten: nur der bisherige Depotstand weiss es
            bonds = {i for i in isins if i in known and known[i].unit == "nominal"}
            unclassified = isins - bonds
        else:
            unclassified = {i for i in isins if i not in classes}
            bonds = {i for i in isins if classes.get(i) == "bond"} | {
                i for i in unclassified if i in known and known[i].unit == "nominal"
            }
            unclassified -= bonds
        result = statement_lines(
            statement,
            bonds=bonds,
            unclassified=unclassified,
            known=known,
            allow_empty=allow_empty,
        )
        return result, classes

    def names(self, isins: Iterable[str]) -> dict[str, str]:
        """F27: der Anzeigename je ISIN (``display_name``), soweit Stammdaten oder ein
        Bewertungslauf ihn kennen; ohne lesbare Marktdaten keiner (die ISIN steht dann da)."""
        wanted = set(isins)
        if self._market is None or not wanted:
            return {}
        try:
            market = self._market.market(wanted)
        except Exception:
            log.warning("Marktdaten nicht lesbar - Namen ohne sie", exc_info=True)
            return {}
        names = {
            isin: display_name(market.securities.get(isin), market.scores.get(isin))
            for isin in wanted
        }
        return {isin: name for isin, name in names.items() if name}

    def _asset_classes(self, isins: set[str]) -> dict[str, str] | None:
        """Anlageklasse je ISIN aus den Stammdaten; ``None``, wenn sie nicht lesbar sind."""
        if self._market is None:
            return None
        try:
            copies = self._market.market(isins).securities
        except Exception:
            log.warning("Stammdaten nicht lesbar - Einheit ohne sie", exc_info=True)
            return None
        return {isin: info.asset_class for isin, info in copies.items()}

    def export_file(
        self, user_id: int, depot_id: int, version: int | None = None
    ) -> tuple[str, bytes]:
        """Die Positionen eines Depotstands im eigenen Format; der Name enthaelt nur Zahlen."""
        snapshot = self.holdings(user_id, depot_id, version)
        return f"depot-{depot_id}-v{snapshot.version}.csv", write_holdings(snapshot.lines)

    def _with_units(
        self, lines: Sequence[FileLine], current: Sequence[HoldingLine]
    ) -> tuple[list[HoldingLine], set[str] | None]:
        """Die Einheit fuer Zeilen ohne: bisherige der ISIN, sonst nach den Stammdaten."""
        known: dict[str, HoldingUnit] = {line.isin: line.unit for line in current}
        securities = self._asset_classes({line.isin for line in lines})
        bonds = {isin for isin, kind in (securities or {}).items() if kind == "bond"}

        def unit(line: FileLine) -> HoldingUnit:
            if line.unit is not None:
                return line.unit
            fallback: HoldingUnit = "nominal" if line.isin in bonds else "pieces"
            return known.get(line.isin) or fallback

        resolved = [
            HoldingLine(line.isin, line.quantity, unit(line), line.cost_basis_eur, line.note)
            for line in lines
        ]
        return resolved, None if securities is None else set(securities)

    # --- News (D6.4) -------------------------------------------------------------------

    def news(
        self,
        user_id: int,
        depot_id: int,
        *,
        isin: str | None = None,
        kinds: Sequence[str] = (),
        since: datetime | None = None,
        limit: int = 50,
    ) -> DepotNews | None:
        """Die Meldungen zu den Positionen des neuesten Depotstands, neueste zuerst; ``None`` ohne
        lesbare Kopien. Ein Wertpapier, das nicht im Depot steht, ist unbekannt."""
        depot = self._owned(user_id, depot_id)
        snapshot = self._store.snapshot(depot.id) or Snapshot(depot.id, 0)
        isins = {line.isin for line in snapshot.lines}
        if isin is not None:
            if isin not in isins:
                msg = f"Kein Wertpapier {isin} im Depot"
                raise DepotNotFound(msg)
            isins = {isin}
        read_until = self._store.read_until(depot.id, user_id)
        if self._market is None:
            return None
        try:
            mentions = self._market.news(
                isins, since=since and _aware(since), kinds=kinds, limit=limit
            )
        except Exception:
            log.warning("News nicht lesbar", exc_info=True)
            return None
        return DepotNews(depot.id, read_until, group(mentions, read_until))

    def security_news(
        self,
        user_id: int,
        isin: str,
        *,
        kinds: Sequence[str] = (),
        since: datetime | None = None,
        limit: int = 50,
    ) -> SecurityNews | None:
        """D6.5: die News zu einem Wertpapier, nur wenn es im neuesten Depotstand eines eigenen
        aktiven Depots steht (sonst unbekannt); "neu" gegen die juengste Marke dieser Depots."""
        holding = [
            depot
            for depot in self._store.depots(user_id, include_archived=False)
            if (snapshot := self._store.snapshot(depot.id)) is not None
            and any(line.isin == isin for line in snapshot.lines)
        ]
        if not holding:
            msg = f"Kein Wertpapier {isin} in einem eigenen Depot"
            raise DepotNotFound(msg)
        marks = [m for d in holding if (m := self._store.read_until(d.id, user_id)) is not None]
        read_until = max(marks) if marks else None
        if self._market is None:
            return None
        try:
            mentions = self._market.news(
                {isin}, since=since and _aware(since), kinds=kinds, limit=limit
            )
        except Exception:
            log.warning("News nicht lesbar", exc_info=True)
            return None
        return SecurityNews(isin, read_until, group(mentions, read_until))

    def mark_read(
        self, user_id: int, depot_id: int, read_until: datetime | None = None
    ) -> datetime:
        """Die Marke "gelesen bis"; leer oder in der Zukunft: jetzt. Auch fuer ein archiviertes
        Depot, die Marke aendert nichts am Depot."""
        depot = self._owned(user_id, depot_id)
        now = self._clock()
        until = now if read_until is None else min(_aware(read_until), now)
        self._store.save_read_marker(depot.id, user_id=user_id, read_until=until, at=now)
        return until

    def held_isins(self) -> list[str]:
        """Die ISINs der neuesten Depotstaende aktiver Depots aller Nutzer (fuer die News)."""
        return self._store.held_isins()

    def news_matched(self, new: Sequence[NewsMention]) -> list[Envelope[Any]]:
        """Je aktivem Depot mit neuen Meldungen ``portfolio.news.matched`` an den Besitzer."""
        if not new:
            return []
        depots = []
        for depot in self._store.active_depots():
            snapshot = self._store.snapshot(depot.id)
            isins = {line.isin for line in snapshot.lines} if snapshot else set()
            depots.append((depot.id, depot.owner_user_id, isins))
        return [
            new_envelope(
                NEWS_MATCHED,
                NewsMatchedV1(
                    depot_id=m.depot_id, owner_user_id=m.owner_user_id, count=m.count, adhoc=m.adhoc
                ),
                source=SOURCE,
            )
            for m in matched(new, depots)
        ]

    # --- Abdeckung (D3.3) ---------------------------------------------------------------

    def announce_coverage(self) -> None:
        """Die ganze Abdeckung melden, auch unveraendert (Start und taeglich): So kommt eine
        verlorene Meldung an, und market-data loest eine ISIN, die einmal scheiterte, neu auf."""
        self._store.add_coverage(_coverage)
        self._after_write()

    def _held(self) -> list[str] | None:
        try:
            return self._store.held_isins()
        except Exception:
            log.warning("Abdeckung nicht lesbar - sie geht nach der Aenderung raus", exc_info=True)
            return None

    def _coverage_since(self, before: list[str] | None) -> None:
        """Meldet die Abdeckung, wenn sie sich seit ``before`` geaendert hat (``None``: immer).
        Ein Fehler hier kostet nicht die Aenderung selbst; die naechste Meldung holt ihn nach."""
        try:
            self._store.add_coverage(_coverage, unless=before)
        except Exception:
            log.warning(
                "Abdeckung nicht gemeldet - die naechste Meldung holt es nach", exc_info=True
            )

    # --- intern -----------------------------------------------------------------------

    def _owned(self, user_id: int, depot_id: int) -> Depot:
        depot = self._store.depot(depot_id)
        if depot is None or depot.owner_user_id != user_id:
            msg = f"Kein Depot {depot_id}"
            raise DepotNotFound(msg)
        return depot

    def _writable(self, user_id: int, depot_id: int) -> Depot:
        depot = self._owned(user_id, depot_id)
        if depot.status == "archived":
            msg = f"Depot {depot_id} ist archiviert"
            raise ArchivedDepot(msg)
        return depot

    def analysis(self, user_id: int, depot_id: int) -> DepotAnalysis | None:
        """D4.4: Analyse des neuesten Depotstands; ``None`` ohne lesbare Marktdaten."""
        evaluated = self._evaluate(self._owned(user_id, depot_id))
        return None if evaluated is None else evaluated.analysis

    def hints(self, user_id: int, depot_id: int) -> StoredRun | None:
        """D5.2: der juengste Lauf mit Hinweisen; ohne Lauf wird zuerst einer gerechnet."""
        depot = self._owned(user_id, depot_id)
        if self._store.latest_run(depot.id) is None:
            self._refresh(depot, "request")
        return self._store.latest_run(depot.id)

    def comparison(self, user_id: int, depot_id: int, isin: str) -> Comparison | None:
        """D5.5, HIN-06: Pruefkandidaten zu einer Aktie des neuesten Depotstands.

        Ein Wertpapier, das nicht im Depot steht, ist unbekannt (wie ein fremdes Depot). Solange
        die Pruefkandidaten in den Schwellen aus sind, ``enabled`` falsch und keine Titel;
        ``None`` ohne lesbare Marktdaten.
        """
        depot = self._owned(user_id, depot_id)
        snapshot = self._store.snapshot(depot.id) or Snapshot(depot.id, 0)
        held = {line.isin for line in snapshot.lines}
        if isin not in held:
            msg = f"Kein Wertpapier {isin} im Depot"
            raise DepotNotFound(msg)
        if not self.candidates_enabled(depot.id):
            return Comparison(isin, enabled=False)
        if self._market is None:
            return None
        try:
            score = self._market.market([isin]).scores.get(isin)
            universe = self._market.universe(score.scoring_run_id) if score else []
        except Exception:
            log.warning("Marktdaten nicht lesbar - kein Vergleich", exc_info=True)
            return None
        if score is None:
            return Comparison(isin, enabled=True)
        return Comparison(
            isin,
            enabled=True,
            sector=score.sector,
            scoring_run_id=score.scoring_run_id,
            as_of=score.as_of,
            candidates=candidates(score, universe, held),
        )

    def candidates_enabled(self, depot_id: int) -> bool:
        """D5.5: Pruefkandidaten in den Schwellen eingeschaltet (``HintParamsV1.candidates``)."""
        settings = self._store.settings(depot_id)
        return HintParamsV1.model_validate(settings.hint_params).candidates

    def settings(self, user_id: int, depot_id: int) -> StoredSettings:
        """D5.3: Schwellen und Zielallokation, ohne gespeicherte die Standardwerte."""
        return self._store.settings(self._owned(user_id, depot_id).id)

    def save_hint_params(
        self, user_id: int, depot_id: int, base_version: int, params: HintParamsV1
    ) -> StoredSettings:
        """Neue Schwellen auf ``base_version``; danach rechnet das Depot neu."""
        depot = self._writable(user_id, depot_id)
        current = self._store.settings(depot.id)
        version = next_version(newest=current.hint_params_version, base=base_version)
        self._store.save_hint_params(
            depot.id,
            version=version,
            params=params.model_dump(mode="json"),
            by=user_id,
            at=self._clock(),
        )
        return self._after_settings(depot)

    def save_target(
        self, user_id: int, depot_id: int, base_version: int, target: TargetAllocationV1
    ) -> StoredSettings:
        """Neue Zielallokation auf ``base_version`` (leer: ohne Ziel); danach rechnet das Depot neu."""
        depot = self._writable(user_id, depot_id)
        current = self._store.settings(depot.id)
        version = next_version(newest=current.target_version, base=base_version)
        self._store.save_target(
            depot.id,
            version=version,
            shares={str(k): v for k, v in target.shares.items()},
            by=user_id,
            at=self._clock(),
        )
        return self._after_settings(depot)

    def acknowledge(self, user_id: int, depot_id: int, key: str) -> StoredRun | None:
        """D5.3, HIN-05: einen Hinweis des juengsten Laufs zur Kenntnis nehmen; ein archiviertes
        Depot ist schreibgeschuetzt."""
        depot = self._writable(user_id, depot_id)
        run = self._store.latest_run(depot.id)
        tracked = next(
            (t for t in (run.hints if run else []) if t.hint.key == key and t.status != "resolved"),
            None,
        )
        if tracked is None:
            msg = f"Kein Hinweis {key}"
            raise DepotNotFound(msg)
        assert run is not None  # sonst gaebe es keinen Hinweis
        self._store.save_ack(
            depot.id,
            key=key,
            user_id=user_id,
            run_id=run.id,
            measured=tracked.hint.measured,
            severity=tracked.hint.severity,
            at=self._clock(),
        )
        return run

    def acknowledged(self, depot_id: int, run: StoredRun) -> set[str]:
        """Die Schluessel der Hinweise des Laufs, die noch als zur Kenntnis genommen gelten:
        nicht erledigt, seit der Kenntnisnahme nicht neu erschienen, nicht verschlechtert."""
        acks = self._store.acks(depot_id)
        if not acks:
            return set()
        since = self._store.since_new(depot_id)
        return {
            t.hint.key
            for t in run.hints
            if t.status != "resolved"
            and (ack := acks.get(t.hint.key)) is not None
            and ack.run_id >= since.get(t.hint.key, 0)
            and still_acknowledged(t.hint, ack)
        }

    def _after_settings(self, depot: Depot) -> StoredSettings:
        try:
            self._refresh(depot, "settings")
        except Exception:
            log.warning("Analyse von Depot %s nicht gespeichert", depot.id, exc_info=True)
        self._after_write()
        return self._store.settings(depot.id)

    def refresh_all(self, trigger: str) -> int:
        """D5.2: alle aktiven Depots neu rechnen (neue Kurse, Scores, Stammdaten); wirft nicht."""
        runs = 0
        try:
            depots = self._store.active_depots()
        except Exception:
            log.warning("Depots nicht lesbar - keine neue Analyse", exc_info=True)
            return 0
        for depot in depots:
            try:
                runs += self._refresh(depot, trigger) is not None
            except Exception:
                log.warning("Analyse von Depot %s nicht gespeichert", depot.id, exc_info=True)
        if runs:
            self._after_write()
        return runs

    def _refresh(self, depot: Depot, trigger: str) -> int | None:
        """Ein neuer Lauf, wenn sich Analyse oder Hinweise geaendert haben; sonst ``None``."""
        evaluated = self._evaluate(depot)
        if evaluated is None:
            return None
        result = DepotAnalysisV1.model_validate(asdict(evaluated.analysis)).model_dump(mode="json")
        fingerprint = _fingerprint(evaluated.version, result, evaluated.hints)
        previous = self._store.latest_run(depot.id)
        if previous is not None and previous.fingerprint == fingerprint:
            return None
        before = previous.hints if previous else []
        tracked = track(before, evaluated.hints)
        reasons = alert_reasons(before, tracked)
        return self._store.save_run(
            depot.id,
            version=evaluated.version,
            trigger=trigger,
            fingerprint=fingerprint,
            result=result,
            hints=tracked,
            at=self._clock(),
            events=lambda run_id: _run_events(depot, run_id, tracked, reasons),
        )

    def _evaluate(self, depot: Depot) -> Evaluated | None:
        """Analyse und Hinweise des neuesten Depotstands; ``None`` ohne lesbare Marktdaten."""
        if self._market is None:
            return None
        snapshot = self._store.snapshot(depot.id) or Snapshot(depot.id, 0)
        isins = {line.isin for line in snapshot.lines}
        settings = self._store.settings(depot.id)
        params = HintParamsV1.model_validate(settings.hint_params)
        today = self._clock().date()
        # D6.4: die Meldungen fuer HIN-N01/N02, ab Mitternacht vor dem laengsten Zeitraum
        since = datetime.combine(today - timedelta(days=news_window(params)), time(), UTC)
        try:
            market = self._market.market(isins)
            found = securities(self._market.security_payloads(isins))
            inside = fund_isins(found) - isins
            scores = {**market.scores, **(self._market.market(inside).scores if inside else {})}
            previous = self._market.previous_scores(isins)
            news = self._market.news(isins, since=since, kinds=NEWS_KINDS)
        except Exception:
            log.warning("Marktdaten nicht lesbar - Depot ohne Analyse", exc_info=True)
            return None
        value = value_depot(depot.kind, snapshot.lines, snapshot.cash, market)
        data = analysis_input(value, found, scores)
        analysis = analyze(data)
        source = HintInput(
            data,
            analysis,
            today,
            leis={i: s.lei for i, s in found.items() if s.lei},
            fund_sizes=fund_sizes(found, market.fx),
            previous_scores=previous,
            target=settings.target,
            news=news,
            bank_since=self._bank_since(depot),
        )
        return Evaluated(snapshot.version, analysis, evaluate(source, params))

    def _bank_since(self, depot: Depot) -> date | None:
        """D9.3b (HIN-D02): mit Depotkonto der Tag des juengsten Stands von der Bank, ohne einen
        seit dem Verknuepfen der Tag der Verknuepfung; ohne Depotkonto ``None``."""
        link = self._store.bank_link(depot.id)
        if link is None or not link.linked:
            return None
        last = self._store.last_bank_state(depot.id)
        since = _aware(link.at) if last is None else max(_aware(last), _aware(link.at))
        return since.astimezone(UTC).date()  # wie ``today``; Postgres liefert in seiner Zone

    def _summary(self, depot: Depot) -> DepotSummary:
        version, positions = self._store.summary(depot.id)
        return DepotSummary(depot, version, positions, bank_link=self._linked(depot.id))

    def _linked(self, depot_id: int) -> BankLink | None:
        link = self._store.bank_link(depot_id)
        return link if link is not None and link.linked else None

    def _summaries(self, depots: Sequence[Depot]) -> list[DepotSummary]:
        """Mit Bewertung, wenn es Marktdaten gibt: je Depot der neueste Depotstand, die Kopien
        der Marktdaten einmal fuer alle zusammen. Seit D9.3b mit dem Depotkonto."""
        links = {
            depot_id: link
            for depot_id, link in self._store.bank_links([d.id for d in depots]).items()
            if link.linked
        }
        if self._market is None:
            return [
                DepotSummary(depot, *self._store.summary(depot.id), bank_link=links.get(depot.id))
                for depot in depots
            ]
        snapshots = {d.id: self._store.snapshot(d.id) or Snapshot(d.id, 0) for d in depots}
        try:
            market = self._market.market(
                {line.isin for snap in snapshots.values() for line in snap.lines}
            )
        except Exception:
            log.warning("Marktdaten nicht lesbar - Depots ohne Bewertung", exc_info=True)
            market = None
        return [
            DepotSummary(
                depot,
                snapshots[depot.id].version,
                len(snapshots[depot.id].lines),
                None
                if market is None
                else value_depot(
                    depot.kind, snapshots[depot.id].lines, snapshots[depot.id].cash, market
                ),
                links.get(depot.id),
            )
            for depot in depots
        ]

    def _after_write(self) -> None:
        if self._flush is None:
            return
        try:
            self._flush()
        except Exception:
            log.warning("Outbox nicht geleert - das Event geht spaeter raus", exc_info=True)
