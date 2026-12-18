"""Loeschkommando fuer das Schema ``identity`` (D1.6, ADR-0012, nutzer.md).

Konten werden sonst nie geloescht, nur deaktiviert. Auf ausdruecklichen Wunsch einer Person loescht
ein Admin-Kommando alle ihre Zeilen in ``identity``, Outbox eingeschlossen. Es laeuft mit der Rolle
des Besitzers und schaltet den Schutz nur fuer diese Transaktion ab. Das Protokoll
``erasure_log`` haelt fest, dass geloescht wurde, aber nicht wen oder was: nur den Hash der
Nutzer-ID, den Admin und die Zeilenzahlen.
"""

from __future__ import annotations

import hashlib
import io
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from va_contracts import new_envelope
from va_contracts.events.v1 import EMAIL_CONFIRMATION_REQUESTED, EmailConfirmationRequestedV1
from va_contracts.reports import ReportScheduleV1
from va_web_api.adapters.postgres.identity_erasure import UnknownAccount, erase_user
from va_web_api.adapters.postgres.identity_store import PostgresIdentityStore
from va_web_api.adapters.postgres.report_store import PostgresSubscriptionStore
from va_web_api.adapters.postgres.second_factor_store import PostgresSecondFactorStore
from va_web_api.adapters.postgres.slot_store import PostgresSlotStore
from va_web_api.identity.second_factor import (
    new_challenge,
    new_recovery_codes,
    new_user_handle,
    recovery_code_hash,
)
from va_web_api.identity.second_factor_ports import EventActor, NewKey
from va_web_api.reports.slots import SlotTarget, request_envelope
from va_web_api.reports.subscriptions import SubscriptionSettings

T0 = datetime(2026, 11, 7, 12, 0, tzinfo=UTC)
HASH = "scrypt$1024$8$1$c2FsdA$aGFzaA"

_KEYS = "SELECT id FROM identity.webauthn_credential WHERE user_id = :id"
_SETS = "SELECT id FROM identity.recovery_code_set WHERE user_id = :id"
# Jede Tabelle mit Bezug zu einem Konto und wie man seine Zeilen findet
PER_USER = {
    "user_account": "id = :id",
    "user_profile_version": "user_id = :id",
    "user_status": "user_id = :id",
    "password_credential": "user_id = :id",
    "session": "user_id = :id",
    "session_seen": "id_hash IN (SELECT id_hash FROM identity.session WHERE user_id = :id)",
    "session_revocation": "id_hash IN (SELECT id_hash FROM identity.session WHERE user_id = :id)",
    "login_event": "user_id = :id OR username = :name",
    "email_confirmation": "user_id = :id",
    "email_confirmation_used": (
        "token_hash IN (SELECT token_hash FROM identity.email_confirmation WHERE user_id = :id)"
    ),
    "outbox": "(payload -> 'data' ->> 'user_id')::bigint = :id",
    # D7.2: Abos der Depotberichte
    "report_subscription": "user_id = :id",
    "report_subscription_version": (
        "subscription_id IN (SELECT id FROM identity.report_subscription WHERE user_id = :id)"
    ),
    # D7.3: Slots mit ihren Zustaenden (die Anfragen liegen in der Outbox, mit user_id)
    "report_slot": (
        "subscription_id IN (SELECT id FROM identity.report_subscription WHERE user_id = :id)"
    ),
    "report_slot_event": (
        "slot_id IN (SELECT sl.id FROM identity.report_slot sl"
        " JOIN identity.report_subscription s ON s.id = sl.subscription_id WHERE s.user_id = :id)"
    ),
    # D11.1: zweiter Faktor
    "webauthn_user": "user_id = :id",
    "webauthn_credential": "user_id = :id",
    "webauthn_credential_label": f"key_id IN ({_KEYS})",
    "webauthn_credential_revocation": f"key_id IN ({_KEYS})",
    "webauthn_assertion": f"key_id IN ({_KEYS})",
    "webauthn_challenge": "user_id = :id",
    "webauthn_challenge_used": (
        "challenge_id IN (SELECT id FROM identity.webauthn_challenge WHERE user_id = :id)"
    ),
    "recovery_code_set": "user_id = :id",
    "recovery_code_set_revocation": f"set_id IN ({_SETS})",
    "recovery_code": f"set_id IN ({_SETS})",
    "recovery_code_used": (
        f"code_id IN (SELECT id FROM identity.recovery_code WHERE set_id IN ({_SETS}))"
    ),
    "session_verification": (
        "id_hash IN (SELECT id_hash FROM identity.session WHERE user_id = :id)"
    ),
    "second_factor_event": "user_id = :id",
}


