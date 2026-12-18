"""Tests fuer Report-Generierung."""

from __future__ import annotations

import re
from datetime import date, datetime
from pathlib import Path
from typing import get_args

import pandas as pd
import pytest

from src.regression.replay import standard_v2_config
from va_contracts.profile import QualityFactorKey, ValueFactorKey
from va_market_data.domain.universe import FALLBACK_SOURCE
from va_notification.domain.factors import QUALITY_FACTORS, VALUE_FACTORS, active_factors
from va_notification.domain.report import (
    SECTORS,
    _build_subject,
    _fmt_num,
    _fmt_pct,
    build_report,
)
from va_scoring.domain.scoring import ScoringConfig, score

NBSP = "\u00a0"  # geschuetztes Leerzeichen: "6,6 %" bricht in der Spalte nicht um (F16)


class TestFormatters:
    """F16 (UI-Sichtung 12/2026): Zahlen deutsch wie im UI."""

    @pytest.mark.parametrize(
        ("v", "expected"),
        [
            (None, "-"),
            (1234.567, "1.234,57"),
            (-1234567.891, "-1.234.567,89"),
            (0.0, "0,00"),
        ],
    )
    def test_fmt_num(self, v, expected):
        assert _fmt_num(v) == expected

    @pytest.mark.parametrize(
        ("v", "expected"),
        [
            (None, "-"),
            (0.05, f"5,0{NBSP}%"),
            (0.123, f"12,3{NBSP}%"),
            (-0.02, f"-2,0{NBSP}%"),
        ],
    )
    def test_fmt_pct(self, v, expected):
        assert _fmt_pct(v) == expected


class TestSubject:
    """F03 und F16: Das Kennzeichen zaehlt die Abrufe, das Datum ist deutsch."""

    TS = datetime(2026, 5, 16, 7, 30)

    def test_ok_tag(self):
        s = _build_subject(fetched=110, universe_size=110, top_name="SAP", timestamp=self.TS)
        assert s == "[ok 110/110] Value-Screening DAX/MDAX 16.05.2026 - Top: SAP"

    def test_a_failed_fetch_makes_it_partial(self):
        s = _build_subject(fetched=109, universe_size=110, top_name="BMW", timestamp=self.TS)
        assert s.startswith("[teilweise 109/110]")


class TestCounts:
    """F03 (UI-Sichtung 12/2026): Titel ohne Composite sind nicht fehlgeschlagen."""

    def test_titles_without_composite_are_counted_apart(self, mock_universe_df):
        scored = score(mock_universe_df, ScoringConfig())
        with_composite = int(scored["composite_score"].notna().sum())
        report = build_report(scored, universe_size=8, fetched=8)
        assert (report.scored, report.unscored, report.failed) == (
            with_composite,
            8 - with_composite,
            0,
        )
        assert report.subject.startswith("[ok 8/8]")
        assert f"{8 - with_composite} ohne Composite, 0 fehlgeschlagen" in report.html

    def test_failed_fetches(self, mock_universe_df):
        scored = score(mock_universe_df, ScoringConfig())
        report = build_report(scored, universe_size=9, fetched=8)
        assert report.failed == 1
        assert report.subject.startswith("[teilweise 8/9]")

    def test_without_count_the_ranked_titles_were_fetched(self, mock_universe_df):
        # Aeltere Events ohne fetched_count: abgerufen sind die Titel ueber der Groessenschwelle
        scored = score(mock_universe_df, ScoringConfig())
        report = build_report(scored, universe_size=8)
        assert report.failed == 8 - len(scored)


class TestGermanMail:
    """F16 (UI-Sichtung 12/2026): Sektoren, Datum und Name wie im UI."""

    def test_sectors_are_german(self, mock_universe_df):
        report = build_report(score(mock_universe_df, ScoringConfig()), top_n=8, universe_size=8)
        assert '<td class="text">Industrie</td>' in report.html  # VAL.DE: Industrials
        assert '<td class="text">Tech</td>' in report.html  # unbekannt: wie geliefert
        # Die CSV bleibt bei den Werten von Yahoo (Daten fuer Excel, nicht fuer Menschen)
        assert ";Industrials;" in report.csv_bytes.decode("utf-8-sig")

    def test_sectors_match_the_ui(self):
        """Dieselben elf Sektoren wie die Pipe ``sector`` im UI (``frontend``)."""
        source = (
            Path(__file__).parents[1] / "frontend" / "src" / "app" / "shared" / "format.ts"
        ).read_text(encoding="utf-8")
        block = source.split("export const SECTORS")[1].split("};")[0]
        pairs = re.findall(r"'?([A-Z][A-Za-z ]+?)'?: '([^']+)'", block)
        assert dict(pairs) == SECTORS

    def test_dates_are_german(self, mock_universe_df):
        report = build_report(
            score(mock_universe_df, ScoringConfig()),
            universe_size=8,
            universe_source="iShares",
            universe_as_of=date(2026, 10, 2),
            now=datetime(2026, 10, 3, 7, 30),
        )
        assert "Stand: 03.10.2026, 07:30" in report.html
        assert "(Stand 02.10.2026)" in report.html
        assert "2026-10" not in report.html

    def test_the_app_is_named_value_analyzer(self, mock_universe_df):
        html = build_report(score(mock_universe_df, ScoringConfig()), version="1.2.3").html
        assert "Value-Analyzer v1.2.3" in html
        assert "value-analyzer" not in html


