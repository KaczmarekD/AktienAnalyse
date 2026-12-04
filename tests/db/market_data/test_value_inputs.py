"""Eingaben der Wertlinie aus den Tabellen von market-data (F3.2b).

Jahresabschluesse in ihrer juengsten Version ueber alle gespeicherten Geschaeftsjahre, gelesen
ueber die ``FIELD_MAP``, die gespeicherten Kurse ab dem aeltesten Geschaeftsjahr und der Faktor
Berichts- -> Handelswaehrung aus dem juengsten Abruf, der ihn kannte.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pandas as pd

from va_market_data.adapters.postgres import MarketDataRepository, snapshot_values
from va_market_data.adapters.postgres.value_inputs import PostgresValueInputs
from va_market_data.application.value_history import ValueHistoryService
from va_market_data.domain.fundamentals import Fundamentals, Identity, Provenance
from va_market_data.domain.history import PriceBar
from va_market_data.domain.value_history import FISCAL_PRICE_MAX_GAP_DAYS
from va_platform.db import session_scope

T0 = datetime(2026, 10, 3, 5, 30, tzinfo=UTC)
NEW, OLD = pd.Timestamp("2025-12-31"), pd.Timestamp("2024-12-31")


def _bar(close: float, *, split: float = 0.0) -> PriceBar:
    return PriceBar(close=close, adj_close=close, dividend=0.0, split=split)


def _statements(net_income_old: float) -> dict[str, pd.DataFrame]:
    income = pd.DataFrame({NEW: [120.0], OLD: [net_income_old]}, index=["Net Income"])
    balance = pd.DataFrame(
        {NEW: [1_000.0, 10.0], OLD: [900.0, 10.0]},
        index=["Stockholders Equity", "Ordinary Shares Number"],
    )
    cashflow = pd.DataFrame({NEW: [80.0], OLD: [70.0]}, index=["Free Cash Flow"])
    return {"income": income, "balance": balance, "cashflow": cashflow}


def _snapshot(fx: float | None) -> Fundamentals:
    return Fundamentals(
        identity=Identity(
            symbol="SAP.DE", name="SAP", index="DAX", currency="EUR", financial_currency="USD"
        ),
        provenance=Provenance(fetched_at=T0, statement_fx=fx),
    )


def _write(
    engine,
    *,
    at: datetime,
    statements=None,
    bars=None,
    quarterly=None,
    snapshot: bool = False,
    fx: float | None = None,
) -> None:
    """``snapshot``: dazu ein Snapshot des Abrufs mit ``fx`` als ``statement_fx``."""
    with session_scope(engine) as s:
        repo = MarketDataRepository(s)
        fid = repo.write_fetch_run_start(
            provider="yfinance",
            provider_version="test",
            universe_source="iShares",
            universe_size=1,
            started_at=at,
        )
        iid = repo.get_or_create_instruments(["SAP.DE"])["SAP.DE"]
        if snapshot:
            repo.write_snapshot(fid, iid, snapshot_values(_snapshot(fx)))
        if statements is not None:
            repo.write_statements(fid, iid, statements, currency="EUR", fetched_at=at)
        if quarterly is not None:
            repo.write_statements(
                fid, iid, quarterly, currency="EUR", fetched_at=at, frequency="quarterly"
            )
        if bars is not None:
            repo.write_price_bars(fid, iid, bars, fetched_at=at)


OLDEST = date(2024, 12, 31)
BARS = {
    OLDEST - timedelta(days=FISCAL_PRICE_MAX_GAP_DAYS + 1): _bar(80.0),
    OLDEST - timedelta(days=FISCAL_PRICE_MAX_GAP_DAYS): _bar(85.0),
    date(2024, 12, 30): _bar(90.0),
    date(2025, 12, 30): _bar(110.0),
}


class TestValueInputs:
    def test_newest_statements_of_all_years_and_prices_since_the_oldest(self, engine):
        _write(engine, at=T0, statements=_statements(95.0), bars=BARS)
        # Restatement des Vorjahres eine Woche spaeter: Es gilt der neue Wert
        _write(engine, at=T0 + timedelta(days=7), statements=_statements(100.0))
        inputs = PostgresValueInputs(engine).value_inputs("SAP.DE")
        assert inputs is not None
        found = [
            (y.period_end, y.net_income, y.free_cash_flow, y.total_equity, y.shares)
            for y in inputs.years
        ]
        assert found == [
            (date(2025, 12, 31), 120.0, 80.0, 1_000.0, 10.0),
            (date(2024, 12, 31), 100.0, 70.0, 900.0, 10.0),
        ]
        assert sorted(inputs.bars) == sorted(BARS)[1:]

    def test_quarterly_statements_do_not_count(self, engine):
        quarter = pd.DataFrame({pd.Timestamp("2026-06-30"): [30.0]}, index=["Net Income"])
        _write(engine, at=T0, statements=_statements(95.0), quarterly={"income": quarter})
        inputs = PostgresValueInputs(engine).value_inputs("SAP.DE")
        assert inputs is not None
        assert [y.period_end for y in inputs.years] == [date(2025, 12, 31), date(2024, 12, 31)]

    def test_exchange_rate_of_the_newest_fetch_that_knew_it(self, engine):
        _write(engine, at=T0, statements=_statements(95.0), snapshot=True, fx=1.1)
        _write(engine, at=T0 + timedelta(days=7), snapshot=True, fx=0.9)
        # Im juengsten Abruf fehlte der Wechselkurs: Es gilt der vorige
        _write(engine, at=T0 + timedelta(days=14), snapshot=True, fx=None)
        inputs = PostgresValueInputs(engine).value_inputs("SAP.DE")
        assert inputs is not None
        assert inputs.fx == 0.9

    def test_without_statements_and_snapshots_the_inputs_are_empty(self, engine):
        _write(engine, at=T0, bars=BARS)
        inputs = PostgresValueInputs(engine).value_inputs("SAP.DE")
        assert inputs is not None
        assert (list(inputs.years), dict(inputs.bars), inputs.fx) == ([], {}, None)

    def test_unknown_symbol(self, engine):
        assert PostgresValueInputs(engine).value_inputs("UNBEKANNT.DE") is None

    def test_value_history_from_the_store(self, engine):
        _write(engine, at=T0, statements=_statements(95.0), bars=BARS, snapshot=True, fx=1.0)
        history = ValueHistoryService(PostgresValueInputs(engine)).value_history("SAP.DE")
        assert history is not None
        assert [(p.fiscal_year_end, p.price, p.earnings_per_share) for p in history.points] == [
            (date(2024, 12, 31), 90.0, 9.5),
            (date(2025, 12, 31), 110.0, 12.0),
        ]
