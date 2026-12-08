"""Bestand aus einer Depotquelle als Positionen (D8.4, DEP-05, BANK-09).

depot-gateway liest Dateien in fremdem Format (und spaeter Banken) und liefert einen normierten
Bestand (``va_contracts.bank.HoldingsStatementV1``). Hier wird er zu Positionen eines
Depotstands, wie eine Datei im eigenen Format (``holdings_file``): Jede Zeile wird gelesen oder
mit Grund abgelehnt, und was angepasst wurde, sagt eine Warnung.

- **Anleihen in Stueck:** Portfolio Performance fuehrt Anleihen in Stueck zu 100 Nennwert mit
  Kurs in Prozent (``bond_nominal_per_piece``). Welche Zeile eine Anleihe ist, wissen nur die
  Stammdaten von portfolio. Eine Anleihe in Stueck wird mit dem Nennwert je Stueck umgerechnet,
  aber nur, wenn ihr Kurs ein Kurs in Prozent sein kann (``PERCENT_PRICE``). Eine von Hand
  angelegte Anleihe (Stueck zu 1000 oder zu 1 Euro) hat einen anderen Kurs; geraten waere der
  Depotwert falsch, also ist die Zeile nicht erkannt. Ohne Stammdaten bleibt Stueck, mit Warnung.
- **Einstand:** Das Depot fuehrt ihn in EUR. Ohne Waehrung gilt er als EUR. In fremder Waehrung
  wird er nicht uebernommen (ein Kurs von heute waere fuer einen Kauf von damals falsch); wie
  ohne Einstand in der Quelle bleibt dann der bisherige der Position, die Quelle loescht ihn nie.
- **Notizen** kennt keine Quelle: Die Notiz der bisherigen Position bleibt.
- **Keine Position:** Ein Bestand ohne Zeilen ist kein Depotstand, sondern ein Fehler (wie beim
  eigenen Format); er wuerde alle Positionen entfallen lassen. Nur ein Abruf bei der Bank
  (D9.3b, ``allow_empty``) darf leer sein: Die Bank meldet ein leeres Depot ausdruecklich.
- **Kasse** uebernimmt portfolio nicht (sie bleibt wie im Depotstand); hat die Quelle eine,
  sagt das eine Warnung.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

from va_contracts.portfolio import MAX_LINES

from .depots import HoldingLine
from .holdings_file import FileError, RejectedRow

if TYPE_CHECKING:
    from collections.abc import Mapping, Set
    from datetime import date

    from va_contracts.portfolio import HoldingUnit

__all__ = ["PERCENT_PRICE", "Statement", "StatementLines", "StatementRow", "statement_lines"]

# Kurs einer Anleihe in Prozent vom Nennwert: von stark abgezinsten Nullkupons bis zu hohen
# Kupons. Stueck zu 1000 Euro Nennwert kosten um 1000, Stueck zu 1 Euro um 1.
PERCENT_PRICE = (Decimal(5), Decimal(250))
EURO = "EUR"


@dataclass(frozen=True)
class StatementRow:
    """Eine Position der Quelle. ``line``: Zeile der Datei, sonst die laufende Nummer."""

    line: int
    isin: str
    quantity: Decimal
    unit: HoldingUnit = "pieces"
    price: Decimal | None = None  # bei Anleihen in Prozent vom Nennwert, wenn die Quelle so fuehrt
    cost_basis: Decimal | None = None  # Einstandswert der ganzen Position
    cost_currency: str | None = None


@dataclass(frozen=True)
class Statement:
    rows: tuple[StatementRow, ...]
    rejected: tuple[RejectedRow, ...] = ()
    warnings: tuple[str, ...] = ()
    as_of: date | None = None
    bond_nominal_per_piece: Decimal | None = None
    cash: int = 0  # Verrechnungskonten der Quelle


@dataclass(frozen=True)
class StatementLines:
    lines: tuple[HoldingLine, ...]
    rejected: tuple[RejectedRow, ...]  # nach Zeile
    warnings: tuple[str, ...]  # die der Quelle zuerst


class _NotRecognized(ValueError):
    pass


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _decimal(value: Decimal) -> str:
    return format(value.normalize(), "f").replace(".", ",")


def _bond_quantity(row: StatementRow, per_piece: Decimal | None) -> Decimal:
    """Der Nennwert einer Anleihe, die die Quelle in Stueck fuehrt."""
    if per_piece is None:
        msg = "Anleihe in Stück, der Nennwert je Stück ist unbekannt: bitte den Nennwert angeben"
        raise _NotRecognized(msg)
    if row.price is None:
        msg = "Anleihe in Stück ohne Kurs: Der Nennwert je Stück lässt sich nicht prüfen"
        raise _NotRecognized(msg)
    low, high = PERCENT_PRICE
    if not low <= row.price <= high:
        msg = (
            f"Anleihe in Stück: Kurs {_decimal(row.price)} ist kein Kurs in Prozent vom "
            "Nennwert, der Nennwert ist unklar"
        )
        raise _NotRecognized(msg)
    return row.quantity * per_piece


def statement_lines(
    statement: Statement,
    *,
    bonds: Set[str],
    unclassified: Set[str],
    known: Mapping[str, HoldingLine],
    allow_empty: bool = False,
) -> StatementLines:
    """Die Positionen eines Bestands. ``bonds``: ISINs, die portfolio als Anleihe kennt;
    ``unclassified``: ISINs ohne Stammdaten; ``known``: die bisherigen Positionen (fuer Notiz
    und Einstand).

    Wirft ``FileError`` ohne jede Zeile (ausser mit ``allow_empty``) und bei mehr als
    ``MAX_LINES`` Zeilen (gelesen und abgelehnt), wie beim eigenen Format.
    """
    if not statement.rows and not statement.rejected and not allow_empty:
        msg = "Die Datei enthaelt keine Position"
        raise FileError(msg)
    if len(statement.rows) + len(statement.rejected) > MAX_LINES:
        msg = f"Hoechstens {MAX_LINES} Zeilen je Datei"
        raise FileError(msg)
    lines: list[HoldingLine] = []
    rejected = list(statement.rejected)
    first_row: dict[str, int] = {}
    converted = without_master_data = 0
    euro_assumed = kept = 0
    dropped: dict[str, int] = {}
    for row in statement.rows:
        try:
            if row.isin in first_row:
                msg = f"{row.isin} steht schon in Zeile {first_row[row.isin]}"
                raise _NotRecognized(msg)
            quantity, unit = row.quantity, row.unit
            if unit == "pieces" and row.isin in bonds:
                quantity, unit = _bond_quantity(row, statement.bond_nominal_per_piece), "nominal"
                converted += 1
            elif (
                unit == "pieces"
                and row.isin in unclassified
                and statement.bond_nominal_per_piece is not None
            ):
                without_master_data += 1
        except _NotRecognized as e:
            rejected.append(RejectedRow(row.line, str(e)))
            continue
        previous = known.get(row.isin)
        before = previous.cost_basis_eur if previous is not None else None
        cost, currency = row.cost_basis, row.cost_currency
        if cost is None:
            cost = before
            kept += before is not None
        elif currency is None:
            euro_assumed += 1
        elif currency != EURO:
            dropped[currency] = dropped.get(currency, 0) + 1
            cost = before
        first_row[row.isin] = row.line
        note = previous.note if previous is not None else None
        lines.append(HoldingLine(row.isin, quantity, unit, cost, note))

    warnings = list(statement.warnings)
    if converted:
        warnings.append(
            f"{_count(converted, 'Anleihe', 'Anleihen')} von Stück in Nennwert umgerechnet "
            f"({_decimal(statement.bond_nominal_per_piece or Decimal(0))} je Stück)"
        )
    if without_master_data:
        warnings.append(
            "Ohne Stammdaten in Stück übernommen: "
            f"{_count(without_master_data, 'Wertpapier', 'Wertpapiere')}. Ist eine Anleihe "
            "darunter, bitte den Nennwert prüfen."
        )
    if euro_assumed:
        warnings.append(
            "Einstand ohne Währung als EUR übernommen "
            f"({_count(euro_assumed, 'Position', 'Positionen')})"
        )
    warnings += [
        f"Einstand in {currency} nicht übernommen ({_count(n, 'Position', 'Positionen')}): "
        "Das Depot führt ihn in EUR, ein bisheriger bleibt"
        for currency, n in sorted(dropped.items())
    ]
    if kept:
        warnings.append(
            "Ohne Einstand in der Datei, der bisherige bleibt "
            f"({_count(kept, 'Position', 'Positionen')})"
        )
    if statement.cash:
        warnings.append("Kasse der Quelle nicht übernommen, sie bleibt wie im Depotstand")
    return StatementLines(
        tuple(lines), tuple(sorted(rejected, key=lambda r: r.line)), tuple(warnings)
    )
