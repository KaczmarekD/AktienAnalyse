"""``/instruments``: ein Titel mit neuestem Snapshot und Score-Verlauf.

Seit F3.2b dazu die Wertlinie (``/instruments/{symbol}/value-history``): market-data rechnet sie
per Request/Reply aus allen gespeicherten Geschaeftsjahren und Kursen. Ohne NATS oder ohne
market-data antwortet der Endpunkt mit 503, ein unbekannter Titel mit 404.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Request

from va_contracts.value_history import ValueHistoryV1

from ..models import Instrument
from ..ports import MarketDataUnavailable, ValueHistories
from .deps import NOT_FOUND, Reader, not_found

router = APIRouter(tags=["instruments"])

UNAVAILABLE: dict[int | str, dict[str, Any]] = {
    503: {"description": "market-data nicht erreichbar"}
}


def _value_histories(request: Request) -> ValueHistories:
    values = getattr(request.app.state, "value_histories", None)
    if values is None:
        raise MarketDataUnavailable("market-data")
    return values


Values = Annotated[ValueHistories, Depends(_value_histories)]


@router.get("/instruments/{symbol}", responses=NOT_FOUND)
def get_instrument(symbol: str, reader: Reader) -> Instrument:
    instrument = reader.get_instrument(symbol)
    if instrument is None:
        raise not_found("Titel")
    return instrument


@router.get("/instruments/{symbol}/value-history", responses={**NOT_FOUND, **UNAVAILABLE})
def get_value_history(
    symbol: Annotated[str, Path(min_length=1, max_length=40)], values: Values
) -> ValueHistoryV1:
    """Kurs gegen Wertlinie und Renditezerlegung aus allen gespeicherten Geschaeftsjahren.

    Nicht im Score (ADR-0011). Leer, solange kein Jahresabschluss gespeichert ist.
    """
    history = values.value_history(symbol)
    if history is None:
        raise not_found("Titel")
    return history
