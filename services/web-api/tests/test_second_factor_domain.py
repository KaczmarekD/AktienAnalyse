"""Fachregeln des zweiten Faktors (D11.1): Pflicht je Rolle, Codes, Zaehler, Fristen, RP-ID.

Dazu die Pruefung beim Start (``WebApiSettings``): Eine Pflicht ohne RP-ID oder eine RP-ID ohne
passende Origin startet das web-api nicht (MFA-09).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import SecretStr, ValidationError

from va_web_api.identity.domain import FAILURE_REASONS, LOGIN_REASONS, REVOKE_REASONS
from va_web_api.identity.second_factor import (
    CONFIRM_WINDOW,
    LABEL_MAX_LENGTH,
    RECOVERY_CODE_ALPHABET,
    RECOVERY_CODE_COUNT,
    InvalidLabel,
    SecondFactorPolicy,
    clean_label,
    format_recovery_code,
    matching_origins,
    new_challenge,
    new_recovery_codes,
    new_user_handle,
    normalize_recovery_code,
    recovery_code_hash,
    recovery_code_set_problems,
    rp_id_problem,
    sign_count_regressed,
    verification_fresh,
)
from va_web_api.settings import WebApiSettings

T0 = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
CODE = "ABCD2345EFGH6723"


class TestPolicy:
    @pytest.mark.parametrize(
        ("mode", "admin", "user"),
        [("optional", False, False), ("admins", True, False), ("all", True, True)],
    )
    def test_required_by_role(self, mode, admin, user):
        policy = SecondFactorPolicy(mode=mode, rp_id="nas.fritz.box")
        assert policy.enabled
        assert policy.required("admin") is admin
        assert policy.required("user") is user

    def test_without_rp_id_nothing_is_required(self):
        # Die Pflicht ohne RP-ID verhindert den Start; hier nur: kein zweiter Faktor
        policy = SecondFactorPolicy(mode="all", rp_id=None)
        assert not policy.enabled
        assert not policy.required("admin")

    def test_needs_enrollment_only_without_active_key(self):
        policy = SecondFactorPolicy(mode="admins", rp_id="localhost")
        assert policy.needs_enrollment(role="admin", active_keys=0)
        assert not policy.needs_enrollment(role="admin", active_keys=1)
        assert not policy.needs_enrollment(role="user", active_keys=0)


class TestLabel:
    def test_trimmed(self):
        assert clean_label("  YubiKey Schreibtisch ") == "YubiKey Schreibtisch"

    @pytest.mark.parametrize("raw", ["", "   ", "x" * (LABEL_MAX_LENGTH + 1), "a\nb", "a\x00b"])
    def test_invalid(self, raw):
        with pytest.raises(InvalidLabel):
            clean_label(raw)

    def test_longest(self):
        assert clean_label("ä" * LABEL_MAX_LENGTH) == "ä" * LABEL_MAX_LENGTH


class TestRecoveryCodes:
    def test_ten_different_codes_in_the_format(self):
        codes = new_recovery_codes()
        assert len(codes) == RECOVERY_CODE_COUNT == len(set(codes))
        assert all(normalize_recovery_code(code) == code for code in codes)
        assert recovery_code_set_problems(codes) == []

    def test_format_in_groups_of_four(self):
        assert format_recovery_code(CODE) == "ABCD-2345-EFGH-6723"

    @pytest.mark.parametrize(
        "typed",
        [
            CODE,
            "ABCD-2345-EFGH-6723",
            "abcd-2345-efgh-6723",
            " abcd 2345\tefgh-6723 ",
            "AB-CD2345EFGH6723",
        ],
    )
    def test_normalized_like_in_the_csv(self, typed):
        assert normalize_recovery_code(typed) == CODE

    @pytest.mark.parametrize(
        "typed",
        [
            "",
            "ABCD-2345-EFGH-672",
            "ABCD-2345-EFGH-67230",
            "ABCD-2345-EFGH-6701",
            "ABCD_2345_EFGH_6723",
        ],
    )
    def test_not_a_code(self, typed):
        # 0, 1, 8, 9 und _ gibt es in Base32 nicht
        assert normalize_recovery_code(typed) is None

    def test_alphabet_is_base32(self):
        assert RECOVERY_CODE_ALPHABET == "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"

    def test_hash_is_sha256_of_the_normalized_code(self):
        digest = recovery_code_hash(CODE)
        assert len(digest) == 64
        assert digest == recovery_code_hash(normalize_recovery_code("abcd-2345-efgh-6723") or "")
        assert digest != recovery_code_hash("ABCD2345EFGH6724")

    def test_set_problems(self):
        codes = new_recovery_codes()
        assert recovery_code_set_problems(codes[:9]) == [f"genau {RECOVERY_CODE_COUNT} Codes"]
        assert recovery_code_set_problems([*codes[:9], codes[0]]) == ["jeder Code nur einmal"]
        assert recovery_code_set_problems([*codes[:9], "ABCD-2345-EFGH-6723"]) == [
            "je 16 Zeichen aus A-Z und 2-7"
        ]


class TestRandom:
    def test_handles_and_challenges(self):
        assert len(new_user_handle()) == 32
        assert len(new_challenge()) == 32
        assert len({new_user_handle() for _ in range(20)}) == 20
        assert len({new_challenge() for _ in range(20)}) == 20


class TestSignCount:
    @pytest.mark.parametrize(
        ("previous", "current", "regressed"),
        [(0, 0, False), (5, 0, False), (0, 1, False), (5, 6, False), (5, 5, True), (5, 4, True)],
    )
    def test_regression(self, previous, current, regressed):
        assert sign_count_regressed(previous, current) is regressed


class TestConfirmWindow:
    def test_fresh_for_ten_minutes(self):
        assert timedelta(minutes=10) == CONFIRM_WINDOW
        assert verification_fresh(T0, T0 + CONFIRM_WINDOW - timedelta(seconds=1))
        assert not verification_fresh(T0, T0 + CONFIRM_WINDOW)
        assert not verification_fresh(None, T0)


class TestReasons:
    def test_second_factor_failures_count_for_the_lock(self):
        # MFA-06: falscher Schluessel oder Code zaehlt wie ein falsches Passwort; ein richtiges
        # Passwort allein setzt die Sperre nicht zurueck
        assert {"wrong_second_factor", "wrong_recovery_code"} <= set(FAILURE_REASONS)
        assert "second_factor_pending" in LOGIN_REASONS
        assert "second_factor_pending" not in FAILURE_REASONS
        assert "second_factor" in REVOKE_REASONS


class TestRpId:
    @pytest.mark.parametrize("rp_id", ["localhost", "nas", "nas.fritz.box", "va-nas.example.de"])
    def test_domain(self, rp_id):
        assert rp_id_problem(rp_id) is None

    @pytest.mark.parametrize("rp_id", ["192.168.1.10", "::1", "[::1]", "10.0.0"])
    def test_ip_address(self, rp_id):
        assert rp_id_problem(rp_id) is not None

    @pytest.mark.parametrize(
        "rp_id", ["https://nas", "nas:8443", "nas/", "NAS", "nas..box", "-nas", "nas_1", ""]
    )
    def test_not_a_domain(self, rp_id):
        assert rp_id_problem(rp_id) is not None

    def test_matching_origins(self):
        origins = [
            "https://nas.fritz.box",
            "https://nas.fritz.box:8443",
            "https://ui.nas.fritz.box",
            "https://nas.fritz.box.evil.example",
            "http://192.168.1.10:8080",
        ]
        assert matching_origins("nas.fritz.box", origins) == {
            "https://nas.fritz.box",
            "https://nas.fritz.box:8443",
        }


def _settings(**kwargs: object) -> WebApiSettings:
    return WebApiSettings(database_url=SecretStr("postgresql+psycopg://x@nowhere/x"), **kwargs)  # type: ignore[arg-type]


class TestSettings:
    def test_default_without_second_factor(self):
        settings = _settings()
        assert settings.webauthn_rp_id is None
        assert settings.second_factor == "optional"
        assert settings.webauthn_rp_name == "Value-Analyzer"
        assert not settings.second_factor_policy.enabled

    def test_blank_rp_id_is_none(self):
        assert _settings(webauthn_rp_id="  ").webauthn_rp_id is None

    def test_policy(self):
        settings = _settings(
            webauthn_rp_id="nas.fritz.box",
            second_factor="admins",
            allowed_origins="https://nas.fritz.box, http://192.168.1.10:8080",
        )
        assert settings.second_factor_policy == SecondFactorPolicy("admins", "nas.fritz.box")

    @pytest.mark.parametrize("mode", ["admins", "all"])
    def test_required_without_rp_id_does_not_start(self, mode):
        with pytest.raises(ValidationError, match="WEB_API_WEBAUTHN_RP_ID"):
            _settings(second_factor=mode)

    def test_rp_id_without_matching_origin_does_not_start(self):
        with pytest.raises(ValidationError, match="WEB_API_ALLOWED_ORIGINS"):
            _settings(webauthn_rp_id="nas.fritz.box", allowed_origins="https://nas:8443")

    def test_rp_id_without_any_origin_does_not_start(self):
        # Ohne Liste vergleicht das web-api mit dem Host; fuer Schluessel braucht es sie
        with pytest.raises(ValidationError, match="WEB_API_ALLOWED_ORIGINS"):
            _settings(webauthn_rp_id="localhost")

    @pytest.mark.parametrize(
        ("origin", "problem"),
        [
            ("https://nas.fritz.box:443", "Standard-Port"),
            ("http://nas.fritz.box:80", "Standard-Port"),
            ("http://nas.fritz.box:8080", "HTTPS"),
        ],
    )
    def test_origin_the_browser_never_sends_does_not_start(self, origin, problem):
        with pytest.raises(ValidationError, match=problem):
            _settings(webauthn_rp_id="nas.fritz.box", allowed_origins=origin)

    def test_http_only_for_localhost(self):
        settings = _settings(webauthn_rp_id="localhost", allowed_origins="http://localhost:18080")
        assert settings.second_factor_policy.enabled

    def test_ip_as_rp_id_does_not_start(self):
        with pytest.raises(ValidationError, match="IP-Adresse"):
            _settings(webauthn_rp_id="192.168.1.10", allowed_origins="http://192.168.1.10:8080")

    def test_unknown_mode(self):
        with pytest.raises(ValidationError):
            _settings(second_factor="sometimes")

    def test_from_environment(self, monkeypatch):
        monkeypatch.setenv("WEB_API_WEBAUTHN_RP_ID", "localhost")
        monkeypatch.setenv("WEB_API_SECOND_FACTOR", "all")
        monkeypatch.setenv("WEB_API_ALLOWED_ORIGINS", "http://localhost:8080")
        settings = _settings()
        assert settings.second_factor_policy.required("user")
