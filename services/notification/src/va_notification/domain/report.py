"""Report-Generierung: HTML-Mail-Body + CSV-Anhang.

Subject-Tag traegt eine Erfolgsstatistik der Abrufe (``ok 110/110`` oder
``teilweise 108/110``), damit der Posteingang als Health-Check dient. Titel ohne Composite
zaehlen nicht als fehlgeschlagen (F03, UI-Sichtung 12/2026).

Das HTML spricht Deutsch wie das UI (F16): Datum ``09.12.2026``, Zahlen mit Dezimalkomma,
Prozent mit geschuetztem Leerzeichen, Sektoren auf Deutsch (``SECTORS``, wie die Pipe ``sector``
im UI). Die CSV bleibt bei den Rohwerten (Dezimalkomma, Sektoren von Yahoo).

Die CSV entsteht nur im Speicher: Sie geht als Mail-Anhang raus und wird mit
dem Report in der Datenbank abgelegt. Dateien schreibt nur der Dry-Run.
"""

from __future__ import annotations

import logging
from collections.abc import Hashable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from importlib import resources
from typing import Any

import numpy as np
import pandas as pd
from jinja2 import Template

from va_contracts.profile import ProfileParamsV1

from .factors import MailFactor, active_factors

# Name der Fallback-Quelle wie in market-data (Import verboten, ein Test vergleicht beide)
FALLBACK_SOURCE = "Fallback-CSV"

# Die elf Sektoren von Yahoo auf Deutsch, wie ``SECTORS`` in frontend/src/app/shared/format.ts
# (ein Test vergleicht beide). Was die Liste nicht kennt, bleibt wie geliefert.
SECTORS: dict[str, str] = {
    "Basic Materials": "Grundstoffe",
    "Communication Services": "Kommunikation",
    "Consumer Cyclical": "Zyklischer Konsum",
    "Consumer Defensive": "Basiskonsum",
    "Energy": "Energie",
    "Financial Services": "Finanzen",
    "Healthcare": "Gesundheit",
    "Industrials": "Industrie",
    "Real Estate": "Immobilien",
    "Technology": "Technologie",
    "Utilities": "Versorger",
}

# Zwischen Zahl und Prozentzeichen, damit "6,6 %" in der Spalte nicht umbricht
NBSP = "\u00a0"

log = logging.getLogger(__name__)


# Das Template liegt als Datei im Paket (auch installiert im Image in site-packages)
TEMPLATE_NAME = "report.html.j2"
HTML_TEMPLATE = Template(
    resources.files("va_notification")
    .joinpath("templates", TEMPLATE_NAME)
    .read_text(encoding="utf-8"),
    autoescape=True,
)


def render_html(**context: Any) -> str:
    """Das HTML der Mail aus dem Template."""
    return HTML_TEMPLATE.render(**context)


# Textspalten, die das Template mit "or '-'" o. ae. auswertet. Zahlen bleiben NaN (das
# Template prueft sie mit x == x bzw. fmt_*).
_TEXT_COLUMNS = ("symbol", "name", "index", "sector", "industry", "currency", "financial_currency")


def _template_rows(frame: pd.DataFrame) -> list[dict[Hashable, Any]]:
    """Zeilen fuers Template: fehlende Texte als None, Sektoren auf Deutsch.

    Seit pandas 3 sind fehlende Werte in Textspalten NaN (truthy) statt None - im
    Template stuende sonst "nan" statt "-".
    """
    rows = frame.to_dict(orient="records")
    for row in rows:
        for col in _TEXT_COLUMNS:
            value = row.get(col)
            if value is not None and not isinstance(value, str) and pd.isna(value):
                row[col] = None
        sector = row.get("sector")
        if isinstance(sector, str):
            row["sector"] = SECTORS.get(sector, sector)
    return rows


def _numbers(frame: pd.DataFrame, column: str) -> pd.Series:
    """Spalte als Zahlen; fehlt sie, NaN."""
    if column not in frame.columns:
        return pd.Series(np.nan, index=frame.index, dtype=float)
    return pd.to_numeric(frame[column], errors="coerce").astype(float)


def _financial_rows(
    scored: pd.DataFrame, cost_of_capital: float, terminal_growth: float
) -> list[dict[Hashable, Any]]:
    """Titel unter der Branchenregel (F2.4) fuer den Abschnitt "Finanzwerte", nach Symbol.

    ROE = KBV / KGV (Gewinn je Buchwert), nur mit positivem KBV und KGV. Gerechtfertigtes KBV
    nach ADR-0011, Punkt 3: (ROE - g) / (r - g).
    """
    if "industry_rule" not in scored.columns:
        return []
    rows = scored[scored["industry_rule"].fillna(value=False).astype(bool)].copy()
    if rows.empty:
        return []
    pb, pe = _numbers(rows, "pb_ratio"), _numbers(rows, "pe_ratio")
    roe = (pb / pe).where((pb > 0) & (pe > 0), np.nan)
    rows["roe"] = roe
    rows["justified_pb"] = (roe - terminal_growth) / (cost_of_capital - terminal_growth)
    return _template_rows(rows.sort_values("symbol", kind="stable"))


