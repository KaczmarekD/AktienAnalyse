"""``python -m va_web_api.admin create-user`` (D1.1, NUT-04): der erste Admin ohne Standardpasswort.

Das Kommando laeuft im Container des web-api mit ``WEB_API_IDENTITY_DATABASE_URL`` (Rolle
``va_identity``). Hier gegen die Test-Datenbank, das Passwort kommt per ``--password-stdin``.
Seit D11.3 auch ``second-factor-status`` und ``reset-second-factor`` (MFA-07, MFA-08).
"""

from __future__ import annotations

import io
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url

from tests.db.conftest import ROLE_PASSWORDS, _url_for
from va_web_api import admin
from va_web_api.adapters.postgres.identity_store import PostgresIdentityStore
from va_web_api.adapters.postgres.second_factor_store import PostgresSecondFactorStore
from va_web_api.identity.second_factor import new_recovery_codes, recovery_code_hash
from va_web_api.identity.second_factor_ports import EventActor, NewKey

PASSWORD = "Kiefer-Wolke-Rhein-42"


@pytest.fixture
def identity_url(db_url, monkeypatch) -> str:
    database = make_url(db_url).database
    assert database
    url = _url_for(database, "va_identity", ROLE_PASSWORDS["va_identity"])
    monkeypatch.setenv("WEB_API_DATABASE_URL", "postgresql+psycopg://x:x@127.0.0.1:1/none")
    monkeypatch.setenv("WEB_API_IDENTITY_DATABASE_URL", url)
    return url


def _run(*argv: str, stdin: str = PASSWORD + "\n") -> int:
    return admin.main(list(argv), stdin=io.StringIO(stdin))


def _roles(engine) -> dict[str, str]:
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT username, role FROM identity.user_account")).all()
    return {str(name): str(role) for name, role in rows}


def test_creates_the_first_admin(identity_url, engine, capsys):
    assert _run("create-user", "Dennis", "--admin", "--password-stdin") == 0
    assert _roles(engine) == {"dennis": "admin"}
    out = capsys.readouterr().out
    assert "dennis" in out
    assert PASSWORD not in out


def test_without_admin_flag_a_normal_user(identity_url, engine):
    assert _run("create-user", "anna", "--password-stdin", "--email", "anna@example.com") == 0
    assert _roles(engine) == {"anna": "user"}


def test_stores_only_the_hash(identity_url, engine):
    _run("create-user", "dennis", "--admin", "--password-stdin")
    with engine.connect() as conn:
        stored = conn.execute(text("SELECT hash FROM identity.password_credential")).scalar_one()
    assert stored.startswith("scrypt$")
    assert PASSWORD not in stored


def test_a_weak_password_creates_nobody(identity_url, engine, capsys):
    assert _run("create-user", "dennis", "--admin", "--password-stdin", stdin="kurz\n") == 1
    assert _roles(engine) == {}
    assert "12" in capsys.readouterr().err


def test_an_existing_name_is_an_error(identity_url, engine, capsys):
    assert _run("create-user", "dennis", "--admin", "--password-stdin") == 0
    assert _run("create-user", "Dennis", "--password-stdin") == 1
    assert "gibt es schon" in capsys.readouterr().err


def test_without_any_settings_no_traceback(monkeypatch, capsys):
    monkeypatch.delenv("WEB_API_DATABASE_URL", raising=False)
    monkeypatch.delenv("WEB_API_IDENTITY_DATABASE_URL", raising=False)
    assert _run("create-user", "dennis", "--password-stdin") == 2
    assert "WEB_API_IDENTITY_DATABASE_URL" in capsys.readouterr().err


def test_without_identity_database(monkeypatch, capsys):
    monkeypatch.setenv("WEB_API_DATABASE_URL", "postgresql+psycopg://x:x@127.0.0.1:1/none")
    monkeypatch.delenv("WEB_API_IDENTITY_DATABASE_URL", raising=False)
    assert _run("create-user", "dennis", "--password-stdin") == 2
    assert "WEB_API_IDENTITY_DATABASE_URL" in capsys.readouterr().err


