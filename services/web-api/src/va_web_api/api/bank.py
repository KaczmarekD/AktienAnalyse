"""``/bank``: Depotquellen bei depot-gateway (D8.4, docs/architecture/depot/bankanbindung.md).

depot-gateway liest Bestaende aus Dateien in fremdem Format, ab D9 auch von Banken, nur lesend
(ADR-0014). Das web-api fragt ihn per Request/Reply, jede Anfrage signiert mit ``BANK_RPC_KEY``.

- ``GET /bank/sources``: die Quellen mit Faehigkeiten und Anmeldeart, heute nur Dateien. Das
  eigene Format steht nicht darin, es braucht depot-gateway nicht.
- Eine Datei in fremdem Format liest ``parsed`` fuer den Import der Depots (``api/depots.py``):
  unbekanntes Format oder unlesbare Datei 422 (mit dem Grund des Adapters), Fehler im Adapter
  502, ohne depot-gateway (keine Verbindung, kein Schluessel, keine Antwort) 503.
- Nur mit echter Sitzung wie die Depots.
- Seit D9.1 die Bankverbindungen einer Person (BANK-08, NUT-03): ``/bank/connections`` anlegen
  (Bank, Anmeldename, Name; nie eine PIN), umbenennen, beenden, Konten lesen (nur maskiert).
  depot-gateway speichert sie im Schema ``bank`` und prueft den Besitz selbst; eine fremde ist
  404 wie eine unbekannte. Eine beendete bleibt beendet (409 beim Umbenennen), ein zweites
  Beenden aendert nichts. Nur lesender Zugriff: Dieses System erteilt keine Auftraege.
- Seit D9.3a die Abrufe (BANK-06, 07, 14): ``POST /bank/connections/{id}/syncs`` mit der PIN
  startet einen (202, er laeuft in depot-gateway weiter), ``GET /bank/syncs/{id}`` liest den
  Stand (mit dem Bild der Freigabe), ``POST …/tan`` antwortet auf die Freigabe, ``POST …/cancel``
  bricht ab. Den Fortschritt meldet der WebSocket an ``user:<id>``. Je Verbindung ein Abruf
  (409) und hoechstens drei je Stunde (429), beides prueft depot-gateway. PIN und TAN stehen in
  keiner Antwort und keinem Log; ein 422 wiederholt keine Eingabe (``main.PASSWORD_PATHS``).
  Eine echte Bank nur ueber HTTPS (NUT-07): Ohne ``WEB_API_COOKIE_SECURE`` (das Cookie nur ueber
  HTTPS) startet ein Abruf nur bei der Testbank, sonst 403. Das Schema der Anfrage sieht das
  web-api nicht, nginx hinter dem Reverse-Proxy von DSM meldet ``http``.
- Seit D9.3c fragt der Start portfolio nach den Verrechnungskonten der Verbindung, die ein Depot
  als Kasse eingeschaltet hat, und gibt sie depot-gateway mit: Nur fuer sie holt er den Saldo.
  Ohne portfolio startet der Abruf ohne Kasse.
"""

from __future__ import annotations

import base64
import logging
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Request

from va_contracts.bank import (
    SYNC_ID_PATTERN,
    BankAccountV1,
    BankConnectionV1,
    BankSyncV1,
    HoldingsStatementV1,
)

from ..models import (
    AnswerBankSync,
    BankAccount,
    BankChallenge,
    BankConnection,
    BankSource,
    BankSync,
    CreateBankConnection,
    RenameBankConnection,
    StartBankSync,
)
from ..ports import (
    BankConnectionConflict,
    BankConnectionEnded,
    BankConnectionInvalid,
    BankConnectionNotFound,
    BankFailed,
    BankFileInvalid,
    BankGateway,
    BankSyncConflict,
    BankSyncLimited,
    BankSyncNotFound,
    BankUnavailable,
    UnknownSource,
)
from .auth import DepotOwner, Settings
from .deps import NOT_FOUND, not_found

log = logging.getLogger(__name__)

router = APIRouter(tags=["bank"])

