"""Fachregeln der Anmeldung (D1.1, docs/architecture/depot/nutzer.md): rein, ohne Datenbank.

Benutzernamen, Passwortregeln (NUT-05), Hash mit scrypt, Sitzungsfristen (NUT-01) und die
Sperre nach Fehlversuchen (NUT-06). Seit F29 ein Regeltext fuer Benutzernamen in Server und UI,
seit S13 Woerterbuch und einfache Muster, seit S04 das Ende einer Sperre, seit S09 die Kennung
einer Sitzung zum Beenden.
"""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from va_web_api.identity.domain import (
    MIN_PASSWORD_LENGTH,
    USERNAME_PATTERN,
    USERNAME_RULE,
    Failures,
    InvalidUsername,
    LockoutPolicy,
    PasswordHasher,
    SessionPolicy,
    new_session_token,
    normalize_username,
    password_problems,
    session_key,
    token_hash,
)

FRONTEND = Path(__file__).resolve().parents[3] / "frontend" / "src" / "app"

# Schnell fuer Tests; der Standard (N = 2**17) braucht 128 MiB je Hash
FAST = PasswordHasher(n=2**10)
T0 = datetime(2026, 11, 6, 12, 0, tzinfo=UTC)


class TestUsername:
    def test_is_trimmed_and_lowercased(self):
        assert normalize_username("  Alice.B ") == "alice.b"

    @pytest.mark.parametrize("raw", ["ab", "a" * 33, "mit leer", "jürgen", "-start", "", "a;b"])
    def test_invalid_names_are_rejected(self, raw):
        with pytest.raises(InvalidUsername):
            normalize_username(raw)

    @pytest.mark.parametrize("raw", ["abc", "dennis", "d.k", "user_1", "a-b-c", "x" * 32])
    def test_valid_names(self, raw):
        assert normalize_username(raw) == raw

    def test_the_error_is_the_rule(self):
        """F29: Die Meldung des Servers ist der Text unter dem Feld."""
        with pytest.raises(InvalidUsername) as raised:
            normalize_username("UI Test")
        assert str(raised.value) == USERNAME_RULE

    def test_the_ui_shows_the_same_rule_and_checks_the_same_pattern(self):
        controls = (FRONTEND / "shared" / "auth" / "controls.ts").read_text(encoding="utf-8")
        assert f"export const USERNAME_RULE =\n  '{USERNAME_RULE}';" in controls
        assert f"/^{USERNAME_PATTERN.pattern}$/" in controls


# Die Liste vor S13: Alle bleiben abgelehnt
OLD_LIST = (
    "123456789012",
    "1234567890123",
    "12345678901234",
    "123123123123",
    "111111111111",
    "000000000000",
    "qwertzuiop12",
    "qwertyuiop12",
    "qwertzuiopü1",
    "asdfghjkl123",
    "password1234",
    "password12345",
    "passwort1234",
    "passwort12345",
    "passwordpassword",
    "passwortpasswort",
    "iloveyou1234",
    "letmein12345",
    "welcome12345",
    "willkommen12",
    "willkommen123",
    "geheimgeheim",
    "hallohallo12",
    "sommer2026!!",
    "winter2026!!",
    "administrator",
    "administrator1",
    "changeme1234",
    "bitteaendern",
    "bitte-aendern",
    "dkbbanking12",
    "aktienanalyse",
)


class TestPasswordRules:
    @pytest.mark.parametrize(
        "good",
        [
            "Kiefer-Wolke-Rhein-42",
            "Ahorn-Nebel-Mosel-17",
            "Wegwerf-Stack-E2E-2026",  # E2E (docker/e2e.env)
            "Birke-Regen-Elbe-2026",
            "h7Kmq-2xRtc-Mp9aZ-kq3Rs",  # Einmal-Passwort aus dem UI
            "correct horse battery staple",
            "Mein Hund heisst Bello!",
            "Pferdebatterie",
        ],
    )
    def test_long_unusual_passwords_pass(self, good):
        assert password_problems(good, username="dennis") == []

    def test_too_short(self):
        problems = password_problems("Kurz-1!", username="dennis")
        assert any(str(MIN_PASSWORD_LENGTH) in p for p in problems)

    @pytest.mark.parametrize("common", ["passwort1234", "Password1234", "123456789012"])
    def test_common_passwords_are_rejected(self, common):
        assert password_problems(common, username="dennis")

    @pytest.mark.parametrize("old", OLD_LIST)
    def test_the_old_list_stays_rejected(self, old):
        assert password_problems(old, username="dennis")

    @pytest.mark.parametrize(
        "word",
        [
            "Dezember2026",  # S13: Wort aus dem Woerterbuch mit Jahr
            "P@ssw0rd2026!",
            "Sonnenblume-2026",
            "Hund-2026-11-23!",
            "Schalke04Schalke04",  # Wiederholung eines Wortes mit Ziffern
            "valueanalyzer1",
        ],
    )
    def test_dictionary_words_with_digits_are_rejected(self, word):
        assert any("häufig" in p for p in password_problems(word, username="dennis"))

    @pytest.mark.parametrize(
        "pattern",
        ["aaaaaaaaaaab", "1q2w3e4r5t6z", "abcdefghijklmn", "Aa1!Aa1!Aa1!", "asdfghjklöä#"],
    )
    def test_simple_patterns_are_rejected(self, pattern):
        assert any("Muster" in p for p in password_problems(pattern, username="dennis"))

    def test_must_not_contain_the_username(self):
        assert password_problems("xx-Dennis-Sommer-xx", username="dennis")

    def test_one_repeated_character_is_rejected(self):
        assert password_problems("a" * 20, username="dennis")


