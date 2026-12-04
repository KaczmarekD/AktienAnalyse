"""Datei-Adapter (D8.2, BANK-09): die Vermögensaufstellung aus Portfolio Performance.

Grundlage ist der Quellcode von PP 0.90 (docs/research/2026-12-portfolio-performance-csv.md).
Gelesen wird der Tabellen-Export „Berichte → Vermögensaufstellung → Daten exportieren“, am
besten je Depot mit Klassifizierung „(keine)“ und eingeblendeter Spalte ISIN:

- UTF-8 mit oder ohne BOM, sonst Windows-1252 (nach Excel); CRLF oder LF; eine Kopfzeile.
- Trennzeichen aus der Kopfzeile (``;`` oder ``,``). Das Zahlenformat gilt für die ganze Datei:
  bei ``,`` englisch (``1,234.56``, auch ``1,00,000.00`` und ``1'234.56``), bei ``;`` deutsch
  (``1.234,56``) oder schweizerisch (``1'234.56``), erkannt an den Zahlen. Bleibt es offen (nur
  ``1.500``), wird die Datei abgelehnt statt geraten.
- Spalten nur über ihren Namen, deutsch oder englisch, Groß- und Kleinschreibung egal: PP lässt
  sie ein- und ausblenden, umbenennen und umsortieren. Unbekannte Spalten zählen nicht. Ein Kopf
  mit Datum und Typ sind Umsätze (Assistent oder Tabelle) und wird abgelehnt.
- Zeilen ohne Bestand und ohne ISIN (Summe, Kategorie, Konto) sind keine Position. Eine Zeile
  mit Bestand ohne gültige ISIN, mit ISIN ohne Bestand oder mit unlesbarem Bestand wird mit Grund
  abgelehnt, die übrigen bleiben. Ein unlesbarer Kurs, Marktwert oder Einstand bleibt leer, mit
  Warnung.
- Steht ein Wertpapier mehrfach da, teilt es die Klassifizierung nach Gewicht: zusammengezählt,
  mit Warnung. Ohne Kategoriezeilen gibt es das nicht, die Zeilen werden abgelehnt. Hat eine
  Kategorie „Aktien (3)“ weniger Zeilen als angekündigt, war sie eingeklappt: Warnung.
- Beträge ohne Währungscode sind in der Basiswährung der PP-Datei. Sie folgt aus einem Kurs ohne
  Code und der Spalte Währung, sonst bleibt die Währung leer. Pence (``GBX``) werden Pfund. Der
  Stichtag ist das jüngste Kursdatum.
- Anleihen führt PP in Stück zu je 100 Nennwert mit Kurs in Prozent (``bond_nominal_per_piece``).
- Wie beim eigenen Format höchstens ``MAX_FILE_BYTES`` und ``MAX_LINES`` Datenzeilen.

Kein Netz, keine Speicherung. Die Datei ergibt genau einen Bestand ohne Depotnummer. Gründe
abgelehnter Zeilen zitieren bis zu 40 Zeichen der Zelle: nur für den Nutzer, nicht fürs Log.
"""

from __future__ import annotations

import csv
import io
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

from pydantic import ValidationError

from va_contracts.bank import (
    HoldingsStatementV1,
    SourceInfoV1,
    StatementHoldingV1,
    StatementRejectV1,
)
from va_contracts.portfolio import MAX_FILE_BYTES, MAX_LINES, MAX_TEXT
from va_contracts.securities import valid_isin
from va_depot_gateway.application.ports import (
    ChallengeAnswer,
    HoldingsResult,
    SyncFailed,
    SyncHandle,
    SyncRequest,
    SyncStep,
)

SOURCE_ID = "file-portfolio-performance"
INFO = SourceInfoV1(
    id=SOURCE_ID,
    name="Portfolio Performance (CSV)",
    kind="file",
    auth="none",
    capabilities=["holdings", "cost_basis"],
)
NOMINAL_PER_PIECE = Decimal(100)  # Anleihen in Stück zu 100 (PDF-Importer von PP)

