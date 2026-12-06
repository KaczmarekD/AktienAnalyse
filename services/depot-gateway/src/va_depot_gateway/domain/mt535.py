"""MT535 lesen (D9.2): die Depotaufstellung, die eine Bank per FinTS liefert (HIWPD).

MT535 („Statement of Holdings“, SWIFT) in der Form deutscher Banken: Blöcke ``:16R:X`` bis
``:16S:X`` (``GENL`` Kopf, ``FIN`` je Wertpapier, darin ``SUBBAL``), Felder ``:TAG::QUAL//Wert``,
Folgezeilen ohne Doppelpunkt, Dezimalkomma, am Ende ``-``. Gelesen wird:

- Kopf: Stichtag (``:98A::STAT//JJJJMMTT`` oder ``:98C::STAT//…hhmmss``), Depot
  (``:97A::SAFE//BLZ/Nummer``, nur maskiert).
- je Wertpapier: ISIN, WKN und Name (``:35B:``), Menge in Stück oder Nennwert
  (``:93B::AGGR//UNIT/…`` bzw. ``FAMT``), Kurs (``:90B::MRKT//ACTU/EUR…`` oder in Prozent
  ``:90A::MRKT//PRCT/…``), Kursdatum (``:98A::PRIC//``/``:98C::PRIC//``), Marktwert
  (``:19A::HOLD//EUR…``) und Einstand (``:70E::HOLD//``).
- Einstand im Format der Deutschen Kreditwirtschaft: Zeile 1 ``1`` und Stückart, dahinter
  Felder mit ``+``, Zeile 2 ``2``, Kurs und ``+Währung``; manche Banken ohne Zeilenumbruch
  (``1STK260,6094+USD``). Die DKB nennt im fünften Feld von Zeile 1 das Kaufdatum
  (``1STK++++20250818``, python-fints #195): dann ist es ein Kaufposten, sonst der
  Durchschnittskurs. Mehrere Einstände eines Wertpapiers (in ``SUBBAL`` mit eigener Menge) sind
  mehrere Posten. Einstand der Position = Kurs mal Menge, beim Nennwert Kurs in Prozent.

Reine Funktionen, kein Netz. Eine Position ohne gültige ISIN oder ohne lesbaren Bestand wird mit
ihrer Zeile abgelehnt, ein unlesbarer Kurs, Marktwert oder Einstand bleibt leer, mit Warnung.
Warnungen und Gründe zitieren nichts aus der Aufstellung (keine Depotnummer, keine Felder).
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from pydantic import ValidationError

from va_contracts.bank import (
    HoldingsStatementV1,
    StatementHoldingV1,
    StatementLotV1,
    StatementRejectV1,
)
from va_contracts.portfolio import MAX_LINES, MAX_TEXT
from va_contracts.securities import valid_isin
from va_depot_gateway.domain.accounts import mask_account

__all__ = ["Mt535Rejected", "parse_mt535"]

PLACES = Decimal("0.00000001")  # wie Quantity und Amount im Contract
HUNDRED = Decimal(100)
OPTIONAL = {"price": "Kurs", "market_value": "Marktwert", "cost_basis": "Einstand"}

_FIELD = re.compile(r"^:(?P<tag>\d{2}[A-Z]):(?P<value>.*)$")
_NUMBER = re.compile(r"^(?P<sign>N?)(?P<int>\d+),(?P<frac>\d*)$")
_ISIN = re.compile(r"^ISIN\s+(?P<isin>[A-Z0-9]{12})(?:\s*/DE/(?P<wkn>[A-Z0-9]{6}))?\s*$")
_WKN = re.compile(r"^/DE/(?P<wkn>[A-Z0-9]{6})\s*$")
_PRICE = re.compile(r"^:MRKT//(?:ACTU/(?P<currency>[A-Z]{3})|PRCT/)(?P<amount>N?[\d,]+)$")
_DATE = re.compile(r"^:(?P<qualifier>STAT|PRIC|PREP)//(?P<date>\d{8})(?:\d{6})?$")
_QUANTITY = re.compile(
    r"^:(?P<qualifier>AGGR|TAVI)//(?P<unit>UNIT|FAMT)/(?:[A-Z]{4}/)?(?P<amount>N?[\d,]+)$"
)
_MONEY = re.compile(r"^(?P<sign>N?)(?P<currency>[A-Z]{3})(?P<amount>N?[\d,]+)$")
# Einstand: Zeile 1 „1“ + Stückart + Felder, Zeile 2 „2“ + Kurs + „+Währung“
_COST = re.compile(
    r"^1(?P<kind>[A-Z]{2,4})(?P<fields>(?:\+[^\n]*)?)\n?2(?P<price>\d+,\d*)(?:\+(?P<currency>[A-Z]{3}))?"
)


class Mt535Rejected(ValueError):
    """Die Aufstellung als Ganzes ist nicht lesbar."""


@dataclass
class _Field:
    tag: str
    lines: list[str]
    line: int  # erste Zeile im Text, ab 1

    @property
    def value(self) -> str:
        return "\n".join(self.lines)


@dataclass
class _Block:
    name: str
    line: int
    fields: list[_Field] = field(default_factory=list)
    blocks: list[_Block] = field(default_factory=list)


@dataclass
class _Cost:
    price: Decimal
    currency: str | None
    bought_on: date | None
    quantity: Decimal | None  # aus SUBBAL, falls dort


@dataclass
class _Holding:
    holding: StatementHoldingV1
    unreadable: set[str]


def _fields(text: str) -> list[_Field]:
    """Felder mit ihren Folgezeilen. ``-`` beendet eine Nachricht; mit Aufsetzpunkt folgen
    weitere Teile, sie werden wie eine Aufstellung gelesen."""
    fields: list[_Field] = []
    ended = False
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.rstrip()
        if not line:
            continue
        match = _FIELD.match(line)
        if match:
            fields.append(_Field(match["tag"], [match["value"]], number))
            ended = False
        elif line == "-":
            ended = True
        elif fields and not ended:
            fields[-1].lines.append(line)
    return fields


def _blocks(fields: list[_Field]) -> list[_Block]:
    """``:16R:`` öffnet, ``:16S:`` schließt; Felder außerhalb eines Blocks zählen nicht."""
    top: list[_Block] = []
    stack: list[_Block] = []
    for item in fields:
        if item.tag == "16R":
            block = _Block(item.value.strip(), item.line)
            (stack[-1].blocks if stack else top).append(block)
            stack.append(block)
        elif item.tag == "16S":
            name = item.value.strip()
            while stack:
                if stack.pop().name == name:
                    break
        elif stack:
            stack[-1].fields.append(item)
    return top


def _normalized(value: Decimal) -> Decimal:
    """Höchstens acht Nachkommastellen wie im Contract, ganze Zahlen ohne Nachkommastellen."""
    exponent = value.as_tuple().exponent
    if isinstance(exponent, int) and exponent < PLACES.as_tuple().exponent:  # type: ignore[operator]
        value = value.quantize(PLACES)
    if value == value.to_integral_value():
        return value.quantize(Decimal(1))
    return value.normalize()


def _decimal(raw: str) -> Decimal | None:
    """``12,5`` → 12.5, ``100,`` → 100; negativ (``N``) oder unlesbar → None."""
    match = _NUMBER.match(raw.strip())
    if match is None or match["sign"]:
        return None
    try:
        return _normalized(Decimal(f"{match['int']}.{match['frac'] or '0'}"))
    except InvalidOperation:  # pragma: no cover - das Muster lässt nur Ziffern zu
        return None


def _date(raw: str) -> date | None:
    try:
        return datetime.strptime(raw, "%Y%m%d").date()
    except ValueError:
        return None


def _cost(item: _Field) -> _Cost | None:
    value = item.value
    if not value.startswith(":HOLD//"):
        return None
    match = _COST.match(value.removeprefix(":HOLD//"))
    if match is None:
        raise ValueError
    price = _decimal(match["price"])
    if price is None:
        raise ValueError
    bought_on = None
    for part in match["fields"].split("+"):
        if len(part) == 8 and part.isdigit():
            bought_on = _date(part)
            if bought_on is not None:
                break
    return _Cost(price=price, currency=match["currency"], bought_on=bought_on, quantity=None)


def _identification(item: _Field) -> tuple[str | None, str | None, str | None]:
    """ISIN, WKN und Name aus ``:35B:``: ``ISIN DE…`` (auch mit ``/DE/WKN`` dahinter), dann
    ``/DE/WKN``, dann der Name über eine oder mehrere Zeilen."""
    isin = wkn = None
    rest = [line.strip() for line in item.lines]
    match = _ISIN.match(rest[0])
    if match:
        isin, wkn = match["isin"], match["wkn"]
        rest = rest[1:]
    if rest and wkn is None and (national := _WKN.match(rest[0])):
        wkn = national["wkn"]
        rest = rest[1:]
    name = " ".join(part for part in rest if part) or None
    if name is not None and len(name) > MAX_TEXT:
        name = name[: MAX_TEXT - 1] + "…"
    return isin, wkn, name


class _FinReader:
    """Eine Position aus einem ``FIN``-Block."""

    def __init__(self, block: _Block) -> None:
        self.block = block
        self.unreadable: set[str] = set()
        self.isin: str | None = None
        self.wkn: str | None = None
        self.name: str | None = None
        self.quantity: Decimal | None = None
        self.unit: str | None = None
        self.quantity_seen = False
        self.price: Decimal | None = None
        self.price_currency: str | None = None
        self.percent = False
        self.price_date: date | None = None
        self.market_value: Decimal | None = None
        self.market_value_currency: str | None = None
        self.costs: list[_Cost] = []

    def read(self) -> _Holding:
        for item in self.block.fields:
            self._field(item)
        for sub in self.block.blocks:
            self._subbalance(sub)
        if self.isin is None:
            raise _Reject("Position ohne ISIN")
        if not valid_isin(self.isin):
            raise _Reject("Position mit ungültiger ISIN")
        if self.quantity is None or self.unit is None:
            raise _Reject("Position ohne lesbaren Bestand")
        return self._holding()

    def _field(self, item: _Field) -> None:
        value = item.value
        if item.tag == "35B":
            self.isin, self.wkn, self.name = _identification(item)
        elif item.tag == "93B":
            match = _QUANTITY.match(value)
            if match and match["qualifier"] == "AGGR":
                self.quantity_seen = True
                self.quantity = _decimal(match["amount"])
                self.unit = "nominal" if match["unit"] == "FAMT" else "pieces"
        elif item.tag in {"90A", "90B"} and value.startswith(":MRKT//"):
            match = _PRICE.match(value)
            price = _decimal(match["amount"]) if match else None
            if price is None:
                self.unreadable.add("price")
            else:
                self.price, self.price_currency = price, match["currency"] if match else None
                self.percent = self.price_currency is None
        elif item.tag in {"98A", "98C"}:
            match = _DATE.match(value)
            if match and match["qualifier"] == "PRIC":
                self.price_date = _date(match["date"])
        elif item.tag == "19A" and value.startswith(":HOLD//"):
            match = _MONEY.match(value.removeprefix(":HOLD//"))
            amount = None if match is None or match["sign"] else _decimal(match["amount"])
            if amount is None:
                self.unreadable.add("market_value")
            else:
                self.market_value = amount
                self.market_value_currency = match["currency"] if match else None
        elif item.tag == "70E":
            self._cost(item, None)

    def _cost(self, item: _Field, quantity: Decimal | None) -> None:
        try:
            cost = _cost(item)
        except ValueError:
            self.unreadable.add("cost_basis")
            return
        if cost is not None:
            cost.quantity = quantity
            self.costs.append(cost)

    def _subbalance(self, block: _Block) -> None:
        quantity = None
        for item in block.fields:
            match = _QUANTITY.match(item.value) if item.tag == "93C" else None
            if match:
                quantity = _decimal(match["amount"])
        for item in block.fields:
            if item.tag == "70E":
                self._cost(item, quantity)

    def _holding(self) -> _Holding:
        assert self.quantity is not None
        lots, cost_basis, cost_currency = self._lots()
        holding = StatementHoldingV1(
            line=self.block.line,
            isin=self.isin or "",
            wkn=self.wkn,
            name=self.name,
            quantity=self.quantity,
            unit="nominal" if self.unit == "nominal" else "pieces",
            price=self.price,
            price_currency=self.price_currency,
            price_date=self.price_date,
            market_value=self.market_value,
            market_value_currency=(
                self.market_value_currency if self.market_value is not None else None
            ),
            cost_basis=cost_basis,
            cost_basis_currency=cost_currency if cost_basis is not None else None,
            lots=lots,
        )
        return _Holding(holding, self.unreadable)

    def _lots(self) -> tuple[list[StatementLotV1], Decimal | None, str | None]:
        assert self.quantity is not None
        costs = self.costs
        if not costs:
            return [], None, None
        if len(costs) == 1:
            costs[0].quantity = self.quantity
        if any(cost.quantity is None for cost in costs):
            self.unreadable.add("cost_basis")
            return [], None, None
        currencies = {cost.currency for cost in costs}
        if len(currencies) > 1:
            self.unreadable.add("cost_basis")
            return [], None, None
        factor = HUNDRED if self.unit == "nominal" else Decimal(1)
        total = sum(
            (cost.price * (cost.quantity or Decimal(0)) / factor for cost in costs), Decimal(0)
        )
        lots: list[StatementLotV1] = []
        if len(costs) > 1 or costs[0].bought_on is not None:
            lots = [
                StatementLotV1(
                    quantity=cost.quantity or Decimal(0),
                    bought_on=cost.bought_on,
                    price=cost.price,
                    price_currency=cost.currency,
                )
                for cost in costs
            ]
        return lots, _normalized(total), currencies.pop()


class _Reject(ValueError):
    """Eine Position, die nicht gelesen werden kann, mit Grund."""


def _merge(first: StatementHoldingV1, other: StatementHoldingV1) -> StatementHoldingV1:
    """Dasselbe Wertpapier an zwei Stellen (z. B. Lagerstellen): Mengen und Werte addiert, was
    sich nicht addieren lässt, bleibt leer."""
    if first.unit != other.unit:
        raise _Reject("Wertpapier mehrfach mit verschiedener Einheit")

    def add(
        a: Decimal | None, ca: str | None, b: Decimal | None, cb: str | None
    ) -> tuple[Decimal | None, str | None]:
        if a is None or b is None or ca != cb:
            return None, None
        return _normalized(a + b), ca

    market_value, market_currency = add(
        first.market_value,
        first.market_value_currency,
        other.market_value,
        other.market_value_currency,
    )
    cost_basis, cost_currency = add(
        first.cost_basis, first.cost_basis_currency, other.cost_basis, other.cost_basis_currency
    )
    priced = first if first.price is not None else other  # Kurs mit Währung und Datum
    return first.model_copy(
        update={
            "quantity": _normalized(first.quantity + other.quantity),
            "market_value": market_value,
            "market_value_currency": market_currency,
            "cost_basis": cost_basis,
            "cost_basis_currency": cost_currency,
            "lots": [*first.lots, *other.lots][:MAX_LINES],
            "price": priced.price,
            "price_currency": priced.price_currency,
            "price_date": priced.price_date,
        }
    )


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _general(blocks: list[_Block]) -> tuple[date | None, str | None]:
    as_of = account = None
    for block in blocks:
        if block.name != "GENL":
            continue
        for item in block.fields:
            if item.tag in {"98A", "98C"}:
                match = _DATE.match(item.value)
                if match and match["qualifier"] == "STAT" and as_of is None:
                    as_of = _date(match["date"])
            elif item.tag == "97A" and item.value.startswith(":SAFE//") and account is None:
                number = item.value.removeprefix(":SAFE//").rsplit("/", 1)[-1]
                account = mask_account(number) if number.strip() else None
    return as_of, account


def parse_mt535(text: str, *, source: str) -> HoldingsStatementV1:
    """Eine Depotaufstellung als normierter Bestand; wirft ``Mt535Rejected``, wenn der Text
    keine Aufstellung ist oder mehr als ``MAX_LINES`` Positionen hat."""
    blocks = _blocks(_fields(text))
    if not blocks:
        msg = "Die Bank hat keine lesbare Depotaufstellung geliefert"
        raise Mt535Rejected(msg)
    fins = [block for block in blocks if block.name == "FIN"]
    if len(fins) > MAX_LINES:
        msg = f"Höchstens {MAX_LINES} Positionen je Depot"
        raise Mt535Rejected(msg)
    as_of, account = _general(blocks)

    holdings: dict[str, StatementHoldingV1] = {}
    rejected: list[StatementRejectV1] = []
    unreadable: Counter[str] = Counter()
    repeated: set[str] = set()
    for block in fins:
        reader = _FinReader(block)
        try:
            read = reader.read()
        except _Reject as reject:
            rejected.append(StatementRejectV1(line=block.line, reason=str(reject)))
            continue
        except ValidationError:
            rejected.append(StatementRejectV1(line=block.line, reason="Position nicht lesbar"))
            continue
        unreadable.update(read.unreadable)
        holding = read.holding
        if holding.isin in holdings:
            try:
                holdings[holding.isin] = _merge(holdings[holding.isin], holding)
            except (_Reject, ValidationError) as error:
                reason = str(error) if isinstance(error, _Reject) else "Position nicht lesbar"
                rejected.append(StatementRejectV1(line=block.line, reason=reason))
                continue
            repeated.add(holding.isin)
        else:
            holdings[holding.isin] = holding

    warnings: list[str] = []
    if repeated:
        warnings.append(
            f"{_plural(len(repeated), 'Wertpapier', 'Wertpapiere')} mehrfach aufgeführt "
            "(Lagerstellen), Bestand zusammengezählt"
        )
    for name, label in OPTIONAL.items():
        if unreadable[name]:
            warnings.append(
                f"{label} in {_plural(unreadable[name], 'Position', 'Positionen')} nicht lesbar, "
                "leer gelassen"
            )
    if as_of is None:
        dates = [h.price_date for h in holdings.values() if h.price_date is not None]
        as_of = max(dates) if dates else None
    try:
        return HoldingsStatementV1(
            source=source,
            account_ref=account,
            as_of=as_of,
            holdings=list(holdings.values()),
            warnings=warnings,
            rejected=rejected,
        )
    except ValidationError:  # pragma: no cover - Grenzen sind oben geprüft
        msg = "Die Depotaufstellung ergibt keinen gültigen Bestand"
        raise Mt535Rejected(msg) from None
