"""Wertlinie eines Titels auf Anfrage (F3.2b): aus dem Speicher von market-data gerechnet.

Das web-api fragt sie per Request/Reply (``rpc.va.marketdata.value_history``), wenn jemand das
Titel-Detail oeffnet. Nichts davon wird gespeichert: Abschluesse und Kurse liegen schon in
``market_data``, die Rechnung dauert Millisekunden.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from ..domain.value_history import value_history

if TYPE_CHECKING:
    from ..domain.value_history import ValueHistory, ValueInputs


class ValueInputSource(Protocol):
    def value_inputs(self, symbol: str) -> ValueInputs | None:
        """``None`` fuer einen unbekannten Titel."""
        ...


@dataclass(frozen=True)
class ValueHistoryService:
    source: ValueInputSource

    def value_history(self, symbol: str) -> ValueHistory | None:
        """``None`` fuer einen unbekannten Titel, leer ohne Geschaeftsjahr."""
        inputs = self.source.value_inputs(symbol)
        if inputs is None:
            return None
        return value_history(inputs.years, inputs.bars, fx=inputs.fx)
