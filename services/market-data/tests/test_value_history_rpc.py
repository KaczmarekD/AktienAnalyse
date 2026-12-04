"""Request/Reply der Wertlinie (F3.2b): market-data rechnet sie auf Anfrage des web-api.

Ein unbekannter Titel ist eine leere Antwort (das web-api macht daraus 404), ein Titel ohne
Geschaeftsjahr eine leere Wertlinie.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from va_contracts.rpc.v1 import VALUE_HISTORY, ValueHistoryReplyV1, ValueHistoryRequestV1
from va_market_data.domain.value_history import (
    ReturnDecomposition,
    ValueHistory,
    ValueLine,
    ValuePoint,
)
from va_market_data.entrypoints.rpc import handlers

END = date(2024, 12, 31)

HISTORY = ValueHistory(
    points=(
        ValuePoint(
            fiscal_year_end=END,
            price_date=date(2024, 12, 30),
            price=40.0,
            shares=10.0,
            earnings_per_share=4.0,
            fcf_per_share=2.5,
            book_per_share=None,
        ),
    ),
    lines=(ValueLine(basis="earnings", multiple=11.0, multiple_years=4, values=((END, 44.0),)),),
    decomposition=ReturnDecomposition(
        start=date(2021, 12, 31),
        end=END,
        years=3.0,
        total=0.08,
        dividends=0.03,
        earnings_growth=0.04,
        share_count=0.01,
        valuation=0.0,
    ),
    closes=((date(2024, 12, 30), 40.0),),
)


@dataclass
class FakeSecurities:
    def search(self, query: str) -> list:
        return []

    def resolve(self, isin: str, symbol: str | None = None) -> None:
        return None


@dataclass
class FakeValues:
    histories: dict[str, ValueHistory]
    asked: list[str] = field(default_factory=list)

    def value_history(self, symbol: str) -> ValueHistory | None:
        self.asked.append(symbol)
        return self.histories.get(symbol)


def _ask(values: FakeValues, symbol: str) -> ValueHistoryReplyV1:
    reply = handlers(FakeSecurities(), values)[VALUE_HISTORY](ValueHistoryRequestV1(symbol=symbol))
    assert isinstance(reply, ValueHistoryReplyV1)
    return reply


def test_the_history_as_contract():
    values = FakeValues({"SAP.DE": HISTORY})
    reply = _ask(values, "SAP.DE")
    assert reply.error is None
    history = reply.history
    assert history is not None
    [point] = history.points
    assert (point.fiscal_year_end, point.price, point.earnings_per_share) == (END, 40.0, 4.0)
    [line] = history.lines
    assert (line.basis, line.multiple, line.multiple_years) == ("earnings", 11.0, 4)
    assert [(v.fiscal_year_end, v.value) for v in line.values] == [(END, 44.0)]
    assert history.decomposition is not None
    assert history.decomposition.total == 0.08
    assert [(c.day, c.close) for c in history.closes] == [(date(2024, 12, 30), 40.0)]
    assert values.asked == ["SAP.DE"]


def test_unknown_symbol_is_empty():
    reply = _ask(FakeValues({}), "UNBEKANNT.DE")
    assert (reply.history, reply.error) == (None, None)


def test_without_fiscal_years_the_history_is_empty():
    reply = _ask(FakeValues({"SAP.DE": ValueHistory()}), "SAP.DE")
    assert reply.history is not None
    assert (reply.history.points, reply.history.lines, reply.history.decomposition) == (
        [],
        [],
        None,
    )


def test_securities_alone_offer_no_value_history():
    """Ohne Wertlinien-Dienst bleiben Suche und Aufloesung, wie seit D2.1."""
    assert VALUE_HISTORY not in handlers(FakeSecurities())
