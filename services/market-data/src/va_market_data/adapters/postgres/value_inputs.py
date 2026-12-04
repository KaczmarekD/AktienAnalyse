"""Eingaben der Wertlinie aus dem Schema ``market_data`` (F3.2b, Port ``ValueInputSource``).

Alle gespeicherten Jahresabschluesse eines Titels in ihrer juengsten Version, gelesen ueber die
``FIELD_MAP``, die Kurse ab dem aeltesten Geschaeftsjahr und der Faktor Berichts- ->
Handelswaehrung aus dem juengsten Abruf, der ihn kannte. Nur lesend.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

from va_platform.db import session_scope

from ...domain.value_history import FISCAL_PRICE_MAX_GAP_DAYS, ValueInputs
from ..yahoo import fiscal_years
from .repository import MarketDataRepository

if TYPE_CHECKING:
    from sqlalchemy import Engine


class PostgresValueInputs:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def value_inputs(self, symbol: str) -> ValueInputs | None:
        """``None`` fuer einen unbekannten Titel, ohne Abschluss leer."""
        with session_scope(self._engine) as s:
            repo = MarketDataRepository(s)
            if repo.get_instrument(symbol) is None:
                return None
            years = fiscal_years(repo.get_annual_statements(symbol))
            ends = [y.period_end for y in years if y.period_end is not None]
            bars = (
                repo.get_price_bars_since(
                    [symbol], min(ends) - timedelta(days=FISCAL_PRICE_MAX_GAP_DAYS)
                ).get(symbol, {})
                if ends
                else {}
            )
            fx = repo.get_statement_fx(symbol)
        return ValueInputs(years=years, bars=bars, fx=fx)
