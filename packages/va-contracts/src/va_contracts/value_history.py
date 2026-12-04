"""Wertlinie und Renditezerlegung eines Titels (F3.2b, ADR-0011).

market-data rechnet sie auf Anfrage (``rpc.va.marketdata.value_history``) aus allen gespeicherten
Geschaeftsjahren und Kursen eines Titels. Alle Betraege je Aktie in Handelswaehrung. Aenderungen
nur additiv.
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import Field

from .base import Contract

ValueBasis = Literal["earnings", "fcf", "book"]


class ValuePointV1(Contract):
    """Ein Geschaeftsjahr: Kurs zum Stichtag und Basis je Aktie."""

    fiscal_year_end: date
    price_date: date | None = None  # letzter Handelstag bis zum Stichtag, hoechstens 7 Tage davor
    price: float | None = None
    shares: float | None = None  # Aktienanzahl der Bilanz, auf heutige Splits umgerechnet
    earnings_per_share: float | None = None
    fcf_per_share: float | None = None
    book_per_share: float | None = None


class LineValueV1(Contract):
    fiscal_year_end: date
    value: float  # Wert je Aktie


class ValueLineV1(Contract):
    """Basis je Aktie mal dem Median-Multiple der eigenen Historie."""

    basis: ValueBasis
    multiple: float  # Median der Multiples (Kurs durch Basis je Aktie)
    multiple_years: int = Field(ge=1)  # Jahre mit Multiple im Median
    values: list[LineValueV1] = Field(default_factory=list)  # aeltestes Jahr zuerst


class ReturnDecompositionV1(Contract):
    """Gesamtrendite p. a. zwischen zwei Geschaeftsjahren und ihre Teile (Summe = total)."""

    start: date
    end: date
    years: float
    total: float
    dividends: float
    earnings_growth: float
    share_count: float
    valuation: float


class MonthlyCloseV1(Contract):
    day: date  # letzter Handelstag des Monats
    close: float


class ValueHistoryV1(Contract):
    """Punkte je Geschaeftsjahr, Wertlinien (nur mit mindestens drei Jahren), Zerlegung, Kurse."""

    points: list[ValuePointV1] = Field(default_factory=list)  # aeltestes Jahr zuerst
    lines: list[ValueLineV1] = Field(default_factory=list)
    decomposition: ReturnDecompositionV1 | None = None
    closes: list[MonthlyCloseV1] = Field(default_factory=list)  # je Monat, aeltester zuerst
