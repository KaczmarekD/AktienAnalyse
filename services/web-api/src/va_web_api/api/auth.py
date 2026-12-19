"""``/auth`` und ``/me``: Anmelden, Abmelden, eigenes Konto (D1.1, ADR-0012).

Das Cookie enthaelt nur eine zufaellige Sitzungs-ID (``HttpOnly``, ``SameSite=Strict``, mit HTTPS
``Secure`` und Name ``__Host-va_session``). Die Datenbank kennt nur ihren SHA-256. Ohne
``WEB_API_IDENTITY_DATABASE_URL`` antworten die Endpunkte mit 503.

Seit D1.2 verlangen die uebrigen Router eine Sitzung (``current_user``, eingebunden in
``main.create_app``), Run-Start und Profil-Befehle zusaetzlich die Rolle Admin (``Admin``).

Seit D1.6 bestaetigt ``POST /auth/confirm-email`` eine neue Mail-Adresse, ohne Sitzung: Der
Link aus der Mail kann in einem anderen Browser geoeffnet werden, das Token ist der Nachweis.

Seit D11.2 (ADR-0015): Ein Konto mit Sicherheitsschluessel bekommt nach dem Passwort keine Sitzung,
sondern 200 mit den Optionen fuer den Schluessel und ein Ticket im Cookie ``__Host-va_login``
(5 Minuten, einmal). ``POST /auth/login/second-factor`` prueft die Antwort oder einen
Wiederherstellungscode und setzt erst dann das Sitzungs-Cookie. Ein Konto mit Pflicht ohne
Schluessel („Einrichtung noetig“) erreicht nur ``/me`` (403 wie beim Einmal-Passwort).
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from ..identity.domain import token_hash
from ..identity.second_factor_service import (
    LoginPending,
    SecondFactorFailed,
    SecondFactorUnavailable,
    TicketInvalid,
)
from ..identity.service import (
    LAN_USER,
    IdentityService,
    InvalidConfirmation,
    LoginFailed,
    LoginLocked,
    LoginResult,
    User,
)
from ..models import (
    EmailConfirmation,
    LoginChallenge,
    LoginRequest,
    Me,
    PublicKeyCredentialRequestOptionsJSON,
    SecondFactorAnswer,
    SessionState,
)
from ..settings import WebApiSettings

router = APIRouter(tags=["auth"])

UNAVAILABLE: dict[int | str, dict[str, Any]] = {
    503: {"description": "Anmeldung nicht eingerichtet (ohne Identitaets-Datenbank)"}
}
LOGIN_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {
        "model": LoginChallenge,
        "description": "Passwort richtig, der zweite Schritt fehlt; das Ticket steht im Cookie",
    },
    401: {"description": "Benutzername oder Passwort falsch"},
    429: {"description": "Zu viele Fehlversuche, voruebergehend gesperrt"},
    503: {
        "description": "Anmeldung nicht eingerichtet, oder das Konto hat einen Schluessel und "
        "der zweite Faktor ist nicht eingerichtet"
    },
}
SECOND_STEP_RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"description": "Anmeldung abgelaufen, oder Schluessel bzw. Code nicht akzeptiert"},
    429: {"description": "Zu viele Fehlversuche, voruebergehend gesperrt"},
    503: {"description": "Zweiter Faktor nicht eingerichtet"},
}
ME_RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"description": "Nicht angemeldet"},
    **UNAVAILABLE,
}


def _identity(request: Request) -> IdentityService:
    service = getattr(request.app.state, "identity", None)
    if service is None:
        raise HTTPException(status_code=503, detail="Anmeldung ist nicht eingerichtet")
    return service


def _settings(request: Request) -> WebApiSettings:
    return request.app.state.settings


Identity = Annotated[IdentityService, Depends(_identity)]
Settings = Annotated[WebApiSettings, Depends(_settings)]


UNAUTHORIZED: dict[int | str, dict[str, Any]] = {401: {"description": "Nicht angemeldet"}}
FORBIDDEN: dict[int | str, dict[str, Any]] = {403: {"description": "Nur fuer Admins"}}
# D1.4: Mit Einmal-Passwort geht nur das eigene Konto (``/me``) und Abmelden
MUST_CHANGE = "Bitte zuerst das Einmal-Passwort durch ein eigenes ersetzen."
# D11.2 (MFA-03): Pflicht ohne Schluessel, ebenso nur ``/me``
MUST_ENROLL = "Bitte zuerst einen Sicherheitsschluessel einrichten."
SECOND_FACTOR_UNAVAILABLE = "Der zweite Faktor ist nicht eingerichtet."
TICKET_INVALID = "Die Anmeldung ist abgelaufen. Bitte erneut anmelden."
SECOND_FACTOR_FAILED = "Sicherheitsschluessel oder Code nicht akzeptiert. Bitte erneut anmelden."


def _ensure_ready(user: User) -> None:
    """403, solange das Einmal-Passwort ersetzt (D1.4) oder ein Schluessel eingerichtet werden
    muss (D11.2)."""
    if user.must_change_password:
        raise HTTPException(status_code=403, detail=MUST_CHANGE)
    if user.must_enroll_second_factor:
        raise HTTPException(status_code=403, detail=MUST_ENROLL)


def _authenticated(request: Request, identity: IdentityService, settings: WebApiSettings) -> User:
    user = identity.authenticate(request.cookies.get(settings.cookie_name))
    if user is None:
        raise HTTPException(status_code=401, detail="Nicht angemeldet")
    return user


def session_user(request: Request, identity: Identity, settings: Settings) -> User:
    """Der Nutzer einer echten Sitzung, sonst 401; auch im Uebergang und mit Einmal-Passwort
    (``/me``)."""
    return _authenticated(request, identity, settings)


def current_user(request: Request, settings: Settings) -> User:
    """Wer eine Anfrage stellt (D1.2). Ohne Sitzungspflicht ``LAN_USER``, sonst 401 ohne Sitzung
    und 403 mit Einmal-Passwort (D1.4) oder bei „Einrichtung noetig“ (D11.2)."""
    if not settings.auth_required:
        return LAN_USER
    user = _authenticated(request, _identity(request), settings)
    _ensure_ready(user)
    return user


def require_admin(user: Annotated[User, Depends(current_user)]) -> User:
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Nur fuer Admins")
    return user


def session_admin(user: Annotated[User, Depends(session_user)]) -> User:
    """Ein Admin mit echter Sitzung, auch im Uebergang (Nutzerverwaltung, D1.4).

    Im Uebergang gilt sonst jeder im LAN als Admin und koennte das Passwort des echten Admins
    zuruecksetzen.
    """
    _ensure_ready(user)
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Nur fuer Admins")
    return user


def depot_owner(user: Annotated[User, Depends(session_user)]) -> User:
    """Wer Depots liest oder aendert (D3.2): immer eine echte Sitzung, auch im Uebergang ohne
    Sitzungspflicht (Depots gehoeren einer Person, nicht ``LAN_USER``), ohne Einmal-Passwort."""
    _ensure_ready(user)
    return user


def disconnect(request: Request, sessions: list[str]) -> None:
    """Trennt die WebSockets dieser Sitzungen (Hashes, D1.3). Die Endpunkte laufen im Threadpool,
    der Hub in der Event-Loop: deshalb ueber den Broadcaster."""
    broadcaster = getattr(request.app.state, "broadcaster", None)
    if broadcaster is not None:
        for session in sessions:
            broadcaster.close_session(session)


def session_hash(request: Request, settings: WebApiSettings) -> str | None:
    """Hash der Sitzung dieser Anfrage, falls ein Cookie da ist."""
    token = request.cookies.get(settings.cookie_name)
    return token_hash(token) if token else None


def _current_session(request: Request, settings: Settings) -> str:
    found = session_hash(request, settings)
    if found is None:  # session_user hat das Cookie schon geprueft
        raise HTTPException(status_code=401, detail="Nicht angemeldet")
    return found


# Hash der Sitzung dieser Anfrage; nur neben ``session_user`` oder ``session_admin``
Session = Annotated[str, Depends(_current_session)]
SessionUser = Annotated[User, Depends(session_user)]
CurrentUser = Annotated[User, Depends(current_user)]
Admin = Annotated[User, Depends(require_admin)]
DepotOwner = Annotated[User, Depends(depot_owner)]
SessionAdmin = Annotated[User, Depends(session_admin)]


def _locked(e: LoginLocked) -> HTTPException:
    return HTTPException(
        status_code=429,
        detail="Zu viele Fehlversuche. Bitte in 15 Minuten erneut versuchen.",
        headers={"Retry-After": str(e.retry_after_seconds)},
    )


def _cookie(response: Response, settings: WebApiSettings, name: str, value: str, age: int) -> None:
    response.set_cookie(
        name,
        value,
        max_age=age,
        path="/",
        secure=settings.cookie_secure,
        httponly=True,
        samesite="strict",
    )


def _forget_ticket(response: Response, settings: WebApiSettings) -> None:
    response.delete_cookie(
        settings.login_cookie_name,
        path="/",
        secure=settings.cookie_secure,
        httponly=True,
        samesite="strict",
    )


def _session_started(
    result: LoginResult, identity: IdentityService, settings: WebApiSettings
) -> Response:
    response = Response(status_code=204)
    _cookie(
        response,
        settings,
        settings.cookie_name,
        result.token,
        int(identity.sessions.absolute.total_seconds()),
    )
    return response


@router.post("/auth/login", status_code=204, responses=LOGIN_RESPONSES, response_class=Response)
def login(body: LoginRequest, request: Request, identity: Identity, settings: Settings) -> Response:
    """Meldet an und setzt das Sitzungs-Cookie; mit Sicherheitsschluessel stattdessen 200 mit den
    Optionen fuer den Schluessel und das Ticket als Cookie (D11.2)."""
    client = request.client.host if request.client else None
    try:
        result = identity.login(
            body.username,
            body.password,
            ip=client,
            user_agent=request.headers.get("user-agent"),
        )
    except LoginLocked as e:
        raise _locked(e) from e
    except LoginFailed as e:
        raise HTTPException(status_code=401, detail="Benutzername oder Passwort falsch") from e
    except SecondFactorUnavailable as e:
        raise HTTPException(status_code=503, detail=SECOND_FACTOR_UNAVAILABLE) from e
    if isinstance(result, LoginPending):
        challenge = LoginChallenge(
            methods=list(result.methods),  # type: ignore[arg-type]
            public_key=PublicKeyCredentialRequestOptionsJSON.model_validate(result.options),
            expires_at=result.expires_at,
        )
        response = JSONResponse(
            status_code=200, content=jsonable_encoder(challenge, exclude_none=True)
        )
        age = int((result.expires_at - identity.now()).total_seconds())
        _cookie(response, settings, settings.login_cookie_name, result.ticket, age)
        return response
    return _session_started(result, identity, settings)


@router.post(
    "/auth/login/second-factor",
    status_code=204,
    responses=SECOND_STEP_RESPONSES,
    response_class=Response,
)
def login_second_factor(
    body: SecondFactorAnswer, request: Request, identity: Identity, settings: Settings
) -> Response:
    """Zweiter Schritt (MFA-02): Antwort des Schluessels oder Wiederherstellungscode, das Ticket
    kommt als Cookie mit. Erfolg setzt das Sitzungs-Cookie; ein Fehlversuch verbraucht das
    Ticket und zaehlt fuer die Sperre (MFA-06)."""
    client = request.client.host if request.client else None
    try:
        result = identity.login_second_factor(
            request.cookies.get(settings.login_cookie_name),
            credential=None
            if body.credential is None
            else body.credential.model_dump(exclude_none=True),
            recovery_code=body.recovery_code,
            ip=client,
            user_agent=request.headers.get("user-agent"),
        )
    except LoginLocked as e:
        raise _locked(e) from e
    except SecondFactorUnavailable as e:
        raise HTTPException(status_code=503, detail=SECOND_FACTOR_UNAVAILABLE) from e
    except (TicketInvalid, SecondFactorFailed) as e:
        detail = TICKET_INVALID if isinstance(e, TicketInvalid) else SECOND_FACTOR_FAILED
        rejected = JSONResponse(status_code=401, content={"detail": detail})
        _forget_ticket(rejected, settings)
        return rejected
    response = _session_started(result, identity, settings)
    _forget_ticket(response, settings)
    return response


@router.post("/auth/logout", status_code=204, responses=UNAVAILABLE)
def logout(request: Request, response: Response, identity: Identity, settings: Settings) -> None:
    """Beendet die Sitzung auf dem Server, trennt ihre WebSockets und loescht das Cookie."""
    token = request.cookies.get(settings.cookie_name)
    identity.logout(token)
    if token:
        disconnect(request, [token_hash(token)])  # D1.3
    response.delete_cookie(
        settings.cookie_name,
        path="/",
        secure=settings.cookie_secure,
        httponly=True,
        samesite="strict",
    )


def me_of(user: User, identity: IdentityService | None = None) -> Me:
    """Das Konto fuer die Antwort; mit ``identity`` auch die Adresse, die auf ihre
    Bestaetigung wartet (D1.6)."""
    return Me(
        id=user.id,
        username=user.username,
        role=user.role,  # type: ignore[arg-type]
        display_name=user.display_name,
        email=user.email,
        must_change_password=user.must_change_password,
        pending_email=None if identity is None else identity.pending_email(user),
        email_confirmed_at=user.email_confirmed_at,
        second_factor_required=user.second_factor_required,
        must_enroll_second_factor=user.must_enroll_second_factor,
    )


@router.get("/me", responses=ME_RESPONSES)
def me(user: SessionUser, identity: Identity) -> Me:
    """Das eigene Konto."""
    return me_of(user, identity)


@router.get("/auth/session")
def current_session(request: Request, settings: Settings) -> SessionState:
    """Wer angemeldet ist, ohne 401 (D1.4). Das UI fragt das bei jedem Start; ein 401 stuende
    sonst bei jedem Aufruf der Anmeldeseite als Fehler in der Konsole des Browsers."""
    identity: IdentityService | None = getattr(request.app.state, "identity", None)
    user = (
        None
        if identity is None
        else identity.authenticate(request.cookies.get(settings.cookie_name))
    )
    return SessionState(user=None if user is None else me_of(user, identity))


INVALID_LINK = "Der Link ist ungueltig oder abgelaufen."


@router.post(
    "/auth/confirm-email",
    status_code=204,
    responses={400: {"description": INVALID_LINK}, **UNAVAILABLE},
)
def confirm_email(body: EmailConfirmation, identity: Identity) -> None:
    """Bestaetigt eine neue Mail-Adresse mit dem Token aus dem Link (einmalig, 24 h, nur
    die juengste Anfrage). Ohne Sitzung: Das Token ist der Nachweis."""
    try:
        identity.confirm_email(body.token)
    except InvalidConfirmation as e:
        raise HTTPException(status_code=400, detail=INVALID_LINK) from e