def test_unlock_user(identity_url, engine, capsys):
    """S04: die Sperre nach Fehlversuchen aufheben, etwa fuer den einzigen Admin."""
    _run("create-user", "dennis", "--admin", "--password-stdin")
    assert _run("unlock-user", "Dennis") == 0
    assert "dennis" in capsys.readouterr().out
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT username, user_id, ip, ok, reason FROM identity.login_event")
        ).one()
    assert (row.username, row.ip, row.ok, row.reason) == ("dennis", None, False, "unlocked")
    assert row.user_id is not None


def test_unlock_an_unknown_user(identity_url, capsys):
    assert _run("unlock-user", "niemand") == 1
    assert "niemand" in capsys.readouterr().err


def test_unlock_needs_the_identity_database(monkeypatch):
    monkeypatch.delenv("WEB_API_IDENTITY_DATABASE_URL", raising=False)
    monkeypatch.setenv("WEB_API_DATABASE_URL", "postgresql+psycopg://x:x@127.0.0.1:1/none")
    assert _run("unlock-user", "dennis") == 2


# --- zweiter Faktor (D11.3) ---

T0 = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
CREDENTIAL = bytes.fromhex("c0ffee00") * 4
SESSION = "5e" * 32


def _admin_with_key(identity_engine, *, label: str = "YubiKey blau") -> int:
    """dennis (Admin) mit einem Schluessel, zehn Codes und einer offenen Sitzung."""
    assert _run("create-user", "dennis", "--admin", "--password-stdin") == 0
    users = PostgresIdentityStore(identity_engine)
    user = users.find_user("dennis")
    assert user is not None
    factor = PostgresSecondFactorStore(identity_engine)
    me = EventActor("self", user.id)
    key = NewKey(
        credential_id=CREDENTIAL,
        public_key=b"\xa5\x01\x02\x03\x26\x01",
        algorithm=-7,
        sign_count=0,
        aaguid=None,
        transports=("usb",),
    )
    factor.add_key(user.id, key, label=label, actor=me, at=T0)
    codes = [recovery_code_hash(code) for code in new_recovery_codes()]
    factor.replace_recovery_codes(user.id, codes, actor=me, at=T0)
    users.create_session(
        id_hash=SESSION,
        user_id=user.id,
        created_at=T0,
        expires_at=datetime.now(UTC) + timedelta(days=1),
        user_agent=None,
        ip=None,
    )
    return user.id


@pytest.fixture
def duty(identity_url, monkeypatch) -> None:
    """Pflicht fuer Admins mit RP-ID wie auf der NAS."""
    monkeypatch.setenv("WEB_API_WEBAUTHN_RP_ID", "va.example.de")
    monkeypatch.setenv("WEB_API_ALLOWED_ORIGINS", "https://va.example.de")
    monkeypatch.setenv("WEB_API_SECOND_FACTOR", "admins")


