"""Speicher des zweiten Faktors (D11.1): dieselben Regeln im Prozess und in Postgres.

Die Tests laufen gegen ``MemorySecondFactorStore`` (immer) und ``PostgresSecondFactorStore``
(nur mit ``TEST_DATABASE_URL``, Rolle ``va_identity``). Was genau einmal geschehen darf
(Challenge, Code, Widerruf), prueft fuer Postgres zusaetzlich ``test_second_factor_db.py`` mit
gleichzeitigen Transaktionen.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from va_web_api.identity.memory import MemoryIdentityStore
from va_web_api.identity.second_factor import (
    MAX_ACTIVE_KEYS,
    new_challenge,
    new_recovery_codes,
    new_user_handle,
    recovery_code_hash,
)
from va_web_api.identity.second_factor_memory import MemorySecondFactorStore
from va_web_api.identity.second_factor_ports import (
    CodeExists,
    CredentialExists,
    EventActor,
    LastKey,
    NewKey,
    SecondFactorStore,
    TooManyKeys,
    UnknownKey,
)

if TYPE_CHECKING:
    from va_web_api.identity.ports import IdentityStore

T0 = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
HASH = "scrypt$1024$8$1$c2FsdA$aGFzaA"
SELF = EventActor("self", None)


@dataclass
class Stores:
    identity: IdentityStore
    factor: SecondFactorStore


@pytest.fixture(params=["memory", "postgres"])
def stores(request) -> Stores:
    if request.param == "memory":
        identity = MemoryIdentityStore()
        return Stores(identity, MemorySecondFactorStore(identity))
    from va_web_api.adapters.postgres.identity_store import PostgresIdentityStore
    from va_web_api.adapters.postgres.second_factor_store import PostgresSecondFactorStore

    engine = request.getfixturevalue("identity_engine")
    return Stores(PostgresIdentityStore(engine), PostgresSecondFactorStore(engine))


def _user(stores: Stores, name: str = "anna", role: str = "user") -> int:
    return stores.identity.create_user(
        username=name, role=role, password_hash=HASH, display_name=None, email=None, at=T0
    )


def _session(stores: Stores, user_id: int, id_hash: str) -> str:
    stores.identity.create_session(
        id_hash=id_hash,
        user_id=user_id,
        created_at=T0,
        expires_at=T0 + timedelta(days=1),
        user_agent=None,
        ip=None,
    )
    return id_hash


def _new_key(n: int = 1, *, sign_count: int = 0) -> NewKey:
    return NewKey(
        credential_id=bytes([n]) * 16,
        public_key=b"\xa5\x01\x02\x03\x26" + bytes([n]),
        algorithm=-7,
        sign_count=sign_count,
        aaguid="ee882879-721c-4913-9775-3dfcce97072a",
        transports=("usb", "nfc"),
    )


def _actor(user_id: int) -> EventActor:
    return EventActor("self", user_id)


class TestHandle:
    def test_once_per_account(self, stores):
        user_id = _user(stores)
        assert stores.factor.user_handle(user_id, create=None, at=T0) is None
        first = new_user_handle()
        assert stores.factor.user_handle(user_id, create=first, at=T0) == first
        assert stores.factor.user_handle(user_id, create=new_user_handle(), at=T0) == first
        assert stores.factor.user_handle(user_id, create=None, at=T0) == first


class TestKeys:
    def test_add_and_list(self, stores):
        user_id = _user(stores)
        key_id = stores.factor.add_key(
            user_id, _new_key(sign_count=7), label="YubiKey", actor=_actor(user_id), at=T0
        )
        [key] = stores.factor.keys(user_id)
        assert key.id == key_id
        assert key.user_id == user_id
        assert key.credential_id == _new_key().credential_id
        assert key.public_key == _new_key().public_key
        assert key.algorithm == -7
        assert key.transports == ("usb", "nfc")
        assert key.aaguid == "ee882879-721c-4913-9775-3dfcce97072a"
        assert key.label == "YubiKey"
        assert key.created_at == T0
        assert key.sign_count == 7
        assert key.last_used_at is None
        assert not key.revoked
        assert stores.factor.find_key(key.credential_id) == key
        assert stores.factor.find_key(b"\x09" * 16) is None

    def test_credential_id_only_once_across_accounts(self, stores):
        anna, bert = _user(stores, "anna"), _user(stores, "bert")
        stores.factor.add_key(anna, _new_key(1), label="A", actor=_actor(anna), at=T0)
        with pytest.raises(CredentialExists):
            stores.factor.add_key(bert, _new_key(1), label="B", actor=_actor(bert), at=T0)
        assert stores.factor.keys(bert) == []

    def test_at_most_ten_active(self, stores):
        user_id = _user(stores)
        for n in range(MAX_ACTIVE_KEYS):
            stores.factor.add_key(user_id, _new_key(n + 1), label=f"K{n}", actor=SELF, at=T0)
        with pytest.raises(TooManyKeys):
            stores.factor.add_key(user_id, _new_key(99), label="zu viel", actor=SELF, at=T0)
        first = stores.factor.keys(user_id)[0]
        stores.factor.revoke_key(first.id, reason="user", actor=SELF, at=T0, action="key_revoked")
        stores.factor.add_key(user_id, _new_key(99), label="Ersatz", actor=SELF, at=T0)
        assert len(stores.factor.keys(user_id)) == MAX_ACTIVE_KEYS

    def test_unknown_key(self, stores):
        with pytest.raises(UnknownKey):
            stores.factor.rename_key(999_999, "x", actor=SELF, at=T0)
        with pytest.raises(UnknownKey):
            stores.factor.revoke_key(
                999_999, reason="user", actor=SELF, at=T0, action="key_revoked"
            )

    def test_rename_keeps_history(self, stores):
        user_id = _user(stores)
        key_id = stores.factor.add_key(user_id, _new_key(), label="alt", actor=SELF, at=T0)
        stores.factor.rename_key(key_id, "neu", actor=_actor(user_id), at=T0 + timedelta(1))
        assert stores.factor.keys(user_id)[0].label == "neu"
        actions = [e.action for e in stores.factor.events(user_id)]
        assert actions == ["key_renamed", "key_added"]

    def test_revoke_once(self, stores):
        user_id = _user(stores)
        key_id = stores.factor.add_key(user_id, _new_key(), label="K", actor=SELF, at=T0)
        assert stores.factor.revoke_key(
            key_id, reason="user", actor=_actor(user_id), at=T0, action="key_revoked"
        )
        assert not stores.factor.revoke_key(
            key_id, reason="admin", actor=_actor(user_id), at=T0, action="key_revoked"
        )
        assert stores.factor.keys(user_id) == []
        [revoked] = stores.factor.keys(user_id, include_revoked=True)
        assert revoked.revoked
        assert [e.action for e in stores.factor.events(user_id)] == ["key_revoked", "key_added"]

    def test_last_key_ends_the_codes(self, stores):
        user_id = _user(stores)
        first = stores.factor.add_key(user_id, _new_key(1), label="A", actor=SELF, at=T0)
        second = stores.factor.add_key(user_id, _new_key(2), label="B", actor=SELF, at=T0)
        hashes = [recovery_code_hash(c) for c in new_recovery_codes()]
        stores.factor.replace_recovery_codes(user_id, hashes, actor=SELF, at=T0)
        stores.factor.revoke_key(first, reason="user", actor=SELF, at=T0, action="key_revoked")
        assert stores.factor.recovery_codes_left(user_id) == 10
        stores.factor.revoke_key(second, reason="user", actor=SELF, at=T0, action="key_revoked")
        assert stores.factor.recovery_codes_left(user_id) == 0
        assert not stores.factor.use_recovery_code(user_id, hashes[0], at=T0)

    def test_keep_last(self, stores):
        """D11.2: Bei Pflicht bleibt der letzte Schluessel, geprueft unter der Sperre."""
        user_id = _user(stores)
        first = stores.factor.add_key(user_id, _new_key(1), label="A", actor=SELF, at=T0)
        second = stores.factor.add_key(user_id, _new_key(2), label="B", actor=SELF, at=T0)
        assert stores.factor.revoke_key(
            first, reason="user", actor=SELF, at=T0, action="key_revoked", keep_last=True
        )
        with pytest.raises(LastKey):
            stores.factor.revoke_key(
                second, reason="user", actor=SELF, at=T0, action="key_revoked", keep_last=True
            )
        assert [k.id for k in stores.factor.keys(user_id)] == [second]
        assert [e.action for e in stores.factor.events(user_id)].count("key_revoked") == 1

    def test_clone_suspected_is_its_own_action(self, stores):
        user_id = _user(stores)
        key_id = stores.factor.add_key(user_id, _new_key(), label="K", actor=SELF, at=T0)
        stores.factor.revoke_key(
            key_id,
            reason="clone_suspected",
            actor=_actor(user_id),
            at=T0,
            action="sign_count_regression",
        )
        assert stores.factor.events(user_id)[0].action == "sign_count_regression"

    def test_assertions_raise_counter_and_last_use(self, stores):
        user_id = _user(stores)
        key_id = stores.factor.add_key(
            user_id, _new_key(sign_count=3), label="K", actor=SELF, at=T0
        )
        stores.factor.record_assertion(key_id, sign_count=9, purpose="login", at=T0 + timedelta(1))
        stores.factor.record_assertion(
            key_id, sign_count=4, purpose="confirm", at=T0 + timedelta(2)
        )
        [key] = stores.factor.keys(user_id)
        assert key.sign_count == 9  # der hoechste gesehene, nicht der juengste
        assert key.last_used_at == T0 + timedelta(2)


class TestChallenges:
    def _add(self, stores, user_id, *, at=T0, purpose="login"):
        return stores.factor.add_challenge(
            purpose=purpose,
            user_id=user_id,
            binding_hash="a" * 64,
            challenge=new_challenge(),
            expires_at=at + timedelta(minutes=5),
            at=at,
        )

    def test_used_exactly_once(self, stores):
        user_id = _user(stores)
        challenge_id = self._add(stores, user_id)
        record = stores.factor.challenge(challenge_id)
        assert record is not None
        assert (record.purpose, record.user_id, record.binding_hash) == ("login", user_id, "a" * 64)
        assert len(record.challenge) == 32
        assert record.expires_at == T0 + timedelta(minutes=5)
        assert not record.used
        assert stores.factor.use_challenge(challenge_id, ok=True, at=T0)
        assert not stores.factor.use_challenge(challenge_id, ok=True, at=T0)
        assert stores.factor.challenge(challenge_id).used

    def test_unknown(self, stores):
        assert stores.factor.challenge(999_999) is None
        assert not stores.factor.use_challenge(999_999, ok=False, at=T0)

    def test_count_for_the_limit(self, stores):
        anna, bert = _user(stores, "anna"), _user(stores, "bert")
        self._add(stores, anna, at=T0 - timedelta(hours=2))
        self._add(stores, anna, at=T0, purpose="register")
        self._add(stores, anna, at=T0 + timedelta(minutes=1), purpose="confirm")
        self._add(stores, bert, at=T0)
        assert stores.factor.count_challenges(anna, since=T0 - timedelta(hours=1)) == 2
        self._add(stores, anna, at=T0)
        # D11.2: Die Grenze zaehlt nur Registrieren und Bestaetigen
        since = T0 - timedelta(hours=1)
        assert stores.factor.count_challenges(anna, since=since) == 3
        assert stores.factor.count_challenges(anna, since=since, purposes=("register",)) == 1
        both = ("register", "confirm")
        assert stores.factor.count_challenges(anna, since=since, purposes=both) == 2


class TestRecoveryCodes:
    def test_use_once(self, stores):
        user_id = _user(stores)
        hashes = [recovery_code_hash(c) for c in new_recovery_codes()]
        stores.factor.replace_recovery_codes(user_id, hashes, actor=_actor(user_id), at=T0)
        assert stores.factor.recovery_codes_left(user_id) == 10
        assert stores.factor.use_recovery_code(user_id, hashes[3], at=T0)
        assert not stores.factor.use_recovery_code(user_id, hashes[3], at=T0)
        assert stores.factor.recovery_codes_left(user_id) == 9
        assert [e.action for e in stores.factor.events(user_id)] == [
            "recovery_code_used",
            "recovery_codes_created",
        ]

    def test_usable_uses_nothing(self, stores):
        anna, bert = _user(stores, "anna"), _user(stores, "bert")
        hashes = [recovery_code_hash(c) for c in new_recovery_codes()]
        assert not stores.factor.recovery_code_usable(anna, hashes[0])
        stores.factor.replace_recovery_codes(anna, hashes, actor=_actor(anna), at=T0)
        assert stores.factor.recovery_code_usable(anna, hashes[0])
        assert stores.factor.recovery_code_usable(anna, hashes[0])
        assert not stores.factor.recovery_code_usable(bert, hashes[0])
        assert stores.factor.recovery_codes_left(anna) == 10
        stores.factor.use_recovery_code(anna, hashes[0], at=T0)
        assert not stores.factor.recovery_code_usable(anna, hashes[0])
        stores.factor.replace_recovery_codes(
            anna, [recovery_code_hash(c) for c in new_recovery_codes()], actor=_actor(anna), at=T0
        )
        assert not stores.factor.recovery_code_usable(anna, hashes[1])

    def test_without_set(self, stores):
        user_id = _user(stores)
        assert stores.factor.recovery_codes_left(user_id) == 0
        assert not stores.factor.use_recovery_code(user_id, "0" * 64, at=T0)

    def test_new_set_ends_the_old(self, stores):
        user_id = _user(stores)
        old = [recovery_code_hash(c) for c in new_recovery_codes()]
        new = [recovery_code_hash(c) for c in new_recovery_codes()]
        stores.factor.replace_recovery_codes(user_id, old, actor=SELF, at=T0)
        stores.factor.use_recovery_code(user_id, old[0], at=T0)
        stores.factor.replace_recovery_codes(user_id, new, actor=SELF, at=T0 + timedelta(1))
        assert stores.factor.recovery_codes_left(user_id) == 10
        assert not stores.factor.use_recovery_code(user_id, old[1], at=T0)
        assert stores.factor.use_recovery_code(user_id, new[1], at=T0)

    def test_code_hash_only_once(self, stores):
        anna, bert = _user(stores, "anna"), _user(stores, "bert")
        hashes = [recovery_code_hash(c) for c in new_recovery_codes()]
        stores.factor.replace_recovery_codes(anna, hashes, actor=SELF, at=T0)
        with pytest.raises(CodeExists):
            stores.factor.replace_recovery_codes(bert, hashes, actor=SELF, at=T0)
        assert stores.factor.recovery_codes_left(bert) == 0

    def test_code_of_another_account(self, stores):
        anna, bert = _user(stores, "anna"), _user(stores, "bert")
        hashes = [recovery_code_hash(c) for c in new_recovery_codes()]
        stores.factor.replace_recovery_codes(anna, hashes, actor=SELF, at=T0)
        assert not stores.factor.use_recovery_code(bert, hashes[0], at=T0)
        assert stores.factor.recovery_codes_left(anna) == 10


class TestVerification:
    def test_latest_counts(self, stores):
        user_id = _user(stores)
        key_id = stores.factor.add_key(user_id, _new_key(), label="K", actor=SELF, at=T0)
        id_hash = _session(stores, user_id, "s" * 64)
        assert stores.factor.last_verification(id_hash) is None
        stores.factor.add_verification(id_hash, method="password", key_id=None, at=T0)
        stores.factor.add_verification(
            id_hash, method="webauthn", key_id=key_id, at=T0 + timedelta(1)
        )
        last = stores.factor.last_verification(id_hash)
        assert last is not None
        assert (last.method, last.key_id, last.at) == ("webauthn", key_id, T0 + timedelta(1))

    def test_the_first_names_the_login(self, stores):
        """D11.2: Wie eine Sitzung begann, zeigt die Liste der Sitzungen; spaetere Bestaetigungen
        aendern das nicht."""
        user_id = _user(stores)
        key_id = stores.factor.add_key(user_id, _new_key(), label="K", actor=SELF, at=T0)
        first, second, plain = "a" * 64, "b" * 64, "c" * 64
        for id_hash in (first, second, plain):
            _session(stores, user_id, id_hash)
        stores.factor.add_verification(first, method="recovery_code", key_id=None, at=T0)
        stores.factor.add_verification(
            first, method="webauthn", key_id=key_id, at=T0 + timedelta(1)
        )
        stores.factor.add_verification(second, method="password", key_id=None, at=T0)
        assert stores.factor.session_methods([first, second, plain]) == {
            first: "recovery_code",
            second: "password",
        }
        assert stores.factor.session_methods([]) == {}


class TestEvents:
    def test_actor_and_order(self, stores):
        user_id = _user(stores)
        admin = _user(stores, "admin", role="admin")
        stores.factor.record_event(
            user_id, action="reset", key_id=None, actor=EventActor("admin", admin), at=T0
        )
        stores.factor.record_event(
            user_id,
            action="reset",
            key_id=None,
            actor=EventActor("cli", None, "dennis"),
            at=T0 + timedelta(1),
        )
        cli, ui = stores.factor.events(user_id)
        assert (cli.via, cli.actor_user_id, cli.actor_name) == ("cli", None, "dennis")
        assert (ui.via, ui.actor_user_id, ui.actor_name) == ("admin", admin, None)
        assert stores.factor.events(user_id, limit=1) == [cli]
        assert stores.factor.events(admin) == []


class TestReset:
    def test_everything_ends(self, stores):
        user_id = _user(stores, role="admin")
        other = _user(stores, "bert")
        admin = _user(stores, "chef", role="admin")
        for n in (1, 2):
            stores.factor.add_key(user_id, _new_key(n), label=f"K{n}", actor=SELF, at=T0)
        stores.factor.add_key(other, _new_key(3), label="B", actor=SELF, at=T0)
        hashes = [recovery_code_hash(c) for c in new_recovery_codes()]
        stores.factor.replace_recovery_codes(user_id, hashes, actor=SELF, at=T0)
        sessions = {_session(stores, user_id, "a" * 64), _session(stores, user_id, "b" * 64)}
        _session(stores, other, "c" * 64)

        result = stores.factor.reset(user_id, actor=EventActor("admin", admin), at=T0)

        assert result.keys_revoked == 2
        assert result.codes_revoked
        assert set(result.sessions) == sessions
        assert stores.factor.keys(user_id) == []
        assert stores.factor.recovery_codes_left(user_id) == 0
        assert all(stores.identity.find_session(s).revoked for s in sessions)
        assert not stores.identity.find_session("c" * 64).revoked
        assert len(stores.factor.keys(other)) == 1
        event = stores.factor.events(user_id)[0]
        assert (event.action, event.via, event.actor_user_id) == ("reset", "admin", admin)

    def test_without_anything(self, stores):
        user_id = _user(stores)
        result = stores.factor.reset(user_id, actor=EventActor("cli", None, "dennis"), at=T0)
        assert (result.keys_revoked, result.codes_revoked, result.sessions) == (0, False, [])
        assert stores.factor.events(user_id)[0].action == "reset"


class TestExport:
    def test_without_secrets(self, stores):
        user_id = _user(stores)
        key_id = stores.factor.add_key(user_id, _new_key(), label="YubiKey", actor=SELF, at=T0)
        stores.factor.record_assertion(key_id, sign_count=2, purpose="login", at=T0)
        hashes = [recovery_code_hash(c) for c in new_recovery_codes()]
        stores.factor.replace_recovery_codes(user_id, hashes, actor=SELF, at=T0)
        stores.factor.use_recovery_code(user_id, hashes[0], at=T0)

        exported = stores.factor.export(user_id)

        [key] = exported["second_factor_keys"]
        assert key["label"] == "YubiKey"
        assert key["last_used_at"] == T0
        assert not key["revoked"]
        assert exported["recovery_codes"] == [{"left": 9}]
        assert [e["action"] for e in exported["second_factor_events"]] == [
            "key_added",
            "recovery_codes_created",
            "recovery_code_used",
        ]
        text = repr(exported)
        assert "credential_id" not in text
        assert "public_key" not in text
        assert all(h not in text for h in hashes)
