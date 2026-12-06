"""``/bank``: Depotquellen bei depot-gateway (D8.4, docs/architecture/depot/bankanbindung.md).

depot-gateway liest Bestaende aus Dateien in fremdem Format, ab D9 auch von Banken, nur lesend
(ADR-0014). Das web-api fragt ihn per Request/Reply, jede Anfrage signiert mit ``BANK_RPC_KEY``.

- ``GET /bank/sources``: die Quellen mit Faehigkeiten und Anmeldeart, heute nur Dateien. Das
  eigene Format steht nicht darin, es braucht depot-gateway nicht.
- Eine Datei in fremdem Format liest ``parsed`` fuer den Import der Depots (``api/depots.py``):
  unbekanntes Format oder unlesbare Datei 422 (mit dem Grund des Adapters), Fehler im Adapter
  502, ohne depot-gateway (keine Verbindung, kein Schluessel, keine Antwort) 503.
- Nur mit echter Sitzung wie die Depots: Ab D9 stehen hier die Bankverbindungen einer Person.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request

from va_contracts.bank import HoldingsStatementV1

from ..models import BankSource
from ..ports import BankFailed, BankFileInvalid, BankGateway, BankUnavailable, UnknownSource

router = APIRouter(tags=["bank"])

UNAVAILABLE: dict[int | str, dict[str, Any]] = {
    503: {"description": "depot-gateway nicht erreichbar oder ohne Schluessel"}
}
PARSE: dict[int | str, dict[str, Any]] = {
    422: {"description": "Unbekanntes Format oder Datei nicht lesbar (mit Grund)"},
    502: {"description": "Der Adapter fuer das Format ist gescheitert"},
}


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
