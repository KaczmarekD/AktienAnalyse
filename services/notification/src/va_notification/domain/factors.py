"""Die Faktoren eines Profils in der Mail (F2.5b): Spaltenkopf, Spalte, Format und Richtung.

Die Schluessel sind die aus ``va_contracts.profile`` (``ValueFactorKey``, ``QualityFactorKey``),
die Reihenfolge ist die der Kataloge von scoring. notification darf ``va_scoring`` nicht
importieren; ein Test haelt den Katalog vollstaendig. So zeigen Top-Tabelle und Methodik die
Faktoren, mit denen der Lauf rechnete, nicht fest die von "Standard" v1.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

Format = Literal["num", "pct", "int"]


@dataclass(frozen=True)
class MailFactor:
    key: str  # Schluessel im Profil
    label: str  # Spaltenkopf und Name im Methodik-Text
    column: str  # Spalte der Kennzahl im Ranking
    fmt: Format
    better: Literal["niedrig", "hoch"]


VALUE_FACTORS: tuple[MailFactor, ...] = (
    MailFactor("ev_ebit", "EV/EBIT", "ev_ebit", "num", "niedrig"),
    MailFactor("pb", "P/B", "pb_ratio", "num", "niedrig"),
    MailFactor("p_fcf", "P/FCF", "p_fcf", "num", "niedrig"),
    MailFactor("shareholder_yield", "Shareholder Yield", "shareholder_yield", "pct", "hoch"),
    MailFactor("net_share_issuance", "Netto-Emission", "net_share_issuance", "pct", "niedrig"),
)

QUALITY_FACTORS: tuple[MailFactor, ...] = (
    MailFactor("roic", "ROIC", "roic", "pct", "hoch"),
    MailFactor("fcf_margin", "FCF-Marge", "fcf_margin", "pct", "hoch"),
    MailFactor("operating_margin", "Op. Marge", "operating_margin", "pct", "hoch"),
    MailFactor("net_debt_ebitda", "NetDebt/EBITDA", "net_debt_ebitda", "num", "niedrig"),
    MailFactor("earnings_stability", "Stabilitaet", "earnings_stability", "num", "hoch"),
    MailFactor("f_score", "F-Score", "f_score", "int", "hoch"),
    MailFactor("operating_accruals", "Accruals", "operating_accruals", "pct", "niedrig"),
    MailFactor("cfo_assets", "CFO/Bilanzsumme", "cfo_assets", "pct", "hoch"),
)


@dataclass(frozen=True)
class ActiveFactors:
    value: tuple[MailFactor, ...]
    quality: tuple[MailFactor, ...]

    @property
    def all(self) -> tuple[MailFactor, ...]:
        return self.value + self.quality


def active_factors(keys: Sequence[str]) -> ActiveFactors:
    """Die aktiven Faktoren in fester Reihenfolge; unbekannte Schluessel fallen weg."""
    wanted = set(keys)
    return ActiveFactors(
        value=tuple(f for f in VALUE_FACTORS if f.key in wanted),
        quality=tuple(f for f in QUALITY_FACTORS if f.key in wanted),
    )