def _with_coverage(scored: pd.DataFrame, factors: Sequence[str] | None) -> pd.DataFrame:
    """Je Titel die aktiven Faktoren mit Rang und die Zahl der aktiven Faktoren (F2.5).

    Ohne ``factors`` gelten die Rang-Spalten aus ``score()`` als aktiv. Ein aktiver Faktor ohne
    Spalte, etwa der F-Score auf einem aelteren Abruf, zaehlt als fehlend.
    """
    factors = _factor_keys(scored, factors)
    present = pd.Series(0, index=scored.index, dtype=int)
    for key in factors:
        present += _numbers(scored, f"rank_{key}").notna().astype(int)
    return scored.assign(factors_present=present, factors_active=len(factors))


def _factor_keys(scored: pd.DataFrame, factors: Sequence[str] | None) -> list[str]:
    """Die aktiven Faktoren des Laufs; ohne Angabe die mit Rang-Spalte aus ``score()``."""
    if factors is not None:
        return list(factors)
    return [
        c.removeprefix("rank_")
        for c in scored.columns
        if c.startswith("rank_") and c != "rank_overall"
    ]


def _factor_list(factors: Sequence[MailFactor]) -> str:
    """Faktoren fuer den Methodik-Text, etwa "EV/EBIT (niedrig) und P/FCF (niedrig)"."""
    names = [f"{f.label} ({f.better})" for f in factors]
    if not names:
        return "-"
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} und {names[-1]}"


def _german(text: str) -> str:
    """Zahl aus dem englischen Format (``1,234.5``) ins deutsche (``1.234,5``)."""
    return text.replace(",", "\x00").replace(".", ",").replace("\x00", ".")


def _fmt_num(v: Any) -> str:
    if v is None or pd.isna(v):
        return "-"
    return _german(f"{v:,.2f}")


def _fmt_pct(v: Any) -> str:
    if v is None or pd.isna(v):
        return "-"
    return f"{_german(f'{v * 100:.1f}')}{NBSP}%"


def _day(value: date | datetime) -> str:
    return value.strftime("%d.%m.%Y")


def _fmt_int(v: Any) -> str:
    if v is None or pd.isna(v):
        return "-"
    return str(round(v))


def _fmt_factor(v: Any, fmt: str) -> str:
    """Kennzahl eines Faktors im Format des Katalogs (``va_notification.domain.factors``)."""
    return {"pct": _fmt_pct, "int": _fmt_int}.get(fmt, _fmt_num)(v)


@dataclass
class ReportArtifacts:
    html: str
    csv_bytes: bytes
    csv_filename: str
    subject: str
    top_count: int
    bottom_count: int
    scored: int  # mit Composite
    failed: int  # Abruf gescheitert (F03), nicht: ohne Composite
    universe_size: int
    unscored: int = 0  # abgerufen, aber ohne Composite (auch unter der Groessenschwelle)


def _build_subject(
    *,
    fetched: int,
    universe_size: int,
    top_name: str,
    timestamp: datetime,
) -> str:
    """``[ok 90/90]`` heisst: alle Abrufe gelangen; ``teilweise`` sagt, dass welche scheiterten."""
    tag = "ok" if fetched >= universe_size else "teilweise"
    return (
        f"[{tag} {fetched}/{universe_size}] "
        f"Value-Screening DAX/MDAX {_day(timestamp)} "
        f"- Top: {top_name}"
    )