# Feld → Köpfe der Vermögensaufstellung (DE, EN), kleingeschrieben
COLUMNS: dict[str, tuple[str, ...]] = {
    "quantity": ("bestand", "shares"),
    "name": ("name",),
    "isin": ("isin",),
    "wkn": ("wkn",),
    "price": ("kurs", "quote"),
    "price_date": ("kursdatum", "date of quote"),
    "market_value": ("marktwert", "market value"),
    "cost_basis": ("einstandspreis", "purchase value"),
    "currency": ("währung", "currency"),
}
AMOUNTS = ("quantity", "price", "market_value", "cost_basis")
# Beträge, die leer bleiben dürfen, mit ihrem Namen für die Warnung
OPTIONAL = {"price": "Kurs", "market_value": "Marktwert", "cost_basis": "Einstandspreis"}
# Zahlenspalten, die nur das Zahlenformat verraten
FORMAT_HINTS = ("anteil in %", "share in %", "einstandskurs", "purchase price")
# Umsätze (Assistent und Tabelle): Datum und Typ; die Vermögensaufstellung hat beides nicht
TRANSACTIONS = (frozenset({"datum", "typ"}), frozenset({"date", "type"}))
SUMS = frozenset({"summe", "sum"})
DISCREET = "***"
# Währungen von PP in Hundertsteln (nicht ISO 4217) → ISO-Code
SUBUNITS = {"GBX": "GBP", "ZAC": "ZAR", "ILA": "ILS"}

_MONEY = re.compile(
    r"^(?:(?P<pre>[A-Z]{3})\s*)?(?P<number>[-\d.,'\u2019]+?)(?:\s*(?P<post>[A-Z]{3}))?$"
)
_NUMBERISH = re.compile(r"^-?[\d.,'\u2019]*\d[\d.,'\u2019]*$")
_DOT_GROUPED = re.compile(r"^-?\d{1,3}(\.\d{3})+$")
_CURRENCY = re.compile(r"^[A-Z]{3}$")
_WKN = re.compile(r"^[A-Z0-9]{6}$")
_ISO_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})", re.ASCII)
_GERMAN_DATE = re.compile(r"^(\d{2})\.(\d{2})\.(\d{4})$", re.ASCII)
_CATEGORY = re.compile(r"^(?P<label>.+) \((?P<count>\d{1,4})\)$", re.ASCII)
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_INVISIBLE = str.maketrans("", "", "\u00a0\u202f")
_BLANK = ' \t,;"'  # eine Zeile nur daraus ist leer, gleich mit welchem Trennzeichen
_BOM = b"\xef\xbb\xbf"


class FileRejected(ValueError):
    """Die Datei ist als Ganzes nicht lesbar; der Text sagt dem Nutzer, was zu tun ist."""


class _RowError(ValueError):
    pass


@dataclass(frozen=True)
class NumberFormat:
    decimal: str
    groups: str  # erlaubte Tausendertrenner
    pattern: re.Pattern[str]  # eine ganze Zahl in diesem Format


def _number_format_of(decimal: str, groups: str) -> NumberFormat:
    g, d = f"[{re.escape(groups)}]", re.escape(decimal)
    pattern = re.compile(rf"^-?(\d{{1,3}}({g}\d{{3}})+|\d+)({d}\d+)?$")
    return NumberFormat(decimal, groups, pattern)


GERMAN = _number_format_of(",", ".")
SWISS = _number_format_of(".", "'\u2019")
# Komma als Trennzeichen: Punkt als Dezimalzeichen, Gruppen mit Komma (auch Lakh, en_IN) oder
# Apostroph (de_LI)
ENGLISH = NumberFormat(
    ".",
    ",'\u2019",
    re.compile(
        r"^-?(\d{1,3}(,\d{3})+|\d{1,2}(,\d{2})+,\d{3}|\d{1,3}(['\u2019]\d{3})+|\d+)(\.\d+)?$"
    ),
)


@dataclass
class _Table:
    delimiter: str
    header: list[str]
    rows: list[tuple[int, list[str]]]  # Zeilennummer des Anfangs, Zellen
    too_long: bool


@dataclass
class _Row:
    holding: StatementHoldingV1
    base: str | None  # Basiswährung, falls der Kurs ohne Code in der Spalte Währung steht
    unreadable: list[str]  # Beträge, die leer bleiben