def _count(engine: Engine, table: str, user_id: int, name: str) -> int:
    with engine.connect() as conn:
        return int(
            conn.execute(
                text(f"SELECT count(*) FROM identity.{table} WHERE {PER_USER[table]}"),
                {"id": user_id, "name": name},
            ).scalar_one()
        )


def _account(store: PostgresIdentityStore, name: str, n: int) -> int:
    user_id = store.create_user(
        username=name,
        role="user",
        password_hash=HASH,
        display_name=name.title(),
        email=f"{name}@example.com",
        at=T0,
    )
    session = f"{n}" * 64
    store.create_session(
        id_hash=session,
        user_id=user_id,
        created_at=T0,
        expires_at=T0 + timedelta(days=30),
        user_agent="Firefox",
        ip="10.0.0.1",
    )
    store.touch_session(session, at=T0 + timedelta(minutes=20))
    store.revoke_session(session, reason="logout", at=T0 + timedelta(hours=1))
    store.record_login(username=name, user_id=user_id, ip="10.0.0.1", ok=True, reason="ok", at=T0)
    store.record_login(
        username=name, user_id=None, ip="10.0.0.1", ok=False, reason="unknown_user", at=T0
    )
    store.set_status(user_id, "disabled", reason="test", at=T0 + timedelta(minutes=1))
    store.set_password(user_id, HASH + "2", must_change=True, at=T0 + timedelta(minutes=2))
    token = f"t{n}" * 32
    data = EmailConfirmationRequestedV1(
        user_id=user_id,
        email=f"neu-{name}@example.com",
        link=f"https://va.example/confirm-email?token={n}",
        expires_at=T0 + timedelta(hours=24),
    )
    store.add_email_confirmation(
        user_id,
        email=f"neu-{name}@example.com",
        token_hash=token,
        expires_at=T0 + timedelta(hours=24),
        at=T0,
        envelope=new_envelope(EMAIL_CONFIRMATION_REQUESTED, data, source="va/web-api"),
    )
    store.confirm_email(token, at=T0 + timedelta(hours=2))
    return user_id


def _second_factor(factor: PostgresSecondFactorStore, user_id: int, n: int) -> None:
    """D11.1: Zeilen in jeder Tabelle des zweiten Faktors."""
    me = EventActor("self", user_id)
    factor.user_handle(user_id, create=new_user_handle(), at=T0)
    keys = [
        factor.add_key(
            user_id,
            NewKey(bytes([n, k]) * 8, b"\xa1\x01\x02", -7, 0, None, ("usb",)),
            label=f"K{k}",
            actor=me,
            at=T0,
        )
        for k in (1, 2)
    ]
    factor.rename_key(keys[0], "Schreibtisch", actor=me, at=T0)
    factor.record_assertion(keys[0], sign_count=1, purpose="login", at=T0)
    factor.revoke_key(keys[1], reason="user", actor=me, at=T0, action="key_revoked")
    challenge = factor.add_challenge(
        purpose="login",
        user_id=user_id,
        binding_hash="b" * 64,
        challenge=new_challenge(),
        expires_at=T0 + timedelta(minutes=5),
        at=T0,
    )
    factor.use_challenge(challenge, ok=True, at=T0)
    sets = [[recovery_code_hash(code) for code in new_recovery_codes()] for _ in range(2)]
    for hashes in sets:  # der erste Satz endet: recovery_code_set_revocation
        factor.replace_recovery_codes(user_id, hashes, actor=me, at=T0)
    factor.use_recovery_code(user_id, sets[-1][0], at=T0)
    factor.add_verification(f"{n}" * 64, method="webauthn", key_id=keys[0], at=T0)


