"""Wertlinie und Renditezerlegung je Titel (F3.2b, ADR-0011).

Gerechnet wird aus allem, was market-data gespeichert hat: den Jahresabschluessen aller
Geschaeftsjahre und den Kursen. Die Wertlinie stellt den Kurs neben einen fundamentalen Wert, die
Renditezerlegung sagt, woher die Rendite zwischen zwei Geschaeftsjahren kam.

- **Je Geschaeftsjahr** der Schlusskurs am letzten Handelstag bis zum Stichtag (hoechstens
  ``FISCAL_PRICE_MAX_GAP_DAYS`` davor) und Gewinn, FCF und Buchwert je Aktie in Handelswaehrung.
  Yahoo bereinigt die Kurse um Splits, die Aktienanzahl der Bilanz nicht: Sie wird mit den Splits
  nach dem Stichtag auf den heutigen Stand gebracht.
- **Wertlinie** je Basis: Basis je Aktie mal dem Median der Multiples (Kurs durch Basis je Aktie)
  der eigenen Historie. Unter ``VALUE_LINE_MIN_YEARS`` Jahren mit Multiple bleibt sie leer.
- **Renditezerlegung** vom aeltesten bis zum juengsten Geschaeftsjahr mit Kurs und Gewinn: In
  Logarithmen ist die Gesamtrendite genau die Summe aus Ausschuettungen, Gewinnwachstum,
  Aktienanzahl und Bewertungsaenderung. Die Teile werden auf ein Jahr gerechnet und mit demselben
  Faktor auf die geometrische Rendite p. a. skaliert, so ergeben sie sie zusammen.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from dataclasses import dataclass
from statistics import median
from typing import TYPE_CHECKING, Literal

from .history import total_return

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence
    from datetime import date

    from .history import PriceBar
    from .metrics import FiscalYear

# Der Kurs eines Geschaeftsjahres ist der letzte Handelstag bis zum Stichtag, hoechstens so
# viele Tage davor (Wochenende, Feiertage)
FISCAL_PRICE_MAX_GAP_DAYS = 7
# Mindestzahl der Jahre mit Multiple fuer eine Wertlinie (F3.2: lieber leer als geschaetzt)
VALUE_LINE_MIN_YEARS = 3
# Mindestabstand der beiden Enden der Renditezerlegung
DECOMPOSITION_MIN_DAYS = 365
DAYS_PER_YEAR = 365.25

Basis = Literal["earnings", "fcf", "book"]
BASES: tuple[Basis, ...] = ("earnings", "fcf", "book")


@dataclass(frozen=True)
class ValueInputs:
    """Was die Wertlinie eines Titels braucht: Geschaeftsjahre, gespeicherte Kurse und den Faktor
    Berichts- -> Handelswaehrung (ohne ihn bleibt nur der Kurs)."""

    years: Sequence[FiscalYear]
    bars: Mapping[date, PriceBar]
    fx: float | None = None


@dataclass(frozen=True)
class ValuePoint:
    """Ein Geschaeftsjahr: Kurs zum Stichtag und Basis je Aktie in Handelswaehrung."""

    fiscal_year_end: date
    price_date: date | None
    price: float | None
    shares: float | None  # auf den heutigen Stand der Splits umgerechnet
    earnings_per_share: float | None
    fcf_per_share: float | None
    book_per_share: float | None

    def per_share(self, basis: Basis) -> float | None:
        return {
            "earnings": self.earnings_per_share,
            "fcf": self.fcf_per_share,
            "book": self.book_per_share,
        }[basis]


@dataclass(frozen=True)
class ValueLine:
    """Basis je Aktie mal Median-Multiple, je Geschaeftsjahr mit positiver Basis."""

    basis: Basis
    multiple: float
    multiple_years: int  # Jahre mit Multiple im Median
    values: tuple[tuple[date, float], ...]  # (Stichtag, Wert je Aktie), aeltestes zuerst


@dataclass(frozen=True)
class ReturnDecomposition:
    """Gesamtrendite p. a. und ihre Teile; die Summe der Teile ist die Gesamtrendite."""

    start: date  # Geschaeftsjahr am Anfang
    end: date  # Geschaeftsjahr am Ende
    years: float  # Jahre zwischen den beiden Kursen
    total: float
    dividends: float
    earnings_growth: float
    share_count: float
    valuation: float


@dataclass(frozen=True)
class ValueHistory:
    points: tuple[ValuePoint, ...] = ()  # aeltestes Geschaeftsjahr zuerst
    lines: tuple[ValueLine, ...] = ()  # in der Reihenfolge von ``BASES``, nur mit genug Jahren
    decomposition: ReturnDecomposition | None = None
    closes: tuple[tuple[date, float], ...] = ()  # je Monat der letzte Handelstag


def _price_on(days: Sequence[date], target: date) -> date | None:
    """Der letzte Handelstag bis ``target``, hoechstens ``FISCAL_PRICE_MAX_GAP_DAYS`` davor."""
    index = bisect_right(days, target) - 1
    if index < 0 or (target - days[index]).days > FISCAL_PRICE_MAX_GAP_DAYS:
        return None
    return days[index]


def _split_factor(splits: Mapping[date, float], after: date) -> float:
    """Produkt der Split-Verhaeltnisse nach ``after`` (2.0 = 2:1)."""
    return math.prod(ratio for day, ratio in splits.items() if day > after)


def _has_figures(year: FiscalYear) -> bool:
    return any(v is not None for v in (year.net_income, year.free_cash_flow, year.total_equity))


def value_points(
    years: Iterable[FiscalYear], bars: Mapping[date, PriceBar], *, fx: float | None
) -> list[ValuePoint]:
    """Geschaeftsjahre mit Stichtag und mindestens einem Posten, aeltestes zuerst.

    ``fx`` rechnet von der Berichts- in die Handelswaehrung; ohne ihn bleibt nur der Kurs.
    """
    days = sorted(bars)
    splits = {day: bar.split for day, bar in bars.items() if bar.split > 0}
    points: list[ValuePoint] = []
    dated = sorted(
        ((y.period_end, y) for y in years if y.period_end is not None and _has_figures(y)),
        key=lambda pair: pair[0],
    )
    for end, year in dated:
        price_date = _price_on(days, end)
        shares = (
            year.shares * _split_factor(splits, end)
            if year.shares is not None and year.shares > 0
            else None
        )

        def per_share(value: float | None, shares: float | None = shares) -> float | None:
            if value is None or shares is None or fx is None:
                return None
            return value * fx / shares

        points.append(
            ValuePoint(
                fiscal_year_end=end,
                price_date=price_date,
                price=None if price_date is None else bars[price_date].close,
                shares=shares,
                earnings_per_share=per_share(year.net_income),
                fcf_per_share=per_share(year.free_cash_flow),
                book_per_share=per_share(year.total_equity),
            )
        )
    return points


def value_line(points: Sequence[ValuePoint], basis: Basis) -> ValueLine | None:
    """Wertlinie einer Basis; ``None`` unter ``VALUE_LINE_MIN_YEARS`` Jahren mit Multiple."""
    multiples = [
        p.price / value
        for p in points
        if p.price is not None and (value := p.per_share(basis)) is not None and value > 0
    ]
    if len(multiples) < VALUE_LINE_MIN_YEARS:
        return None
    multiple = median(multiples)
    values = tuple(
        (p.fiscal_year_end, multiple * value)
        for p in points
        if (value := p.per_share(basis)) is not None and value > 0
    )
    return ValueLine(basis=basis, multiple=multiple, multiple_years=len(multiples), values=values)


@dataclass(frozen=True)
class _End:
    """Ein Ende der Renditezerlegung: Jahr mit Kurs, Aktienanzahl und positivem Gewinn."""

    fiscal_year_end: date
    price_date: date
    price: float
    shares: float
    eps: float

    @classmethod
    def of(cls, p: ValuePoint) -> _End | None:
        eps = p.earnings_per_share
        if p.price is None or p.price_date is None or p.shares is None or eps is None or eps <= 0:
            return None
        return cls(p.fiscal_year_end, p.price_date, p.price, p.shares, eps)


def return_decomposition(
    points: Sequence[ValuePoint], bars: Mapping[date, PriceBar]
) -> ReturnDecomposition | None:
    """Zerlegung zwischen dem aeltesten und dem juengsten Jahr mit Kurs, Gewinn und Aktien.

    Mit Kurs P, Gewinn je Aktie E, Aktien S und Gewinn N = E * S gilt in Logarithmen:
    ln(Gesamtrendite) = ln(Gesamtrendite / Kursrendite) + ln(N1/N0) - ln(S1/S0) + ln(KGV1/KGV0).
    """
    usable = [end for p in points if (end := _End.of(p)) is not None]
    if len(usable) < 2:
        return None
    first, last = usable[0], usable[-1]
    days = (last.price_date - first.price_date).days
    if days < DECOMPOSITION_MIN_DAYS:
        return None
    growth = total_return(bars, first.price_date, last.price_date)
    if growth is None or growth <= -1:
        return None
    years = days / DAYS_PER_YEAR
    log_total = math.log1p(growth)
    log_price = math.log(last.price / first.price)
    log_eps = math.log(last.eps / first.eps)
    share_count = -math.log(last.shares / first.shares)
    logs = {
        "dividends": log_total - log_price,
        "earnings_growth": log_eps - share_count,
        "share_count": share_count,
        "valuation": log_price - log_eps,
    }
    annual = log_total / years
    total = math.expm1(annual)
    scale = total / annual if annual != 0 else 1.0
    return ReturnDecomposition(
        start=first.fiscal_year_end,
        end=last.fiscal_year_end,
        years=years,
        total=total,
        **{name: log / years * scale for name, log in logs.items()},
    )


def monthly_closes(bars: Mapping[date, PriceBar], *, since: date) -> tuple[tuple[date, float], ...]:
    """Je Monat der letzte Handelstag ab ``since`` mit seinem Schlusskurs."""
    last: dict[tuple[int, int], date] = {}
    for day in bars:
        if day < since:
            continue
        month = (day.year, day.month)
        if month not in last or day > last[month]:
            last[month] = day
    return tuple((day, bars[day].close) for day in sorted(last.values()))


def value_history(
    years: Iterable[FiscalYear], bars: Mapping[date, PriceBar], *, fx: float | None
) -> ValueHistory:
    """Punkte, Wertlinien, Renditezerlegung und Monatskurse eines Titels."""
    points = value_points(years, bars, fx=fx)
    if not points:
        return ValueHistory()
    lines = tuple(line for basis in BASES if (line := value_line(points, basis)) is not None)
    since = min(p.price_date or p.fiscal_year_end for p in points)
    return ValueHistory(
        points=tuple(points),
        lines=lines,
        decomposition=return_decomposition(points, bars),
        closes=monthly_closes(bars, since=since),
    )