UNAVAILABLE: dict[int | str, dict[str, Any]] = {
    503: {"description": "depot-gateway nicht erreichbar oder ohne Schluessel"}
}
PARSE: dict[int | str, dict[str, Any]] = {
    422: {"description": "Unbekanntes Format oder Datei nicht lesbar (mit Grund)"},
    502: {"description": "Der Adapter fuer das Format ist gescheitert"},
}
# D9.1: Bankverbindungen
CONNECTION: dict[int | str, dict[str, Any]] = {
    **NOT_FOUND,
    **UNAVAILABLE,
    502: {"description": "depot-gateway kann die Bankverbindungen gerade nicht lesen"},
}
CHANGE: dict[int | str, dict[str, Any]] = {
    **CONNECTION,
    409: {"description": "Bankverbindung beendet oder Zugang schon verbunden"},
    422: {"description": "Bank nicht angeboten, zu viele Verbindungen oder Eingabe falsch"},
}
# D9.3a: Abrufe
SYNC: dict[int | str, dict[str, Any]] = {
    **NOT_FOUND,
    **UNAVAILABLE,
    502: {"description": "depot-gateway kann den Abruf gerade nicht fuehren"},
}
START: dict[int | str, dict[str, Any]] = {
    **SYNC,
    403: {"description": "Eine echte Bank nur ueber HTTPS"},
    409: {"description": "Bankverbindung beendet oder Abruf laeuft schon"},
    422: {"description": "Bank nicht angeboten oder Eingabe falsch"},
    429: {"description": "Hoechstens drei Abrufe je Bankverbindung und Stunde"},
}
ANSWER: dict[int | str, dict[str, Any]] = {
    **SYNC,
    409: {"description": "Der Abruf wartet gerade auf keine Antwort"},
}
# Ohne HTTPS nur diese Quellen: Die Testbank (nur mit DEPOT_GATEWAY_FAKE_BANK) kennt keine
# echte PIN
TEST_BANKS = frozenset({"fake-bank"})
# Die ID ist ein bigint in depot-gateway
ConnectionId = Annotated[int, Path(ge=1, le=2**63 - 1)]
SyncId = Annotated[str, Path(pattern=SYNC_ID_PATTERN)]


def _gateway(request: Request) -> BankGateway:
    gateway = getattr(request.app.state, "bank", None)
    if gateway is None:
        raise BankUnavailable("depot-gateway")
    return gateway


Gateway = Annotated[BankGateway, Depends(_gateway)]


@router.get(
    "/bank/sources",
    responses={**UNAVAILABLE, 502: {"description": "depot-gateway nennt seine Quellen nicht"}},
)
def bank_sources(gateway: Gateway) -> list[BankSource]:
    """Die Depotquellen von depot-gateway (BANK-02); in D8 nur Dateien in fremdem Format."""
    try:
        sources = gateway.sources()
    except BankFailed as e:
        raise HTTPException(status_code=502, detail=str(e)) from e
    return [BankSource.model_validate(source.model_dump()) for source in sources]


def parsed(request: Request, source: str, content: bytes) -> HoldingsStatementV1:
    """Die Datei als normierter Bestand; die Fehler von depot-gateway als Antwort."""
    try:
        return _gateway(request).parse_file(source, content)
    except UnknownSource as e:
        raise HTTPException(status_code=422, detail=f"Unbekanntes Dateiformat: {source}") from e
    except BankFileInvalid as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    except BankFailed as e:
        raise HTTPException(status_code=502, detail=str(e)) from e


# --- D9.1: Bankverbindungen ---------------------------------------------------------------


def _guarded[T](work: Callable[[], T]) -> T:
    """Die Fehler des Ports als Antwort; depot-gateway nennt nichts aus fremden Verbindungen."""
    try:
        return work()
    except BankConnectionNotFound as e:
        raise not_found("Bankverbindung") from e
    except BankConnectionEnded as e:
        raise HTTPException(status_code=409, detail="Die Bankverbindung ist beendet") from e
    except BankConnectionConflict as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except BankConnectionInvalid as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    except BankSyncNotFound as e:
        raise not_found("Abruf") from e
    except BankSyncConflict as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except BankSyncLimited as e:
        raise HTTPException(status_code=429, detail=str(e)) from e
    except BankFailed as e:
        raise HTTPException(status_code=502, detail=str(e)) from e


