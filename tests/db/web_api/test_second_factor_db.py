"""Tabellen des zweiten Faktors in Postgres (D11.1): einmalig auch bei gleichzeitigen Anfragen,
Pruefbedingungen, neue Gruende in ``login_event`` und ``session_revocation``.

Loeschschutz, Rechte und ``erase_user`` pruefen die allgemeinen Tests (``test_protection.py``,
``test_identity_db.py``, ``test_identity_erasure.py``) fuer jede Tabelle in ``identity``.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

from va_web_api.adapters.postgres.identity_store import PostgresIdentityStore
from va_web_api.adapters.postgres.second_factor_store import PostgresSecondFactorStore
from va_web_api.identity.second_factor import (
    MAX_ACTIVE_KEYS,
    new_challenge,
    new_recovery_codes,
    recovery_code_hash,
)
from va_web_api.identity.second_factor_ports import EventActor, NewKey, TooManyKeys

T0 = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
HASH = "scrypt$1024$8$1$c2FsdA$aGFzaA"
SELF = EventActor("self", None)
PARALLEL = 8


@pytest.fixture
def identity(identity_engine: Engine) -> PostgresIdentityStore:
    return PostgresIdentityStore(identity_engine)


@pytest.fixture
def factor(identity_engine: Engine) -> PostgresSecondFactorStore:
    return PostgresSecondFactorStore(identity_engine)


@pytest.fixture
def user_id(identity: PostgresIdentityStore) -> int:
    return identity.create_user(
        username="anna", role="admin", password_hash=HASH, display_name=None, email=None, at=T0
    )


def _key(n: int) -> NewKey:
    return NewKey(bytes([n]) * 16, b"\xa1\x01\x02", -7, 0, None, ("usb",))


def _at_once(call, count: int = PARALLEL) -> list:
    """``call`` gleichzeitig aus ``count`` Threads, jeder mit eigener Verbindung."""
    barrier = Barrier(count)

    def run(n: int):
        barrier.wait()
        try:
            return call(n)
        except Exception as exc:
            return exc

    with ThreadPoolExecutor(count) as pool:
        return list(pool.map(run, range(count)))


class TestOnce:
    def test_challenge(self, factor, user_id):
        challenge_id = factor.add_challenge(
            purpose="login",
            user_id=user_id,
            binding_hash="b" * 64,
            challenge=new_challenge(),
            expires_at=T0 + timedelta(minutes=5),
            at=T0,
        )
        results = _at_once(lambda _: factor.use_challenge(challenge_id, ok=True, at=T0))
        assert results.count(True) == 1
        assert results.count(False) == PARALLEL - 1

    def test_recovery_code(self, factor, user_id):
        hashes = [recovery_code_hash(code) for code in new_recovery_codes()]
        factor.replace_recovery_codes(user_id, hashes, actor=SELF, at=T0)
        results = _at_once(lambda _: factor.use_recovery_code(user_id, hashes[0], at=T0))
        assert results.count(True) == 1
        assert factor.recovery_codes_left(user_id) == 9
        used = [e for e in factor.events(user_id) if e.action == "recovery_code_used"]
        assert len(used) == 1

    def test_key_limit(self, factor, user_id):
        for n in range(MAX_ACTIVE_KEYS - 2):
            factor.add_key(user_id, _key(n + 1), label="K", actor=SELF, at=T0)
        results = _at_once(
            lambda n: factor.add_key(user_id, _key(100 + n), label="K", actor=SELF, at=T0)
        )
        assert sum(isinstance(r, int) for r in results) == 2
        assert sum(isinstance(r, TooManyKeys) for r in results) == PARALLEL - 2
        assert len(factor.keys(user_id)) == MAX_ACTIVE_KEYS

    def test_revoke(self, factor, user_id):
        key_id = factor.add_key(user_id, _key(1), label="K", actor=SELF, at=T0)
        results = _at_once(
            lambda _: factor.revoke_key(
                key_id, reason="user", actor=SELF, at=T0, action="key_revoked"
            )
        )
        assert results.count(True) == 1
        assert [e.action for e in factor.events(user_id)] == ["key_revoked", "key_added"]

    def test_new_code_sets(self, factor, user_id):
        sets = [[recovery_code_hash(code) for code in new_recovery_codes()] for _ in range(4)]
        _at_once(
            lambda n: factor.replace_recovery_codes(user_id, sets[n], actor=SELF, at=T0), count=4
        )
        with factor._engine.connect() as conn:
            active = conn.execute(
                text(
                    "SELECT count(*) FROM identity.recovery_code_set s WHERE NOT EXISTS"
                    " (SELECT 1 FROM identity.recovery_code_set_revocation r WHERE r.set_id = s.id)"
                )
            ).scalar_one()
        assert active == 1
        assert factor.recovery_codes_left(user_id) == 10


class TestChecks:
    def _insert(self, engine: Engine, sql: str, **params) -> None:
        with engine.begin() as conn:
            conn.execute(text(sql), params)

    def test_only_es256_and_eddsa(self, identity_engine, user_id):
        with pytest.raises(IntegrityError, match="ck_webauthn_credential_algorithm"):
            self._insert(
                identity_engine,
                "INSERT INTO identity.webauthn_credential (user_id, credential_id, public_key,"
                " algorithm, sign_count, aaguid, transports, created_at)"
                " VALUES (:u, '\\x01', '\\x02', -257, 0, NULL, '[]', :at)",
                u=user_id,
                at=T0,
            )

    def test_codes_only_as_hash(self, factor, identity_engine, user_id):
        set_id = factor.replace_recovery_codes(
            user_id,
            [recovery_code_hash(code) for code in new_recovery_codes()],
            actor=SELF,
            at=T0,
        )
        with pytest.raises(IntegrityError, match="ck_recovery_code_code_hash"):
            self._insert(
                identity_engine,
                "INSERT INTO identity.recovery_code (set_id, code_hash) VALUES (:s, :h)",
                s=set_id,
                h="ABCD-2345-EFGH-6723",
            )

    def test_label_length(self, factor, user_id):
        key_id = factor.add_key(user_id, _key(1), label="K", actor=SELF, at=T0)
        with pytest.raises(IntegrityError, match="ck_webauthn_credential_label_label"):
            factor.rename_key(key_id, "x" * 65, actor=SELF, at=T0)

    def test_challenge_has_32_bytes(self, factor, user_id):
        with pytest.raises(IntegrityError, match="ck_webauthn_challenge_challenge"):
            factor.add_challenge(
                purpose="login",
                user_id=user_id,
                binding_hash="b" * 64,
                challenge=b"kurz",
                expires_at=T0,
                at=T0,
            )


class TestReasons:
    @pytest.mark.parametrize(
        "reason", ["wrong_second_factor", "wrong_recovery_code", "second_factor_pending"]
    )
    def test_login_event(self, identity, user_id, reason):
        identity.record_login(
            username="anna", user_id=user_id, ip="10.0.0.1", ok=False, reason=reason, at=T0
        )

    def test_failures_with_the_second_factor_count_for_the_lock(self, identity, user_id):
        for reason in ("wrong_second_factor", "wrong_recovery_code", "second_factor_pending"):
            identity.record_login(
                username="anna", user_id=user_id, ip="10.0.0.1", ok=False, reason=reason, at=T0
            )
        failures = identity.count_failures(
            username="anna", ip="10.0.0.1", since=T0 - timedelta(minutes=15), now=T0
        )
        assert (failures.by_user, failures.by_ip) == (2, 2)

    def test_session_revocation(self, identity, factor, user_id):
        identity.create_session(
            id_hash="a" * 64,
            user_id=user_id,
            created_at=T0,
            expires_at=T0 + timedelta(days=1),
            user_agent=None,
            ip=None,
        )
        result = factor.reset(user_id, actor=EventActor("cli", None, "dennis"), at=T0)
        assert result.sessions == ["a" * 64]
        session = identity.find_session("a" * 64)
        assert session is not None
        assert session.revoked
