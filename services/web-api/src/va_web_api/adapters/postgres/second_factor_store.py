"""``SecondFactorStore`` in Postgres (D11.1): Schema ``identity``, Rolle ``va_identity``.

Nur ``INSERT`` und ``SELECT``. Was genau einmal geschehen darf (Challenge verbrauchen, Code
benutzen, Widerruf), ist eine Zeile mit dem Benutzten als Primaerschluessel und
``ON CONFLICT DO NOTHING``: Von zwei gleichzeitigen Anfragen gewinnt genau eine. Aenderungen an
den Schluesseln und Codes eines Kontos laufen unter einer Transaktionssperre je Konto
(``pg_advisory_xact_lock``), damit Grenze und „letzter Schluessel“ auch bei gleichzeitigen
Anfragen stimmen.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from sqlalchemy import insert, text
from sqlalchemy.exc import IntegrityError

from ...identity.second_factor import MAX_ACTIVE_KEYS
from ...identity.second_factor_ports import (
    ChallengeRecord,
    CodeExists,
    CredentialExists,
    EventActor,
    LastKey,
    ResetResult,
    SecondFactorEventRecord,
    TooManyKeys,
    UnknownKey,
    Verification,
    WebAuthnKey,
)
from .identity_models import (
    RecoveryCode,
    RecoveryCodeSet,
    SecondFactorEvent,
    SessionVerification,
    WebAuthnAssertion,
    WebAuthnChallenge,
    WebAuthnCredential,
    WebAuthnCredentialLabel,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from sqlalchemy import Connection, Engine, Row

    from ...identity.second_factor_ports import NewKey

# Namensraum der Transaktionssperre (pg_advisory_xact_lock(int, int)), je Konto ein Schluessel;
# eigener Wert neben denen von portfolio (0x5641_0D..) und depot-gateway (0x5641_D9..)
_LOCK_SPACE = 0x5641_2FA1

_KEYS = """
SELECT k.id, k.user_id, k.credential_id, k.public_key, k.algorithm, k.transports, k.aaguid,
       k.created_at,
       (SELECT label FROM identity.webauthn_credential_label l
        WHERE l.key_id = k.id ORDER BY l.id DESC LIMIT 1) AS label,
       GREATEST(k.sign_count, COALESCE((SELECT max(a.sign_count)
                                        FROM identity.webauthn_assertion a
                                        WHERE a.key_id = k.id), 0)) AS sign_count,
       (SELECT max(a.at) FROM identity.webauthn_assertion a WHERE a.key_id = k.id) AS last_used_at,
       EXISTS (SELECT 1 FROM identity.webauthn_credential_revocation r
               WHERE r.key_id = k.id) AS revoked
FROM identity.webauthn_credential k
"""

_ACTIVE_SET = """
SELECT s.id FROM identity.recovery_code_set s
WHERE s.user_id = :user_id
  AND NOT EXISTS (SELECT 1 FROM identity.recovery_code_set_revocation r WHERE r.set_id = s.id)
ORDER BY s.id DESC LIMIT 1
"""

_REVOKE_SET = f"""
INSERT INTO identity.recovery_code_set_revocation (set_id, reason, at)
SELECT id, :reason, :at FROM ({_ACTIVE_SET}) active
ON CONFLICT (set_id) DO NOTHING
RETURNING set_id
"""

_REVOKE_KEY = """
INSERT INTO identity.webauthn_credential_revocation (key_id, reason, by_user_id, at)
VALUES (:key_id, :reason, :by_user_id, :at)
ON CONFLICT (key_id) DO NOTHING
RETURNING key_id
"""

_ACTIVE_KEYS = """
SELECT k.id FROM identity.webauthn_credential k
WHERE k.user_id = :user_id
  AND NOT EXISTS (SELECT 1 FROM identity.webauthn_credential_revocation r WHERE r.key_id = k.id)
ORDER BY k.id
"""

_USE_CODE = f"""
INSERT INTO identity.recovery_code_used (code_id, at)
SELECT c.id, :at FROM identity.recovery_code c
WHERE c.code_hash = :code_hash AND c.set_id = ({_ACTIVE_SET})
ON CONFLICT (code_id) DO NOTHING
RETURNING code_id
"""

_CODE_USABLE = f"""
SELECT 1 FROM identity.recovery_code c
WHERE c.code_hash = :code_hash AND c.set_id = ({_ACTIVE_SET})
  AND NOT EXISTS (SELECT 1 FROM identity.recovery_code_used u WHERE u.code_id = c.id)
"""

_CODES_LEFT = f"""
SELECT count(*) FROM identity.recovery_code c
WHERE c.set_id = ({_ACTIVE_SET})
  AND NOT EXISTS (SELECT 1 FROM identity.recovery_code_used u WHERE u.code_id = c.id)
