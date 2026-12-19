"""``/admin/users``: Nutzerverwaltung (D1.4, Rollen in docs/architecture/depot/nutzer.md).

Nur mit echter Admin-Sitzung, auch im Uebergang ohne Sitzungspflicht (``session_admin``). Ein Admin
vergibt Einmal-Passwoerter, der Nutzer ersetzt sie bei der ersten Anmeldung. Der Server schickt
nie ein Passwort zurueck. Am eigenen Konto deaktiviert und setzt ein Admin hier nichts zurueck.
Seit S04 sieht er, bis wann ein Konto nach Fehlversuchen gesperrt ist, und hebt die Sperre auf.
Seit D11.3 sieht er je Konto den Stand des zweiten Faktors (nur Zahlen) und setzt ihn zurueck
(MFA-07), nie am eigenen Konto: Dafuer gibt es ``/me/second-factor`` oder im Container
``python -m va_web_api.admin reset-second-factor``.

MFA-16: Jede Aenderung verlangt jedes Mal Passwort und zweiten Faktor des Admins (``confirmation``
im Body, sonst 428 und nichts passiert). Eine fruehere Bestaetigung zaehlt nicht, die Antwort des
Schluessels gilt genau einmal. Ohne eigenen Schluessel genuegt das Passwort. Den zweiten Faktor
anderer setzt aber nur zurueck, wer selbst einen Schluessel hat (409), und nur mit dessen Antwort
auf ``reset-second-factor/options`` fuer genau dieses Konto. ``_confirmed`` steht in jedem
aendernden Endpunkt an erster Stelle (``test_authz.py`` prueft es).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request

from ..identity.domain import InvalidUsername
from ..identity.ports import UserExists
from ..identity.second_factor_service import (
    ChallengeInvalid,
    ChangeConfirmation,
    KeyAnswerRequired,
    NeedsConfirmation,
    NoActiveKey,
    SecondFactorFailed,
    SecondFactorSummary,
    SecondFactorUnavailable,
    TooManyChallenges,
)
from ..identity.service import Account as AccountRecord
from ..identity.service import LoginLocked, OwnAccount, UnknownUser, WrongPassword
from ..models import (
    Account,
    AccountChange,
    AccountSecondFactor,
    AuthenticationChallenge,
    NewAccount,
    PasswordReset,
    PublicKeyCredentialRequestOptionsJSON,
)
from .auth import (
    FORBIDDEN,
    ME_RESPONSES,
    Identity,
    Session,
    SessionAdmin,
    disconnect,
    session_admin,
)
from .deps import path_ids

if TYPE_CHECKING:
    from ..identity.service import IdentityService, User

router = APIRouter(
    prefix="/admin/users",
    tags=["admin"],
    # S05: unmoegliche IDs im Pfad sind 404, erst nach der Anmeldung (wie in main.create_app)
    dependencies=[Depends(session_admin), Depends(path_ids)],
    responses={**ME_RESPONSES, **FORBIDDEN},
)

CONFIRMATION_RESPONSES: dict[int | str, dict[str, Any]] = {
    428: {"description": "Passwort oder zweiter Faktor des Admins fehlt oder stimmt nicht"},
    429: {"description": "Zu viele Fehlversuche in den Sitzungen des Admins"},
    503: {"description": "Zweiter Faktor nicht eingerichtet"},
}
CHANGE_RESPONSES: dict[int | str, dict[str, Any]] = {
    404: {"description": "Konto unbekannt"},
    409: {"description": "Nicht am eigenen Konto"},
    **CONFIRMATION_RESPONSES,
}
# Das UI zeigt diese Texte im Dialog
CONFIRM = "Bitte mit Passwort und zweitem Faktor bestätigen."
WRONG_PASSWORD = "Das Passwort stimmt nicht."
NOT_ACCEPTED = "Sicherheitsschlüssel oder Code nicht akzeptiert."
KEY_ONLY = "Das Zurücksetzen bestätigt nur der Sicherheitsschlüssel, kein Wiederherstellungscode."
CHALLENGE_INVALID = "Die Bestätigung ist abgelaufen. Bitte erneut versuchen."
LOCKED = "Zu viele Fehlversuche. Bitte in 15 Minuten erneut versuchen."
OWN_KEY = "Den zweiten Faktor anderer setzt nur zurück, wer einen eigenen Sicherheitsschlüssel hat."
UNAVAILABLE = "Der zweite Faktor ist nicht eingerichtet."
OWN_ACCOUNT = "Das eigene Konto geht hier nicht, nur unter „Konto“."
TOO_MANY = "Zu viele Anfragen. Bitte später erneut versuchen."

Change = Annotated[AccountChange, Body(default_factory=AccountChange)]


def _confirmed(
    identity: IdentityService,
    admin: User,
    session: str,
    change: AccountChange,
    *,
    reset_of: int | None = None,
) -> None:
    """Prueft die Bestaetigung des Admins und verbraucht sie (MFA-16), bevor sich etwas aendert.

    Alles, was an ihr fehlt oder falsch ist, ist 428: So unterscheidet der Aufrufer es von einem
    abgelehnten Namen oder Einmal-Passwort (400), und 401 heisst im UI „Sitzung abgelaufen“.
    """
    given = change.confirmation
    try:
        identity.confirm_change(
            admin,
            None
            if given is None
            else ChangeConfirmation(
                password=given.password,
                challenge_id=given.challenge_id,
                credential=None
                if given.credential is None
                else given.credential.model_dump(exclude_none=True),
                recovery_code=given.recovery_code,
            ),
            session=session,
            reset_of=reset_of,
        )
    except KeyAnswerRequired as e:
        raise HTTPException(status_code=428, detail=KEY_ONLY) from e
    except NeedsConfirmation as e:
        raise HTTPException(status_code=428, detail=CONFIRM) from e
    except WrongPassword as e:
        raise HTTPException(status_code=428, detail=WRONG_PASSWORD) from e
    except SecondFactorFailed as e:
        raise HTTPException(status_code=428, detail=NOT_ACCEPTED) from e
    except ChallengeInvalid as e:
        raise HTTPException(status_code=428, detail=CHALLENGE_INVALID) from e
    except LoginLocked as e:
        raise HTTPException(
            status_code=429, detail=LOCKED, headers={"Retry-After": str(e.retry_after_seconds)}
        ) from e
    except NoActiveKey as e:
        raise HTTPException(status_code=409, detail=OWN_KEY) from e
    except SecondFactorUnavailable as e:
        raise HTTPException(status_code=503, detail=UNAVAILABLE) from e


def _second_factor(summary: SecondFactorSummary | None) -> AccountSecondFactor | None:
    if summary is None:
        return None
    return AccountSecondFactor(
        available=summary.available,
        required=summary.required,
        must_enroll=summary.must_enroll,
        keys=summary.keys,
        recovery_codes_left=summary.recovery_codes_left,
        last_used_at=summary.last_used_at,
    )


def _account(record: AccountRecord) -> Account:
    return Account(
        id=record.id,
        username=record.username,
        role=record.role,  # type: ignore[arg-type]
        display_name=record.display_name,
        email=record.email,
        active=record.active,
        must_change_password=record.must_change_password,
        created_at=record.created_at,
        locked_until=record.locked_until,
        second_factor=_second_factor(record.second_factor),
    )


@router.get("")
def list_users(identity: Identity) -> list[Account]:
    """Alle Konten in der Reihenfolge, in der sie angelegt wurden."""
    return [_account(record) for record in identity.accounts()]


@router.post(
    "",
    status_code=201,
    responses={
        400: {"description": "Name, Mail-Adresse oder Einmal-Passwort ungueltig"},
        409: {"description": "Den Benutzernamen gibt es schon"},
        **CONFIRMATION_RESPONSES,
    },
)
def create_user(
    body: NewAccount, admin: SessionAdmin, session: Session, identity: Identity
) -> Account:
    """Legt ein Konto mit Einmal-Passwort an."""
    _confirmed(identity, admin, session, body)
    try:
        record = identity.create_account(
            body.username,
            body.one_time_password,
            role=body.role,
            display_name=body.display_name,
            email=body.email,
        )
    except UserExists as e:
        raise HTTPException(status_code=409, detail="Den Benutzernamen gibt es schon.") from e
    except (InvalidUsername, ValueError) as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return _account(record)


def _change(request: Request, action: Any) -> None:
    try:
        revoked = action()
    except UnknownUser as e:
        raise HTTPException(status_code=404, detail="Konto unbekannt") from e
    except OwnAccount as e:
        raise HTTPException(status_code=409, detail=OWN_ACCOUNT) from e
    except ValueError as e:  # schwaches Einmal-Passwort
        raise HTTPException(status_code=400, detail=str(e)) from e
    disconnect(request, revoked)


@router.post("/{user_id}/disable", status_code=204, responses=CHANGE_RESPONSES)
def disable_user(
    user_id: int,
    request: Request,
    admin: SessionAdmin,
    session: Session,
    identity: Identity,
    body: Change,
) -> None:
    """Deaktiviert ein Konto; alle seine Sitzungen enden."""
    _confirmed(identity, admin, session, body)
    _change(request, lambda: identity.set_active(admin, user_id, active=False))


@router.post("/{user_id}/enable", status_code=204, responses=CHANGE_RESPONSES)
def enable_user(
    user_id: int,
    request: Request,
    admin: SessionAdmin,
    session: Session,
    identity: Identity,
    body: Change,
) -> None:
    """Aktiviert ein Konto wieder; es braucht eine neue Anmeldung."""
    _confirmed(identity, admin, session, body)
    _change(request, lambda: identity.set_active(admin, user_id, active=True))


@router.post(
    "/{user_id}/unlock",
    status_code=204,
    responses={404: {"description": "Konto unbekannt"}, **CONFIRMATION_RESPONSES},
)
def unlock_user(
    user_id: int, admin: SessionAdmin, session: Session, identity: Identity, body: Change
) -> None:
    """Hebt die Sperre nach Fehlversuchen auf (S04), auch am eigenen Konto; die Sitzungen
    bleiben, wie sie sind."""
    _confirmed(identity, admin, session, body)
    try:
        identity.unlock(user_id, by=admin)
    except UnknownUser as e:
        raise HTTPException(status_code=404, detail="Konto unbekannt") from e


@router.post(
    "/{user_id}/reset-password",
    status_code=204,
    responses={**CHANGE_RESPONSES, 400: {"description": "Einmal-Passwort zu schwach"}},
)
def reset_password(
    user_id: int,
    body: PasswordReset,
    request: Request,
    admin: SessionAdmin,
    session: Session,
    identity: Identity,
) -> None:
    """Setzt ein Einmal-Passwort; alle Sitzungen des Kontos enden."""
    _confirmed(identity, admin, session, body)
    _change(request, lambda: identity.reset_password(admin, user_id, body.one_time_password))


@router.post(
    "/{user_id}/reset-second-factor/options",
    responses={
        404: {"description": "Konto unbekannt"},
        409: {"description": "Nicht am eigenen Konto, oder der Admin hat keinen Schluessel"},
        429: {"description": "Zu viele Anfragen"},
        503: {"description": "Zweiter Faktor nicht eingerichtet"},
    },
    response_model_exclude_none=True,  # wie /me/second-factor/confirm/options
)
def reset_second_factor_options(
    user_id: int, admin: SessionAdmin, session: Session, identity: Identity
) -> AuthenticationChallenge:
    """Frage an den Schluessel des Admins fuer das Zuruecksetzen genau dieses Kontos; aendert
    nichts. Die Antwort gehoert in ``confirmation`` von ``reset-second-factor``."""
    try:
        found = identity.reset_options(admin, user_id, session=session)
    except SecondFactorUnavailable as e:
        raise HTTPException(status_code=503, detail=UNAVAILABLE) from e
    except UnknownUser as e:
        raise HTTPException(status_code=404, detail="Konto unbekannt") from e
    except OwnAccount as e:
        raise HTTPException(status_code=409, detail=OWN_ACCOUNT) from e
    except NoActiveKey as e:
        raise HTTPException(status_code=409, detail=OWN_KEY) from e
    except TooManyChallenges as e:
        raise HTTPException(
            status_code=429, detail=TOO_MANY, headers={"Retry-After": str(e.retry_after_seconds)}
        ) from e
    return AuthenticationChallenge(
        challenge_id=found.challenge_id,
        public_key=PublicKeyCredentialRequestOptionsJSON.model_validate(found.options),
    )


@router.post(
    "/{user_id}/reset-second-factor",
    status_code=204,
    responses={
        **CHANGE_RESPONSES,
        409: {"description": "Nicht am eigenen Konto, oder der Admin hat keinen Schluessel"},
    },
)
def reset_second_factor(
    user_id: int,
    request: Request,
    admin: SessionAdmin,
    session: Session,
    identity: Identity,
    body: Change,
) -> None:
    """Widerruft alle Schluessel und Wiederherstellungscodes des Kontos (MFA-07); alle seine
    Sitzungen enden, danach meldet es sich nur mit dem Passwort an. Das Protokoll nennt den Admin.
    Nie am eigenen Konto und nur mit dem eigenen Schluessel auf die Frage von
    ``reset-second-factor/options`` (MFA-16); ohne Schluessel oder RP-ID bleibt das Kommando im
    Container."""
    _confirmed(identity, admin, session, body, reset_of=user_id)
    _change(
        request,
        lambda: identity.reset_second_factor(admin, user_id, by=admin.username).sessions,
    )