@dataclass
class _Categories:
    """Kategoriezeilen „Aktien (3)“; Positionen eingeklappter Kategorien fehlen im Export."""

    columns: dict[str, int]
    seen: bool = False
    short: list[str] = field(default_factory=list[str])
    _open: tuple[str, int] | None = None
    _count: int = 0

    def see(self, row: list[str]) -> None:
        quantity = _cell(row, self.columns.get("quantity"))
        if not quantity and not _cell(row, self.columns.get("isin")):
            name = _cell(row, self.columns.get("name"))
            category = _CATEGORY.match(name)
            if category:
                self.close()
                self.seen = True
                self._open, self._count = (category["label"], int(category["count"])), 0
                return
            if name.lower() in SUMS:
                self.close()
                return
        if self._open is not None:
            self._count += 1

    def close(self) -> None:
        if self._open is not None and self._count < self._open[1]:
            label, count = self._open
            label = label if len(label) <= 40 else label[:39] + "…"
            self.short.append(f"„{label}“ ({self._count} von {count})")
        self._open = None


def _short(raw: str) -> str:
    text = raw.strip()
    return repr(text if len(text) <= 40 else text[:39] + "…")


def _text(content: bytes | None) -> str:
    if content is None:
        msg = "Keine Datei übergeben"
        raise FileRejected(msg)
    if len(content) > MAX_FILE_BYTES:
        msg = f"Die Datei ist größer als {MAX_FILE_BYTES // 1024} KiB"
        raise FileRejected(msg)
    content = content.removeprefix(_BOM)  # auch vor Windows-1252, wenn Excel gespeichert hat
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError:
        pass
    try:
        return content.decode("cp1252")
    except UnicodeDecodeError:
        msg = "Der Zeichensatz der Datei ist nicht lesbar (UTF-8 oder Windows-1252)"
        raise FileRejected(msg) from None


def _table(text: str) -> _Table:
    """Trennzeichen aus der Kopfzeile, Kopf (klein) und Datenzeilen bis knapp über die Grenze."""
    first = next((line for line in text.splitlines() if line.strip(_BLANK)), "")
    if not first:
        msg = "Die Datei ist leer"
        raise FileRejected(msg)
    delimiter = ";" if ";" in first else ","
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    header: list[str] | None = None
    rows: list[tuple[int, list[str]]] = []
    start = 1
    try:
        for row in reader:
            line, start = start, reader.line_num + 1
            if not any(cell.strip(_BLANK) for cell in row):
                continue
            if header is None:
                header = [cell.translate(_INVISIBLE).strip().lower() for cell in row]
                continue
            if len(rows) >= MAX_LINES:
                return _Table(delimiter, header, rows, too_long=True)
            rows.append((line, row))
    except csv.Error:
        msg = "Die Datei ist kein lesbares CSV"
        raise FileRejected(msg) from None
    return _Table(delimiter, header or [], rows, too_long=False)


def _columns(header: list[str]) -> dict[str, int]:
    names = set(header)
    if any(kind <= names for kind in TRANSACTIONS):
        msg = (
            "Das sind Depotumsätze. Bitte in Portfolio Performance die Vermögensaufstellung "
            "exportieren (Berichte → Vermögensaufstellung → Daten exportieren)."
        )
        raise FileRejected(msg)
    columns: dict[str, int] = {}
    for name, heads in COLUMNS.items():
        index = next((i for i, head in enumerate(header) if head in heads), None)
        if index is not None:
            columns[name] = index
    if "quantity" not in columns:
        msg = (
            "Kein Export der Vermögensaufstellung von Portfolio Performance: "
            "die Spalte Bestand (Shares) fehlt."
        )
        raise FileRejected(msg)
    if "isin" not in columns:
        msg = (
            "Die Spalte ISIN fehlt. Bitte in Portfolio Performance unter „Spalten anzeigen“ "
            "einblenden und erneut exportieren."
        )
        raise FileRejected(msg)
    return columns


def _cell(row: list[str], index: int | None) -> str:
    if index is None or index >= len(row):
        return ""
    return _CONTROL.sub("", row[index].translate(_INVISIBLE)).strip()


def _number_cells(
    header: list[str], columns: dict[str, int], rows: list[tuple[int, list[str]]]
) -> list[str]:
    indexes = [columns[name] for name in AMOUNTS if name in columns]
    indexes += [i for i, head in enumerate(header) if head in FORMAT_HINTS]
    return [_cell(row, i) for _, row in rows for i in indexes]