"""

_REVOKE_SESSIONS = """
INSERT INTO identity.session_revocation (id_hash, reason, at)
SELECT s.id_hash, 'second_factor', :at FROM identity.session s WHERE s.user_id = :user_id
ON CONFLICT (id_hash) DO NOTHING
RETURNING id_hash
"""

_EVENTS = """
SELECT id, user_id, action, key_id, actor_user_id, actor_name, via, at
FROM identity.second_factor_event WHERE user_id = :user_id ORDER BY id DESC LIMIT :limit
"""

# Export (MFA-10): ohne oeffentliche Schluessel, Credential-IDs, Hashes und Challenges
_EXPORT = {
    "second_factor_keys": f"""
        SELECT label, algorithm, aaguid, transports, created_at, last_used_at, revoked
        FROM ({_KEYS} WHERE k.user_id = :user_id) keys ORDER BY id""",
    "second_factor_events": """
        SELECT action, via, actor_user_id, actor_name, at
        FROM identity.second_factor_event WHERE user_id = :user_id ORDER BY id""",
    "recovery_codes": f"SELECT ({_CODES_LEFT}) AS left",
}


def _key(row: Row) -> WebAuthnKey:
    return WebAuthnKey(
        id=row.id,
        user_id=row.user_id,
        credential_id=bytes(row.credential_id),
        public_key=bytes(row.public_key),
        algorithm=row.algorithm,
        transports=tuple(row.transports),
        aaguid=row.aaguid,
        label=row.label,
        created_at=row.created_at,
        sign_count=row.sign_count,
        last_used_at=row.last_used_at,
        revoked=row.revoked,
    )


def _constraint(exc: IntegrityError) -> str | None:
    diag = getattr(exc.orig, "diag", None)
    return getattr(diag, "constraint_name", None)


def _lock(conn: Connection, user_id: int) -> None:
    conn.execute(
        text("SELECT pg_advisory_xact_lock(CAST(:space AS integer), CAST(:key AS integer))"),
        {"space": _LOCK_SPACE, "key": user_id % 2**31},
    )


def _event(
    conn: Connection,
    user_id: int,
    *,
    action: str,
    key_id: int | None,
    actor: EventActor,
    at: datetime,
) -> None:
    conn.execute(
        insert(SecondFactorEvent).values(
            user_id=user_id,
            action=action,
            key_id=key_id,
            actor_user_id=actor.user_id,
            actor_name=actor.name,
            via=actor.via,
            at=at,
        )
    )


class PostgresSecondFactorStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    # --- Schluessel ---

    def user_handle(self, user_id: int, *, create: bytes | None, at: datetime) -> bytes | None:
        with self._engine.begin() as conn:
            if create is not None:
                conn.execute(
                    text(
                        "INSERT INTO identity.webauthn_user (user_id, handle, created_at)"
                        " VALUES (:user_id, :handle, :at) ON CONFLICT (user_id) DO NOTHING"
                    ),
                    {"user_id": user_id, "handle": create, "at": at},
                )
            found = conn.execute(
                text("SELECT handle FROM identity.webauthn_user WHERE user_id = :user_id"),
                {"user_id": user_id},
            ).scalar()
        return None if found is None else bytes(found)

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
        try:
            with self._engine.begin() as conn:
                _lock(conn, user_id)
                active = conn.execute(text(_ACTIVE_KEYS), {"user_id": user_id}).all()
                if len(active) >= max_active:
                    raise TooManyKeys
                key_id = conn.execute(
                    insert(WebAuthnCredential)
                    .values(
                        user_id=user_id,
                        credential_id=key.credential_id,
                        public_key=key.public_key,
                        algorithm=key.algorithm,
                        sign_count=key.sign_count,
                        aaguid=key.aaguid,
                        transports=list(key.transports),
                        created_at=at,
                    )
                    .returning(WebAuthnCredential.id)
                ).scalar_one()
                conn.execute(
                    insert(WebAuthnCredentialLabel).values(key_id=key_id, label=label, at=at)
                )
                _event(conn, user_id, action="key_added", key_id=key_id, actor=actor, at=at)
        except IntegrityError as exc:
            if _constraint(exc) == "uq_webauthn_credential_credential_id":
                raise CredentialExists from None
            raise
        return key_id

    def keys(self, user_id: int, *, include_revoked: bool = False) -> list[WebAuthnKey]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                text(f"{_KEYS} WHERE k.user_id = :user_id ORDER BY k.id"), {"user_id": user_id}
            ).all()
        return [_key(row) for row in rows if include_revoked or not row.revoked]

    def find_key(self, credential_id: bytes) -> WebAuthnKey | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                text(f"{_KEYS} WHERE k.credential_id = :credential_id"),
                {"credential_id": credential_id},
            ).one_or_none()
        return None if row is None else _key(row)

    def _owner(self, conn: Connection, key_id: int) -> int:
        owner = conn.execute(
            text("SELECT user_id FROM identity.webauthn_credential WHERE id = :id"), {"id": key_id}
        ).scalar()
        if owner is None:
            raise UnknownKey
        return owner

    def rename_key(self, key_id: int, label: str, *, actor: EventActor, at: datetime) -> None:
        with self._engine.begin() as conn:
            user_id = self._owner(conn, key_id)
            conn.execute(insert(WebAuthnCredentialLabel).values(key_id=key_id, label=label, at=at))
            _event(conn, user_id, action="key_renamed", key_id=key_id, actor=actor, at=at)

    def revoke_key(
        self,
        key_id: int,
        *,
        reason: str,
        actor: EventActor,
        at: datetime,
        action: str,
        keep_last: bool = False,
    ) -> bool:
        with self._engine.begin() as conn:
            user_id = self._owner(conn, key_id)
            _lock(conn, user_id)
            if keep_last:
                active = [r.id for r in conn.execute(text(_ACTIVE_KEYS), {"user_id": user_id})]
                if active == [key_id]:
                    raise LastKey(key_id)
            revoked = conn.execute(
                text(_REVOKE_KEY),
                {"key_id": key_id, "reason": reason, "by_user_id": actor.user_id, "at": at},
            ).first()
            if revoked is None:
                return False
            _event(conn, user_id, action=action, key_id=key_id, actor=actor, at=at)
            if not conn.execute(text(_ACTIVE_KEYS), {"user_id": user_id}).first():
                conn.execute(
                    text(_REVOKE_SET), {"user_id": user_id, "reason": "last_key_removed", "at": at}
                )
        return True

    def record_assertion(self, key_id: int, *, sign_count: int, purpose: str, at: datetime) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                insert(WebAuthnAssertion).values(
                    key_id=key_id, sign_count=sign_count, purpose=purpose, at=at
                )
            )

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
        with self._engine.begin() as conn:
            return conn.execute(
                insert(WebAuthnChallenge)
                .values(
                    purpose=purpose,
                    user_id=user_id,
                    binding_hash=binding_hash,
                    challenge=challenge,
                    expires_at=expires_at,
                    created_at=at,
                )
                .returning(WebAuthnChallenge.id)
            ).scalar_one()

    def challenge(self, challenge_id: int) -> ChallengeRecord | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT c.id, c.purpose, c.user_id, c.binding_hash, c.challenge,"
                    " c.expires_at, c.created_at,"
                    " EXISTS (SELECT 1 FROM identity.webauthn_challenge_used u"
                    "         WHERE u.challenge_id = c.id) AS used"
                    " FROM identity.webauthn_challenge c WHERE c.id = :id"
                ),
                {"id": challenge_id},
            ).one_or_none()
        if row is None:
            return None
        return ChallengeRecord(
            id=row.id,
            purpose=row.purpose,
            user_id=row.user_id,
            binding_hash=row.binding_hash,
            challenge=bytes(row.challenge),
            expires_at=row.expires_at,
            created_at=row.created_at,
            used=row.used,
        )

    def use_challenge(self, challenge_id: int, *, ok: bool, at: datetime) -> bool:
        with self._engine.begin() as conn:
            used = conn.execute(
                text(
                    "INSERT INTO identity.webauthn_challenge_used (challenge_id, ok, at)"
                    " SELECT id, :ok, :at FROM identity.webauthn_challenge WHERE id = :id"
                    " ON CONFLICT (challenge_id) DO NOTHING RETURNING challenge_id"
                ),
                {"id": challenge_id, "ok": ok, "at": at},
            ).first()
        return used is not None

    def count_challenges(
        self, user_id: int, *, since: datetime, purposes: Sequence[str] | None = None
    ) -> int:
        with self._engine.connect() as conn:
            return conn.execute(
                text(
                    "SELECT count(*) FROM identity.webauthn_challenge"
                    " WHERE user_id = :user_id AND created_at >= :since"
                    " AND (CAST(:purposes AS text[]) IS NULL OR purpose = ANY(:purposes))"
                ),
                {
                    "user_id": user_id,
                    "since": since,
                    "purposes": None if purposes is None else list(purposes),
                },
            ).scalar_one()

    # --- Wiederherstellungscodes ---

    def replace_recovery_codes(
        self, user_id: int, code_hashes: Sequence[str], *, actor: EventActor, at: datetime
    ) -> int:
        try:
            with self._engine.begin() as conn:
                _lock(conn, user_id)
                conn.execute(
                    text(_REVOKE_SET), {"user_id": user_id, "reason": "replaced", "at": at}
                )
                set_id = conn.execute(
                    insert(RecoveryCodeSet)
                    .values(user_id=user_id, created_at=at)
                    .returning(RecoveryCodeSet.id)
                ).scalar_one()
                conn.execute(
                    insert(RecoveryCode), [{"set_id": set_id, "code_hash": h} for h in code_hashes]
                )
                _event(
                    conn, user_id, action="recovery_codes_created", key_id=None, actor=actor, at=at
                )
        except IntegrityError as exc:
            if _constraint(exc) == "uq_recovery_code_code_hash":
                raise CodeExists from None
            raise
        return set_id

    def recovery_codes_left(self, user_id: int) -> int:
        with self._engine.connect() as conn:
            return conn.execute(text(_CODES_LEFT), {"user_id": user_id}).scalar_one()

    def recovery_code_usable(self, user_id: int, code_hash: str) -> bool:
        with self._engine.connect() as conn:
            found = conn.execute(
                text(_CODE_USABLE), {"user_id": user_id, "code_hash": code_hash}
            ).first()
        return found is not None

    def use_recovery_code(self, user_id: int, code_hash: str, *, at: datetime) -> bool:
        with self._engine.begin() as conn:
            # Unter der Sperre des Kontos: Ein Code des Satzes, den ein neuer gerade ersetzt, gilt
            # nicht mehr, sobald der neue gespeichert ist
            _lock(conn, user_id)
            used = conn.execute(
                text(_USE_CODE), {"user_id": user_id, "code_hash": code_hash, "at": at}
            ).first()
            if used is None:
                return False
            _event(
                conn,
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
        with self._engine.begin() as conn:
            conn.execute(
                insert(SessionVerification).values(
                    id_hash=id_hash, method=method, key_id=key_id, at=at
                )
            )

    def last_verification(self, id_hash: str) -> Verification | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT method, key_id, at FROM identity.session_verification"
                    " WHERE id_hash = :id_hash ORDER BY id DESC LIMIT 1"
                ),
                {"id_hash": id_hash},
            ).one_or_none()
        return None if row is None else Verification(row.method, row.key_id, row.at)

    def session_methods(self, id_hashes: Sequence[str]) -> dict[str, str]:
        if not id_hashes:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT DISTINCT ON (id_hash) id_hash, method"
                    " FROM identity.session_verification WHERE id_hash = ANY(:hashes)"
                    " ORDER BY id_hash, id"
                ),
                {"hashes": list(id_hashes)},
            ).all()
        return {row.id_hash: row.method for row in rows}

    def record_event(
        self, user_id: int, *, action: str, key_id: int | None, actor: EventActor, at: datetime
    ) -> None:
        with self._engine.begin() as conn:
            _event(conn, user_id, action=action, key_id=key_id, actor=actor, at=at)

    def events(self, user_id: int, *, limit: int = 50) -> list[SecondFactorEventRecord]:
        with self._engine.connect() as conn:
            rows = conn.execute(text(_EVENTS), {"user_id": user_id, "limit": limit}).all()
        return [SecondFactorEventRecord(**row._asdict()) for row in rows]

    def reset(self, user_id: int, *, actor: EventActor, at: datetime) -> ResetResult:
        reason = "cli" if actor.via == "cli" else "admin"
        with self._engine.begin() as conn:
            _lock(conn, user_id)
            keys = 0
            for row in conn.execute(text(_ACTIVE_KEYS), {"user_id": user_id}).all():
                params = {"key_id": row.id, "reason": reason, "by_user_id": actor.user_id, "at": at}
                keys += conn.execute(text(_REVOKE_KEY), params).first() is not None
            codes = conn.execute(
                text(_REVOKE_SET), {"user_id": user_id, "reason": reason, "at": at}
            ).first()
            _event(conn, user_id, action="reset", key_id=None, actor=actor, at=at)
            sessions = conn.execute(text(_REVOKE_SESSIONS), {"user_id": user_id, "at": at}).all()
        return ResetResult(
            keys_revoked=keys,
            codes_revoked=codes is not None,
            sessions=[row.id_hash for row in sessions],
        )

    def export(self, user_id: int) -> dict[str, list[dict[str, Any]]]:
        with self._engine.connect() as conn:
            return {
                section: [
                    dict(row) for row in conn.execute(text(query), {"user_id": user_id}).mappings()
                ]
                for section, query in _EXPORT.items()
            }
