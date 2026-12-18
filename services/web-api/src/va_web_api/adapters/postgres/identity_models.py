"""Schema ``identity``: Konten, Anmeldungen und Sitzungen des web-api (D1.1, ADR-0012).

Persoenliche Daten: Nur die Rolle ``va_identity`` liest und schreibt hier, ``va_read`` und
``va_app`` bekommen nichts (``identity`` steht nicht in ``SCHEMAS`` von ``va_platform.db.ddl``).
Alles nur zum Anfuegen: Name, Mail und Status aendern sich als neue Zeile, gueltig ist die
juengste. Von einer Sitzung steht nur der SHA-256 ihrer ID hier, nie der Wert aus dem Cookie.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, get_args

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Identity,
    Index,
    LargeBinary,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from va_contracts.reports import SlotKind, SubscriptionStatus
from va_platform.db import Base, in_values
from va_platform.messaging import InboxMixin, OutboxMixin, outbox_table_args

from ...identity.domain import LOGIN_REASONS, REVOKE_REASONS, ROLES, STATUSES
from ...identity.second_factor import (
    ALGORITHMS,
    ASSERTION_PURPOSES,
    CHALLENGE_PURPOSES,
    CODE_SET_REVOKE_REASONS,
    EVENT_ACTIONS,
    EVENT_VIA,
    KEY_REVOKE_REASONS,
    LABEL_MAX_LENGTH,
    VERIFY_METHODS,
)
from ...reports.slots import SLOT_STATES

SCHEMA = "identity"
SUBSCRIPTION_STATUSES: tuple[str, ...] = get_args(SubscriptionStatus)
SLOT_KINDS: tuple[str, ...] = get_args(SlotKind)


class UserAccount(Base):
    __tablename__ = "user_account"
    __table_args__ = (
        CheckConstraint(in_values("role", ROLES), name="role"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    username: Mapped[str] = mapped_column(Text, unique=True)
    role: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class UserProfileVersion(Base):
    __tablename__ = "user_profile_version"
    __table_args__ = {"schema": SCHEMA}  # noqa: RUF012

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.user_account.id"), index=True)
    display_name: Mapped[str | None]
    email: Mapped[str | None]
    email_confirmed_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class UserStatus(Base):
    __tablename__ = "user_status"
    __table_args__ = (
        CheckConstraint(in_values("status", STATUSES), name="status"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.user_account.id"), index=True)
    status: Mapped[str]
    reason: Mapped[str | None]
    at: Mapped[datetime] = mapped_column(server_default=func.now())


class PasswordCredential(Base):
    __tablename__ = "password_credential"
    __table_args__ = {"schema": SCHEMA}  # noqa: RUF012

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.user_account.id"), index=True)
    hash: Mapped[str]  # scrypt$n$r$p$salt$hash
    must_change: Mapped[bool] = mapped_column(server_default="false")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Session(Base):
    __tablename__ = "session"
    __table_args__ = {"schema": SCHEMA}  # noqa: RUF012

    id_hash: Mapped[str] = mapped_column(Text, primary_key=True)  # SHA-256 der Cookie-ID
    user_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.user_account.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    expires_at: Mapped[datetime]  # absolutes Ende
    user_agent: Mapped[str | None]
    ip: Mapped[str | None]


class SessionSeen(Base):
    """Aktivitaet einer Sitzung, hoechstens alle 10 Minuten eine Zeile."""

    __tablename__ = "session_seen"
    __table_args__ = (
        Index("ix_session_seen_id_hash_seen_at", "id_hash", "seen_at"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    id_hash: Mapped[str] = mapped_column(ForeignKey(f"{SCHEMA}.session.id_hash"))
    seen_at: Mapped[datetime] = mapped_column(server_default=func.now())


class SessionRevocation(Base):
    __tablename__ = "session_revocation"
    __table_args__ = (
        CheckConstraint(in_values("reason", REVOKE_REASONS), name="reason"),
        {"schema": SCHEMA},
    )

    id_hash: Mapped[str] = mapped_column(ForeignKey(f"{SCHEMA}.session.id_hash"), primary_key=True)
    reason: Mapped[str]
    at: Mapped[datetime] = mapped_column(server_default=func.now())


class LoginEvent(Base):
    """Jeder Anmeldeversuch, ohne Passwort. Grundlage der Sperre (NUT-06)."""

    __tablename__ = "login_event"
    __table_args__ = (
        CheckConstraint(in_values("reason", LOGIN_REASONS), name="reason"),
        Index("ix_login_event_username_at", "username", "at"),
        Index("ix_login_event_ip_at", "ip", "at"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    username: Mapped[str]
    user_id: Mapped[int | None]  # bewusst ohne Fremdschluessel: auch unbekannte Namen
    ip: Mapped[str | None]
    ok: Mapped[bool]
    reason: Mapped[str]
    at: Mapped[datetime] = mapped_column(server_default=func.now())


class IdentityInbox(InboxMixin, Base):
    __table_args__ = {"schema": SCHEMA}  # noqa: RUF012


class IdentityOutbox(OutboxMixin, Base):
    """Ab D1.6 die Bestaetigungsmail (``priv.va.identity.email_confirmation.requested``), ab D7.3
    die Anfragen der Depotberichte (``priv.va.digest.run.requested``)."""

    __table_args__ = outbox_table_args(SCHEMA)


class EmailConfirmation(Base):
    """D1.6 (NUT-10): Anfrage, eine neue Adresse zu bestaetigen. Nur der SHA-256 des Tokens."""

    __tablename__ = "email_confirmation"
    __table_args__ = {"schema": SCHEMA}  # noqa: RUF012

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.user_account.id"), index=True)
    email: Mapped[str]
    token_hash: Mapped[str] = mapped_column(Text, unique=True)
    expires_at: Mapped[datetime]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class EmailConfirmationUsed(Base):
    """D1.6: Der Link wurde benutzt; einmalig, deshalb ist das Token der Schluessel."""

    __tablename__ = "email_confirmation_used"
    __table_args__ = {"schema": SCHEMA}  # noqa: RUF012

    token_hash: Mapped[str] = mapped_column(
        ForeignKey(f"{SCHEMA}.email_confirmation.token_hash"), primary_key=True
    )
    at: Mapped[datetime] = mapped_column(server_default=func.now())


class ErasureLog(Base):
    """D1.6 (ADR-0012): Das Loeschkommando lief. Ohne Inhalte: nur der Hash der Nutzer-ID, wer
    loeschte und wie viele Zeilen je Tabelle."""

    __tablename__ = "erasure_log"
    __table_args__ = {"schema": SCHEMA}  # noqa: RUF012

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    user_key: Mapped[str]  # SHA-256 der Nutzer-ID
    by_admin: Mapped[str]
    rows: Mapped[dict[str, int]] = mapped_column(JSONB)
    at: Mapped[datetime] = mapped_column(server_default=func.now())


class ReportSubscription(Base):
    """D7.2 (BER-01): ein Abo der Depotberichte; die Einstellungen stehen in den Versionen."""

    __tablename__ = "report_subscription"
    __table_args__ = {"schema": SCHEMA}  # noqa: RUF012

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.user_account.id"), index=True)
    created_at: Mapped[datetime]


class ReportSubscriptionVersion(Base):
    """D7.2 (BER-02, 03, 09): Depots, Termin, Bausteine, Sofortmeldung und Status eines Abos;
    gueltig ist die juengste Version."""

    __tablename__ = "report_subscription_version"
    __table_args__ = (
        UniqueConstraint("subscription_id", "version"),
        CheckConstraint(in_values("status", SUBSCRIPTION_STATUSES), name="status"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    subscription_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.report_subscription.id"))
    version: Mapped[int]
    depot_ids: Mapped[Any] = mapped_column(JSONB)
    schedule: Mapped[Any] = mapped_column(JSONB)
    modules: Mapped[Any] = mapped_column(JSONB)
    alerts: Mapped[bool]
    status: Mapped[str]
    created_at: Mapped[datetime]


class ReportSlot(Base):
    """D7.3 (BER-04, BER-05): ein Bericht zu einem Termin eines Abos, eindeutig je Abo, Art und
    Termin. Der Zeitraum steht fest, auch fuer Wiederholungen."""

    __tablename__ = "report_slot"
    __table_args__ = (
        UniqueConstraint("subscription_id", "kind", "due_at"),
        CheckConstraint(in_values("kind", SLOT_KINDS), name="kind"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    subscription_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.report_subscription.id"))
    kind: Mapped[str]
    due_at: Mapped[datetime]
    period_from: Mapped[datetime]
    period_to: Mapped[datetime]
    created_at: Mapped[datetime]


class ReportSlotEvent(Base):
    """D7.3: Zustand eines Versuchs (angefordert, verschickt, gescheitert); gueltig der juengste.
    Ohne Inhalte, ``reason`` nur die Art des Fehlers."""

    __tablename__ = "report_slot_event"
    __table_args__ = (
        UniqueConstraint("slot_id", "attempt", "state"),
        CheckConstraint(in_values("state", SLOT_STATES), name="state"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    slot_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.report_slot.id"))
    state: Mapped[str]
    attempt: Mapped[int]
    stage: Mapped[str | None]
    reason: Mapped[str | None]
    at: Mapped[datetime]


# --- D11.1 (ADR-0015): zweiter Faktor mit Sicherheitsschluessel ---------------------------------
# Alles nur zum Anfuegen: Ein Schluessel ist aktiv ohne Widerruf, der Satz Codes gilt ohne
# Widerruf, jede Nutzung ist eine Zeile mit dem Benutzten als Primaerschluessel (genau einmal).
# Oeffentliche Schluessel und Challenges sind keine Geheimnisse; Codes nur als SHA-256.

_KEY = f"{SCHEMA}.webauthn_credential.id"
_ALGORITHMS = f"algorithm IN ({', '.join(str(a) for a in ALGORITHMS)})"


class WebAuthnUser(Base):
    """Kennung des Kontos beim Schluessel (``user.id`` in WebAuthn), einmal je Konto."""

    __tablename__ = "webauthn_user"
    __table_args__ = (
        CheckConstraint("length(handle) = 32", name="handle"),
        {"schema": SCHEMA},
    )

    user_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.user_account.id"), primary_key=True)
    handle: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    created_at: Mapped[datetime]


class WebAuthnCredential(Base):
    """Ein registrierter Schluessel; die Credential-ID gibt es nur einmal (MFA-01)."""

    __tablename__ = "webauthn_credential"
    __table_args__ = (
        CheckConstraint(_ALGORITHMS, name="algorithm"),
        CheckConstraint("sign_count >= 0", name="sign_count"),
        CheckConstraint("length(credential_id) BETWEEN 1 AND 1023", name="credential_id"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.user_account.id"), index=True)
    credential_id: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    public_key: Mapped[bytes] = mapped_column(LargeBinary)  # COSE
    algorithm: Mapped[int]
    sign_count: Mapped[int]  # bei der Registrierung
    aaguid: Mapped[str | None]
    transports: Mapped[Any] = mapped_column(JSONB)
    created_at: Mapped[datetime]


class WebAuthnCredentialLabel(Base):
    """Bezeichnung eines Schluessels; gueltig die juengste."""

    __tablename__ = "webauthn_credential_label"
    __table_args__ = (
        CheckConstraint(f"length(label) BETWEEN 1 AND {LABEL_MAX_LENGTH}", name="label"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    key_id: Mapped[int] = mapped_column(ForeignKey(_KEY), index=True)
    label: Mapped[str]
    at: Mapped[datetime]


class WebAuthnCredentialRevocation(Base):
    """Widerruf eines Schluessels, einmal je Schluessel. ``by_user_id`` ohne Fremdschluessel:
    Der Admin kann spaeter geloescht sein."""

    __tablename__ = "webauthn_credential_revocation"
    __table_args__ = (
        CheckConstraint(in_values("reason", KEY_REVOKE_REASONS), name="reason"),
        {"schema": SCHEMA},
    )

    key_id: Mapped[int] = mapped_column(ForeignKey(_KEY), primary_key=True)
    reason: Mapped[str]
    by_user_id: Mapped[int | None]
    at: Mapped[datetime]


class WebAuthnAssertion(Base):
    """Eine Anmeldung oder Bestaetigung mit dem Schluessel; daraus „zuletzt benutzt“ und der
    hoechste Zaehler (MFA-11)."""

    __tablename__ = "webauthn_assertion"
    __table_args__ = (
        CheckConstraint(in_values("purpose", ASSERTION_PURPOSES), name="purpose"),
        CheckConstraint("sign_count >= 0", name="sign_count"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    key_id: Mapped[int] = mapped_column(ForeignKey(_KEY), index=True)
    sign_count: Mapped[int]
    purpose: Mapped[str]
    at: Mapped[datetime]


class WebAuthnChallenge(Base):
    """Eine Challenge, gebunden an das Ticket der Anmeldung oder an die Sitzung (nur als
    SHA-256). Die Challenge selbst ist ohne den privaten Schluessel wertlos."""

    __tablename__ = "webauthn_challenge"
    __table_args__ = (
        CheckConstraint(in_values("purpose", CHALLENGE_PURPOSES), name="purpose"),
        CheckConstraint("length(challenge) = 32", name="challenge"),
        Index("ix_webauthn_challenge_user_id_created_at", "user_id", "created_at"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    purpose: Mapped[str]
    user_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.user_account.id"))
    binding_hash: Mapped[str]
    challenge: Mapped[bytes] = mapped_column(LargeBinary)
    expires_at: Mapped[datetime]
    created_at: Mapped[datetime]


class WebAuthnChallengeUsed(Base):
    """Die Challenge ist verbraucht; der Primaerschluessel macht das genau einmal moeglich."""

    __tablename__ = "webauthn_challenge_used"
    __table_args__ = {"schema": SCHEMA}  # noqa: RUF012

    challenge_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.webauthn_challenge.id"), primary_key=True
    )
    ok: Mapped[bool]
    at: Mapped[datetime]


class RecoveryCodeSet(Base):
    """Ein Satz Wiederherstellungscodes (MFA-04); gueltig der juengste ohne Widerruf."""

    __tablename__ = "recovery_code_set"
    __table_args__ = {"schema": SCHEMA}  # noqa: RUF012

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.user_account.id"), index=True)
    created_at: Mapped[datetime]


class RecoveryCodeSetRevocation(Base):
    __tablename__ = "recovery_code_set_revocation"
    __table_args__ = (
        CheckConstraint(in_values("reason", CODE_SET_REVOKE_REASONS), name="reason"),
        {"schema": SCHEMA},
    )

    set_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.recovery_code_set.id"), primary_key=True
    )
    reason: Mapped[str]
    at: Mapped[datetime]


class RecoveryCode(Base):
    """Ein Code, nur als SHA-256; derselbe Hash nirgends zweimal."""

    __tablename__ = "recovery_code"
    __table_args__ = (
        CheckConstraint("code_hash ~ '^[0-9a-f]{64}$'", name="code_hash"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    set_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.recovery_code_set.id"), index=True)
    code_hash: Mapped[str] = mapped_column(Text, unique=True)


class RecoveryCodeUsed(Base):
    __tablename__ = "recovery_code_used"
    __table_args__ = {"schema": SCHEMA}  # noqa: RUF012

    code_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.recovery_code.id"), primary_key=True)
    at: Mapped[datetime]


class SessionVerification(Base):
    """Womit eine Sitzung angemeldet oder zuletzt bestaetigt wurde (MFA-05)."""

    __tablename__ = "session_verification"
    __table_args__ = (
        CheckConstraint(in_values("method", VERIFY_METHODS), name="method"),
        Index("ix_session_verification_id_hash_id", "id_hash", "id"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    id_hash: Mapped[str] = mapped_column(ForeignKey(f"{SCHEMA}.session.id_hash"))
    method: Mapped[str]
    key_id: Mapped[int | None] = mapped_column(ForeignKey(_KEY))
    at: Mapped[datetime]


class SecondFactorEvent(Base):
    """Pruefprotokoll (MFA-08): wer wann was am zweiten Faktor eines Kontos geaendert hat.
    ``actor_user_id`` ohne Fremdschluessel: Der Admin kann spaeter geloescht sein."""

    __tablename__ = "second_factor_event"
    __table_args__ = (
        CheckConstraint(in_values("action", EVENT_ACTIONS), name="action"),
        CheckConstraint(in_values("via", EVENT_VIA), name="via"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.user_account.id"), index=True)
    action: Mapped[str]
    key_id: Mapped[int | None] = mapped_column(ForeignKey(_KEY))
    actor_user_id: Mapped[int | None]
    actor_name: Mapped[str | None]
    via: Mapped[str]
    at: Mapped[datetime]
