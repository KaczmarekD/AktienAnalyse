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
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Request

from va_contracts.bank import BankAccountV1, BankConnectionV1, HoldingsStatementV1

from ..models import (
    BankAccount,
    BankConnection,
    BankSource,
    CreateBankConnection,
    RenameBankConnection,
)
from ..ports import (
    BankConnectionConflict,
    BankConnectionEnded,
    BankConnectionInvalid,
    BankConnectionNotFound,
    BankFailed,
    BankFileInvalid,
    BankGateway,
    BankUnavailable,
    UnknownSource,
)
from .auth import DepotOwner
from .deps import NOT_FOUND, not_found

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
# Die ID ist ein bigint in depot-gateway
ConnectionId = Annotated[int, Path(ge=1, le=2**63 - 1)]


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
    except BankFailed as e:
        raise HTTPException(status_code=502, detail=str(e)) from e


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