def check_depot_account(
    request: Request,
    user_id: int,
    connection_id: int,
    account_id: int,
    cash_account_id: int | None = None,
) -> None:
    """D9.3b: Verbindung und Depotkonto gehoeren dem Nutzer (depot-gateway prueft den Besitz).
    Fremd oder unbekannt 404, beendet 409, kein Depotkonto dieser Verbindung 422. D9.3c: ebenso
    das Verrechnungskonto, ein Konto der Art ``cash`` derselben Verbindung (sonst 422)."""
    gateway = _gateway(request)
    connections = _guarded(lambda: gateway.connections(user_id))
    connection = next((c for c in connections if c.id == connection_id), None)
    if connection is None:
        raise not_found("Bankverbindung")
    if connection.status != "active":
        raise HTTPException(status_code=409, detail="Die Bankverbindung ist beendet")
    accounts = _guarded(lambda: gateway.accounts(user_id, connection_id))
    if not any(a.id == account_id and a.kind == "depot" for a in accounts):
        raise HTTPException(status_code=422, detail="Kein Depotkonto dieser Bankverbindung")
    if cash_account_id is not None and not any(
        a.id == cash_account_id and a.kind == "cash" for a in accounts
    ):
        raise HTTPException(status_code=422, detail="Kein Verrechnungskonto dieser Bankverbindung")


def _cash_accounts(request: Request, user_id: int, connection_id: int) -> list[int]:
    """D9.3c: die Verrechnungskonten, die ein Depot des Nutzers als Kasse eingeschaltet hat.
    Ohne portfolio keine: Der Abruf holt dann keinen Saldo, der Bestand kommt trotzdem."""
    directory = getattr(request.app.state, "depots", None)
    if directory is None:
        return []
    try:
        return directory.cash_accounts(user_id, connection_id)
    except Exception as error:  # Kasse ist Zugabe: ohne sie startet der Abruf
        log.warning("Verrechnungskonten nicht gelesen (%s), Abruf ohne Kasse", type(error).__name__)
        return []


def _connection(connection: BankConnectionV1) -> BankConnection:
    return BankConnection.model_validate(connection.model_dump())


def _account(account: BankAccountV1) -> BankAccount:
    return BankAccount.model_validate(account.model_dump())


@router.get("/bank/connections", responses=CONNECTION)
def list_connections(user: DepotOwner, gateway: Gateway) -> list[BankConnection]:
    """Die eigenen Bankverbindungen, auch beendete, in der Reihenfolge des Anlegens."""
    return [_connection(c) for c in _guarded(lambda: gateway.connections(user.id))]


@router.post("/bank/connections", status_code=201, responses=CHANGE)
def create_connection(
    user: DepotOwner, gateway: Gateway, body: CreateBankConnection
) -> BankConnection:
    """Eine neue Verbindung zu einer Bank aus ``/bank/sources`` (Art ``bank``). Die PIN kommt
    erst mit dem Abruf, gespeichert wird sie nie."""
    return _connection(
        _guarded(
            lambda: gateway.create_connection(
                user.id, source=body.source, login_name=body.login_name, label=body.label
            )
        )
    )


@router.put("/bank/connections/{connection_id}", responses=CHANGE)
def rename_connection(
    user: DepotOwner, gateway: Gateway, connection_id: ConnectionId, body: RenameBankConnection
) -> BankConnection:
    """Neuer Name (neue Zeile, der Verlauf bleibt); eine beendete Verbindung ergibt 409."""
    return _connection(
        _guarded(lambda: gateway.rename_connection(user.id, connection_id, label=body.label))
    )


@router.post("/bank/connections/{connection_id}/end", responses=CONNECTION)
def end_connection(
    user: DepotOwner, gateway: Gateway, connection_id: ConnectionId
) -> BankConnection:
    """Beendet die Verbindung endgueltig; ein zweites Mal aendert nichts. Geloescht wird nichts,
    der gespeicherte Zustand der Bank-Sitzung gilt danach nicht mehr."""
    return _connection(_guarded(lambda: gateway.end_connection(user.id, connection_id)))


@router.get("/bank/connections/{connection_id}/accounts", responses=CONNECTION)
def connection_accounts(
    user: DepotOwner, gateway: Gateway, connection_id: ConnectionId
) -> list[BankAccount]:
    """Die Konten der Verbindung, nur maskiert; leer bis zum ersten Abruf."""
    return [_account(a) for a in _guarded(lambda: gateway.accounts(user.id, connection_id))]


