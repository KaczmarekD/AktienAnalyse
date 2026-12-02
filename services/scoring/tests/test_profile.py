"""Parameter eines Scoring-Profils (P2b.1, P2b.2, ADR-0009).

P2b.1: die Parameter aus der heutigen ``ScoringConfig``. P2b.2: ``ScoringProfileParams`` prueft
sie und bildet sie auf ``score()`` ab.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, get_args

import pytest
from pydantic import ValidationError

from va_scoring.domain.profile import (
    DEFAULT_PROFILE_NAME,
    QualityFactorKey,
    ScoringProfileParams,
    ValueFactorKey,
    profile_params,
)
from va_scoring.domain.scoring import (
    DEFAULT_QUALITY_FACTORS,
    DEFAULT_VALUE_FACTORS,
    QUALITY_FACTOR_CATALOG,
    VALUE_FACTOR_CATALOG,
    ScoringConfig,
    score,
)

if TYPE_CHECKING:
    import pandas as pd


def test_default_profile_is_called_standard():
    assert DEFAULT_PROFILE_NAME == "Standard"


def test_params_of_todays_defaults():
    assert profile_params(ScoringConfig()) == {
        "value_weight": 0.6,
        "min_market_cap": 300_000_000.0,
        "min_value_factor_share": 0.5,
        "min_quality_factor_share": 0.5,
        "min_factor_count": 2,
        "value_trap_value_threshold": 0.70,
        "value_trap_quality_threshold": 0.30,
        "drop_negative_value_metrics": True,
        "value_factors": ["ev_ebit", "p_fcf", "pb", "shareholder_yield"],
        "quality_factors": [
            "earnings_stability",
            "fcf_margin",
            "net_debt_ebitda",
            "operating_margin",
            "roic",
        ],
        # F2.4 (ADR-0011, Punkt 3 und Ergänzungen bei der Annahme): abgeschaltet
        "industry_rules": False,
        "industry_prefixes": ["Banks", "Insurance", "Capital Markets", "Real Estate", "REIT"],
        "cost_of_capital": 0.08,
        "terminal_growth": 0.02,
        # F2.3 (ADR-0011, Punkt 5): abgeschaltet
        "trap_momentum_rule": False,
        "trap_momentum_max_rank": 0.30,
        "trap_fscore_max": 3,
        # F3.1 (ADR-0011, Punkt 6): Jahre des Reverse DCF
        "dcf_years": 10,
    }


def test_values_from_the_environment_are_taken_over():
    cfg = ScoringConfig(value_weight=0.5, quality_weight=0.5, min_market_cap=1e9)
    params = profile_params(cfg)
    assert (params["value_weight"], params["min_market_cap"]) == (0.5, 1e9)


def test_only_factor_keys_no_columns_or_directions():
    # Katalog und Richtung der Faktoren bleiben im Code (ADR-0009)
    params = profile_params(ScoringConfig())
    assert all(isinstance(key, str) for key in params["value_factors"])
    assert "quality_weight" not in params  # immer 1 - value_weight


def test_params_are_plain_json():
    params = profile_params(ScoringConfig())
    assert json.loads(json.dumps(params)) == params


# --- P2b.2 ScoringProfileParams --------------------------------------------------------------

ALL_VALUE = set(VALUE_FACTOR_CATALOG)  # F2.2: Katalog, nicht nur die Standardauswahl
ALL_QUALITY = set(QUALITY_FACTOR_CATALOG)  # F2.1: Katalog, nicht nur die Standardauswahl


def _params(**values: Any) -> ScoringProfileParams:
    """Wie gespeicherte oder vom UI geschickte params: Faktoren als einfache Strings."""
    return ScoringProfileParams.model_validate(values)


class TestCatalog:
    def test_factor_keys_are_the_catalog_in_the_code(self):
        # Neue Faktoren bleiben Code-Aenderungen (ADR-0009): Katalog und Literal gehen zusammen
        assert set(get_args(ValueFactorKey)) == ALL_VALUE
        assert set(get_args(QualityFactorKey)) == ALL_QUALITY


class TestDefaults:
    def test_are_todays_scoring_config(self):
        cfg = ScoringProfileParams().to_config()
        assert cfg == ScoringConfig()
        # Gleiche Reihenfolge der Faktoren wie im Katalog: Golden-Files bleiben gleich
        assert list(cfg.value_factors) == list(DEFAULT_VALUE_FACTORS)
        assert list(cfg.quality_factors) == list(DEFAULT_QUALITY_FACTORS)

    def test_quality_weight_is_the_rest(self):
        cfg = ScoringProfileParams(value_weight=0.7).to_config()
        assert cfg.value_weight == 0.7
        assert cfg.quality_weight == pytest.approx(0.3)

    def test_stored_standard_from_p2b1_stays_valid(self):
        params = ScoringProfileParams.model_validate(profile_params(ScoringConfig()))
        assert params == ScoringProfileParams()

    def test_profile_params_go_through_the_model(self):
        cfg = ScoringConfig(value_weight=0.5, quality_weight=0.5, min_market_cap=1e9)
        params = profile_params(cfg)
        assert ScoringProfileParams.model_validate(params).to_config() == cfg


class TestJson:
    def test_factors_are_sorted_lists(self):
        params = _params(
            value_factors={"shareholder_yield", "ev_ebit"}, quality_factors={"roic", "fcf_margin"}
        )
        dumped = params.model_dump(mode="json")
        assert dumped["value_factors"] == ["ev_ebit", "shareholder_yield"]
        assert dumped["quality_factors"] == ["fcf_margin", "roic"]

    def test_round_trip_through_json(self):
        params = _params(value_weight=0.55, value_factors={"pb", "p_fcf"})
        text = json.dumps(params.model_dump(mode="json"))
        assert ScoringProfileParams.model_validate(json.loads(text)) == params


class TestRules:
    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("value_weight", -0.1),
            ("value_weight", 1.1),
            ("min_market_cap", -1),
            ("min_value_factor_share", 1.5),
            ("min_quality_factor_share", -0.5),
            ("value_trap_value_threshold", 2),
            ("value_trap_quality_threshold", -1),
            ("min_factor_count", 0),
            ("cost_of_capital", 0),
            ("cost_of_capital", 0.6),
            ("terminal_growth", -0.1),
            ("terminal_growth", 0.2),
            ("trap_momentum_max_rank", -0.1),
            ("trap_momentum_max_rank", 1.1),
            ("trap_fscore_max", -1),
            ("trap_fscore_max", 10),
            ("dcf_years", 0),
            ("dcf_years", 31),
        ],
    )
    def test_bounds(self, field: str, value: Any):
        with pytest.raises(ValidationError, match=field):
            ScoringProfileParams.model_validate({field: value})

    def test_unknown_factor_is_rejected(self):
        with pytest.raises(ValidationError, match="value_factors"):
            ScoringProfileParams.model_validate({"value_factors": ["ev_ebit", "pe_ratio"]})

    def test_unknown_field_is_rejected(self):
        # Ein Tippfehler in gespeicherten params darf nicht still wegfallen
        with pytest.raises(ValidationError, match="value_wieght"):
            ScoringProfileParams.model_validate({"value_wieght": 0.5})

    @pytest.mark.parametrize("group", ["value_factors", "quality_factors"])
    def test_at_least_two_factors_per_group(self, group: str):
        keys = sorted(ALL_VALUE if group == "value_factors" else ALL_QUALITY)
        with pytest.raises(ValidationError, match="mindestens 2"):
            ScoringProfileParams.model_validate({group: keys[:1]})

    def test_not_fewer_factors_than_min_factor_count(self):
        # Sonst entstuende nie ein Score
        with pytest.raises(ValidationError, match="min_factor_count"):
            _params(min_factor_count=3, value_factors={"ev_ebit", "pb"})

    def test_cost_of_capital_above_terminal_growth(self):
        # Sonst ist das gerechtfertigte KBV (ROE - g) / (r - g) nicht definiert
        with pytest.raises(ValidationError, match="cost_of_capital"):
            _params(cost_of_capital=0.03, terminal_growth=0.03)

    def test_industry_prefixes_are_not_empty(self):
        with pytest.raises(ValidationError, match="industry_prefixes"):
            ScoringProfileParams.model_validate({"industry_prefixes": ["Banks", ""]})

    def test_is_immutable(self):
        params = ScoringProfileParams()
        with pytest.raises(ValidationError):
            params.value_weight = 0.5  # type: ignore[misc]


class TestDisabledFactor:
    """Ein abgeschalteter Faktor faellt aus Ranking und Mittelwert, die uebrigen bleiben."""

    def test_disabled_factor_has_no_rank(self, mock_universe_df: pd.DataFrame):
        cfg = _params(value_factors=ALL_VALUE - {"pb"}).to_config()
        out = score(mock_universe_df, cfg)
        assert "rank_pb" not in out.columns
        assert {"rank_ev_ebit", "rank_p_fcf", "rank_shareholder_yield"} <= set(out.columns)

    def test_value_score_is_the_mean_of_the_remaining_factors(self, mock_universe_df: pd.DataFrame):
        cfg = _params(value_factors={"ev_ebit", "p_fcf"}).to_config()
        out = score(mock_universe_df, cfg)
        both = out[out["rank_ev_ebit"].notna() & out["rank_p_fcf"].notna()]
        assert not both.empty
        expected = (both["rank_ev_ebit"] + both["rank_p_fcf"]) / 2
        assert both["value_score"].tolist() == pytest.approx(expected.tolist())

    def test_changes_the_ranking(self, mock_universe_df: pd.DataFrame):
        default = score(mock_universe_df, ScoringProfileParams().to_config())
        without_pb = score(mock_universe_df, _params(value_factors=ALL_VALUE - {"pb"}).to_config())
        before = default.set_index("symbol")["value_score"]
        after = without_pb.set_index("symbol")["value_score"].reindex(before.index)
        assert not before.equals(after)


# --- P3.3: Katalog fuer das UI, Modell als Contract ------------------------------------------


def test_every_factor_has_label_and_hint():
    from va_scoring.domain.profile import FACTOR_INFO

    assert set(FACTOR_INFO) == ALL_VALUE | ALL_QUALITY
    assert all(label and hint for label, hint in FACTOR_INFO.values())


def test_factor_texts_match_the_ui_glossary():
    # Track G (G2): Labels wie in frontend/src/app/shared/glossary/glossary.ts, Texte aus dem
    # Katalog der Spec mit echten Umlauten; das UI zeigt sie als Tooltip (höchstens 200 Zeichen)
    from va_scoring.domain.profile import FACTOR_INFO

    labels = {key: label for key, (label, _hint) in FACTOR_INFO.items()}
    assert labels == {
        "ev_ebit": "EV/EBIT",
        "pb": "KBV",
        "p_fcf": "Kurs/FCF",
        "shareholder_yield": "Shareholder Yield",
        "roic": "ROIC",
        "fcf_margin": "FCF-Marge",
        "operating_margin": "Operative Marge",
        "net_debt_ebitda": "Net Debt/EBITDA",
        "earnings_stability": "Gewinnstabilität",
        "f_score": "F-Score",
        "operating_accruals": "Accruals",
        "cfo_assets": "CFO/Bilanzsumme",
        "net_share_issuance": "Netto-Emission",
    }
    # Ersatzschreibungen der alten Texte; "Steuern" o. Ä. sind echte Wörter und bleiben erlaubt
    ascii_umlauts = ("verhaeltnis", "beschoen", "rueck", "boerse", "stabilitaet", "ueber", "fuenf")
    ascii_umlauts += ("geschaeft", "unabhaengig", "zaehl")
    for label, hint in FACTOR_INFO.values():
        assert len(hint) <= 200, label
        text = f"{label} {hint}".lower()
        assert not [word for word in ascii_umlauts if word in text], label


def test_params_are_the_shared_contract():
    # Das web-api kennt nur den Contract; scoring ergaenzt die Abbildung auf score()
    from va_contracts.profile import ProfileParamsV1

    assert issubclass(ScoringProfileParams, ProfileParamsV1)
    stored = ProfileParamsV1().model_dump(mode="json")
    assert ScoringProfileParams.model_validate(stored).to_config() == ScoringConfig()


class TestIndustryRuleParams:
    """F2.4: Branchenregel, Präfixe und die Parameter des gerechtfertigten KBV."""

    def test_stored_params_without_them_get_the_defaults(self):
        # Profile, die vor F2.4 gespeichert wurden, rechnen weiter wie bisher
        stored = {"value_weight": 0.6, "min_market_cap": 300_000_000.0}
        params = ScoringProfileParams.model_validate(stored)
        assert params.industry_rules is False
        assert params.cost_of_capital == 0.08
        assert params.terminal_growth == 0.02

    def test_are_passed_to_score(self):
        cfg = _params(
            industry_rules=True,
            industry_prefixes=["Banks", "REIT"],
            cost_of_capital=0.09,
            terminal_growth=0.01,
        ).to_config()
        assert cfg.industry_rules is True
        assert cfg.industry_prefixes == ("Banks", "REIT")
        assert cfg.cost_of_capital == 0.09
        assert cfg.terminal_growth == 0.01

    def test_round_trip_from_config(self):
        cfg = ScoringConfig(industry_rules=True, industry_prefixes=("Insurance",))
        assert ScoringProfileParams.model_validate(profile_params(cfg)).to_config() == cfg


class TestBilanzqualitaetInTheProfile:
    """F2.1: Die neuen Faktoren lassen sich im Profil einschalten, Standard ist aus."""

    def test_default_profile_keeps_the_five_quality_factors(self):
        assert ScoringProfileParams().quality_factors == set(DEFAULT_QUALITY_FACTORS)

    def test_can_be_switched_on(self):
        cfg = _params(quality_factors={"roic", "f_score", "cfo_assets"}).to_config()
        assert list(cfg.quality_factors) == ["roic", "f_score", "cfo_assets"]


class TestNetShareIssuanceInTheProfile:
    """F2.2: Netto-Emission lässt sich einschalten, Standard ist aus."""

    def test_default_profile_keeps_the_four_value_factors(self):
        assert ScoringProfileParams().value_factors == set(DEFAULT_VALUE_FACTORS)

    def test_can_be_switched_on(self):
        cfg = _params(value_factors={"ev_ebit", "net_share_issuance"}).to_config()
        assert list(cfg.value_factors) == ["ev_ebit", "net_share_issuance"]


class TestMomentumTrapParams:
    """F2.3: die Value-Trap-Regel mit Momentum, im Profil v1 aus."""

    def test_stored_params_without_them_get_the_defaults(self):
        stored = {"value_weight": 0.6, "min_market_cap": 300_000_000.0}
        params = ScoringProfileParams.model_validate(stored)
        assert params.trap_momentum_rule is False
        assert params.trap_momentum_max_rank == 0.30
        assert params.trap_fscore_max == 3

    def test_are_passed_to_score(self):
        cfg = _params(
            trap_momentum_rule=True, trap_momentum_max_rank=0.2, trap_fscore_max=2
        ).to_config()
        assert (cfg.trap_momentum_rule, cfg.trap_momentum_max_rank, cfg.trap_fscore_max) == (
            True,
            0.2,
            2,
        )

    def test_round_trip_from_config(self):
        cfg = ScoringConfig(trap_momentum_rule=True, trap_momentum_max_rank=0.25, trap_fscore_max=4)
        assert ScoringProfileParams.model_validate(profile_params(cfg)).to_config() == cfg


class TestAnchorParams:
    """F3.1: Jahre des Reverse DCF; Kapitalkosten und Endwachstum gibt es seit F2.4."""

    def test_stored_params_without_it_get_the_default(self):
        params = ScoringProfileParams.model_validate({"value_weight": 0.6})
        assert params.dcf_years == 10

    def test_is_passed_to_score(self):
        assert _params(dcf_years=5).to_config().dcf_years == 5

    def test_round_trip_from_config(self):
        cfg = ScoringConfig(dcf_years=7)
        assert ScoringProfileParams.model_validate(profile_params(cfg)).to_config() == cfg


class TestStandardV2:
    """F2.5 (ADR-0011, Punkt 2, 3 und 5): die Parameter von "Standard" v2 aus einer Vorlage."""

    def test_factors_and_rules_of_adr_0011(self):
        from va_scoring.domain.profile import standard_v2

        v2 = standard_v2(profile_params(ScoringConfig()))
        assert v2["value_factors"] == ["ev_ebit", "net_share_issuance", "p_fcf"]
        assert v2["quality_factors"] == [
            "cfo_assets",
            "f_score",
            "fcf_margin",
            "operating_accruals",
            "roic",
        ]
        assert v2["industry_rules"] is True
        assert v2["trap_momentum_rule"] is True

    def test_everything_else_stays_as_in_the_template(self):
        from va_scoring.domain.profile import STANDARD_V2_CHANGES, standard_v2

        v1 = profile_params(
            ScoringConfig(min_market_cap=500_000_000.0, value_weight=0.7, quality_weight=0.3)
        )
        v2 = standard_v2(v1)
        assert v2.keys() == v1.keys()
        assert {k: v for k, v in v2.items() if k not in STANDARD_V2_CHANGES} == {
            k: v for k, v in v1.items() if k not in STANDARD_V2_CHANGES
        }

    def test_template_without_newer_params_gets_their_defaults(self):
        from va_scoring.domain.profile import standard_v2

        # So hat P2b.1 "Standard" v1 gespeichert, vor F2.3 und F3.1
        stored = {
            k: v
            for k, v in profile_params(ScoringConfig()).items()
            if k not in {"trap_momentum_max_rank", "trap_fscore_max", "dcf_years"}
        }
        v2 = standard_v2(stored)
        assert (v2["trap_momentum_max_rank"], v2["trap_fscore_max"], v2["dcf_years"]) == (
            0.30,
            3,
            10,
        )

    def test_is_a_valid_profile_for_score(self):
        from va_scoring.domain.profile import standard_v2

        cfg = ScoringProfileParams.model_validate(
            standard_v2(profile_params(ScoringConfig()))
        ).to_config()
        assert list(cfg.value_factors) == ["ev_ebit", "p_fcf", "net_share_issuance"]
        assert list(cfg.quality_factors) == [
            "roic",
            "fcf_margin",
            "f_score",
            "operating_accruals",
            "cfo_assets",
        ]
        assert cfg.industry_rules
        assert cfg.trap_momentum_rule
