"""Zweiter Faktor bei der Anmeldung und am eigenen Konto (D11.2, ADR-0015).

Die Ablaeufe aus docs/architecture/depot/zweiter-faktor.md ueber den Ports aus D11.1
(``SecondFactorStore``, ``WebAuthnVerifier``). ``IdentityService`` erbt sie: Anmeldung, Sperre und
Sitzungen bleiben dort.

- **Anmelden:** Ein Konto mit aktivem Schluessel bekommt nach dem Passwort keine Sitzung, sondern ein
  Ticket (``<ID der Challenge>.<Token>``, in der Datenbank nur der SHA-256 des Tokens) und die
  Optionen fuer ``navigator.credentials.get``. Der zweite Schritt prueft Sperre, Ticket und Antwort
  (oder einen Wiederherstellungscode); jedes Ticket gilt einmal, ein Fehlversuch verbraucht es.
- **Frische Bestaetigung** (MFA-05): mit Schluessel oder Code, 10 Minuten je Sitzung; die Anmeldung
  selbst zaehlt.
- **Registrieren:** der erste Schluessel mit dem Passwort, jeder weitere mit frischer Bestaetigung.
  Mit dem ersten enden alle anderen Sitzungen (MFA-13).
- **Nutzerverwaltung** (MFA-16): Jede Aenderung bringt Passwort und zweiten Faktor des Admins mit
  (``confirm_change``), jedes Mal neu; die frische Bestaetigung zaehlt dort nicht.
- **Fehlversuche** im zweiten Schritt zaehlen fuer die Sperre wie ein falsches Passwort (MFA-06),
  bei der Bestaetigung nur fuer das Konto (wie beim Passwort aendern).
- **Zaehler** (MFA-11): Ein Zaehler, der nicht waechst, lehnt ab und widerruft den Schluessel, aber
  nie den letzten aktiven: Sonst waere der zweite Faktor aus, und wer das Passwort und die Kopie
  hat, kaeme danach mit dem Passwort allein hinein.

Im Log stehen nur IDs, nie Tickets, Codes, Challenges oder Antworten des Schluessels (MFA-10).
"""

from __future__ import annotations

import hmac
import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, NoReturn

from .domain import new_session_token, token_hash
from .second_factor import (
    CHALLENGE_LIMIT,
    CHALLENGE_LIMIT_WINDOW,
    CHALLENGE_VALIDITY,
    CONFIRM_WINDOW,
    TICKET_VALIDITY,
    SecondFactorPolicy,
    clean_label,
    new_challenge,
    new_user_handle,
    normalize_recovery_code,
    recovery_code_hash,
    recovery_code_set_problems,
    sign_count_regressed,
    verification_fresh,
)
from .second_factor_ports import (
    CodeExists,
    EventActor,
    LastKey,
    ResetResult,
    SecondFactorEventRecord,
    UnknownKey,
    WebAuthnKey,
    WebAuthnRejected,
)

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime, timedelta

    from .ports import IdentityStore, UserRecord
    from .second_factor_ports import ChallengeRecord, SecondFactorStore, WebAuthnVerifier
    from .service import LoginResult, User

log = logging.getLogger(__name__)

_SELF = "self"
CODES_TAKEN = "Diese Codes wurden schon einmal gespeichert; bitte einen neuen Satz erzeugen"


class SecondFactorUnavailable(Exception):
    """Ohne RP-ID kein zweiter Faktor: Ein Konto mit Schluessel meldet sich dann nicht an (MFA-09,
    503), die Endpunkte des zweiten Faktors antworten mit 503."""


class TicketInvalid(Exception):
    """Ticket unbekannt, abgelaufen oder schon benutzt; bewusst ohne Angabe, was davon. Zaehlt
    nicht als Fehlversuch."""


class SecondFactorFailed(Exception):
    """Antwort des Schluessels oder Code nicht akzeptiert; zaehlt als Fehlversuch."""


class NeedsConfirmation(Exception):
    """Die Aenderung braucht eine frische Bestaetigung in dieser Sitzung (MFA-05, 428)."""


class KeyAnswerRequired(NeedsConfirmation):
    """Hier zaehlt nur der Schluessel, kein Wiederherstellungscode (Reset eines Kontos, MFA-16)."""