# --- D9.3a: Abrufe ------------------------------------------------------------------------


def _sync(sync: BankSyncV1) -> BankSync:
    challenge = sync.challenge
    return BankSync(
        sync_id=sync.sync_id,
        connection_id=sync.connection_id,
        state=sync.state,
        changed_at=sync.changed_at,
        challenge=None
        if challenge is None
        else BankChallenge(
            kind=challenge.kind,
            text=challenge.text,
            deadline=challenge.deadline,
            number=challenge.number,
            polling=challenge.polling,
            has_image=challenge.has_image,
            # Base64 wie in einer data:-URL (nicht die URL-sichere Variante von pydantic)
            image=None if challenge.image is None else base64.b64encode(challenge.image).decode(),
        ),
        reason=sync.reason,
        text=sync.text,
        accounts=[_account(a) for a in sync.accounts],
    )


def _test_bank_only(gateway: BankGateway, user_id: int, connection_id: int) -> None:
    """Ohne HTTPS (``WEB_API_COOKIE_SECURE=false``) nur die Testbank: Eine echte PIN liefe sonst
    im Klartext durchs Netz."""
    connections = _guarded(lambda: gateway.connections(user_id))
    connection = next((c for c in connections if c.id == connection_id), None)
    if connection is None:
        raise not_found("Bankverbindung")
    if connection.source not in TEST_BANKS:
        raise HTTPException(status_code=403, detail="Abrufe bei einer Bank nur über HTTPS")


@router.post("/bank/connections/{connection_id}/syncs", status_code=202, responses=START)
def start_sync(
    request: Request,
    user: DepotOwner,
    gateway: Gateway,
    settings: Settings,
    connection_id: ConnectionId,
    body: StartBankSync,
) -> BankSync:
    """Startet einen Abruf mit der PIN (BANK-06). Die Antwort kommt sofort, der Abruf laeuft in
    depot-gateway weiter; seinen Stand meldet der WebSocket an ``user:<id>``, sonst
    ``GET /bank/syncs/{id}``. Die PIN wird nie gespeichert. Ein zweiter Abruf derselben
    Verbindung ist 409, mehr als drei je Stunde 429 (BANK-14). Den Saldo eines
    Verrechnungskontos holt er nur, wenn ein Depot ihn als Kasse eingeschaltet hat (D9.3c)."""
    if not settings.cookie_secure:
        _test_bank_only(gateway, user.id, connection_id)
    cash = _cash_accounts(request, user.id, connection_id)
    return _sync(
        _guarded(
            lambda: gateway.start_sync(user.id, connection_id, pin=body.pin, cash_account_ids=cash)
        )
    )


@router.get("/bank/syncs/{sync_id}", responses=SYNC)
def get_sync(user: DepotOwner, gateway: Gateway, sync_id: SyncId) -> BankSync:
    """Der Stand eines eigenen Abrufs, bei chipTAN QR mit Bild; ein fremder ist 404 wie ein
    unbekannter. Nach dem Ende vergisst depot-gateway den Abruf (dann 404)."""
    return _sync(_guarded(lambda: gateway.sync(user.id, sync_id)))


@router.post("/bank/syncs/{sync_id}/tan", responses=ANSWER)
def answer_sync(
    user: DepotOwner, gateway: Gateway, sync_id: SyncId, body: AnswerBankSync
) -> BankSync:
    """Antwort auf die Freigabe: die TAN, ohne TAN „in der App freigegeben“. Wartet der Abruf
    gerade auf keine Antwort, 409."""
    return _sync(_guarded(lambda: gateway.answer_sync(user.id, sync_id, tan=body.tan)))


@router.post("/bank/syncs/{sync_id}/cancel", responses=SYNC)
def cancel_sync(user: DepotOwner, gateway: Gateway, sync_id: SyncId) -> BankSync:
    """Bricht den Abruf ab. War der Bestand schon unterwegs, endet er trotzdem mit ``done``."""
    return _sync(_guarded(lambda: gateway.cancel_sync(user.id, sync_id)))
