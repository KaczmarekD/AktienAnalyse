"""``/me/second-factor``: Sicherheitsschluessel und Wiederherstellungscodes am eigenen Konto (D11.2).

Immer mit echter Sitzung (``session_user``), auch bei „Einrichtung noetig“: Hier richtet ein Konto
mit Pflicht seinen ersten Schluessel ein. Mit Einmal-Passwort erst das Passwort (403).

- Der erste Schluessel braucht das aktuelle Passwort, jeder weitere, das Entfernen und neue Codes
  eine frische Bestaetigung mit Schluessel oder Code in dieser Sitzung (428 ohne sie, MFA-05).
- Ein fremder oder widerrufener Schluessel ist 404. Ohne RP-ID antworten alle Endpunkte ausser dem
  Stand mit 503 (MFA-09); der Stand sagt es mit ``available``, damit das UI ohne Fehler in der
  Konsole auskommt.
- Eine falsche Antwort ist 400, nie 401: Das UI liest 401 als „Sitzung abgelaufen“.
- Alle Pfade liegen unter ``main.PASSWORD_PATHS``: ein 422 wiederholt weder Passwort noch Code.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from ..identity.second_factor import InvalidLabel
from ..identity.second_factor_ports import CredentialExists, TooManyKeys, UnknownKey
from ..identity.second_factor_service import (
    ChallengeInvalid,
    InvalidRecoveryCodes,
    LastKeyRequired,
    NeedsConfirmation,
    NoActiveKey,
    SecondFactorFailed,
    SecondFactorUnavailable,
    TooManyChallenges,
)
from ..identity.service import LoginLocked, User, WrongPassword
from ..models import (
    AuthenticationChallenge,
    KeyLabel,
    KeyOptionsRequest,
    KeyRegistration,
    PublicKeyCredentialCreationOptionsJSON,
    PublicKeyCredentialRequestOptionsJSON,
    RecoveryCodeSet,
    RegistrationChallenge,
    SecondFactorConfirm,
    SecondFactorConfirmation,
    SecondFactorEvent,
    SecondFactorKey,
    SecondFactorState,
)
from .auth import (
    ME_RESPONSES,
    MUST_CHANGE,
    SECOND_FACTOR_UNAVAILABLE,
    Identity,
    SessionUser,
    Settings,
    disconnect,
    session_hash,
    session_user,
)
from .deps import path_ids

if TYPE_CHECKING:
    from ..identity.second_factor_ports import WebAuthnKey

router = APIRouter(
    tags=["second-factor"],
    # S05: unmoegliche IDs im Pfad sind 404, erst nach der Anmeldung (wie in api/admin.py)
    dependencies=[Depends(session_user), Depends(path_ids)],
)

KeyId = int
NEEDS_CONFIRMATION = "Bitte zuerst mit dem Sicherheitsschluessel oder einem Code bestaetigen."
NO_KEY = "Das Konto hat keinen aktiven Sicherheitsschluessel."
CHALLENGE_INVALID = "Die Anfrage ist abgelaufen. Bitte erneut versuchen."
NOT_ACCEPTED = "Sicherheitsschluessel oder Code nicht akzeptiert."
UNKNOWN_KEY = "Schluessel unbekannt oder schon entfernt"

COMMON: dict[int | str, dict[str, Any]] = {
    403: {"description": "Erst das Einmal-Passwort ersetzen"},
    503: {"description": "Zweiter Faktor nicht eingerichtet"},
    **ME_RESPONSES,
}
CONFIRMED: dict[int | str, dict[str, Any]] = {
    428: {"description": "Frische Bestaetigung noetig"},
    **COMMON,
}


def _session(request: Request, settings: Settings) -> str:
    found = session_hash(request, settings)
    if found is None:  # session_user hat das Cookie schon geprueft
        raise HTTPException(status_code=401, detail="Nicht angemeldet")
    return found


def _ready(user: SessionUser) -> User:
    if user.must_change_password:
        raise HTTPException(status_code=403, detail=MUST_CHANGE)
    return user


Session = Annotated[str, Depends(_session)]
Owner = Annotated[User, Depends(_ready)]


def _unavailable() -> HTTPException:
    return HTTPException(status_code=503, detail=SECOND_FACTOR_UNAVAILABLE)


def _key(key: WebAuthnKey) -> SecondFactorKey:
    return SecondFactorKey(
        id=key.id,
        label=key.label,
        created_at=key.created_at,
        last_used_at=key.last_used_at,
        transports=list(key.transports),
        aaguid=key.aaguid,
    )


def _locked(e: LoginLocked | TooManyChallenges) -> HTTPException:
    return HTTPException(
        status_code=429,
        detail="Zu viele Versuche. Bitte spaeter erneut versuchen.",
        headers={"Retry-After": str(e.retry_after_seconds)},
    )


@router.get("/me/second-factor", responses=ME_RESPONSES)
def second_factor_state(
    user: SessionUser, identity: Identity, session: Session
) -> SecondFactorState:
    """Stand am eigenen Konto: Pflicht, aktive Schluessel, uebrige Codes, Bestaetigung, Protokoll."""
    status = identity.second_factor_status(user, session=session)
    return SecondFactorState(
        available=status.available,
        required=status.required,
        must_enroll=status.must_enroll,
        keys=[_key(k) for k in status.keys],
        recovery_codes_left=status.recovery_codes_left,
        confirmed_until=status.confirmed_until,
        events=[
            SecondFactorEvent(
                action=e.action,
                key_id=e.key_id,
                via=e.via,  # type: ignore[arg-type]
                actor_user_id=e.actor_user_id,
                actor_name=e.actor_name,
                at=e.at,
            )
            for e in status.events
        ],
    )


@router.post(
    "/me/second-factor/confirm/options",
    responses={409: {"description": NO_KEY}, 429: {"description": "Zu viele Anfragen"}, **COMMON},
    # Der Browser liest die Optionen mit parse...OptionsFromJSON: null statt eines fehlenden
    # Felds lehnt er ab
    response_model_exclude_none=True,
)
def confirm_options(user: Owner, identity: Identity, session: Session) -> AuthenticationChallenge:
    """Optionen fuer die frische Bestaetigung mit dem Schluessel."""
    try:
        found = identity.confirm_options(user, session=session)
    except SecondFactorUnavailable as e:
        raise _unavailable() from e
    except NoActiveKey as e:
        raise HTTPException(status_code=409, detail=NO_KEY) from e
    except TooManyChallenges as e:
        raise _locked(e) from e
    return AuthenticationChallenge(
        challenge_id=found.challenge_id,
        public_key=PublicKeyCredentialRequestOptionsJSON.model_validate(found.options),
    )


@router.post(
    "/me/second-factor/confirm",
    responses={
        400: {"description": NOT_ACCEPTED},
        409: {"description": NO_KEY},
        429: {"description": "Zu viele Fehlversuche"},
        **COMMON,
    },
)
def confirm(
    body: SecondFactorConfirm, user: Owner, identity: Identity, session: Session
) -> SecondFactorConfirmation:
    """Frische Bestaetigung mit Schluessel oder Code; gilt 10 Minuten in dieser Sitzung.
    Fehlversuche zaehlen fuer die Sperre des Kontos."""
    try:
        until = identity.confirm(
            user,
            session=session,
            challenge_id=body.challenge_id,
            credential=None
            if body.credential is None
            else body.credential.model_dump(exclude_none=True),
            recovery_code=body.recovery_code,
        )
    except SecondFactorUnavailable as e:
        raise _unavailable() from e
    except NoActiveKey as e:
        raise HTTPException(status_code=409, detail=NO_KEY) from e
    except LoginLocked as e:
        raise _locked(e) from e
    except ChallengeInvalid as e:
        raise HTTPException(status_code=400, detail=CHALLENGE_INVALID) from e
    except SecondFactorFailed as e:
        raise HTTPException(status_code=400, detail=NOT_ACCEPTED) from e
    return SecondFactorConfirmation(confirmed_until=until)


@router.post(
    "/me/second-factor/keys/options",
    responses={
        400: {"description": "Passwort falsch"},
        429: {"description": "Zu viele Fehlversuche oder Anfragen"},
        **CONFIRMED,
    },
    response_model_exclude_none=True,  # wie bei confirm/options
)
def key_options(
    body: KeyOptionsRequest, user: Owner, identity: Identity, session: Session
) -> RegistrationChallenge:
    """Optionen zum Registrieren: der erste Schluessel mit dem aktuellen Passwort, jeder weitere
    mit frischer Bestaetigung."""
    try:
        found = identity.registration_options(user, session=session, password=body.password)
    except SecondFactorUnavailable as e:
        raise _unavailable() from e
    except NeedsConfirmation as e:
        raise HTTPException(status_code=428, detail=NEEDS_CONFIRMATION) from e
    except (LoginLocked, TooManyChallenges) as e:
        raise _locked(e) from e
    except WrongPassword as e:
        raise HTTPException(status_code=400, detail="Das Passwort stimmt nicht.") from e
    return RegistrationChallenge(
        challenge_id=found.challenge_id,
        public_key=PublicKeyCredentialCreationOptionsJSON.model_validate(found.options),
    )


@router.post(
    "/me/second-factor/keys",
    status_code=201,
    responses={
        400: {"description": "Antwort ungueltig oder Anfrage abgelaufen"},
        409: {"description": "Schluessel schon registriert"},
        422: {"description": "Bezeichnung ungueltig oder zu viele Schluessel"},
        **COMMON,
    },
)
def register_key(
    body: KeyRegistration, request: Request, user: Owner, identity: Identity, session: Session
) -> SecondFactorKey:
    """Speichert den Schluessel. Mit dem ersten enden alle anderen Sitzungen des Kontos."""
    try:
        registered = identity.register_key(
            user,
            session=session,
            challenge_id=body.challenge_id,
            label=body.label,
            credential=body.credential.model_dump(exclude_none=True),
        )
    except SecondFactorUnavailable as e:
        raise _unavailable() from e
    except InvalidLabel as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    except ChallengeInvalid as e:
        raise HTTPException(status_code=400, detail=CHALLENGE_INVALID) from e
    except SecondFactorFailed as e:
        raise HTTPException(
            status_code=400, detail="Die Antwort des Schluessels ist ungueltig."
        ) from e
    except CredentialExists as e:
        raise HTTPException(
            status_code=409, detail="Dieser Schluessel ist schon registriert."
        ) from e
    except TooManyKeys as e:
        raise HTTPException(status_code=422, detail="Hoechstens 10 Schluessel je Konto.") from e
    disconnect(request, registered.revoked_sessions)
    return _key(registered.key)


@router.put(
    "/me/second-factor/keys/{key_id}",
    responses={404: {"description": UNKNOWN_KEY}, 422: {"description": "Ungueltig"}, **COMMON},
)
def rename_key(key_id: KeyId, body: KeyLabel, user: Owner, identity: Identity) -> SecondFactorKey:
    """Neue Bezeichnung, ohne Bestaetigung."""
    try:
        return _key(identity.rename_key(user, key_id, body.label))
    except SecondFactorUnavailable as e:
        raise _unavailable() from e
    except UnknownKey as e:
        raise HTTPException(status_code=404, detail=UNKNOWN_KEY) from e
    except InvalidLabel as e:
        raise HTTPException(status_code=422, detail=str(e)) from e


@router.post(
    "/me/second-factor/keys/{key_id}/revoke",
    status_code=204,
    response_class=Response,
    responses={
        404: {"description": UNKNOWN_KEY},
        409: {"description": "Der letzte Schluessel bleibt, solange die Pflicht gilt"},
        **CONFIRMED,
    },
)
def revoke_key(
    key_id: KeyId, request: Request, user: Owner, identity: Identity, session: Session
) -> Response:
    """Entfernt einen eigenen Schluessel; alle anderen Sitzungen enden."""
    try:
        revoked = identity.revoke_key(user, key_id, session=session)
    except SecondFactorUnavailable as e:
        raise _unavailable() from e
    except UnknownKey as e:
        raise HTTPException(status_code=404, detail=UNKNOWN_KEY) from e
    except NeedsConfirmation as e:
        raise HTTPException(status_code=428, detail=NEEDS_CONFIRMATION) from e
    except LastKeyRequired as e:
        raise HTTPException(
            status_code=409,
            detail="Der letzte Schluessel bleibt: Fuer dieses Konto ist der zweite Faktor Pflicht.",
        ) from e
    disconnect(request, revoked)
    return Response(status_code=204)


@router.post(
    "/me/second-factor/recovery-codes",
    status_code=204,
    response_class=Response,
    responses={
        409: {"description": NO_KEY},
        422: {"description": "Codes ungueltig"},
        **CONFIRMED,
    },
)
def replace_recovery_codes(
    body: RecoveryCodeSet, user: Owner, identity: Identity, session: Session
) -> Response:
    """Neuer Satz Wiederherstellungscodes, im Browser erzeugt; der alte endet. Gespeichert wird nur
    der SHA-256 jedes Codes."""
    try:
        identity.replace_recovery_codes(user, list(body.codes), session=session)
    except SecondFactorUnavailable as e:
        raise _unavailable() from e
    except NoActiveKey as e:
        raise HTTPException(status_code=409, detail=NO_KEY) from e
    except NeedsConfirmation as e:
        raise HTTPException(status_code=428, detail=NEEDS_CONFIRMATION) from e
    except InvalidRecoveryCodes as e:
        raise HTTPException(status_code=422, detail=e.problems) from e
    return Response(status_code=204)
