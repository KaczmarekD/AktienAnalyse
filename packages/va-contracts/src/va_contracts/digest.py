"""Depotberichte (D7.4, docs/architecture/depot/berichte.md): die Bausteine eines Berichts.

portfolio stellt sie zusammen (``priv.va.portfolio.digest.prepared``), notification rendert sie
(D7.5). Persoenliche Daten (Depots, Werte, Empfaenger): die Teile reisen nur in privaten Events.

- ``DigestOverviewV1``: Wert, Einstand und Differenz des neuesten Depotstands, dazu der Wert des
  heutigen Bestands zu Beginn des Zeitraums (reiner Kurseffekt, keine Rendite) und die
  Anlageklassen.
- ``DigestHintsV1``: neu im Zeitraum, weiterhin bestehend (nur Warnung und Kritisch), im Zeitraum
  erledigt.
- ``DigestScoreV1``: Aktien, deren Composite-Perzentil sich um mindestens ``SCORE_STEP`` geaendert
  hat oder die neu als Value-Trap gelten.
- ``DigestNewsV1``: Meldungen seit Beginn des Zeitraums, Pflichtmitteilungen zuerst.
- ``DigestMaturityV1``: Faelligkeiten und Kupons der Anleihen in den naechsten ``MATURITY_DAYS``.
- ``DigestMarketV1``: Top und Flop des juengsten Bewertungslaufs (gekuerzt, wie im Marktbericht).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import Field

from .base import Contract, PositiveId
from .news import NewsKind
from .portfolio import DepotKind, HintV1, HoldingUnit, SliceV1
from .reports import ReportModule
from .securities import AssetClass, IsinStr

SCORE_STEP = 0.10  # Prozentpunkte des Perzentils (BER-03, Baustein Scores)
MATURITY_DAYS = 90  # Faelligkeiten und Kupons ab dem Ende des Zeitraums
MAX_NEWS = 20  # Meldungen je Depot
MARKET_TITLES = 5  # Top und Flop
MaturityEvent = Literal["maturity", "coupon"]


class DigestPositionV1(Contract):
    """D7.5 (BER-11): eine Position fuer die CSV im Anhang, wie in der Bewertung des Depots."""

    isin: IsinStr
    name: str | None = None
    asset_class: AssetClass | None = None
    quantity: Decimal | None = None
    unit: HoldingUnit = "pieces"
    price: Decimal | None = None
    price_currency: str | None = None
    price_date: date | None = None
    value_eur: Decimal | None = None
    cost_basis_eur: Decimal | None = None
    difference_eur: Decimal | None = None


class DigestOverviewV1(Contract):
    value_eur: Decimal | None = None
    cost_basis_eur: Decimal | None = None
    difference_eur: Decimal | None = None
    # Menge heute x Kurs und Waehrungskurs zum Beginn; nur, wenn alles bewertbar war
    start_value_eur: Decimal | None = None
    complete: bool = True
    price_date: date | None = None
    allocation: list[SliceV1] = Field(default_factory=list)  # nach Anlageklasse
    positions: list[DigestPositionV1] = Field(default_factory=list)  # D7.5: fuer die CSV


class DigestHintsV1(Contract):
    new: list[HintV1] = Field(default_factory=list)
    existing: list[HintV1] = Field(default_factory=list)  # nur Warnung und Kritisch
    resolved: list[HintV1] = Field(default_factory=list)
    # Additiv (F06 der UI-Sichtung 12/2026): die Namen der Wertpapiere, um die es in den
    # Hinweisen geht, damit der Bericht wie das UI Namen statt ISINs zeigt
    names: dict[IsinStr, str] = Field(default_factory=dict)


class DigestScoreV1(Contract):
    isin: IsinStr
    symbol: str
    name: str | None = None
    percentile_before: float | None = Field(default=None, ge=0, le=1)
    percentile: float | None = Field(default=None, ge=0, le=1)
    value_trap_flag: bool = False
    value_trap_new: bool = False
    as_of: date


class DigestNewsV1(Contract):
    news_id: PositiveId
    title: str
    url: str
    source: str | None = None
    published_at: datetime
    kind: NewsKind
    isins: list[IsinStr] = Field(default_factory=list)
    main: bool = False  # Hauptthema fuer mindestens eine Position


class DigestMaturityV1(Contract):
    isin: IsinStr
    name: str | None = None
    event: MaturityEvent
    on: date
    value_eur: Decimal | None = None


class DigestDepotV1(Contract):
    """Ein Depot im Bericht; je gewaehltem Baustein ein Teil, ``missing`` nennt die Bausteine,
    fuer die Daten fehlten (etwa keine Kurse)."""

    depot_id: PositiveId
    name: str
    kind: DepotKind
    version: int = Field(ge=0)
    overview: DigestOverviewV1 | None = None
    hints: DigestHintsV1 | None = None
    scores: list[DigestScoreV1] | None = None
    news: list[DigestNewsV1] | None = None
    maturities: list[DigestMaturityV1] | None = None
    missing: list[ReportModule] = Field(default_factory=list)


class DigestTitleV1(Contract):
    rank: PositiveId | None = None
    symbol: str
    name: str | None = None
    isin: IsinStr | None = None
    composite_score: float | None = None
    composite_percentile: float | None = Field(default=None, ge=0, le=1)
    value_trap_flag: bool = False


class DigestMarketV1(Contract):
    scoring_run_id: PositiveId
    as_of: date
    top: list[DigestTitleV1] = Field(default_factory=list)
    flop: list[DigestTitleV1] = Field(default_factory=list)


__all__ = [
    "MARKET_TITLES",
    "MATURITY_DAYS",
    "MAX_NEWS",
    "SCORE_STEP",
    "DigestDepotV1",
    "DigestHintsV1",
    "DigestMarketV1",
    "DigestMaturityV1",
    "DigestNewsV1",
    "DigestOverviewV1",
    "DigestPositionV1",
    "DigestScoreV1",
    "DigestTitleV1",
    "MaturityEvent",
]