class TestSecondFactorStatus:
    def test_with_key(self, identity_url, identity_engine, capsys):
        _admin_with_key(identity_engine)
        assert _run("second-factor-status", "Dennis") == 0
        out = capsys.readouterr().out
        assert "dennis" in out
        assert "Schluessel: 1" in out
        assert "YubiKey blau" in out
        assert "registriert 2026-12-18 12:00 UTC" in out
        assert "zuletzt benutzt nie" in out
        assert "Wiederherstellungscodes uebrig: 10" in out
        assert "Pflicht: nein" in out
        assert "Zweiter Faktor: aus" in out  # ohne RP-ID
        assert CREDENTIAL.hex() not in out
        assert SESSION not in out

    def test_duty_without_key(self, duty, capsys):
        assert _run("create-user", "dennis", "--admin", "--password-stdin") == 0
        assert _run("second-factor-status", "dennis") == 0
        out = capsys.readouterr().out
        assert "va.example.de" in out
        assert "Pflicht: ja" in out
        assert "Einrichtung noetig" in out
        assert "Schluessel: 0" in out

    def test_a_label_cannot_steer_the_terminal(self, identity_url, identity_engine, capsys):
        """Der Store nimmt keine C0-Zeichen; die Ausgabe zeigt auch sonst nur Druckbares."""
        _admin_with_key(identity_engine, label="Key\x9b2J\u202eblau")
        assert _run("second-factor-status", "dennis") == 0
        out = capsys.readouterr().out
        assert "\x9b" not in out
        assert "\u202e" not in out
        assert "Key?2J?blau" in out

    def test_unknown(self, identity_url, capsys):
        assert _run("second-factor-status", "niemand") == 1
        assert "niemand" in capsys.readouterr().err

    def test_not_configured(self, monkeypatch, capsys):
        monkeypatch.delenv("WEB_API_IDENTITY_DATABASE_URL", raising=False)
        monkeypatch.setenv("WEB_API_DATABASE_URL", "postgresql+psycopg://x:x@127.0.0.1:1/none")
        assert _run("second-factor-status", "dennis") == 2
        assert "WEB_API_IDENTITY_DATABASE_URL" in capsys.readouterr().err


class TestResetSecondFactor:
    def test_only_with_yes(self, identity_url, identity_engine, capsys):
        user_id = _admin_with_key(identity_engine)
        assert _run("reset-second-factor", "dennis", "--by", "dennis") == 2
        assert "--yes" in capsys.readouterr().err
        assert len(PostgresSecondFactorStore(identity_engine).keys(user_id)) == 1

    def test_reset(self, identity_url, identity_engine, capsys):
        """Der einzige Admin ist ausgesperrt: das Kommando hilft auch am eigenen Konto."""
        user_id = _admin_with_key(identity_engine)
        assert _run("reset-second-factor", "Dennis", "--by", " Dennis ", "--yes") == 0
        out = capsys.readouterr().out
        assert "dennis" in out
        assert "1 Schluessel" in out
        assert "1 Sitzung" in out
        factor = PostgresSecondFactorStore(identity_engine)
        assert factor.keys(user_id) == []
        assert factor.recovery_codes_left(user_id) == 0
        session = PostgresIdentityStore(identity_engine).find_session(SESSION)
        assert session is not None
        assert session.revoked
        event = factor.events(user_id)[0]
        assert (event.action, event.via, event.actor_name) == ("reset", "cli", "dennis")

    def test_with_duty_the_admin_must_enroll_again(self, duty, identity_engine, capsys):
        _admin_with_key(identity_engine)
        assert _run("reset-second-factor", "dennis", "--by", "dennis", "--yes") == 0
        capsys.readouterr()
        assert _run("second-factor-status", "dennis") == 0
        assert "Einrichtung noetig" in capsys.readouterr().out

    def test_unknown(self, identity_url, capsys):
        assert _run("reset-second-factor", "niemand", "--by", "dennis", "--yes") == 1
        assert "niemand" in capsys.readouterr().err

    def test_by_needs_a_name(self, identity_url, identity_engine, capsys):
        user_id = _admin_with_key(identity_engine)
        assert _run("reset-second-factor", "dennis", "--by", "  ", "--yes") == 2
        assert "--by" in capsys.readouterr().err
        assert len(PostgresSecondFactorStore(identity_engine).keys(user_id)) == 1

    def test_not_configured(self, monkeypatch, capsys):
        monkeypatch.delenv("WEB_API_IDENTITY_DATABASE_URL", raising=False)
        monkeypatch.setenv("WEB_API_DATABASE_URL", "postgresql+psycopg://x:x@127.0.0.1:1/none")
        assert _run("reset-second-factor", "dennis", "--by", "dennis", "--yes") == 2
        assert "WEB_API_IDENTITY_DATABASE_URL" in capsys.readouterr().err
