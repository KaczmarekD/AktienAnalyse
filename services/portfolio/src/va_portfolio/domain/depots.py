"""Depots und Depotstaende (D3.1, docs/architecture/depot/depots.md), rein.

- Ein Depotstand ist vollstaendig und unveraenderlich (ADR-0013). Jede Speicherung ergibt die
  naechste Version, aber nur auf die neueste als Basis (DEP-03, sonst ``VersionConflict``).
- Mengen und Betraege sind ``Decimal``, nie ``float``.
- Beobachtungsliste (DEP-09): Wertpapiere ohne Menge, ohne Einstand, ohne Kasse.
- Verknuepfung mit einem Depotkonto der Bank (D9.3b, BANK-08): je Depot hoechstens eines, je
  Depotkonto hoechstens ein Depot des Nutzers; gueltig ist die juengste Zeile.
- Texte ohne Steuerzeichen (S08, ``clean_text``): Zeilenumbrueche und Tabs werden zu einem
  Leerzeichen, andere Steuerzeichen fallen weg. Ein Umbruch im Namen landete sonst im Betreff der
  Depotberichte und im Log. Bereinigt statt abgelehnt: Notizen alter Depotstaende und aus Dateien
  laufen beim naechsten Speichern oder Abruf hier durch und duerfen ihn nicht scheitern lassen.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, get_args

from va_contracts.portfolio import (
    MAX_IMPORT_REJECTED,
    MAX_IMPORT_WARNINGS,
    MAX_LINES,
    MAX_NAME,
    MAX_TEXT,
    BankImportOutcome,
    DepotKind,
    DepotState,
    HoldingUnit,
    SnapshotSource,
)
from va_contracts.securities import valid_isin

if TYPE_CHECKING:
    from .holdings_file import RejectedRow  # importiert dieses Modul

UNITS: tuple[str, ...] = get_args(HoldingUnit)
CASH_CURRENCIES = ("EUR",)
# D10.3: Notizen eines Depotstands zusammen, als JSON. Mit 1000 Positionen bleibt er damit unter
# 1 MiB (NATS); sonst liesse er sich speichern, aber nie wieder lesen oder exportieren.
MAX_NOTES_BYTES = 640 * 1024

__all__ = [
    "AccountLinked",
    "BankImport",
    "BankLink",
    "CashLine",
    "Depot",
    "DepotError",
    "Diff",
    "HoldingLine",
    "Snapshot",
    "VersionConflict",
    "bank_import",
    "check_bank_link",
    "check_holdings",
    "check_name",
    "clean_text",
    "diff",
    "next_version",
    "same_position",
]


class DepotError(ValueError):
    """Eine Eingabe passt nicht (Fehler ``invalid`` am Request/Reply)."""


class VersionConflict(Exception):
    """Die Basisversion ist nicht mehr die neueste; ``newest`` nennt sie."""

    def __init__(self, newest: int) -> None:
        super().__init__(f"Der Depotstand ist inzwischen bei Version {newest}")
        self.newest = newest


class AccountLinked(Exception):
    """D9.3b: Das Depotkonto ist schon mit einem anderen Depot des Nutzers verknuepft (BANK-08),
    auch einem archivierten (Fehler ``conflict``). Seit D9.3c ebenso das Verrechnungskonto
    (``cash``): Sein Saldo zaehlte sonst in zwei Depots als Kasse."""

    def __init__(self, *, cash: bool = False) -> None:
        super().__init__(
            "Das Verrechnungskonto ist schon die Kasse eines anderen Depots"
            if cash
            else "Das Depotkonto ist schon mit einem anderen Depot verknüpft"
        )


@dataclass(frozen=True)
class Depot:
    id: int
    owner_user_id: int
    kind: DepotKind
    name: str
    description: str | None
    status: DepotState
    created_at: datetime


@dataclass(frozen=True)
class HoldingLine:
    isin: str
    quantity: Decimal | None  # Stueck oder Nennwert; in der Beobachtungsliste leer
    unit: HoldingUnit = "pieces"
    cost_basis_eur: Decimal | None = None  # Einstandswert der ganzen Position
    note: str | None = None


@dataclass(frozen=True)
class CashLine:
    amount: Decimal
    currency: str = "EUR"


@dataclass(frozen=True)
class BankImport:
    """D9.6: was aus einem Abruf bei der Bank fuer ein Depot wurde (``portfolio.bank_import``):
    ``saved`` mit ``version``, ``rejected`` mit den Zeilen (hoechstens ``MAX_IMPORT_REJECTED``,
    ``rejected_total`` zaehlt alle), ``failed`` mit ``message``, ``outdated`` (ein neuerer Abruf
    war schon uebernommen). ``warnings``: die Anmerkungen des Abgleichs. Gruende und Anmerkungen
    koennen Text der Bank zitieren; nie ins Log."""

    depot_id: int
    sync_id: str
    fetched_at: datetime
    created_at: datetime
    outcome: BankImportOutcome
    version: int | None = None
    rejected: tuple[RejectedRow, ...] = ()
    rejected_total: int = 0
    warnings: tuple[str, ...] = ()
    message: str | None = None


def bank_import(
    depot_id: int,
    sync_id: str,
    *,
    fetched_at: datetime,
    created_at: datetime,
    outcome: BankImportOutcome,
    version: int | None = None,
    rejected: Sequence[RejectedRow] = (),
    warnings: Sequence[str] = (),
    message: str | None = None,
) -> BankImport:
    """Ein Ergebnis in den Grenzen des Contracts: die ersten ``MAX_IMPORT_REJECTED`` Zeilen
    (nach Zeile), ``MAX_IMPORT_WARNINGS`` Anmerkungen, Texte hoechstens ``MAX_TEXT`` Zeichen."""
    rows = sorted(rejected, key=lambda row: row.line)
    return BankImport(
        depot_id=depot_id,
        sync_id=sync_id,
        fetched_at=fetched_at,
        created_at=created_at,
        outcome=outcome,
        version=version,
        rejected=tuple(
            replace(row, reason=row.reason[:MAX_TEXT]) for row in rows[:MAX_IMPORT_REJECTED]
        ),
        rejected_total=len(rows),
        warnings=tuple(w[:MAX_TEXT] for w in list(warnings)[:MAX_IMPORT_WARNINGS]),
        message=None if message is None else message[:MAX_TEXT],
    )


@dataclass(frozen=True)
class Snapshot:
    """Ein Depotstand; Version 0 ist der leere Stand vor der ersten Speicherung."""

    depot_id: int
    version: int
    source: SnapshotSource | None = None
    created_at: datetime | None = None
    created_by: int | None = None
    lines: tuple[HoldingLine, ...] = ()
    cash: tuple[CashLine, ...] = ()
    source_ref: str | None = None  # D3.5: SHA-256 der Datei, D9.3b: der Abruf bei ``bank``
    as_of: datetime | None = None  # D9.3b: Zeitpunkt des Abrufs bei Herkunft ``bank``


@dataclass(frozen=True)
class BankLink:
    """D9.3b: eine Zeile der Verknuepfung ab ``at``; ohne ``account_id`` geloest. Die IDs kommen
    aus depot-gateway (``bank.connection``, ``bank.account``), den Besitz prueft das web-api.
    ``cash_account_id``: Verrechnungskonto als Kasse (D9.3c), leer heisst aus."""

    depot_id: int
    connection_id: int | None
    account_id: int | None
    cash_account_id: int | None
    at: datetime
    created_by: int

    @property
    def linked(self) -> bool:
        return self.account_id is not None

    def same_target(self, other: BankLink | None) -> bool:
        """Dieselbe Verknuepfung (Verbindung, Konto, Kasse), gleich wann und von wem."""
        if other is None:
            return not self.linked
        return (self.connection_id, self.account_id, self.cash_account_id) == (
            other.connection_id,
            other.account_id,
            other.cash_account_id,
        )


@dataclass(frozen=True)
class Diff:
    added: int
    changed: int
    removed: int


# S08: Zeilenumbrueche (auch NEL, Zeilen- und Absatztrenner) und Tabs; dann alle uebrigen
# Steuerzeichen (C0, DEL, C1)
_BREAKS = re.compile(r"[\t\n\v\f\r\x1c-\x1f\x85\u2028\u2029]+")
_CONTROLS = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def clean_text(value: str) -> str:
    """Ein Text ohne Steuerzeichen: Umbrueche und Tabs werden zu einem Leerzeichen, der Rest
    faellt weg (S08)."""
    return _CONTROLS.sub("", _BREAKS.sub(" ", value))


def _text(value: str | None, label: str, limit: int) -> str | None:
    if value is None:
        return None
    text = clean_text(value).strip()
    if len(text) > limit:
        msg = f"{label} hat hoechstens {limit} Zeichen"
        raise DepotError(msg)
    return text or None


def check_name(name: str, description: str | None) -> tuple[str, str | None]:
    """Name (1 bis 100 Zeichen) und Beschreibung, ohne Leerraum am Rand."""
    clean = _text(name, "Der Name", MAX_NAME)
    if not clean:
        msg = "Der Name fehlt"
        raise DepotError(msg)
    return clean, _text(description, "Die Beschreibung", MAX_TEXT)


def _finite(value: Decimal | None) -> bool:
    return value is None or value.is_finite()


def _check_line(kind: DepotKind, line: HoldingLine) -> HoldingLine:
    isin = line.isin.strip().upper()
    if not valid_isin(isin):
        msg = f"Keine gueltige ISIN: {line.isin!r}"
        raise DepotError(msg)
    if line.unit not in UNITS:
        msg = f"{isin}: unbekannte Einheit {line.unit!r}"
        raise DepotError(msg)
    if not (_finite(line.quantity) and _finite(line.cost_basis_eur)):
        msg = f"{isin}: Menge und Einstand muessen Zahlen sein"
        raise DepotError(msg)
    if kind == "watchlist":
        if line.quantity is not None or line.cost_basis_eur is not None:
            msg = f"{isin}: Eine Beobachtungsliste hat keine Mengen und keinen Einstand"
            raise DepotError(msg)
    elif line.quantity is None or line.quantity <= 0:
        msg = f"{isin}: Die Menge muss groesser als 0 sein"
        raise DepotError(msg)
    if line.cost_basis_eur is not None and line.cost_basis_eur < 0:
        msg = f"{isin}: Der Einstand darf nicht negativ sein"
        raise DepotError(msg)
    return replace(line, isin=isin, note=_text(line.note, f"{isin}: Die Notiz", MAX_TEXT))


def check_holdings(
    kind: DepotKind, lines: Iterable[HoldingLine], cash: Iterable[CashLine]
) -> tuple[tuple[HoldingLine, ...], tuple[CashLine, ...]]:
    """Positionen und Kasse eines neuen Depotstands, geprueft und bereinigt."""
    raw = list(lines)
    if len(raw) > MAX_LINES:
        msg = f"Hoechstens {MAX_LINES} Positionen je Depot"
        raise DepotError(msg)
    checked = tuple(_check_line(kind, line) for line in raw)
    seen: set[str] = set()
    for line in checked:
        if line.isin in seen:
            msg = f"{line.isin} steht doppelt im Depot"
            raise DepotError(msg)
        seen.add(line.isin)
    notes = (json.dumps(line.note, ensure_ascii=False) for line in checked if line.note)
    if sum(len(note.encode()) for note in notes) > MAX_NOTES_BYTES:
        msg = "Die Notizen sind zusammen zu lang, bitte kuerzen"
        raise DepotError(msg)
    cash_lines = tuple(cash)
    if kind == "watchlist" and cash_lines:
        msg = "Eine Beobachtungsliste hat keine Kasse"
        raise DepotError(msg)
    if len(cash_lines) > 1 or any(c.currency not in CASH_CURRENCIES for c in cash_lines):
        msg = "Kasse: hoechstens eine Zeile, in EUR"
        raise DepotError(msg)
    if any(not c.amount.is_finite() for c in cash_lines):
        msg = "Kasse: der Betrag muss eine Zahl sein"
        raise DepotError(msg)
    return checked, cash_lines


def check_bank_link(
    kind: DepotKind,
    connection_id: int | None,
    account_id: int | None,
    cash_account_id: int | None,
) -> None:
    """D9.3b: beide IDs oder keine; eine Beobachtungsliste hat kein Depotkonto. D9.3c: die
    Kasse vom Verrechnungskonto nur mit Depotkonto, und es ist ein anderes Konto."""
    if (connection_id is None) != (account_id is None):
        msg = "Verbindung und Depotkonto: beide oder keins"
        raise DepotError(msg)
    if cash_account_id is not None and account_id is None:
        msg = "Die Kasse vom Verrechnungskonto nur mit Depotkonto"
        raise DepotError(msg)
    if cash_account_id is not None and cash_account_id == account_id:
        msg = "Kasse: Das Verrechnungskonto ist nicht das Depotkonto"
        raise DepotError(msg)
    if account_id is not None and kind == "watchlist":
        msg = "Eine Beobachtungsliste hat kein Depotkonto"
        raise DepotError(msg)


def next_version(*, newest: int, base: int) -> int:
    """Die Version des neuen Depotstands; wirft ``VersionConflict`` auf eine alte Basis."""
    if base != newest:
        raise VersionConflict(newest)
    return newest + 1


def same_position(a: HoldingLine, b: HoldingLine) -> bool:
    """Gleich bis auf die ISIN; ``Decimal`` vergleicht 10 und 10.000 als gleich."""
    return (a.quantity, a.unit, a.cost_basis_eur, a.note) == (
        b.quantity,
        b.unit,
        b.cost_basis_eur,
        b.note,
    )


def diff(previous: Sequence[HoldingLine], current: Sequence[HoldingLine]) -> Diff:
    """Unterschied nach ISIN; ``Decimal`` vergleicht 10 und 10.000 als gleich."""
    before = {line.isin: line for line in previous}
    after = {line.isin: line for line in current}
    added = len(after.keys() - before.keys())
    removed = len(before.keys() - after.keys())
    changed = sum(
        1 for isin in after.keys() & before.keys() if not same_position(before[isin], after[isin])
    )
    return Diff(added, changed, removed)