def _number_format(delimiter: str, cells: list[str]) -> NumberFormat:
    """Das Zahlenformat der ganzen Datei; mehrdeutig wird abgelehnt, nicht geraten."""
    if any(cell == DISCREET for cell in cells):
        msg = (
            "Der diskrete Modus verbirgt die Werte (***). Bitte in Portfolio Performance "
            "ausschalten und erneut exportieren."
        )
        raise FileRejected(msg)
    if delimiter == ",":
        return ENGLISH
    numbers = []
    for cell in cells:
        match = _MONEY.match(cell)
        if match and _NUMBERISH.match(match["number"]):
            numbers.append(match["number"])
    comma = any("," in number for number in numbers)
    apostrophe = any("'" in number or "\u2019" in number for number in numbers)
    dotted = [number for number in numbers if "." in number]
    if comma and not apostrophe:
        return GERMAN
    if apostrophe and not comma:
        return SWISS
    if not comma and not apostrophe:
        if not dotted:
            return GERMAN  # nur ganze Zahlen
        if not all(_DOT_GROUPED.match(number) for number in dotted):
            return SWISS  # der Punkt trennt Nachkommastellen
    msg = (
        "Die Zahlen sind nicht eindeutig (1.500 kann 1500 oder 1,5 heißen). Bitte in Portfolio "
        "Performance die Spalte Marktwert einblenden und erneut exportieren."
    )
    raise FileRejected(msg)


def _amount(raw: str, fmt: NumberFormat, label: str) -> tuple[Decimal | None, str | None]:
    """Zahl und Währungscode (``USD 310,40``); leer ergibt ``(None, None)``."""
    if not raw:
        return None, None
    match = _MONEY.match(raw)
    if match is None or not fmt.pattern.match(match["number"]):
        msg = f"{label} ist keine Zahl: {_short(raw)}"
        raise _RowError(msg)
    if match["pre"] and match["post"]:
        msg = f"{label} hat zwei Währungen: {_short(raw)}"
        raise _RowError(msg)
    plain = match["number"]
    for group in fmt.groups:
        plain = plain.replace(group, "")
    try:
        value = Decimal(plain.replace(fmt.decimal, "."))
    except InvalidOperation:  # pragma: no cover - das Muster lässt nur Zahlen durch
        msg = f"{label} ist keine Zahl: {_short(raw)}"
        raise _RowError(msg) from None
    code = match["pre"] or match["post"]
    if code in SUBUNITS:
        return value / 100, SUBUNITS[code]
    return value, code


def _optional(
    raw: str, fmt: NumberFormat, name: str, unreadable: list[str]
) -> tuple[Decimal | None, str | None]:
    """Ein Betrag, der fehlen darf: unlesbar oder negativ bleibt er leer."""
    try:
        value, code = _amount(raw, fmt, OPTIONAL[name])
    except _RowError:
        unreadable.append(name)
        return None, None
    if value is not None and value < 0:
        unreadable.append(name)
        return None, None
    return value, code


def _date(raw: str) -> date | None:
    iso, german = _ISO_DATE.match(raw), _GERMAN_DATE.match(raw)
    try:
        if iso:
            return date(int(iso[1]), int(iso[2]), int(iso[3]))
        if german:
            return date(int(german[3]), int(german[2]), int(german[1]))
    except ValueError:
        return None
    return None


def _name(raw: str) -> str | None:
    if len(raw) > MAX_TEXT:
        return raw[: MAX_TEXT - 1] + "…"
    return raw or None


def _broken(row: list[str], columns: dict[str, int]) -> bool:
    """Ein Zeilenumbruch in einer gelesenen Zelle: ein Anführungszeichen ist offen geblieben."""
    return any("\n" in row[i] or "\r" in row[i] for i in columns.values() if i < len(row))