@pytest.fixture
def two(identity_engine: Engine) -> dict[str, int]:
    store = PostgresIdentityStore(identity_engine)
    ids = {"anna": _account(store, "anna", 1), "ben": _account(store, "ben", 2)}
    factor = PostgresSecondFactorStore(identity_engine)
    for n, user_id in enumerate(ids.values(), start=1):
        _second_factor(factor, user_id, n)
    # D7.2: je ein Abo mit zwei Versionen
    subscriptions = PostgresSubscriptionStore(identity_engine)
    settings = SubscriptionSettings((), ReportScheduleV1(kind="daily"), ("overview",))
    slots = PostgresSlotStore(identity_engine)
    due = T0 + timedelta(minutes=30)
    for user_id in ids.values():
        sub = subscriptions.create(user_id, settings, "active", T0)
        # D7.3: ein Slot mit Anfrage (Outbox) und Fehlschlag, bevor das Abo pausiert. Die Konten
        # sind deaktiviert, also keine Kandidaten mehr: der Kandidat von Hand
        target = SlotTarget(sub.id, user_id, settings, T0, f"user{user_id}@example.com")
        period = (due - timedelta(days=1), due)
        slot = slots.open_slot(
            sub.id,
            "scheduled",
            due,
            period,
            due,
            lambda slot_id, target=target, period=period: request_envelope(
                target, "scheduled", period, 1, slot_id
            ),
        )
        assert slot is not None
        slots.add_event(slot.id, "failed", 1, due, stage="portfolio", reason="boom")
        subscriptions.add_version(sub.id, 2, settings, "paused", T0 + timedelta(hours=1))
    return ids


def test_every_row_of_the_account_is_gone(engine, two):
    for table in PER_USER:
        assert _count(engine, table, two["anna"], "anna") > 0, table
    report = erase_user(engine, "anna", by="dennis", at=T0 + timedelta(days=1))
    for table in PER_USER:
        assert _count(engine, table, two["anna"], "anna") == 0, table
    assert report.rows["user_account"] == 1
    assert report.rows["login_event"] == 2


def test_other_accounts_stay(engine, two):
    before = {table: _count(engine, table, two["ben"], "ben") for table in PER_USER}
    erase_user(engine, "anna", by="dennis", at=T0 + timedelta(days=1))
    after = {table: _count(engine, table, two["ben"], "ben") for table in PER_USER}
    assert after == before


def test_the_log_says_that_but_not_whom(engine, two):
    erase_user(engine, "anna", by="dennis", at=T0 + timedelta(days=1))
    with engine.connect() as conn:
        [row] = conn.execute(text("SELECT * FROM identity.erasure_log")).mappings().all()
    assert row["user_key"] == hashlib.sha256(str(two["anna"]).encode()).hexdigest()
    assert row["by_admin"] == "dennis"
    assert row["rows"]["user_account"] == 1
    assert "anna" not in repr(dict(row))


def test_the_protection_is_back_afterwards(engine, two):
    erase_user(engine, "anna", by="dennis", at=T0 + timedelta(days=1))
    with pytest.raises(DBAPIError), engine.begin() as conn:
        conn.execute(text("DELETE FROM identity.user_account WHERE id = :id"), {"id": two["ben"]})
    with pytest.raises(DBAPIError), engine.begin() as conn:
        conn.execute(text("DELETE FROM identity.erasure_log"))


def test_unknown_account(engine):
    with pytest.raises(UnknownAccount):
        erase_user(engine, "niemand", by="dennis", at=T0)


def test_the_identity_role_cannot_erase(identity_engine, two):
    """Nur der Besitzer schaltet die Trigger ab; va_identity darf das nicht."""
    with pytest.raises(DBAPIError):
        erase_user(identity_engine, "anna", by="dennis", at=T0)


class TestCommand:
    """``python -m va_web_api.admin erase-user <name> --by <admin> --yes`` mit DATABASE_OWNER_URL."""

    def _main(self, monkeypatch, db_url: str, *argv: str) -> tuple[int, str]:
        from va_web_api import admin

        monkeypatch.setenv("DATABASE_OWNER_URL", db_url)
        out = io.StringIO()
        monkeypatch.setattr("sys.stdout", out)
        return admin.main(list(argv), stdin=io.StringIO("")), out.getvalue()

    def test_erases_with_confirmation(self, monkeypatch, db_url, engine, two):
        code, out = self._main(monkeypatch, db_url, "erase-user", "anna", "--by", "dennis", "--yes")
        assert code == 0
        assert "user_account: 1" in out
        assert _count(engine, "user_account", two["anna"], "anna") == 0

    def test_refuses_without_yes(self, monkeypatch, db_url, engine, two):
        code, _ = self._main(monkeypatch, db_url, "erase-user", "anna", "--by", "dennis")
        assert code == 2
        assert _count(engine, "user_account", two["anna"], "anna") == 1

    def test_needs_the_owner_url(self, monkeypatch, db_url, two):
        from va_web_api import admin

        monkeypatch.delenv("DATABASE_OWNER_URL", raising=False)
        code = admin.main(["erase-user", "anna", "--by", "dennis", "--yes"], stdin=io.StringIO(""))
        assert code == 2