def build_report(
    scored: pd.DataFrame,
    top_n: int = 20,
    bottom_n: int = 10,
    value_weight: float = 0.6,
    quality_weight: float = 0.4,
    version: str = "dev",  # im Betrieb die App-Version aus NotificationConfig
    profile: str | None = None,  # z. B. "Standard v1" (P2b.3), fehlt ohne Profil
    universe_size: int | None = None,
    # F03: Titel mit gelungenem Abruf (``fetched_count`` im Event); ohne Angabe die Titel ueber
    # der Groessenschwelle (aeltere Events)
    fetched: int | None = None,
    universe_source: str | None = None,
    universe_as_of: date | None = None,
    universe_added: Sequence[str] = (),
    universe_removed: Sequence[str] = (),
    now: datetime | None = None,
    # Gerechtfertigtes KBV im Abschnitt "Finanzwerte" (F2.4): aus den Parametern des Laufs,
    # ohne sie die Standardwerte des Contracts
    cost_of_capital: float | None = None,
    terminal_growth: float | None = None,
    # F2.5: die aktiven Faktoren des Laufs fuer die Spalte "Abdeckung"; ohne sie die Rang-Spalten.
    # Seit F2.5b auch fuer die Spalten der Top-Tabelle und den Methodik-Text.
    factors: Sequence[str] | None = None,
    # F2.5b: die zweite Regel des Value-Trap-Flags (Momentum und F-Score) im Methodik-Text
    trap_momentum_rule: bool = False,
) -> ReportArtifacts:
    # Injizierbar, damit Tests (Golden-Master) deterministisch sind. Lokale Zeit:
    # Dockerfile und Compose setzen TZ=Europe/Berlin.
    if now is None:
        now = datetime.now()

    scored = _with_coverage(scored, factors)
    active = active_factors(_factor_keys(scored, factors))
    valid = scored[scored["composite_score"].notna()].copy()
    top_rows = _template_rows(valid.head(top_n))
    bottom_rows = _template_rows(valid.tail(bottom_n).iloc[::-1])

    defaults = ProfileParamsV1()
    rate = cost_of_capital if cost_of_capital is not None else defaults.cost_of_capital
    growth = terminal_growth if terminal_growth is not None else defaults.terminal_growth
    financial_rows = _financial_rows(scored, rate, growth)

    scored_count = int(valid.shape[0])
    universe = universe_size if universe_size is not None else len(scored)
    fetched_count = min(universe, fetched if fetched is not None else len(scored))
    failed = universe - fetched_count
    unscored = max(0, fetched_count - scored_count)

    html = render_html(
        generated_at=now.strftime("%d.%m.%Y, %H:%M"),
        top_n=top_n,
        bottom_n=bottom_n,
        top_rows=top_rows,
        bottom_rows=bottom_rows,
        financial_rows=financial_rows,
        financial_params={"r": rate, "g": growth},
        weights={"value": value_weight, "quality": quality_weight},
        version=version,
        profile=profile,
        universe_source=universe_source,
        universe_as_of=_day(universe_as_of) if universe_as_of else None,
        is_fallback=universe_source == FALLBACK_SOURCE,
        universe_added=list(universe_added),
        universe_removed=list(universe_removed),
        fmt_num=_fmt_num,
        fmt_pct=_fmt_pct,
        fmt_factor=_fmt_factor,
        factors=active,
        methodology={
            "value": _factor_list(active.value),
            "quality": _factor_list(active.quality),
            "momentum": trap_momentum_rule,
        },
        stats={
            "universe_size": universe,
            "scored": scored_count,
            "unscored": unscored,
            "failed": failed,
        },
    )

    csv_filename = f"value_ranking_{now.strftime('%Y%m%d')}.csv"
    cols_order = [
        "rank_overall",
        "symbol",
        "name",
        "index",
        "sector",
        "industry",
        "composite_score",
        "value_score",
        "quality_score",
        # F2.5: Abdeckung, zwei Zahlen statt "7/9" (das liest Excel als Datum)
        "factors_present",
        "factors_active",
        "value_trap_flag",
        "market_cap",
        "price",
        "currency",
        "financial_currency",
        "ev_ebit",
        "pe_ratio",
        "pb_ratio",
        "p_fcf",
        "dividend_yield",
        "buyback_yield",
        "shareholder_yield",
        "roic",
        "roa",
        "fcf_margin",
        "gross_margin",
        "operating_margin",
        "net_debt_ebitda",
        "debt_to_equity",
        "earnings_stability",
        # F2.5b: die Kennzahlen von "Standard" v2 (ADR-0011), Momentum nur fuer das Value-Trap-Flag
        "net_share_issuance",
        "f_score",
        "operating_accruals",
        "cfo_assets",
        "momentum_12_1",
        "revenue_growth_5y",
        "eps_growth_5y",
        # F3.1: fundamentale Anker, nicht im Composite
        "price_to_epv",
        "implied_fcf_growth",
        "errors",
    ]
    export = scored.reindex(columns=[c for c in cols_order if c in scored.columns])
    # utf-8-sig (BOM), damit Excel Umlaute korrekt erkennt. LF fest, sonst haengt das
    # Zeilenende vom Betriebssystem ab (pandas nimmt os.linesep).
    csv_bytes = export.to_csv(index=False, sep=";", decimal=",", lineterminator="\n").encode(
        "utf-8-sig"
    )

    top_name = top_rows[0]["name"] if top_rows else "?"
    subject = _build_subject(
        fetched=fetched_count,
        universe_size=universe,
        top_name=top_name,
        timestamp=now,
    )

    log.info("Report erstellt: HTML %d Zeichen, CSV %s", len(html), csv_filename)
    return ReportArtifacts(
        html=html,
        csv_bytes=csv_bytes,
        csv_filename=csv_filename,
        subject=subject,
        top_count=len(top_rows),
        bottom_count=len(bottom_rows),
        scored=scored_count,
        failed=failed,
        universe_size=universe,
        unscored=unscored,
    )