def _holding(line: int, row: list[str], columns: dict[str, int], fmt: NumberFormat) -> _Row | None:
    """Eine Position; ``None`` für Zeilen ohne Bestand und ISIN (Summe, Kategorie, Konto)."""

    def cell(name: str) -> str:
        return _cell(row, columns.get(name))

    if _broken(row, columns):
        msg = "Zeilenumbruch in einer Zelle: ein Anführungszeichen ist nicht geschlossen"
        raise _RowError(msg)
    raw_quantity, raw_isin = cell("quantity"), cell("isin")
    if not raw_quantity and not raw_isin:
        return None
    isin = raw_isin.upper()
    if not isin:
        msg = "Ohne ISIN: bitte in Portfolio Performance beim Wertpapier eintragen"
        raise _RowError(msg)
    if not valid_isin(isin):
        msg = f"Keine gültige ISIN: {_short(raw_isin)}"
        raise _RowError(msg)
    quantity, quantity_code = _amount(raw_quantity, fmt, "Bestand")
    if quantity is None:
        msg = "Der Bestand fehlt"
        raise _RowError(msg)
    if quantity_code is not None:
        msg = f"Der Bestand ist eine Stückzahl, kein Betrag: {_short(raw_quantity)}"
        raise _RowError(msg)
    if quantity <= 0:
        msg = "Der Bestand muss größer als 0 sein"
        raise _RowError(msg)
    unreadable: list[str] = []
    price, price_code = _optional(cell("price"), fmt, "price", unreadable)
    market_value, value_code = _optional(cell("market_value"), fmt, "market_value", unreadable)
    cost_basis, cost_code = _optional(cell("cost_basis"), fmt, "cost_basis", unreadable)
    currency, base = cell("currency").upper(), None
    if price is not None and price_code is None and _CURRENCY.match(currency):
        price_code = base = currency
    wkn = cell("wkn").upper()
    values: dict[str, object] = {
        "line": line,
        "isin": isin,
        "wkn": wkn if _WKN.match(wkn) else None,
        "name": _name(cell("name")),
        "quantity": quantity,
        "price": price,
        "price_currency": price_code,
        "price_date": _date(cell("price_date")),
        "market_value": market_value,
        "market_value_currency": value_code,
        "cost_basis": cost_basis,
        "cost_basis_currency": cost_code,
    }
    while True:  # je Versuch fällt mindestens ein Betrag weg, höchstens drei
        try:
            return _Row(StatementHoldingV1.model_validate(values), base, unreadable)
        except ValidationError as error:
            failed = {str(detail["loc"][0]) for detail in error.errors() if detail["loc"]}
            if not failed or not failed <= OPTIONAL.keys():
                msg = "Bestand außerhalb der Grenzen (größer 0, höchstens 8 Nachkommastellen)"
                raise _RowError(msg) from None
            for name in failed:
                values[name] = values[f"{name}_currency"] = None
                unreadable.append(name)


def _add(
    a: Decimal | None, a_code: str | None, b: Decimal | None, b_code: str | None
) -> tuple[Decimal | None, str | None]:
    if a is None or b is None or a_code != b_code:
        return None, None
    return a + b, a_code


def _merge(
    first: StatementHoldingV1, other: StatementHoldingV1, lost: Counter[str]
) -> StatementHoldingV1:
    """Ein Wertpapier, das die Klassifizierung auf mehrere Zeilen verteilt hat."""
    values = first.model_dump() | {"quantity": first.quantity + other.quantity}
    for name in ("market_value", "cost_basis"):
        code = f"{name}_currency"
        a, b = getattr(first, name), getattr(other, name)
        values[name], values[code] = _add(a, getattr(first, code), b, getattr(other, code))
        if values[name] is None and (a is not None or b is not None):
            lost[name] += 1
    try:
        return StatementHoldingV1.model_validate(values)
    except ValidationError:
        msg = "Der Bestand ist zusammengezählt zu groß"
        raise _RowError(msg) from None


def _with_base(holding: StatementHoldingV1, base: str) -> StatementHoldingV1:
    """Beträge ohne Code in der Basiswährung (PP schreibt den Code nur, wo sie abweicht)."""
    values = holding.model_dump()
    for name in OPTIONAL:
        if values[name] is not None and values[f"{name}_currency"] is None:
            values[f"{name}_currency"] = base
    return StatementHoldingV1.model_validate(values)


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _cut(text: str) -> str:
    return text if len(text) <= MAX_TEXT else text[: MAX_TEXT - 1] + "…"