class TestBuildReportIntegration:
    def test_html_and_csv_produced(self, mock_universe_df):
        scored = score(mock_universe_df, ScoringConfig())
        report = build_report(scored, top_n=3, bottom_n=2, universe_size=8)
        assert report.html.startswith("<!DOCTYPE")
        assert "<table>" in report.html
        assert "Top 3 Value-Kandidaten" in report.html
        assert report.csv_filename.startswith("value_ranking_")
        assert report.csv_filename.endswith(".csv")
        assert report.csv_bytes.startswith(b"\xef\xbb\xbf")  # BOM fuer Excel
        assert report.top_count == 3
        assert report.bottom_count == 2
        assert report.scored > 0
        assert "Keine Anlageempfehlung" in report.html

    def test_weights_rendered_as_single_percent(self, mock_universe_df):
        scored = score(mock_universe_df, ScoringConfig())
        report = build_report(scored, universe_size=8)
        assert "60 % Value" in report.html
        assert "%%" not in report.html

    def test_subject_contains_stats(self, mock_universe_df):
        scored = score(mock_universe_df, ScoringConfig())
        report = build_report(scored, universe_size=8)
        assert "/8]" in report.subject  # z.B. [ok 8/8]
        assert "Value-Screening DAX/MDAX" in report.subject

    def test_csv_is_german_locale(self, mock_universe_df):
        scored = score(mock_universe_df, ScoringConfig())
        report = build_report(scored, universe_size=8)
        content = report.csv_bytes.decode("utf-8-sig")
        # Deutsche CSV: Semikolon-Trenner, Komma-Dezimalzeichen
        assert ";" in content
        assert "," in content  # Dezimal

    def test_build_report_writes_no_files(self, mock_universe_df, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        build_report(score(mock_universe_df, ScoringConfig()), universe_size=8)
        assert list(tmp_path.iterdir()) == []

    def test_missing_sector_shows_dash_not_nan(self, mock_universe_df):
        # pandas 3: fehlende Texte kommen als NaN (truthy) statt None - im Template "-"
        df = mock_universe_df.copy()
        df.loc[df["symbol"] == "VAL.DE", "sector"] = None
        report = build_report(score(df, ScoringConfig()), top_n=8, bottom_n=8, universe_size=8)
        assert ">nan<" not in report.html
        assert '<td class="text">-</td>' in report.html


class TestFactorsOfTheProfile:
    """F2.5b: Top-Tabelle und Methodik zeigen die Faktoren des Laufs, nicht fest die von v1."""

    V2 = (
        "ev_ebit",
        "net_share_issuance",
        "p_fcf",
        "cfo_assets",
        "f_score",
        "fcf_margin",
        "operating_accruals",
        "roic",
    )

    def _v2_html(self, mock_universe_df) -> str:
        df = mock_universe_df.assign(
            net_share_issuance=-0.01, f_score=7, operating_accruals=-0.02, cfo_assets=0.08
        )
        cfg = standard_v2_config(ScoringConfig())
        report = build_report(
            score(df, cfg), universe_size=8, factors=self.V2, trap_momentum_rule=True
        )
        return report.html

    def test_methodology_names_the_factors_of_the_run(self, mock_universe_df):
        methodology = self._v2_html(mock_universe_df).split("Methodik (kurz)")[1]
        assert "EV/EBIT (niedrig), P/FCF (niedrig) und Netto-Emission (niedrig)" in methodology
        assert (
            "ROIC (hoch), FCF-Marge (hoch), F-Score (hoch), Accruals (niedrig) und "
            "CFO/Bilanzsumme (hoch)" in methodology
        )
        assert "Shareholder Yield" not in methodology
        assert "Momentum" in methodology

    def test_top_table_shows_the_factors_of_the_run(self, mock_universe_df):
        top = self._v2_html(mock_universe_df).split("Watchlist")[0]
        assert "<th>Netto-Emission</th>" in top
        assert "<th>F-Score</th>" in top
        assert "<th>P/B</th>" not in top
        assert "<td>7</td>" in top  # der F-Score als ganze Zahl
        assert f"<td>-1,0{NBSP}%</td>" in top  # die Netto-Emission in Prozent

    def test_without_profile_the_rank_columns_count(self, mock_universe_df):
        # Ohne Parameter im Event: die Faktoren mit Rang-Spalte, wie bei der Abdeckung
        html = build_report(score(mock_universe_df, ScoringConfig()), universe_size=8).html
        methodology = html.split("Methodik (kurz)")[1]
        assert (
            "EV/EBIT (niedrig), P/B (niedrig), P/FCF (niedrig) und Shareholder Yield (hoch)"
            in methodology
        )
        assert "Momentum" not in methodology

    def test_catalog_covers_every_factor_of_the_contract(self):
        assert sorted(f.key for f in VALUE_FACTORS) == sorted(get_args(ValueFactorKey))
        assert sorted(f.key for f in QUALITY_FACTORS) == sorted(get_args(QualityFactorKey))

    def test_order_is_the_catalog_not_the_input(self):
        active = active_factors(["roic", "p_fcf", "f_score", "ev_ebit"])
        assert [f.key for f in active.value] == ["ev_ebit", "p_fcf"]
        assert [f.key for f in active.quality] == ["roic", "f_score"]


class TestAnchorsInTheCsv:
    """F3.1: Preis/EPV und implizites FCF-Wachstum stehen in der CSV vor den Fehlern."""

    def test_columns(self, mock_universe_df):
        from va_scoring.domain.anchors import add_anchors

        scored = add_anchors(score(mock_universe_df, ScoringConfig()), ScoringConfig())
        report = build_report(scored, universe_size=8)
        header = report.csv_bytes.decode("utf-8-sig").splitlines()[0].split(";")
        assert header[-3:] == ["price_to_epv", "implied_fcf_growth", "errors"]


class TestUnscoredTitles:
    """M1: Ein Titel ohne Composite steht nur in der CSV, hinter den bewerteten Titeln."""

    def test_only_in_the_csv(self, mock_universe_df):
        row = mock_universe_df[mock_universe_df["symbol"] == "VAL.DE"].iloc[0].to_dict()
        # Billig wie VAL.DE, aber nur 2 von 5 Quality-Faktoren (wie eine Bank)
        row |= {
            "symbol": "BANK.DE",
            "name": "Bank ohne Quality",
            "roic": None,
            "operating_margin": None,
            "net_debt_ebitda": None,
        }
        df = pd.concat([mock_universe_df, pd.DataFrame([row])], ignore_index=True)
        report = build_report(score(df, ScoringConfig()), top_n=8, bottom_n=8, universe_size=9)
        assert "Bank ohne Quality" not in report.html
        lines = report.csv_bytes.decode("utf-8-sig").strip().splitlines()
        assert "BANK.DE" in lines[-1]
        assert report.scored == 7


class TestUniverseSourceNote:
    def _html(self, mock_universe_df, **kwargs):
        scored = score(mock_universe_df, ScoringConfig())
        return build_report(scored, universe_size=8, **kwargs).html

    def test_shows_source_and_as_of(self, mock_universe_df):
        html = self._html(
            mock_universe_df, universe_source="iShares", universe_as_of=date(2026, 9, 29)
        )
        assert "Indexquelle: iShares (Stand 29.09.2026)" in html
        assert "Fallback-CSV pflegen" not in html

    def test_warns_when_csv_is_outdated(self, mock_universe_df):
        html = self._html(
            mock_universe_df,
            universe_source="iShares",
            universe_added=["Ströer (SAX.DE, MDAX)"],
            universe_removed=["Hugo Boss (BOSS.DE, MDAX)"],
        )
        assert "Fallback-CSV pflegen" in html
        assert "Ströer (SAX.DE, MDAX)" in html
        assert "Hugo Boss (BOSS.DE, MDAX)" in html

    def test_warns_when_only_fallback_available(self, mock_universe_df):
        html = self._html(mock_universe_df, universe_source=FALLBACK_SOURCE)
        assert "Live-Indexquellen nicht erreichbar" in html

    def test_deka_marked_without_as_of(self, mock_universe_df):
        html = self._html(mock_universe_df, universe_source="Deka")
        assert "Indexquelle: Deka (ohne Stichtag)" in html
        assert "Live-Indexquellen nicht erreichbar" not in html

    def test_escapes_names(self, mock_universe_df):
        html = self._html(mock_universe_df, universe_source="iShares", universe_added=["<b>X</b>"])
        assert "<b>X</b>" not in html


def test_fallback_source_is_the_same_in_both_services():
    """notification kennt market-data nicht (import-linter) - der Name muss trotzdem passen."""
    from va_notification.domain.report import FALLBACK_SOURCE as REPORT_FALLBACK

    assert REPORT_FALLBACK == FALLBACK_SOURCE


class TestFinancialsSection:
    """F2.4 (ADR-0011, Punkt 3): Titel unter der Branchenregel stehen in einem eigenen Abschnitt
    mit KBV, KGV, ROE und dem gerechtfertigten KBV (ROE - g) / (r - g). Der ROE folgt aus KBV und
    KGV (Gewinn je Buchwert = KBV / KGV)."""

    def _scored(self, mock_universe_df, pe: float | None = 10.0) -> pd.DataFrame:
        df = mock_universe_df.copy()
        df["industry"] = "Specialty Chemicals"
        df.loc[df["symbol"] == "MID.DE", ["industry", "pb_ratio", "pe_ratio"]] = [
            "Insurance - Diversified",
            2.0,
            pe,
        ]
        return score(df, ScoringConfig(industry_rules=True))

    def _section(self, html: str) -> str:
        assert "Finanzwerte" in html
        return html.split("Finanzwerte", 1)[1]

    def test_lists_the_titles_with_their_figures(self, mock_universe_df):
        scored = self._scored(mock_universe_df)
        html = build_report(
            scored, universe_size=8, cost_of_capital=0.08, terminal_growth=0.02
        ).html
        section = self._section(html)
        assert "Mid Co" in section
        assert f"20,0{NBSP}%" in section  # ROE = 2,0 / 10
        assert "3,00" in section  # (0,20 - 0,02) / (0,08 - 0,02)
        assert f"r = 8,0{NBSP}%" in section
        assert f"g = 2,0{NBSP}%" in section
        # Nicht in Top und Flop: Der Titel hat keinen Composite
        assert "Mid Co" not in html.split("Finanzwerte", 1)[0]

    def test_without_earnings_no_roe(self, mock_universe_df):
        html = build_report(self._scored(mock_universe_df, pe=None), universe_size=8).html
        row = self._section(html).split("Mid Co", 1)[1].split("</tr>", 1)[0]
        assert "%" not in row  # kein ROE, kein gerechtfertigtes KBV

    def test_missing_without_affected_titles(self, mock_universe_df):
        html = build_report(score(mock_universe_df, ScoringConfig()), universe_size=8).html
        assert "Finanzwerte" not in html


class TestCoverage:
    """F2.5: je Titel die aktiven Faktoren mit Rang, x von y, in Mail und CSV."""

    def _header(self, report) -> list[str]:
        return report.csv_bytes.decode("utf-8-sig").splitlines()[0].split(";")

    def _coverage(self, report) -> dict[str, tuple[int, int]]:
        import io

        rows = pd.read_csv(io.BytesIO(report.csv_bytes), sep=";", decimal=",", encoding="utf-8-sig")
        return {
            r["symbol"]: (r["factors_present"], r["factors_active"])
            for r in rows.to_dict("records")
        }

    def test_csv_columns_after_the_quality_score(self, mock_universe_df):
        report = build_report(score(mock_universe_df, ScoringConfig()), universe_size=8)
        header = self._header(report)
        i = header.index("quality_score")
        assert header[i + 1 : i + 3] == ["factors_present", "factors_active"]

    def test_counts_the_active_factors_with_a_rank(self, mock_universe_df):
        df = mock_universe_df.copy()
        df.loc[df["symbol"] == "VAL.DE", ["roic", "net_debt_ebitda"]] = None
        cfg = ScoringConfig()
        factors = [*cfg.value_factors, *cfg.quality_factors]
        report = build_report(score(df, cfg), universe_size=8, factors=factors)
        coverage = self._coverage(report)
        assert coverage["VAL.DE"] == (7, 9)
        assert coverage["QUAL.DE"] == (9, 9)

    def test_a_factor_without_column_counts_as_missing(self, mock_universe_df):
        # Wie v2 auf einem Abruf ohne F-Score: Der Faktor ist aktiv, die Kennzahl fehlt
        cfg = ScoringConfig()
        factors = [*cfg.value_factors, *cfg.quality_factors, "f_score"]
        report = build_report(score(mock_universe_df, cfg), universe_size=8, factors=factors)
        assert self._coverage(report)["QUAL.DE"] == (9, 10)

    def test_without_factors_the_rank_columns(self, mock_universe_df):
        report = build_report(score(mock_universe_df, ScoringConfig()), universe_size=8)
        assert self._coverage(report)["QUAL.DE"] == (9, 9)

    def test_column_in_top_and_flop(self, mock_universe_df):
        cfg = ScoringConfig()
        factors = [*cfg.value_factors, *cfg.quality_factors]
        report = build_report(
            score(mock_universe_df, cfg), top_n=3, bottom_n=3, universe_size=8, factors=factors
        )
        assert report.html.count("<th>Abdeckung</th>") == 2
        assert "<td>9/9</td>" in report.html
