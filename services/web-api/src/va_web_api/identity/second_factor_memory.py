"""``SecondFactorStore`` im Prozess (D11.1), fuer Tests.

Er erfuellt dieselben Regeln wie ``PostgresSecondFactorStore``; das pruefen gemeinsame Tests
(``tests/db/web_api/test_second_factor_store.py``). Sitzungen kennt er ueber den
``MemoryIdentityStore``, mit dem er gebaut wird (Reset und Bestaetigungen).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import count
from typing import TYPE_CHECKING, Any

from .second_factor import MAX_ACTIVE_KEYS
from .second_factor_ports import (
    ChallengeRecord,
    CodeExists,
    CredentialExists,
    EventActor,
    LastKey,
    NewKey,
    ResetResult,
    SecondFactorEventRecord,
    TooManyKeys,
    UnknownKey,
    Verification,
    WebAuthnKey,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from .memory import MemoryIdentityStore


@dataclass
class _Key:
    id: int
    user_id: int
    key: NewKey
    created_at: datetime
    labels: list[str] = field(default_factory=list)
    assertions: list[tuple[int, datetime]] = field(default_factory=list)
    revoked: bool = False


@dataclass
class _CodeSet:
    id: int
    user_id: int
    hashes: dict[str, bool]  # Hash -> benutzt
    revoked: bool = False


@dataclass
class _Challenge:
    record: ChallengeRecord
    used: bool = False


class MemorySecondFactorStore:
    def __init__(self, identity: MemoryIdentityStore) -> None:
        self._identity = identity
        self._ids = count(1)
        self._handles: dict[int, bytes] = {}
        self._keys: list[_Key] = []
        self._challenges: dict[int, _Challenge] = {}
        self._sets: list[_CodeSet] = []
        self._verifications: dict[str, list[Verification]] = {}
        self._events: list[SecondFactorEventRecord] = []

    # --- Schluessel ---

    def user_handle(self, user_id: int, *, create: bytes | None, at: datetime) -> bytes | None:  # noqa: ARG002
        if user_id not in self._handles and create is not None:
            self._handles[user_id] = create
        return self._handles.get(user_id)

    def _record(self, key: _Key) -> WebAuthnKey:
        counts = [key.key.sign_count, *(c for c, _ in key.assertions)]
        return WebAuthnKey(
            id=key.id,
            user_id=key.user_id,
            credential_id=key.key.credential_id,
            public_key=key.key.public_key,
            algorithm=key.key.algorithm,
            transports=key.key.transports,
            aaguid=key.key.aaguid,
            label=key.labels[-1],
            created_at=key.created_at,
            sign_count=max(counts),
            last_used_at=max((at for _, at in key.assertions), default=None),
            revoked=key.revoked,
        )

    def add_key(
        self,
        user_id: int,
        key: NewKey,
        *,
        label: str,
        actor: EventActor,
        at: datetime,
        max_active: int = MAX_ACTIVE_KEYS,
    ) -> int:
        if any(k.key.credential_id == key.credential_id for k in self._keys):
            raise CredentialExists
        if len(self.keys(user_id)) >= max_active:
            raise TooManyKeys
        stored = _Key(id=next(self._ids), user_id=user_id, key=key, created_at=at, labels=[label])
        self._keys.append(stored)
        self.record_event(user_id, action="key_added", key_id=stored.id, actor=actor, at=at)
        return stored.id

    def keys(self, user_id: int, *, include_revoked: bool = False) -> list[WebAuthnKey]:
        return [
            self._record(k)
            for k in self._keys
            if k.user_id == user_id and (include_revoked or not k.revoked)
        ]

    def find_key(self, credential_id: bytes) -> WebAuthnKey | None:
        found = next((k for k in self._keys if k.key.credential_id == credential_id), None)
        return None if found is None else self._record(found)

    def _key(self, key_id: int) -> _Key:
        found = next((k for k in self._keys if k.id == key_id), None)
        if found is None:
            raise UnknownKey
        return found

    def rename_key(self, key_id: int, label: str, *, actor: EventActor, at: datetime) -> None:
        key = self._key(key_id)
        key.labels.append(label)
        self.record_event(key.user_id, action="key_renamed", key_id=key_id, actor=actor, at=at)

    def revoke_key(
        self,
        key_id: int,
        *,
        reason: str,  # noqa: ARG002 - Postgres speichert ihn, hier zaehlt nur der Widerruf
        actor: EventActor,
        at: datetime,
        action: str,
        keep_last: bool = False,
    ) -> bool:
        key = self._key(key_id)
        if key.revoked:
            return False
        if keep_last and [k.id for k in self.keys(key.user_id)] == [key_id]:
            raise LastKey(key_id)
        key.revoked = True
        self.record_event(key.user_id, action=action, key_id=key_id, actor=actor, at=at)
        if not self.keys(key.user_id):
            self._revoke_codes(key.user_id)
        return True

    def record_assertion(self, key_id: int, *, sign_count: int, purpose: str, at: datetime) -> None:  # noqa: ARG002
        self._key(key_id).assertions.append((sign_count, at))

    # --- Challenges ---

    def add_challenge(
        self,
        *,
        purpose: str,
        user_id: int,
        binding_hash: str,
        challenge: bytes,
        expires_at: datetime,
        at: datetime,
    ) -> int:
        challenge_id = next(self._ids)
        self._challenges[challenge_id] = _Challenge(
            ChallengeRecord(
                id=challenge_id,
                purpose=purpose,
                user_id=user_id,
                binding_hash=binding_hash,
                challenge=challenge,
                expires_at=expires_at,
                created_at=at,
                used=False,
            )
        )
        return challenge_id

    def challenge(self, challenge_id: int) -> ChallengeRecord | None:
        found = self._challenges.get(challenge_id)
        if found is None:
            return None
        record = found.record
        return ChallengeRecord(**{**record.__dict__, "used": found.used})

    def use_challenge(self, challenge_id: int, *, ok: bool, at: datetime) -> bool:  # noqa: ARG002
        found = self._challenges.get(challenge_id)
        if found is None or found.used:
            return False
        found.used = True
        return True

    def count_challenges(
        self, user_id: int, *, since: datetime, purposes: Sequence[str] | None = None
    ) -> int:
        return sum(
            1
            for c in self._challenges.values()
            if c.record.user_id == user_id
            and c.record.created_at >= since
            and (purposes is None or c.record.purpose in purposes)
        )

    # --- Wiederherstellungscodes ---

    def _active_set(self, user_id: int) -> _CodeSet | None:
        return next(
            (s for s in reversed(self._sets) if s.user_id == user_id and not s.revoked), None
        )

    def _revoke_codes(self, user_id: int) -> bool:
        active = self._active_set(user_id)
        if active is None:
            return False
        active.revoked = True
        return True

    def replace_recovery_codes(
        self, user_id: int, code_hashes: Sequence[str], *, actor: EventActor, at: datetime
    ) -> int:
        taken = {h for s in self._sets for h in s.hashes}
        if taken & set(code_hashes) or len(set(code_hashes)) != len(code_hashes):
            raise CodeExists
        self._revoke_codes(user_id)
        code_set = _CodeSet(
            id=next(self._ids), user_id=user_id, hashes=dict.fromkeys(code_hashes, False)
        )
        self._sets.append(code_set)
        self.record_event(user_id, action="recovery_codes_created", key_id=None, actor=actor, at=at)
        return code_set.id

    def recovery_codes_left(self, user_id: int) -> int:
        active = self._active_set(user_id)
        return 0 if active is None else sum(1 for used in active.hashes.values() if not used)

    def recovery_code_usable(self, user_id: int, code_hash: str) -> bool:
        active = self._active_set(user_id)
        return active is not None and active.hashes.get(code_hash, True) is False

    def use_recovery_code(self, user_id: int, code_hash: str, *, at: datetime) -> bool:
        active = self._active_set(user_id)
        if active is None or active.hashes.get(code_hash, True):
            return False
        active.hashes[code_hash] = True
        self.record_event(
            user_id,
            action="recovery_code_used",
            key_id=None,
            actor=EventActor("self", user_id),
            at=at,
        )
        return True

    # --- Sitzungen und Protokoll ---

    def add_verification(
        self, id_hash: str, *, method: str, key_id: int | None, at: datetime
    ) -> None:
        self._verifications.setdefault(id_hash, []).append(Verification(method, key_id, at))

    def last_verification(self, id_hash: str) -> Verification | None:
        found = self._verifications.get(id_hash)
        return found[-1] if found else None

    def session_methods(self, id_hashes: Sequence[str]) -> dict[str, str]:
        return {
            h: self._verifications[h][0].method for h in id_hashes if self._verifications.get(h)
        }

    def record_event(
        self, user_id: int, *, action: str, key_id: int | None, actor: EventActor, at: datetime
    ) -> None:
        self._events.append(
            SecondFactorEventRecord(
                id=next(self._ids),
                user_id=user_id,
                action=action,
                key_id=key_id,
                actor_user_id=actor.user_id,
                actor_name=actor.name,
                via=actor.via,
                at=at,
            )
        )

    def events(self, user_id: int, *, limit: int = 50) -> list[SecondFactorEventRecord]:
        return [e for e in reversed(self._events) if e.user_id == user_id][:limit]

    def reset(self, user_id: int, *, actor: EventActor, at: datetime) -> ResetResult:
        keys = [k for k in self._keys if k.user_id == user_id and not k.revoked]
        for key in keys:
            key.revoked = True
        codes = self._revoke_codes(user_id)
        self.record_event(user_id, action="reset", key_id=None, actor=actor, at=at)
        sessions = self._identity.revoke_sessions(user_id, reason="second_factor", at=at)
        return ResetResult(keys_revoked=len(keys), codes_revoked=codes, sessions=sessions)

    def export(self, user_id: int) -> dict[str, list[dict[str, Any]]]:
        return {
            "second_factor_keys": [
                {
                    "label": k.label,
                    "algorithm": k.algorithm,
                    "aaguid": k.aaguid,
                    "transports": list(k.transports),
                    "created_at": k.created_at,
                    "last_used_at": k.last_used_at,
                    "revoked": k.revoked,
                }
                for k in self.keys(user_id, include_revoked=True)
            ],
            "second_factor_events": [
                {
                    "action": e.action,
                    "via": e.via,
                    "actor_user_id": e.actor_user_id,
                    "actor_name": e.actor_name,
                    "at": e.at,
                }
                for e in reversed(self.events(user_id, limit=10_000))
            ],
            "recovery_codes": [{"left": self.recovery_codes_left(user_id)}],
        }
