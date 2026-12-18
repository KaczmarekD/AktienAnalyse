"""Golden-Master fuer die Samstags-Mail (Arbeitspaket P0.1).

Eingefrorener Datensatz (``golden/input_fundamentals.json``) -> ``score()`` -> seit F3.1
``add_anchors()`` wie im Handler -> ``build_report()``. Seit F2.5b mit "Standard" v2 (ADR-0011),
mit dem eine neue Installation rechnet. HTML je Indexquelle und die Metadaten muessen byte-gleich
mit ``tests/golden/`` sein, die CSV inhaltlich gleich (Gleitkommazahlen mit
Toleranz fuer die letzte Stelle) und im selben Format. Das ist das
Sicherungsnetz fuer alle spaeteren Umbauten: Aendert sich die Mail ungewollt,
wird dieser Test rot. Bewusste Aenderungen mit ``pytest --update-golden`` neu
schreiben und im Review begruenden.

Der Datensatz gehoert nur diesem Test. Die geteilte Fixture ``mock_universe_df``
darf sich fuer andere Tests aendern, ohne dass die Golden-Files wackeln.
"""

from __future__ import annotations

import io
import json
from datetime import date, datetime

import pandas as pd
import pytest

from src.regression.replay import standard_v2_config
from tests.conftest import GOLDEN_DIR
from va_market_data.domain.universe import FALLBACK_SOURCE
from va_notification.domain.report import ReportArtifacts, build_report
from va_scoring.domain.anchors import add_anchors
from va_scoring.domain.scoring import ScoringConfig, score

GOLDEN_INPUT = GOLDEN_DIR / "input_fundamentals.json"
FIXED_NOW = datetime(2026, 10, 3, 7, 30)
# F2.5b: "Standard" v2 aus den Startwerten, wie bei einer neuen Installation
CONFIG = standard_v2_config(ScoringConfig())

# Jeder Zweig des Templates rund um die Indexquelle
CASES: dict[str, dict[str, object]] = {
    "ishares": {
        "universe_source": "iShares",
        "universe_as_of": date(2026, 10, 2),
        "universe_added": ["NEU.DE"],
        "universe_removed": ["ALT.DE"],
    },
    "ishares_nur_neu": {
        "universe_source": "iShares",
        "universe_as_of": date(2026, 10, 2),
        "universe_added": ["NEU.DE"],
    },
    "ishares_nur_raus": {
        "universe_source": "iShares",
        "universe_as_of": date(2026, 10, 2),
        "universe_removed": ["ALT.DE"],
    },
    "deka": {"universe_source": "Deka", "universe_as_of": None},
    "fallback": {"universe_source": FALLBACK_SOURCE, "universe_as_of": None},
    # z. B. Altdaten-Import: keine Indexquelle bekannt
    "ohne_quelle": {"universe_source": None, "universe_as_of": None},
}


@pytest.fixture(scope="module")
def scored() -> pd.DataFrame:
    records = json.loads(GOLDEN_INPUT.read_text(encoding="utf-8"))
    # F3.1: Anker wie im Handler von scoring, damit die CSV der echten Mail entspricht
    return add_anchors(score(pd.DataFrame(records), CONFIG), CONFIG)


def _report(scored: pd.DataFrame, case: str) -> ReportArtifacts:
    return build_report(
        scored.copy(),
        top_n=5,
        bottom_n=3,
        version="0.0.0-golden",
        profile="Standard v2",  # P2b.3: der Footer nennt das Profil
        # F2.5b: Faktoren und Regel des Profils wie im Handler von notification
        factors=[*CONFIG.value_factors, *CONFIG.quality_factors],
        trap_momentum_rule=CONFIG.trap_momentum_rule,
        universe_size=8,
        # F03: Alle acht Titel haben eine Marktkapitalisierung, der Abruf gelang also bei allen,
        # wie ``fetched_count`` im Event von scoring
        fetched=8,
        now=FIXED_NOW,
        **CASES[case],  # type: ignore[arg-type]
    )


def _csv_frame(raw: bytes) -> pd.DataFrame:
    return pd.read_csv(io.BytesIO(raw), sep=";", decimal=",", encoding="utf-8-sig")


def _compare_csv(expected: bytes, actual: bytes, name: str) -> None:
    # Inhalt statt Bytes: Nach Upgrades darf sich die letzte Stelle einer Gleitkommazahl
    # aendern, Werte, Spalten und Reihenfolge nicht.
    try:
        pd.testing.assert_frame_equal(
            _csv_frame(actual), _csv_frame(expected), check_exact=False, rtol=1e-12, atol=0.0
        )
    except AssertionError as exc:
        raise AssertionError(f"CSV weicht inhaltlich von golden/{name} ab: {exc}") from exc


@pytest.mark.parametrize("case", sorted(CASES))
def test_mail_html_matches_golden(scored, golden, case):
    golden(f"mail_{case}.html", _report(scored, case).html.encode("utf-8"))


def test_ranking_csv_matches_golden(scored, golden):
    # Die CSV haengt nicht von der Indexquelle ab - ein Golden-File reicht
    golden("ranking.csv", _report(scored, "ishares").csv_bytes, compare=_compare_csv)


def test_csv_format(scored):
    raw = _report(scored, "ishares").csv_bytes
    assert raw.startswith(b"\xef\xbb\xbf"), "BOM fehlt - Excel erkennt sonst keine Umlaute"
    assert b"\r\n" not in raw, "CSV muss LF nutzen, wie auf der NAS (Linux)"
    header = raw[3:].split(b"\n", 1)[0].decode("utf-8")
    assert header.startswith("rank_overall;symbol;name;index;")


def test_mail_meta_matches_golden(scored, golden):
    # Betreff, Dateiname und Zaehler haengen nicht von der Indexquelle ab
    report = _report(scored, "ishares")
    meta = {
        "subject": report.subject,
        "csv_filename": report.csv_filename,
        "top_count": report.top_count,
        "bottom_count": report.bottom_count,
        "scored": report.scored,
        "unscored": report.unscored,
        "failed": report.failed,
        "universe_size": report.universe_size,
    }
    golden("mail_meta.json", (json.dumps(meta, indent=2, ensure_ascii=False) + "\n").encode())


def test_no_stale_golden_files():
    expected = {"input_fundamentals.json", "ranking.csv", "mail_meta.json"} | {
        f"mail_{case}.html" for case in CASES
    }
    actual = {path.name for path in GOLDEN_DIR.iterdir() if path.is_file()}
    assert actual == expected, f"Unerwartet: {actual - expected}, fehlt: {expected - actual}"