class ChallengeInvalid(Exception):
    """Die Challenge gehoert nicht zu dieser Sitzung, ist abgelaufen oder schon benutzt."""


class NoActiveKey(Exception):
    """Das Konto hat keinen aktiven Schluessel (Bestaetigen, Codes)."""


class LastKeyRequired(Exception):
    """Den letzten Schluessel entfernt nur, wer keine Pflicht hat (409)."""


class TooManyChallenges(Exception):
    """Mehr als ``CHALLENGE_LIMIT`` Challenges je Konto und Stunde (429)."""

    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__(retry_after_seconds)
        self.retry_after_seconds = retry_after_seconds


class InvalidRecoveryCodes(ValueError):
    def __init__(self, problems: list[str]) -> None:
        super().__init__("Codes: " + "; ".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class LoginPending:
    """Passwort richtig, der zweite Schritt fehlt (MFA-02)."""

    ticket: str  # nur fuer das Cookie
    options: dict[str, Any]  # ``publicKey`` fuer ``navigator.credentials.get``
    expires_at: datetime
    methods: tuple[str, ...] = ("webauthn",)  # mit unbenutzten Codes auch ``recovery_code``


@dataclass(frozen=True)
class ChallengeOptions:
    challenge_id: int
    options: dict[str, Any]


@dataclass(frozen=True)
class ChangeConfirmation:
    """Womit ein Admin eine Aenderung in der Nutzerverwaltung bestaetigt (MFA-16). Nichts davon
    erscheint in ``repr``."""

    password: str = field(repr=False)
    challenge_id: int | None = None
    credential: Mapping[str, Any] | None = field(default=None, repr=False)
    recovery_code: str | None = field(default=None, repr=False)

    @property
    def has_second_factor(self) -> bool:
        return self.credential is not None or self.recovery_code is not None


@dataclass(frozen=True)
class SecondFactorStatus:
    available: bool  # RP-ID gesetzt
    required: bool  # Pflicht fuer dieses Konto
    must_enroll: bool  # Pflicht und noch kein Schluessel
    keys: list[WebAuthnKey]  # nur aktive
    recovery_codes_left: int
    confirmed_until: datetime | None  # frische Bestaetigung dieser Sitzung
    events: list[SecondFactorEventRecord]


@dataclass(frozen=True)
class SecondFactorSummary:
    """Der Stand eines Kontos fuer Admins (D11.3, MFA-08): nur Zahlen und Zeitpunkte, ohne
    Schluessel, Bezeichnungen und Hashes."""

    available: bool  # RP-ID gesetzt
    required: bool  # Pflicht fuer die Rolle des Kontos
    must_enroll: bool  # Pflicht und noch kein Schluessel
    keys: int  # aktive Schluessel
    recovery_codes_left: int
    last_used_at: datetime | None  # juengste Anmeldung oder Bestaetigung mit einem Schluessel


@dataclass(frozen=True)
class RegisteredKey:
    key: WebAuthnKey
    revoked_sessions: list[str]  # Hashes, fuer den Hub


def _parse_ticket(ticket: str | None) -> tuple[int, str] | None:
    if not ticket:
        return None
    raw_id, _, token = ticket.partition(".")
    # isascii: str.isdigit nimmt auch "²", int() dann nicht
    if not (raw_id.isascii() and raw_id.isdigit()) or not token or len(raw_id) > 18:
        return None
    return int(raw_id), token


class SecondFactorFlows:
    """Die Ablaeufe des zweiten Faktors; ``IdentityService`` erbt sie."""

    if TYPE_CHECKING:
        _store: IdentityStore
        _second: SecondFactorStore | None
        _verifier: WebAuthnVerifier | None
        second_factor_policy: SecondFactorPolicy

        def now(self) -> datetime: ...
        def _ensure_not_locked(self, name: str, ip: str | None, now: datetime) -> None: ...
        def _warn_if_locked(self, record: UserRecord, now: datetime) -> None: ...
        def _log(
            self, name: str, user_id: int | None, ip: str | None, reason: str, at: datetime
        ) -> None: ...
        def _require_password(self, user: User, password: str, now: datetime) -> None: ...
        def _ensure_session_not_locked(self, name: str, now: datetime) -> None: ...
        def _check_password(self, user: User, password: str, now: datetime) -> None: ...
        def _other(self, admin: User, user_id: int) -> UserRecord: ...
        def _open_session(
            self,
            record: UserRecord,
            *,
            ip: str | None,
            user_agent: str | None,
            now: datetime,
            method: str,
            key_id: int | None = None,
        ) -> LoginResult: ...

    # --- Hilfen ---

    @property
    def second_factor_available(self) -> bool:
        return self._second is not None and self._verifier is not None

    def _parts(self) -> tuple[SecondFactorStore, WebAuthnVerifier]:
        if self._second is None or self._verifier is None:
            raise SecondFactorUnavailable
        return self._second, self._verifier

    def active_keys(self, user_id: int) -> list[WebAuthnKey]:
        return [] if self._second is None else self._second.keys(user_id)

    def second_factor_summary(self, user_id: int, role: str) -> SecondFactorSummary | None:
        """Der Stand fuer die Nutzerverwaltung und ``second-factor-status``; ``None`` ohne Speicher
        des zweiten Faktors. Je Konto zwei Abfragen: Es sind wenige Konten (wie die Sperre in
        ``accounts``)."""
        second = self._second
        if second is None:
            return None
        keys = second.keys(user_id)
        required = self.second_factor_policy.required(role)
        return SecondFactorSummary(
            available=self.second_factor_available,
            required=required,
            must_enroll=required and not keys,
            keys=len(keys),
            recovery_codes_left=second.recovery_codes_left(user_id),
            last_used_at=max(
                (key.last_used_at for key in keys if key.last_used_at is not None), default=None
            ),
        )

    def must_enroll(self, role: str, user_id: int) -> bool:
        """„Einrichtung noetig“ (MFA-03): Pflicht fuer die Rolle und kein aktiver Schluessel."""
        if not self.second_factor_policy.required(role):
            return False
        return not self.active_keys(user_id)

    def _challenge_for(
        self,
        challenge_id: int,
        *,
        purpose: str,
        user_id: int,
        binding: str,
        now: datetime,
    ) -> ChallengeRecord | None:
        """Die Challenge, wenn Zweck, Konto, Bindung und Frist passen und sie unbenutzt ist."""
        second, _ = self._parts()
        found = second.challenge(challenge_id)
        if (
            found is None
            or found.used
            or found.purpose != purpose
            or found.user_id != user_id
            or not hmac.compare_digest(found.binding_hash, binding)
            or now >= found.expires_at
        ):
            return None
        return found

    def _new_challenge(
        self, *, purpose: str, user_id: int, binding: str, now: datetime, validity: timedelta
    ) -> tuple[int, bytes]:
        second, _ = self._parts()
        challenge = new_challenge()
        challenge_id = second.add_challenge(
            purpose=purpose,
            user_id=user_id,
            binding_hash=binding,
            challenge=challenge,
            expires_at=now + validity,
            at=now,
        )
        return challenge_id, challenge

    def _limit_challenges(self, user_id: int, now: datetime) -> None:
        second, _ = self._parts()
        # Nur Registrieren und Bestaetigen: Anmeldungen haben ihre eigene Sperre
        count = second.count_challenges(
            user_id, since=now - CHALLENGE_LIMIT_WINDOW, purposes=("register", "confirm")
        )
        if count >= CHALLENGE_LIMIT:
            raise TooManyChallenges(int(CHALLENGE_LIMIT_WINDOW.total_seconds()))

    def _check_assertion(
        self,
        record: UserRecord,
        challenge: ChallengeRecord,
        credential: Mapping[str, Any],
        *,
        purpose: str,
        ip: str | None,
        now: datetime,
    ) -> WebAuthnKey:
        """Prueft die Antwort gegen die aktiven Schluessel des Kontos, verbraucht die Challenge
        und zaehlt die Nutzung. Wirft ``TicketInvalid`` (schon verbraucht),
        ``SecondFactorFailed`` (abgelehnt, als Fehlversuch protokolliert)."""
        second, verifier = self._parts()
        keys = second.keys(record.id)
        try:
            assertion = verifier.verify_authentication(
                challenge=challenge.challenge, keys=keys, response=credential
            )
        except WebAuthnRejected:
            assertion = None
        key = (
            None
            if assertion is None
            else next((k for k in keys if k.credential_id == assertion.credential_id), None)
        )
        cloned = (
            assertion is not None
            and key is not None
            and sign_count_regressed(key.sign_count, assertion.sign_count)
        )
        # Erst pruefen, dann verbrauchen: auch bei gleichzeitigen Anfragen gilt eine Challenge
        # genau einmal, und ``ok`` haelt fest, wie die Antwort war.
        ok = assertion is not None and key is not None and not cloned
        if not second.use_challenge(challenge.id, ok=ok, at=now):
            raise TicketInvalid
        if assertion is None or key is None:
            self._fail(record, "wrong_second_factor", ip, now)
        if cloned:
            self._suspect_clone(record, key, now)
            self._fail(record, "wrong_second_factor", ip, now)
        second.record_assertion(key.id, sign_count=assertion.sign_count, purpose=purpose, at=now)
        return key

    def _suspect_clone(self, record: UserRecord, key: WebAuthnKey, now: datetime) -> None:
        """MFA-11: moeglicherweise kopiert. Widerrufen nur, wenn ein anderer Schluessel bleibt
        (geprueft unter der Sperre des Kontos)."""
        second, _ = self._parts()
        actor = EventActor(_SELF, user_id=record.id)
        try:
            second.revoke_key(
                key.id,
                reason="clone_suspected",
                actor=actor,
                at=now,
                action="sign_count_regression",
                keep_last=True,
            )
            outcome = "widerrufen"
        except LastKey:
            second.record_event(
                record.id, action="sign_count_regression", key_id=key.id, actor=actor, at=now
            )
            outcome = "letzter Schluessel, bleibt aktiv"
        log.warning(
            "Schluessel %d von Konto %d: Zaehler nicht gewachsen, moeglicherweise kopiert; %s",
            key.id,
            record.id,
            outcome,
        )

    def _fail(self, record: UserRecord, reason: str, ip: str | None, now: datetime) -> NoReturn:
        self._log(record.username, record.id, ip, reason, now)
        self._warn_if_locked(record, now)
        raise SecondFactorFailed

    def _use_code(self, record: UserRecord, code: str, *, ip: str | None, now: datetime) -> None:
        second, _ = self._parts()
        normalized = normalize_recovery_code(code)
        if normalized is None or not second.use_recovery_code(
            record.id, recovery_code_hash(normalized), at=now
        ):
            self._fail(record, "wrong_recovery_code", ip, now)

    def _record(self, user_id: int) -> UserRecord:
        record = self._store.get_user(user_id)
        if record is None:
            raise UnknownKey(user_id)
        return record

    def _fresh(self, session: str | None, now: datetime) -> bool:
        if session is None or self._second is None:
            return False
        last = self._second.last_verification(session)
        if last is None or last.method == "password":
            return False
        return verification_fresh(last.at, now)

    # --- Anmelden (MFA-02) ---

    def _start_second_step(
        self, record: UserRecord, keys: list[WebAuthnKey], *, ip: str | None, now: datetime
    ) -> LoginPending:
        second, verifier = self._parts()
        token = new_session_token()
        challenge_id, challenge = self._new_challenge(
            purpose="login",
            user_id=record.id,
            binding=token_hash(token),
            now=now,
            validity=TICKET_VALIDITY,
        )
        self._log(record.username, record.id, ip, "second_factor_pending", now)
        return LoginPending(
            ticket=f"{challenge_id}.{token}",
            options=verifier.authentication_options(allow=keys, challenge=challenge),
            expires_at=now + TICKET_VALIDITY,
            methods=("webauthn", "recovery_code")
            if second.recovery_codes_left(record.id)
            else ("webauthn",),
        )

    def login_second_factor(
        self,
        ticket: str | None,
        *,
        credential: Mapping[str, Any] | None = None,
        recovery_code: str | None = None,
        ip: str | None,
        user_agent: str | None = None,
    ) -> LoginResult:
        """Zweiter Schritt der Anmeldung mit der Antwort des Schluessels oder einem Code.

        Wirft ``TicketInvalid`` (401, kein Fehlversuch), ``LoginLocked`` (429),
        ``SecondFactorFailed`` (401, Fehlversuch, Ticket verbraucht) oder
        ``SecondFactorUnavailable`` (503).
        """
        now = self.now()
        parsed = _parse_ticket(ticket)
        if parsed is None:
            raise TicketInvalid
        challenge_id, token = parsed
        second, _ = self._parts()
        found = second.challenge(challenge_id)
        if found is None or found.purpose != "login":
            raise TicketInvalid
        record = self._store.get_user(found.user_id)
        challenge = self._challenge_for(
            challenge_id,
            purpose="login",
            user_id=found.user_id,
            binding=token_hash(token),
            now=now,
        )
        if record is None or challenge is None:
            raise TicketInvalid
        self._ensure_not_locked(record.username, ip, now)
        if not record.active:
            second.use_challenge(challenge.id, ok=False, at=now)
            self._log(record.username, record.id, ip, "disabled", now)
            raise TicketInvalid
        if credential is not None:
            key = self._check_assertion(
                record, challenge, credential, purpose="login", ip=ip, now=now
            )
            return self._open_session(
                record, ip=ip, user_agent=user_agent, now=now, method="webauthn", key_id=key.id
            )
        if recovery_code is None:
            raise TicketInvalid
        # Wie beim Schluessel: erst pruefen (ohne zu verbrauchen), dann das Ticket, dann den Code.
        # Doppelt geschickt verliert die zweite Anfrage am Ticket, ohne Fehlversuch.
        normalized = normalize_recovery_code(recovery_code)
        usable = normalized is not None and second.recovery_code_usable(
            record.id, recovery_code_hash(normalized)
        )
        if not second.use_challenge(challenge.id, ok=usable, at=now):
            raise TicketInvalid
        self._use_code(record, recovery_code, ip=ip, now=now)
        log.info("Konto %d mit Wiederherstellungscode angemeldet", record.id)
        return self._open_session(
            record, ip=ip, user_agent=user_agent, now=now, method="recovery_code"
        )

    # --- eigenes Konto ---

    def second_factor_status(self, user: User, *, session: str | None) -> SecondFactorStatus:
        now = self.now()
        second = self._second
        keys = [] if second is None else second.keys(user.id)
        last = None if second is None or session is None else second.last_verification(session)
        confirmed_until = (
            last.at + CONFIRM_WINDOW
            if last is not None and last.method != "password" and verification_fresh(last.at, now)
            else None
        )
        required = self.second_factor_policy.required(user.role)
        return SecondFactorStatus(
            available=self.second_factor_available,
            required=required,
            must_enroll=required and not keys,
            keys=keys,
            recovery_codes_left=0 if second is None else second.recovery_codes_left(user.id),
            confirmed_until=confirmed_until,
            events=[] if second is None else second.events(user.id),
        )

    def confirm_options(self, user: User, *, session: str) -> ChallengeOptions:
        """Optionen fuer die frische Bestaetigung (MFA-05). Wirft ``NoActiveKey``,
        ``TooManyChallenges`` oder ``SecondFactorUnavailable``."""
        return self._key_question(user, binding=session)

    def reset_options(self, admin: User, user_id: int, *, session: str) -> ChallengeOptions:
        """Optionen fuer den Reset des zweiten Faktors von ``user_id`` (MFA-07, MFA-16). Die
        Antwort gilt nur fuer dieses Konto und fuer nichts anderes.

        Wirft ``UnknownUser``, ``OwnAccount``, ``NoActiveKey``, ``TooManyChallenges`` oder
        ``SecondFactorUnavailable``.
        """
        self._parts()
        record = self._other(admin, user_id)
        return self._key_question(admin, binding=self._reset_binding(session, record.id))

    @staticmethod
    def _reset_binding(session: str, user_id: int) -> str:
        """Bindung der Frage fuer einen Reset: Sitzung, Zweck und Zielkonto in einem Hash. Sie
        gleicht nie der Bindung einer anderen Frage (dort steht nur die Sitzung). ``purpose``
        bleibt ``confirm``: ein eigener Wert braeuchte nur eine Migration, mehr trennt er nicht."""
        return token_hash(f"reset-second-factor:{user_id}:{session}")

    def _key_question(self, user: User, *, binding: str) -> ChallengeOptions:
        _, verifier = self._parts()
        now = self.now()
        keys = self.active_keys(user.id)
        if not keys:
            raise NoActiveKey
        self._limit_challenges(user.id, now)
        challenge_id, challenge = self._new_challenge(
            purpose="confirm",
            user_id=user.id,
            binding=binding,
            now=now,
            validity=CHALLENGE_VALIDITY,
        )
        return ChallengeOptions(
            challenge_id, verifier.authentication_options(allow=keys, challenge=challenge)
        )

    def confirm(
        self,
        user: User,
        *,
        session: str,
        challenge_id: int | None = None,
        credential: Mapping[str, Any] | None = None,
        recovery_code: str | None = None,
    ) -> datetime:
        """Frische Bestaetigung mit Schluessel oder Code; gibt zurueck, bis wann sie gilt.

        Fehlversuche zaehlen nur fuer das Konto (wie beim Passwort aendern). Wirft ``LoginLocked``,
        ``ChallengeInvalid``, ``SecondFactorFailed``, ``NoActiveKey`` oder
        ``SecondFactorUnavailable``.
        """
        second, _ = self._parts()
        now = self.now()
        record = self._record(user.id)
        if not second.keys(user.id):
            raise NoActiveKey
        self._ensure_not_locked(record.username, None, now)
        key = self._answer(
            record,
            binding=session,
            challenge_id=challenge_id,
            credential=credential,
            recovery_code=recovery_code,
            now=now,
        )
        second.add_verification(
            session,
            method="recovery_code" if key is None else "webauthn",
            key_id=None if key is None else key.id,
            at=now,
        )
        return now + CONFIRM_WINDOW

    def _answer(
        self,
        record: UserRecord,
        *,
        binding: str,
        challenge_id: int | None,
        credential: Mapping[str, Any] | None,
        recovery_code: str | None,
        now: datetime,
    ) -> WebAuthnKey | None:
        """Prueft und verbraucht die Antwort des Schluessels auf die Frage mit dieser Bindung
        (``_key_question``) oder einen Code; gibt den Schluessel zurueck, ``None`` beim Code.
        Wirft ``ChallengeInvalid`` oder ``SecondFactorFailed``."""
        if credential is None:
            if recovery_code is None:
                raise ChallengeInvalid
            self._use_code(record, recovery_code, ip=None, now=now)
            return None
        challenge = (
            None
            if challenge_id is None
            else self._challenge_for(
                challenge_id, purpose="confirm", user_id=record.id, binding=binding, now=now
            )
        )
        if challenge is None:
            raise ChallengeInvalid
        try:
            return self._check_assertion(
                record, challenge, credential, purpose="confirm", ip=None, now=now
            )
        except TicketInvalid as e:
            raise ChallengeInvalid from e

    def confirm_change(
        self,
        admin: User,
        given: ChangeConfirmation | None,
        *,
        session: str,
        reset_of: int | None = None,
    ) -> None:
        """Passwort und zweiter Faktor des Admins fuer genau eine Aenderung in der
        Nutzerverwaltung (MFA-16). Die Antwort ist danach verbraucht, ein Fenster oeffnet sie nicht.

        Ohne eigenen Schluessel genuegt das Passwort (bei Pflicht kommt ein solcher Admin nicht bis
        hierher, MFA-03). Strenger ist der Reset des zweiten Faktors von Konto ``reset_of``: nur
        mit eigenem Schluessel und nur mit dessen Antwort auf ``reset_options`` fuer dieses Konto,
        kein Code. Erst wird geprueft, ob alles da ist, dann gezaehlt: Ein fehlender zweiter Faktor
        ist kein Fehlversuch. Die Sperre zaehlt hier nur Fehlversuche aus Sitzungen: Wer nur den
        Namen des Admins kennt, sperrt ihm die Nutzerverwaltung nicht (S04).

        Wirft ``NeedsConfirmation`` (``KeyAnswerRequired`` bei einem Code fuer den Reset),
        ``NoActiveKey``, ``SecondFactorUnavailable``, ``LoginLocked``, ``WrongPassword``,
        ``ChallengeInvalid`` oder ``SecondFactorFailed``.
        """
        keys = self.active_keys(admin.id)
        if keys or reset_of is not None:
            self._parts()  # ohne RP-ID nie mit dem Passwort allein (MFA-09)
        if reset_of is not None and not keys:
            raise NoActiveKey
        if given is None or (keys and not given.has_second_factor):
            raise NeedsConfirmation
        if reset_of is not None and given.credential is None:
            raise KeyAnswerRequired
        now = self.now()
        record = self._record(admin.id)
        self._ensure_session_not_locked(record.username, now)
        self._check_password(admin, given.password, now)
        if keys:
            self._answer(
                record,
                binding=session if reset_of is None else self._reset_binding(session, reset_of),
                challenge_id=given.challenge_id,
                credential=given.credential,
                recovery_code=given.recovery_code,
                now=now,
            )

    def registration_options(
        self, user: User, *, session: str, password: str | None = None
    ) -> ChallengeOptions:
        """Optionen zum Registrieren: der erste Schluessel mit dem Passwort, jeder weitere mit
        frischer Bestaetigung (MFA-05).

        Wirft ``WrongPassword`` (zaehlt als Fehlversuch des Kontos), ``LoginLocked``,
        ``NeedsConfirmation``, ``TooManyChallenges`` oder ``SecondFactorUnavailable``.
        """
        second, verifier = self._parts()
        now = self.now()
        keys = second.keys(user.id)
        if keys:
            if not self._fresh(session, now):
                raise NeedsConfirmation
        else:
            self._require_password(user, password or "", now)
        self._limit_challenges(user.id, now)
        handle = second.user_handle(user.id, create=new_user_handle(), at=now)
        assert handle is not None
        challenge_id, challenge = self._new_challenge(
            purpose="register",
            user_id=user.id,
            binding=session,
            now=now,
            validity=CHALLENGE_VALIDITY,
        )
        options = verifier.registration_options(
            user_handle=handle,
            username=user.username,
            display_name=user.display_name or user.username,
            exclude=keys,
            challenge=challenge,
        )
        return ChallengeOptions(challenge_id, options)

    def register_key(
        self,
        user: User,
        *,
        session: str,
        challenge_id: int,
        label: str,
        credential: Mapping[str, Any],
    ) -> RegisteredKey:
        """Speichert den Schluessel (MFA-01). Mit dem ersten enden alle anderen Sitzungen, diese
        gilt als bestaetigt (MFA-13).

        Wirft ``InvalidLabel``, ``ChallengeInvalid``, ``SecondFactorFailed`` (Antwort ungueltig),
        ``CredentialExists``, ``TooManyKeys`` oder ``SecondFactorUnavailable``.
        """
        second, verifier = self._parts()
        now = self.now()
        name = clean_label(label)
        challenge = self._challenge_for(
            challenge_id, purpose="register", user_id=user.id, binding=session, now=now
        )
        if challenge is None:
            raise ChallengeInvalid
        try:
            new_key = verifier.verify_registration(
                challenge=challenge.challenge, response=credential
            )
        except WebAuthnRejected:
            new_key = None
        if not second.use_challenge(challenge.id, ok=new_key is not None, at=now):
            raise ChallengeInvalid
        if new_key is None:
            raise SecondFactorFailed
        first = not second.keys(user.id)
        key_id = second.add_key(
            user.id, new_key, label=name, actor=EventActor(_SELF, user_id=user.id), at=now
        )
        revoked: list[str] = []
        if first:
            revoked = self._store.revoke_sessions(
                user.id, reason="second_factor", at=now, keep=session
            )
            second.add_verification(session, method="webauthn", key_id=key_id, at=now)
        log.info("Konto %d: Schluessel %d registriert", user.id, key_id)
        key = next(k for k in second.keys(user.id) if k.id == key_id)
        return RegisteredKey(key, revoked)

    def _own_key(self, user: User, key_id: int) -> WebAuthnKey:
        key = next((k for k in self.active_keys(user.id) if k.id == key_id), None)
        if key is None:
            raise UnknownKey(key_id)
        return key

    def rename_key(self, user: User, key_id: int, label: str) -> WebAuthnKey:
        """Neue Bezeichnung, ohne Bestaetigung. Wirft ``UnknownKey`` (auch fuer fremde oder
        widerrufene Schluessel) oder ``InvalidLabel``."""
        second, _ = self._parts()
        name = clean_label(label)
        self._own_key(user, key_id)
        second.rename_key(key_id, name, actor=EventActor(_SELF, user_id=user.id), at=self.now())
        return self._own_key(user, key_id)

    def revoke_key(self, user: User, key_id: int, *, session: str) -> list[str]:
        """Entfernt einen eigenen Schluessel (frische Bestaetigung); alle anderen Sitzungen enden
        (MFA-13). Den letzten nur ohne Pflicht. Gibt die widerrufenen Sitzungen zurueck.

        Wirft ``NeedsConfirmation``, ``UnknownKey``, ``LastKeyRequired`` oder
        ``SecondFactorUnavailable``.
        """
        second, _ = self._parts()
        now = self.now()
        self._own_key(user, key_id)
        if not self._fresh(session, now):
            raise NeedsConfirmation
        try:
            second.revoke_key(
                key_id,
                reason="user",
                actor=EventActor(_SELF, user_id=user.id),
                at=now,
                action="key_revoked",
                keep_last=self.second_factor_policy.required(user.role),
            )
        except LastKey:
            raise LastKeyRequired from None
        log.info("Konto %d: Schluessel %d entfernt", user.id, key_id)
        return self._store.revoke_sessions(user.id, reason="second_factor", at=now, keep=session)

    def replace_recovery_codes(self, user: User, codes: list[str], *, session: str) -> int:
        """Neuer Satz Codes aus dem Browser (MFA-04, frische Bestaetigung); gespeichert nur als
        SHA-256. Gibt die Anzahl zurueck.

        Wirft ``NeedsConfirmation``, ``NoActiveKey``, ``InvalidRecoveryCodes`` oder
        ``SecondFactorUnavailable``.
        """
        second, _ = self._parts()
        now = self.now()
        if not second.keys(user.id):
            raise NoActiveKey
        if not self._fresh(session, now):
            raise NeedsConfirmation
        normalized = [normalize_recovery_code(c) for c in codes]
        valid = [c for c in normalized if c is not None]
        problems = recovery_code_set_problems(valid)
        if len(valid) != len(codes):
            problems.insert(0, "Nicht jeder Code hat das Format XXXX-XXXX-XXXX-XXXX")
        if problems:
            raise InvalidRecoveryCodes(problems)
        try:
            second.replace_recovery_codes(
                user.id,
                [recovery_code_hash(c) for c in valid],
                actor=EventActor(_SELF, user_id=user.id),
                at=now,
            )
        except CodeExists:
            # Meist derselbe Satz zweimal geschickt; ein Code gilt nie zweimal
            raise InvalidRecoveryCodes([CODES_TAKEN]) from None
        log.info("Konto %d: neuer Satz Wiederherstellungscodes", user.id)
        return len(valid)

    def session_methods(self, sessions: list[str]) -> dict[str, str]:
        """Womit jede dieser Sitzungen angemeldet wurde (Passwort, Schluessel, Code)."""
        if self._second is None or not sessions:
            return {}
        return self._second.session_methods(sessions)

    def second_factor_export(self, user_id: int) -> dict[str, list[dict[str, Any]]]:
        return {} if self._second is None else self._second.export(user_id)

    # --- Reset (MFA-07) ---

    def reset_second_factor(self, admin: User | None, user_id: int, *, by: str) -> ResetResult:
        """Widerruft alle Schluessel und Codes des Kontos und beendet seine Sitzungen.

        ``admin``: der Admin im UI (nie am eigenen Konto, ``OwnAccount``); ``None`` fuer das
        Kommando im Container mit ``by`` (Name aus ``--by``). Wirft ``UnknownUser``.
        """
        if self._second is None:
            raise SecondFactorUnavailable
        if admin is not None:
            record = self._other(admin, user_id)
            actor = EventActor("admin", user_id=admin.id)
        else:
            record = self._store.get_user(user_id)
            if record is None:
                from .service import UnknownUser  # noqa: PLC0415 - Zirkel mit service.py

                raise UnknownUser(user_id)
            actor = EventActor("cli", name=by[:64])
        result = self._second.reset(record.id, actor=actor, at=self.now())
        log.info(
            "Zweiter Faktor von Konto %d zurueckgesetzt (%s): %d Schluessel",
            record.id,
            actor.via,
            result.keys_revoked,
        )
        return result
