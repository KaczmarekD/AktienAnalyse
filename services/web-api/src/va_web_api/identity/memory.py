"""Speicher fuer Konten und Sitzungen im Prozess (D1.1), fuer Tests.

Er erfuellt dieselben Regeln wie ``PostgresIdentityStore``; das pruefen gemeinsame Tests
(``tests/db/web_api/test_identity_store.py``). Nicht fuer den Betrieb: Nach einem Neustart waeren
alle Konten weg.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from itertools import count
from typing import Any

from va_contracts import Envelope

from .domain import FAILURE_REASONS, UNLOCKED, Failures
from .ports import EmailConfirmationRecord, SessionRecord, UserExists, UserRecord


@dataclass(frozen=True)
class LoginEvent:
    username: str
    user_id: int | None
    ip: str | None
    ok: bool
    reason: str
    at: datetime


@dataclass
class _User:
    id: int
    username: str
    role: str
    display_name: str | None
    email: str | None
    created_at: datetime
    email_confirmed_at: datetime | None = None
    statuses: list[str] = field(default_factory=lambda: ["active"])
    # (Hash, must_change); gueltig ist der juengste Eintrag
    passwords: list[tuple[str, bool]] = field(default_factory=list)


@dataclass
class _Session:
    user_id: int
    created_at: datetime
    expires_at: datetime
    user_agent: str | None
    ip: str | None = None
    seen: list[datetime] = field(default_factory=list)
    revoked: bool = False


@dataclass
class _Confirmation:
    token_hash: str
    user_id: int
    email: str
    expires_at: datetime
    created_at: datetime
    used: bool = False


class MemoryIdentityStore:
    def __init__(self) -> None:
        self._ids = count(1)
        self._users: dict[int, _User] = {}
        self._sessions: dict[str, _Session] = {}
        self._events: list[LoginEvent] = []
        self._confirmations: list[_Confirmation] = []
        self._outbox: list[Envelope[Any]] = []
        self._published = 0

    # Nur fuer Tests: was gespeichert ist
    def session_ids(self) -> set[str]:
        return set(self._sessions)

    def login_events(self) -> list[LoginEvent]:
        return list(self._events)

    def outbox(self) -> list[Envelope[Any]]:
        """Events fuer die Outbox (D1.6), in der Reihenfolge, in der sie kamen."""
        return list(self._outbox)

    def create_user(
        self,
        *,
        username: str,
        role: str,
        password_hash: str,
        display_name: str | None,
        email: str | None,
        at: datetime,
        must_change: bool = False,
    ) -> int:
        if any(u.username == username for u in self._users.values()):
            raise UserExists(username)
        user_id = next(self._ids)
        self._users[user_id] = _User(
            user_id,
            username,
            role,
            display_name,
            email,
            created_at=at,
            passwords=[(password_hash, must_change)],
        )
        return user_id

    def _record(self, user: _User) -> UserRecord:
        password_hash, must_change = user.passwords[-1] if user.passwords else (None, False)
        return UserRecord(
            id=user.id,
            username=user.username,
            role=user.role,
            display_name=user.display_name,
            email=user.email,
            active=user.statuses[-1] == "active",
            password_hash=password_hash,
            must_change=must_change,
            created_at=user.created_at,
            email_confirmed_at=user.email_confirmed_at,
        )

    def find_user(self, username: str) -> UserRecord | None:
        for user in self._users.values():
            if user.username == username:
                return self._record(user)
        return None

    def get_user(self, user_id: int) -> UserRecord | None:
        user = self._users.get(user_id)
        return None if user is None else self._record(user)

    def list_users(self) -> list[UserRecord]:
        return [self._record(user) for _, user in sorted(self._users.items())]

    def set_status(
        self,
        user_id: int,
        status: str,
        *,
        reason: str | None,  # noqa: ARG002 - wie der Postgres-Speicher
        at: datetime,  # noqa: ARG002
    ) -> None:
        self._users[user_id].statuses.append(status)

    def set_password(
        self,
        user_id: int,
        password_hash: str,
        *,
        must_change: bool,
        at: datetime,  # noqa: ARG002 - wie der Postgres-Speicher
    ) -> None:
        self._users[user_id].passwords.append((password_hash, must_change))

    def set_display_name(
        self,
        user_id: int,
        display_name: str | None,
        *,
        at: datetime,  # noqa: ARG002 - wie der Postgres-Speicher
    ) -> None:
        self._users[user_id].display_name = display_name

    def record_login(
        self,
        *,
        username: str,
        user_id: int | None,
        ip: str | None,
        ok: bool,
        reason: str,
        at: datetime,
    ) -> None:
        self._events.append(LoginEvent(username, user_id, ip, ok, reason, at))

    def _failures(
        self, events: list[LoginEvent], *, since: datetime, unlock: bool
    ) -> list[LoginEvent]:
        """Fehlversuche nach dem letzten Erfolg (mit ``unlock`` auch nach dem letzten Aufheben).
        "Seit" nach Reihenfolge, nicht nach Zeit: gleiche Zeitstempel."""
        last = max(
            (i for i, e in enumerate(events) if e.ok or (unlock and e.reason == UNLOCKED)),
            default=-1,
        )
        return [
            e
            for e in events[last + 1 :]
            if not e.ok and e.reason in FAILURE_REASONS and since <= e.at
        ]

    def count_failures(
        self, *, username: str, ip: str | None, since: datetime, now: datetime
    ) -> Failures:
        events = [e for e in self._events if e.at <= now]
        own = [e for e in events if e.username == username]
        by_user = len(self._failures(own, since=since, unlock=True))
        by_ip = (
            0
            if ip is None
            else len(self._failures([e for e in events if e.ip == ip], since=since, unlock=False))
        )
        return Failures(by_user=by_user, by_ip=by_ip)

    def count_session_failures(self, *, username: str, since: datetime, now: datetime) -> int:
        own = [e for e in self._events if e.at <= now and e.username == username]
        return sum(e.ip is None for e in self._failures(own, since=since, unlock=True))

    def failure_times(self, *, username: str, since: datetime, now: datetime) -> list[datetime]:
        own = [e for e in self._events if e.at <= now and e.username == username]
        return [e.at for e in self._failures(own, since=since, unlock=True)]

    def create_session(
        self,
        *,
        id_hash: str,
        user_id: int,
        created_at: datetime,
        expires_at: datetime,
        user_agent: str | None,
        ip: str | None,
    ) -> None:
        self._sessions[id_hash] = _Session(user_id, created_at, expires_at, user_agent, ip)

    def _session(self, id_hash: str, session: _Session) -> SessionRecord:
        return SessionRecord(
            id_hash=id_hash,
            user_id=session.user_id,
            created_at=session.created_at,
            expires_at=session.expires_at,
            last_seen=max([session.created_at, *session.seen]),
            revoked=session.revoked,
            user_agent=session.user_agent,
            ip=session.ip,
        )

    def find_session(self, id_hash: str) -> SessionRecord | None:
        session = self._sessions.get(id_hash)
        return None if session is None else self._session(id_hash, session)

    def touch_session(self, id_hash: str, *, at: datetime) -> None:
        self._sessions[id_hash].seen.append(at)

    def revoke_session(self, id_hash: str, *, reason: str, at: datetime) -> None:  # noqa: ARG002
        session = self._sessions.get(id_hash)
        if session is not None:
            session.revoked = True

    def list_sessions(self, user_id: int) -> list[SessionRecord]:
        return [
            self._session(id_hash, session)
            for id_hash, session in self._sessions.items()
            if session.user_id == user_id
        ]

    def revoke_sessions(
        self,
        user_id: int,
        *,
        reason: str,  # noqa: ARG002 - wie der Postgres-Speicher
        at: datetime,  # noqa: ARG002
        keep: str | None = None,
    ) -> list[str]:
        revoked = []
        for id_hash, session in self._sessions.items():
            if session.user_id == user_id and not session.revoked and id_hash != keep:
                session.revoked = True
                revoked.append(id_hash)
        return revoked

    # --- D1.6 ---

    def add_email_confirmation(
        self,
        user_id: int,
        *,
        email: str,
        token_hash: str,
        expires_at: datetime,
        at: datetime,
        envelope: Envelope[Any] | None,
    ) -> None:
        self._confirmations.append(_Confirmation(token_hash, user_id, email, expires_at, at))
        if envelope is not None:
            self._outbox.append(envelope)

    def _confirmation(self, token_hash: str) -> _Confirmation | None:
        return next((c for c in self._confirmations if c.token_hash == token_hash), None)

    def find_email_confirmation(self, token_hash: str) -> EmailConfirmationRecord | None:
        found = self._confirmation(token_hash)
        if found is None:
            return None
        newest = [c for c in self._confirmations if c.user_id == found.user_id][-1]
        return EmailConfirmationRecord(
            user_id=found.user_id,
            email=found.email,
            expires_at=found.expires_at,
            created_at=found.created_at,
            used=found.used,
            latest=newest is found,
        )

    def count_email_confirmations(self, user_id: int, *, since: datetime) -> int:
        return sum(1 for c in self._confirmations if c.user_id == user_id and c.created_at >= since)

    def confirm_email(self, token_hash: str, *, at: datetime) -> bool:
        found = self._confirmation(token_hash)
        if found is None or found.used:
            return False
        found.used = True
        self._users[found.user_id].email = found.email
        self._users[found.user_id].email_confirmed_at = at
        return True

    def pending_email(self, user_id: int, *, now: datetime) -> str | None:
        own = [c for c in self._confirmations if c.user_id == user_id]
        if not own or own[-1].used or own[-1].expires_at <= now:
            return None
        return own[-1].email

    def export(self, user_id: int) -> dict[str, list[dict[str, Any]]]:
        user = self._users[user_id]
        return {
            "account": [
                {
                    "id": user.id,
                    "username": user.username,
                    "role": user.role,
                    "created_at": user.created_at,
                }
            ],
            "profiles": [{"display_name": user.display_name, "email": user.email}],
            "statuses": [{"status": status} for status in user.statuses],
            "credentials": [{"must_change": must} for _, must in user.passwords],
            "sessions": [
                {
                    "created_at": s.created_at,
                    "expires_at": s.expires_at,
                    "user_agent": s.user_agent,
                    "revoked": s.revoked,
                }
                for s in self._sessions.values()
                if s.user_id == user_id
            ],
            "logins": [
                {"username": e.username, "ip": e.ip, "ok": e.ok, "reason": e.reason, "at": e.at}
                for e in self._events
                if e.user_id == user_id or e.username == user.username
            ],
            "email_confirmations": [
                {
                    "email": c.email,
                    "created_at": c.created_at,
                    "expires_at": c.expires_at,
                    "used": c.used,
                }
                for c in self._confirmations
                if c.user_id == user_id
            ],
        }

    def publish_pending(self, publish: Callable[[Envelope[Any]], None]) -> int:
        sent = 0
        while self._published < len(self._outbox):
            publish(self._outbox[self._published])
            self._published += 1
            sent += 1
        return sent