class TestHasher:
    def test_format_carries_the_parameters(self):
        encoded = FAST.hash("Kiefer-Wolke-Rhein-42")
        algorithm, n, r, p, salt, digest = encoded.split("$")
        assert (algorithm, n, r, p) == ("scrypt", "1024", "8", "1")
        assert salt
        assert digest

    def test_verify(self):
        encoded = FAST.hash("Kiefer-Wolke-Rhein-42")
        assert FAST.verify("Kiefer-Wolke-Rhein-42", encoded)
        assert not FAST.verify("kiefer-wolke-rhein-42", encoded)

    def test_salt_differs_per_hash(self):
        assert FAST.hash("Kiefer-Wolke-Rhein-42") != FAST.hash("Kiefer-Wolke-Rhein-42")

    def test_verify_uses_the_parameters_of_the_hash(self):
        """Ein Hash mit anderen Parametern bleibt pruefbar, etwa nach einer Erhoehung von N."""
        older = PasswordHasher(n=2**9).hash("Kiefer-Wolke-Rhein-42")
        assert FAST.verify("Kiefer-Wolke-Rhein-42", older)
        assert FAST.needs_rehash(older)
        assert not FAST.needs_rehash(FAST.hash("x" * 12))

    @pytest.mark.parametrize("broken", ["", "scrypt$1$2", "bcrypt$x$y$z$a$b", "scrypt$a$b$c$d$e"])
    def test_broken_hashes_never_verify(self, broken):
        assert not FAST.verify("egal", broken)

    def test_default_cost_follows_owasp(self):
        default = PasswordHasher()
        assert (default.n, default.r, default.p) == (2**17, 8, 1)


class TestSessionToken:
    def test_the_key_to_end_a_session(self):
        """S09: fest je Sitzung, 16 Hex-Zeichen, weder ID noch ihr Hash."""
        id_hash = token_hash(new_session_token())
        key = session_key(id_hash)
        assert re.fullmatch(r"[0-9a-f]{16}", key)
        assert key == session_key(id_hash)
        assert key not in id_hash
        assert key != session_key(token_hash(new_session_token()))

    def test_has_256_bit(self):
        token = new_session_token()
        assert len(token) >= 43  # 32 Byte base64url
        assert token != new_session_token()

    def test_only_the_hash_is_stored(self):
        token = new_session_token()
        assert token_hash(token) == hashlib.sha256(token.encode()).hexdigest()


class TestSessionPolicy:
    policy = SessionPolicy(
        idle=timedelta(hours=12), absolute=timedelta(days=30), touch_every=timedelta(minutes=10)
    )

    def test_expires_after_the_absolute_lifetime(self):
        assert self.policy.expires_at(T0) == T0 + timedelta(days=30)

    def test_active_within_the_idle_time(self):
        assert self.policy.is_active(
            expires_at=T0 + timedelta(days=30),
            last_seen=T0,
            revoked=False,
            now=T0 + timedelta(hours=11, minutes=59),
        )

    def test_idle_too_long(self):
        assert not self.policy.is_active(
            expires_at=T0 + timedelta(days=30),
            last_seen=T0,
            revoked=False,
            now=T0 + timedelta(hours=12),
        )

    def test_absolute_end_even_when_active(self):
        now = T0 + timedelta(days=30)
        assert not self.policy.is_active(
            expires_at=T0 + timedelta(days=30), last_seen=now, revoked=False, now=now
        )

    def test_revoked(self):
        assert not self.policy.is_active(
            expires_at=T0 + timedelta(days=30), last_seen=T0, revoked=True, now=T0
        )

    def test_touch_at_most_every_ten_minutes(self):
        assert not self.policy.needs_touch(T0, T0 + timedelta(minutes=9))
        assert self.policy.needs_touch(T0, T0 + timedelta(minutes=10))


class TestLockout:
    policy = LockoutPolicy(max_failures=5, window=timedelta(minutes=15))

    def test_four_failures_are_allowed(self):
        assert not self.policy.is_locked(Failures(by_user=4, by_ip=4))

    @pytest.mark.parametrize(("by_user", "by_ip"), [(5, 0), (0, 5), (7, 9)])
    def test_five_failures_lock(self, by_user, by_ip):
        assert self.policy.is_locked(Failures(by_user=by_user, by_ip=by_ip))

    def test_window_start(self):
        assert self.policy.since(T0) == T0 - timedelta(minutes=15)

    def test_not_locked_below_five(self):
        assert self.policy.locked_until([T0 + timedelta(minutes=i) for i in range(4)]) is None

    def test_locked_until_the_fifth_newest_leaves_the_window(self):
        """S04: Die Sperre endet 15 Minuten nach dem fuenftjuengsten Fehlversuch."""
        times = [T0 + timedelta(minutes=i) for i in (6, 0, 1, 2, 3, 4)]
        assert self.policy.locked_until(times) == T0 + timedelta(minutes=1 + 15)  # 6, 4, 3, 2, 1