def parse_statement_of_assets(content: bytes | None) -> HoldingsStatementV1:
    """Liest den Export der Vermögensaufstellung; wirft ``FileRejected`` mit Grund."""
    table = _table(_text(content))
    columns = _columns(table.header)
    if table.too_long:
        msg = f"Höchstens {MAX_LINES} Zeilen je Datei"
        raise FileRejected(msg)
    fmt = _number_format(table.delimiter, _number_cells(table.header, columns, table.rows))
    categories = _Categories(columns)
    parsed: dict[str, list[_Row]] = {}
    rejected: list[StatementRejectV1] = []
    unreadable: Counter[str] = Counter()
    for line, row in table.rows:
        categories.see(row)
        try:
            read = _holding(line, row, columns, fmt)
        except ValueError as error:  # _RowError, sonst was eine fremde Zelle auslösen mag
            reason = str(error) if isinstance(error, _RowError) else "Die Zeile ist nicht lesbar"
            rejected.append(StatementRejectV1(line=line, reason=reason))
            continue
        if read is not None:
            parsed.setdefault(read.holding.isin, []).append(read)
            unreadable.update(read.unreadable)
    categories.close()

    holdings: list[StatementHoldingV1] = []
    repeated: set[str] = set()
    lost: Counter[str] = Counter()
    for isin, reads in parsed.items():
        if len(reads) > 1 and not categories.seen:
            reason = (
                "Das Wertpapier steht mehrfach in der Datei, ohne Kategorien. Bitte die "
                "Vermögensaufstellung mit Klassifizierung „(keine)“ exportieren."
            )
            rejected += [StatementRejectV1(line=r.holding.line or 1, reason=reason) for r in reads]
            continue
        holding = reads[0].holding
        for other in reads[1:]:
            try:
                holding = _merge(holding, other.holding, lost)
            except _RowError as error:
                rejected.append(StatementRejectV1(line=other.holding.line or 1, reason=str(error)))
            else:
                repeated.add(isin)
        holdings.append(holding)
    rejected.sort(key=lambda reject: reject.line)
    if not holdings and not rejected:
        msg = "Die Datei enthält keine Position"
        raise FileRejected(msg)

    warnings: list[str] = []
    bases = {read.base for reads in parsed.values() for read in reads if read.base}
    if len(bases) == 1:
        base = bases.pop()
        holdings = [_with_base(holding, base) for holding in holdings]
    elif bases:
        warnings.append(
            "Basiswährung nicht eindeutig (Kurse ohne Code in mehreren Währungen): Beträge ohne "
            "Code bleiben ohne Währung"
        )
    if categories.short:
        warnings.append(
            _cut(
                "Kategorie eingeklappt, Positionen fehlen: "
                + ", ".join(categories.short)
                + ". Bitte in Portfolio Performance aufklappen oder die Klassifizierung "
                "„(keine)“ wählen."
            )
        )
    if repeated:
        warnings.append(
            f"{_plural(len(repeated), 'Wertpapier', 'Wertpapiere')} mehrfach aufgeführt "
            "(Klassifizierung), Bestand zusammengezählt"
        )
    for name, label in OPTIONAL.items():
        if unreadable[name]:
            warnings.append(
                f"{label} in {_plural(unreadable[name], 'Zeile', 'Zeilen')} nicht lesbar oder "
                "negativ, leer gelassen"
            )
        if lost[name]:
            warnings.append(
                f"{label} bei {_plural(lost[name], 'Wertpapier', 'Wertpapieren')} nicht "
                "zusammenzählbar (Teile ohne Wert oder in verschiedenen Währungen), leer gelassen"
            )
    dates = [holding.price_date for holding in holdings if holding.price_date]
    if not dates and "price_date" in columns:
        warnings.append("Ohne Stichtag: Kursdatum nicht lesbar (erwartet 2026-12-03)")
    elif not dates:
        warnings.append("Ohne Stichtag: Spalte Kursdatum in Portfolio Performance einblenden")
    try:
        return HoldingsStatementV1(
            source=SOURCE_ID,
            as_of=max(dates) if dates else None,
            holdings=holdings,
            warnings=warnings,
            rejected=rejected,
            bond_nominal_per_piece=NOMINAL_PER_PIECE,
        )
    except ValidationError:  # pragma: no cover - Grenzen sind oben schon geprüft
        msg = "Die Datei ergibt keinen gültigen Bestand"
        raise FileRejected(msg) from None


class PortfolioPerformanceCsv:
    """``DepotSource`` für den Export der Vermögensaufstellung: liefert sofort den Bestand."""

    def __init__(self) -> None:
        self.info = INFO

    def start(self, handle: SyncHandle, request: SyncRequest) -> SyncStep:
        del handle
        try:
            statement = parse_statement_of_assets(request.content)
        except FileRejected as rejected:
            return SyncFailed(reason="parse_error", text=str(rejected))
        return HoldingsResult(statements=(statement,))

    def resume(self, handle: SyncHandle, answer: ChallengeAnswer | None) -> SyncStep:
        del handle, answer
        return SyncFailed(reason="unsupported", text="Eine Datei braucht keine Freigabe")

    def cancel(self, handle: SyncHandle) -> None:
        """Nichts zu schließen: Eine Datei hat keinen Dialog."""
        del handle
