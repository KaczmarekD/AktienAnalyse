"""Anmeldung, Sitzungen und Konten (D1.1): der Anwendungsfall ueber dem Port ``IdentityStore``.

Regeln aus docs/architecture/depot/nutzer.md:
- Falsches Passwort, unbekannter Name und deaktiviertes Konto sehen von aussen gleich aus. Fuer
  einen unbekannten Namen wird trotzdem ein Hash geprueft, damit die Antwortzeit nichts verraet.
- Ab 5 Fehlversuchen je Konto oder IP ist 15 Minuten gesperrt, auch fuer das richtige Passwort.
- Jeder Versuch steht in ``login_event``, ohne Passwort.

Seit D1.4 (NUT-11, Rollen): Passwort und Anzeigename aendern, Sitzungen sehen und widerrufen,
Konten verwalten. Ein falsches bisheriges Passwort zaehlt wie ein Fehlversuch beim Anmelden. Ein
Admin vergibt Einmal-Passwoerter (``must_change``), am eigenen Konto aber nicht.

Seit D1.6 (NUT-10, NUT-12): Eine neue Mail-Adresse gilt erst nach dem Link aus der Mail
(einmalig, 24 h, nur die juengste Anfrage). Das Event fuer die Mail geht mit der Anfrage in
einer Transaktion in die Outbox. Export aller eigenen Zeilen ohne Hashes.

Seit S04: Ein Admin sieht, bis wann ein Konto gesperrt ist, und hebt die Sperre auf; wird ein
Konto gesperrt, steht eine Warnung im Log (ID und Rolle, ohne Name und Adresse). Seit S09
beendet ein Nutzer einzelne eigene Sitzungen.

Seit D11.2 (ADR-0015): Ein Konto mit Sicherheitsschluessel meldet sich in zwei Schritten an, die
Ablaeufe des zweiten Faktors stehen in ``second_factor_service`` (``SecondFactorFlows``).
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cached_property
from typing import TYPE_CHECKING, Any

from va_contracts import Envelope, new_envelope
from va_contracts.events.v1 import (
    EMAIL_CONFIRMATION_REQUESTED,
    EmailConfirmationRequestedV1,
)

from .domain import (
    EMAIL_CONFIRMATION_LIMIT,
    EMAIL_CONFIRMATION_VALIDITY,
    EMAIL_CONFIRMATION_WINDOW,
    ROLES,
    UNLOCKED,
    LockoutPolicy,
    PasswordHasher,
    SessionPolicy,
    new_session_token,
    normalize_username,
    password_problems,
    session_key,
    token_hash,
    valid_email,
)
from .ports import IdentityStore, SessionRecord, UserRecord
from .second_factor import SecondFactorPolicy
from .second_factor_service import (
    LoginPending,
    SecondFactorFlows,
    SecondFactorSummary,
    SecondFactorUnavailable,
)

if TYPE_CHECKING:
    from .second_factor_ports import SecondFactorStore, WebAuthnVerifier

SOURCE = "va/web-api"
log = logging.getLogger(__name__)


class LoginFailed(Exception):
    """Name, Passwort oder Konto passen nicht; bewusst ohne Angabe, was davon."""


class LoginLocked(Exception):
    """Zu viele Fehlversuche fuer das Konto oder die IP-Adresse."""

    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__(retry_after_seconds)
        self.retry_after_seconds = retry_after_seconds


class WeakPassword(ValueError):
    def __init__(self, problems: list[str]) -> None:
        super().__init__("Passwort: " + "; ".join(problems))
        self.problems = problems


class WrongPassword(Exception):
    """Das bisherige Passwort stimmt nicht (Passwort aendern, D1.4)."""


class UnknownUser(LookupError):
    """Kein Konto mit dieser ID."""


class InvalidEmail(ValueError):
    """Keine gueltige Mail-Adresse (D1.6)."""


class NoLinkBase(Exception):
    """Die Adresse des UI ist unbekannt, der Link fuer die Mail laesst sich nicht bauen."""


class TooManyConfirmations(Exception):
    """Zu viele Bestaetigungsmails in kurzer Zeit (D1.6)."""

    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__(retry_after_seconds)
        self.retry_after_seconds = retry_after_seconds


class InvalidConfirmation(Exception):
    """Link unbekannt, schon benutzt, abgeloest oder abgelaufen; bewusst ohne Angabe, was
    davon (D1.6)."""


class UnknownSession(LookupError):
    """Keine gueltige eigene Sitzung mit dieser Kennung (S09)."""


class OwnAccount(Exception):
    """Ein Admin deaktiviert oder setzt sein eigenes Konto nicht zurueck: Es bliebe sonst
    womoeglich kein Admin uebrig, der sich anmelden kann."""


@dataclass(frozen=True)
class User:
    id: int
    username: str
    role: str
    display_name: str | None
    email: str | None
    must_change_password: bool = False  # D1.4: Einmal-Passwort, vor allem anderen zu ersetzen
    email_confirmed_at: datetime | None = None  # F28: per Link bestaetigt
    # D11.2 (MFA-03): Pflicht fuer die Rolle; ohne aktiven Schluessel „Einrichtung noetig“
    second_factor_required: bool = False
    must_enroll_second_factor: bool = False

    @classmethod
    def of(cls, record: UserRecord, *, required: bool = False, must_enroll: bool = False) -> User:
        return cls(
            record.id,
            record.username,
            record.role,
            record.display_name,
            record.email,
            must_change_password=record.must_change,
            email_confirmed_at=record.email_confirmed_at,
            second_factor_required=required,
            must_enroll_second_factor=must_enroll,
        )


@dataclass(frozen=True)
class Account:
    """Ein Konto, wie es ein Admin sieht (D1.4), ohne Passwort-Hash."""

    id: int
    username: str
    role: str
    display_name: str | None
    email: str | None
    active: bool
    must_change_password: bool
    created_at: datetime | None
    locked_until: datetime | None = None  # S04: nach zu vielen Fehlversuchen gesperrt bis
    second_factor: SecondFactorSummary | None = None  # D11.3: ohne Speicher des zweiten Faktors

    @classmethod
    def of(
        cls,
        record: UserRecord,
        *,
        locked_until: datetime | None = None,
        second_factor: SecondFactorSummary | None = None,
    ) -> Account:
        return cls(
            record.id,
            record.username,
            record.role,
            record.display_name,
            record.email,
            record.active,
            record.must_change,
            record.created_at,
            locked_until,
            second_factor,
        )


@dataclass(frozen=True)
class ActiveSession:
    """Eine gueltige Sitzung des eigenen Kontos (D1.4), ohne ihre ID; ``key`` nennt sie zum
    Beenden (S09, ``session_key``)."""

    created_at: datetime
    last_seen: datetime
    expires_at: datetime
    user_agent: str | None
    current: bool
    key: str = ""
    ip: str | None = None
    method: str | None = None  # D11.2: password, webauthn oder recovery_code


# D1.2, Uebergang bis D1.4/D1.5 (WEB_API_AUTH_REQUIRED=false): wie unter ADR-0007 darf jeder im
# LAN alles, als waere ein Admin angemeldet. ID 0 gehoert keinem echten Konto.
LAN_USER = User(id=0, username="lan", role="admin", display_name=None, email=None)


@dataclass(frozen=True)
class LoginResult:
    token: str  # nur fuer das Cookie, gespeichert wird sein Hash
    user: User
    expires_at: datetime


HASH_SLOTS = 2


def _utcnow() -> datetime:
    return datetime.now(UTC)


class IdentityService(SecondFactorFlows):
    def __init__(
        self,
        store: IdentityStore,
        *,
        hasher: PasswordHasher | None = None,
        sessions: SessionPolicy | None = None,
        lockout: LockoutPolicy | None = None,
        clock: Callable[[], datetime] = _utcnow,
        second_factor: SecondFactorStore | None = None,
        verifier: WebAuthnVerifier | None = None,
        second_factor_policy: SecondFactorPolicy | None = None,
    ) -> None:
        """``second_factor`` und ``verifier`` (D11.2): ohne Speicher kein zweiter Faktor, ohne
        Pruefung (keine RP-ID) melden sich Konten mit Schluessel nicht an (MFA-09)."""
        self._store = store
        self._second = second_factor
        self._verifier = verifier
        self.second_factor_policy = second_factor_policy or SecondFactorPolicy()
        self._hasher = hasher or PasswordHasher()
        self.sessions = sessions or SessionPolicy()
        self.lockout = lockout or LockoutPolicy()
        self._clock = clock
        # Ein scrypt-Hash belegt 128 MiB: hoechstens zwei zugleich, egal wie viele Anfragen kommen
        self._hash_slots = threading.BoundedSemaphore(HASH_SLOTS)

    def now(self) -> datetime:
        return self._clock()

    @cached_property
    def _dummy_hash(self) -> str:
        """Hash fuer unbekannte Namen: dieselbe Rechenzeit wie bei einem echten Konto."""
        return self._hash(new_session_token())

    def _hash(self, password: str) -> str:
        with self._hash_slots:
            return self._hasher.hash(password)

    def _verify(self, password: str, encoded: str) -> bool:
        with self._hash_slots:
            return self._hasher.verify(password, encoded)

    def create_user(
        self,
        username: str,
        password: str,
        *,
        role: str = "user",
        display_name: str | None = None,
        email: str | None = None,
        must_change: bool = False,
    ) -> User:
        """Wirft ``InvalidUsername``, ``WeakPassword``, ``UserExists`` oder ``ValueError``.

        ``must_change``: ein Einmal-Passwort, das der Nutzer vor allem anderen ersetzt (D1.4).
        """
        name = normalize_username(username)
        if role not in ROLES:
            msg = f"Rolle {role!r} gibt es nicht ({', '.join(ROLES)})"
            raise ValueError(msg)
        problems = password_problems(password, username=name)
        if problems:
            raise WeakPassword(problems)
        email = email.strip() if email else None
        display = display_name.strip() if display_name else None
        if email is not None and not valid_email(email):
            msg = f"Keine gueltige Mail-Adresse: {email!r}"
            raise ValueError(msg)
        user_id = self._store.create_user(
            username=name,
            role=role,
            password_hash=self._hash(password),
            display_name=display,
            email=email,
            at=self.now(),
            must_change=must_change,
        )
        return User(user_id, name, role, display, email, must_change_password=must_change)

    def _ensure_not_locked(self, name: str, ip: str | None, now: datetime) -> None:
        failures = self._store.count_failures(
            username=name, ip=ip, since=self.lockout.since(now), now=now
        )
        if self.lockout.is_locked(failures):
            self._log(name, None, ip, "locked", now)
            raise LoginLocked(int(self.lockout.window.total_seconds()))

    def _ensure_session_not_locked(self, name: str, now: datetime) -> None:
        """Wie ``_ensure_not_locked``, zaehlt aber nur Fehlversuche aus Sitzungen des Kontos
        (MFA-16): Anmeldeversuche Fremder sperren die Nutzerverwaltung nicht."""
        count = self._store.count_session_failures(
            username=name, since=self.lockout.since(now), now=now
        )
        if count >= self.lockout.max_failures:
            self._log(name, None, None, "locked", now)
            raise LoginLocked(int(self.lockout.window.total_seconds()))

    def login(
        self, username: str, password: str, *, ip: str | None, user_agent: str | None = None
    ) -> LoginResult | LoginPending:
        """Erster Schritt; mit aktivem Schluessel ``LoginPending`` statt einer Sitzung (MFA-02).

        Wirft ``LoginLocked``, ``LoginFailed`` oder ``SecondFactorUnavailable`` (Konto mit
        Schluessel, aber keine RP-ID: nie ohne zweiten Faktor, MFA-09).
        """
        now = self.now()
        name = username.strip().lower()
        self._ensure_not_locked(name, ip, now)
        record = self._store.find_user(name)
        if record is None or record.password_hash is None:
            self._verify(password, self._dummy_hash)
            self._log(name, None, ip, "unknown_user", now)
            raise LoginFailed
        if not self._verify(password, record.password_hash):
            self._log(name, record.id, ip, "wrong_password", now)
            self._warn_if_locked(record, now)
            raise LoginFailed
        if not record.active:
            self._log(name, record.id, ip, "disabled", now)
            raise LoginFailed
        keys = self.active_keys(record.id)
        if keys:
            if self._verifier is None:
                self._log(name, record.id, ip, "second_factor_pending", now)
                raise SecondFactorUnavailable
            return self._start_second_step(record, keys, ip=ip, now=now)
        return self._open_session(record, ip=ip, user_agent=user_agent, now=now, method="password")

    def _open_session(
        self,
        record: UserRecord,
        *,
        ip: str | None,
        user_agent: str | None,
        now: datetime,
        method: str,
        key_id: int | None = None,
    ) -> LoginResult:
        """Die Sitzung nach vollstaendiger Anmeldung; ``method`` gilt als ihre erste
        Bestaetigung (D11.2)."""
        token = new_session_token()
        expires_at = self.sessions.expires_at(now)
        id_hash = token_hash(token)
        self._store.create_session(
            id_hash=id_hash,
            user_id=record.id,
            created_at=now,
            expires_at=expires_at,
            user_agent=(user_agent or "")[:300] or None,
            ip=ip,
        )
        if self._second is not None:
            self._second.add_verification(id_hash, method=method, key_id=key_id, at=now)
        self._log(record.username, record.id, ip, "ok", now)
        return LoginResult(token=token, user=self._user(record), expires_at=expires_at)

    def _user(self, record: UserRecord) -> User:
        """Das Konto mit Pflicht und „Einrichtung noetig“ (MFA-03)."""
        required = self.second_factor_policy.required(record.role)
        return User.of(
            record,
            required=required,
            must_enroll=required and not self.active_keys(record.id),
        )

    def authenticate(self, token: str | None, *, touch: bool = True) -> User | None:
        """Der Nutzer einer gueltigen Sitzung, sonst ``None``.

        Mit ``touch`` (Anfragen) verlaengert sie die Inaktivitaetsfrist. Die Pruefung offener
        WebSockets (D1.3) laeuft ohne: Ein offener Tab ist keine Aktivitaet.
        """
        if not token:
            return None
        now = self.now()
        id_hash = token_hash(token)
        session = self._store.find_session(id_hash)
        if session is None or not self.sessions.is_active(
            expires_at=session.expires_at,
            last_seen=session.last_seen,
            revoked=session.revoked,
            now=now,
        ):
            return None
        record = self._store.get_user(session.user_id)
        if record is None or not record.active:
            return None
        if touch and self.sessions.needs_touch(session.last_seen, now):
            self._store.touch_session(id_hash, at=now)
        return self._user(record)

    def logout(self, token: str | None) -> None:
        if not token:
            return
        id_hash = token_hash(token)
        if self._store.find_session(id_hash) is not None:
            self._store.revoke_session(id_hash, reason="logout", at=self.now())

    # --- eigenes Konto (D1.4, NUT-11) ---

    def change_password(
        self, user: User, current: str, new: str, *, session: str | None
    ) -> list[str]:
        """Ersetzt das Passwort und widerruft alle anderen Sitzungen; gibt deren Hashes zurueck.

        Wirft ``LoginLocked``, ``WrongPassword`` (zaehlt als Fehlversuch) oder ``WeakPassword``.
        ``session`` ist der Hash der Sitzung, die bleibt.

        Fehlversuche zaehlen nur fuer das Konto, nicht fuer die IP-Adresse: Hinter nginx teilen
        sich bis D1.5 alle eine Adresse, die Vertipper eines Angemeldeten sperrten sonst jede
        Anmeldung. Wer die Sitzung hat, kann ohnehin nur dieses Konto angreifen.
        """
        now = self.now()
        self._require_password(user, current, now)
        problems = password_problems(new, username=user.username)
        if new == current:
            problems.append("Das neue Passwort muss sich vom bisherigen unterscheiden")
        if problems:
            raise WeakPassword(problems)
        self._store.set_password(user.id, self._hash(new), must_change=False, at=now)
        return self._store.revoke_sessions(user.id, reason="password_changed", at=now, keep=session)

    def _require_password(self, user: User, password: str, now: datetime) -> None:
        """Das aktuelle Passwort eines angemeldeten Kontos; falsch zaehlt als Fehlversuch, nur
        fuer das Konto. Wirft ``LoginLocked`` oder ``WrongPassword``."""
        self._ensure_not_locked(user.username, None, now)
        self._check_password(user, password, now)

    def _check_password(self, user: User, password: str, now: datetime) -> None:
        """Ohne Sperre, die prueft der Aufrufer. Wirft ``WrongPassword`` (als Fehlversuch
        protokolliert)."""
        record = self._store.get_user(user.id)
        if (
            record is None
            or record.password_hash is None
            or not self._verify(password, record.password_hash)
        ):
            self._log(user.username, user.id, None, "wrong_password", now)
            if record is not None:
                self._warn_if_locked(record, now)
            raise WrongPassword

    def set_display_name(self, user: User, display_name: str | None) -> User:
        name = display_name.strip() if display_name else None
        self._store.set_display_name(user.id, name or None, at=self.now())
        record = self._store.get_user(user.id)
        if record is None:
            raise UnknownUser(user.id)
        return self._user(record)

    # --- Mail-Adresse und Export (D1.6, NUT-10, NUT-12) ---

    def change_email(self, user: User, email: str, *, link_base: str | None) -> bool:
        """Fordert die Bestaetigung einer neuen Adresse an; ``False``, wenn es schon die
        bisherige ist. Die neue gilt erst nach ``confirm_email``.

        ``link_base`` ist die Adresse des UI (``https://va.example``), der Link zeigt auf
        ``/confirm-email`` dort. Wirft ``InvalidEmail``, ``NoLinkBase`` oder
        ``TooManyConfirmations`` (hoechstens ``EMAIL_CONFIRMATION_LIMIT`` je Stunde).
        """
        address = email.strip()
        if not valid_email(address):
            raise InvalidEmail(address)
        if user.email is not None and address.lower() == user.email.lower():
            return False
        if not link_base:
            raise NoLinkBase
        now = self.now()
        recent = self._store.count_email_confirmations(
            user.id, since=now - EMAIL_CONFIRMATION_WINDOW
        )
        if recent >= EMAIL_CONFIRMATION_LIMIT:
            raise TooManyConfirmations(int(EMAIL_CONFIRMATION_WINDOW.total_seconds()))
        token = new_session_token()
        expires_at = now + EMAIL_CONFIRMATION_VALIDITY
        envelope: Envelope[Any] = new_envelope(
            EMAIL_CONFIRMATION_REQUESTED,
            EmailConfirmationRequestedV1(
                user_id=user.id,
                email=address,
                link=f"{link_base.rstrip('/')}/confirm-email?token={token}",
                expires_at=expires_at,
            ),
            source=SOURCE,
        )
        self._store.add_email_confirmation(
            user.id,
            email=address,
            token_hash=token_hash(token),
            expires_at=expires_at,
            at=now,
            envelope=envelope,
        )
        return True

    def confirm_email(self, token: str) -> None:
        """Die neue Adresse gilt ab jetzt. Wirft ``InvalidConfirmation``."""
        now = self.now()
        id_hash = token_hash(token)
        found = self._store.find_email_confirmation(id_hash)
        if found is None or found.used or not found.latest or now >= found.expires_at:
            raise InvalidConfirmation
        record = self._store.get_user(found.user_id)
        if record is None or not record.active:
            raise InvalidConfirmation
        if not self._store.confirm_email(id_hash, at=now):
            raise InvalidConfirmation  # gleichzeitig schon benutzt

    def pending_email(self, user: User) -> str | None:
        """Die Adresse, die auf ihre Bestaetigung wartet."""
        if user.id == LAN_USER.id:
            return None
        return self._store.pending_email(user.id, now=self.now())

    def export(self, user: User) -> dict[str, list[dict[str, Any]]]:
        """Alle eigenen Zeilen in ``identity``, ohne Hashes (NUT-12)."""
        return self._store.export(user.id)

    def publish_pending(self, publish: Callable[[Envelope[Any]], None]) -> int:
        """Sendet die offenen Events der Outbox; gibt die Anzahl zurueck."""
        return self._store.publish_pending(publish)

    def _active(self, user: User) -> list[SessionRecord]:
        now = self.now()
        return [
            s
            for s in self._store.list_sessions(user.id)
            if self.sessions.is_active(
                expires_at=s.expires_at, last_seen=s.last_seen, revoked=s.revoked, now=now
            )
        ]

    def active_sessions(self, user: User, *, current: str | None) -> list[ActiveSession]:
        """Die gueltigen Sitzungen, zuletzt aktive zuerst. ``current``: Hash dieser Sitzung."""
        active = sorted(self._active(user), key=lambda s: (s.last_seen, s.created_at), reverse=True)
        methods = self.session_methods([s.id_hash for s in active])
        return [
            ActiveSession(
                s.created_at,
                s.last_seen,
                s.expires_at,
                s.user_agent,
                s.id_hash == current,
                key=session_key(s.id_hash),
                ip=s.ip,
                method=methods.get(s.id_hash),
            )
            for s in active
        ]

    def end_session(self, user: User, key: str) -> str:
        """Beendet eine gueltige eigene Sitzung (S09); gibt ihren Hash zurueck, damit der Hub
        ihre WebSockets trennt. Wirft ``UnknownSession``, auch fuer eine fremde Sitzung."""
        for session in self._active(user):
            if session_key(session.id_hash) == key:
                self._store.revoke_session(session.id_hash, reason="logout", at=self.now())
                return session.id_hash
        raise UnknownSession(key)

    def revoke_all(self, user: User) -> list[str]:
        """Ueberall abmelden, auch diese Sitzung; gibt die widerrufenen Hashes zurueck."""
        return self._store.revoke_sessions(user.id, reason="logout", at=self.now())

    # --- Konten verwalten (D1.4, nur Admins) ---

    def accounts(self) -> list[Account]:
        now = self.now()
        return [
            Account.of(
                record,
                locked_until=self._locked_until(record.username, now),
                second_factor=self.second_factor_summary(record.id, record.role),
            )
            for record in self._store.list_users()
        ]

    def unlock(self, user_id: int, *, by: User | None = None) -> None:
        """Hebt die Sperre eines Kontos nach Fehlversuchen auf (S04), auch am eigenen; danach
        zaehlt es neu. Die Sperre einer IP-Adresse bleibt. ``by``: der Admin im UI, ``None`` fuer
        das Kommando im Container. Wirft ``UnknownUser``."""
        record = self._store.get_user(user_id)
        if record is None:
            raise UnknownUser(user_id)
        self._log(record.username, record.id, None, UNLOCKED, self.now())
        actor = "per Kommando" if by is None else f"von Konto {by.id}"
        log.info("Sperre von Konto %d %s aufgehoben", record.id, actor)

    def _locked_until(self, username: str, now: datetime) -> datetime | None:
        times = self._store.failure_times(username=username, since=self.lockout.since(now), now=now)
        return self.lockout.locked_until(times)

    def _warn_if_locked(self, record: UserRecord, now: datetime) -> None:
        """Warnung im Log, wenn dieser Fehlversuch das Konto sperrt (S04): nur ID und Rolle."""
        times = self._store.failure_times(
            username=record.username, since=self.lockout.since(now), now=now
        )
        if len(times) == self.lockout.max_failures:
            log.warning(
                "Konto %d (%s) nach %d Fehlversuchen fuer %d Minuten gesperrt",
                record.id,
                record.role,
                len(times),
                int(self.lockout.window.total_seconds() // 60),
            )

    def create_account(
        self,
        username: str,
        one_time_password: str,
        *,
        role: str = "user",
        display_name: str | None = None,
        email: str | None = None,
    ) -> Account:
        """Legt ein Konto mit Einmal-Passwort an; Fehler wie ``create_user``."""
        user = self.create_user(
            username,
            one_time_password,
            role=role,
            display_name=display_name,
            email=email,
            must_change=True,
        )
        return self._account(user.id)

    def reset_password(self, admin: User, user_id: int, one_time_password: str) -> list[str]:
        """Setzt ein Einmal-Passwort und widerruft alle Sitzungen des Kontos.

        Wirft ``UnknownUser``, ``OwnAccount`` oder ``WeakPassword``.
        """
        record = self._other(admin, user_id)
        problems = password_problems(one_time_password, username=record.username)
        if problems:
            raise WeakPassword(problems)
        now = self.now()
        self._store.set_password(user_id, self._hash(one_time_password), must_change=True, at=now)
        return self._store.revoke_sessions(user_id, reason="admin", at=now)

    def set_active(self, admin: User, user_id: int, *, active: bool) -> list[str]:
        """Aktiviert oder deaktiviert; Deaktivieren widerruft alle Sitzungen des Kontos.

        Wirft ``UnknownUser`` oder ``OwnAccount``.
        """
        if active:
            if self._store.get_user(user_id) is None:
                raise UnknownUser(user_id)
            self._store.set_status(user_id, "active", reason=None, at=self.now())
            return []
        self._other(admin, user_id)
        now = self.now()
        self._store.set_status(user_id, "disabled", reason="admin", at=now)
        return self._store.revoke_sessions(user_id, reason="disabled", at=now)

    def _other(self, admin: User, user_id: int) -> UserRecord:
        record = self._store.get_user(user_id)
        if record is None:
            raise UnknownUser(user_id)
        if record.id == admin.id:
            raise OwnAccount
        return record

    def _account(self, user_id: int) -> Account:
        record = self._store.get_user(user_id)
        if record is None:
            raise UnknownUser(user_id)
        return Account.of(record, second_factor=self.second_factor_summary(record.id, record.role))

    def _log(
        self, name: str, user_id: int | None, ip: str | None, reason: str, at: datetime
    ) -> None:
        self._store.record_login(
            username=name[:64], user_id=user_id, ip=ip, ok=reason == "ok", reason=reason, at=at
        )
