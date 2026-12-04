"""Wertlinie und Renditezerlegung je Titel (F3.2b, ADR-0011).

- Je Geschaeftsjahr der Schlusskurs am letzten Handelstag bis zum Stichtag (hoechstens 7 Tage
  davor) und Gewinn, FCF und Buchwert je Aktie in Handelswaehrung. Die Aktienanzahl der Bilanz
  wird mit den Splits nach dem Stichtag auf den heutigen Stand gebracht, wie die Kurse.
- Die Wertlinie ist Basis je Aktie mal dem Median-Multiple der eigenen Historie. Unter drei
  Jahren mit Multiple bleibt sie leer, statt geschaetzt zu werden.
- Die Teile der Renditezerlegung ergeben zusammen die Gesamtrendite p. a.
"""

from __future__ import annotations

import math
from datetime import date

import pytest

from va_market_data.application.value_history import ValueHistoryService
from va_market_data.domain.history import PriceBar
from va_market_data.domain.metrics import FiscalYear
from va_market_data.domain.value_history import (
    FISCAL_PRICE_MAX_GAP_DAYS,
    VALUE_LINE_MIN_YEARS,
    ValueHistory,
    ValueInputs,
    ValuePoint,
    monthly_closes,
    return_decomposition,
    value_history,
    value_line,
    value_points,
)


def bar(close: float, *, dividend: float = 0.0, split: float = 0.0) -> PriceBar:
    return PriceBar(close=close, adj_close=None, dividend=dividend, split=split)


def year(
    end: date,
    *,
    net_income: float | None = None,
    fcf: float | None = None,
    equity: float | None = None,
    shares: float | None = None,
) -> FiscalYear:
    return FiscalYear(
        period_end=end,
        net_income=net_income,
        free_cash_flow=fcf,
        total_equity=equity,
        shares=shares,
    )


def point(end: date, price: float | None, eps: float | None, **kw: float | None) -> ValuePoint:
    return ValuePoint(
        fiscal_year_end=end,
        price_date=None if price is None else end,
        price=price,
        shares=kw.get("shares", 10.0),
        earnings_per_share=eps,
        fcf_per_share=kw.get("fcf"),
        book_per_share=kw.get("book"),
    )


ENDS = [date(2021, 12, 31), date(2022, 12, 30), date(2023, 12, 29), date(2024, 12, 31)]


class TestPoints:
    def test_price_is_the_last_trading_day_up_to_the_fiscal_year_end(self):
        """31.12.2022 ist ein Samstag: Es gilt der Freitag davor, nicht der Montag danach."""
        bars = {date(2022, 12, 30): bar(50.0), date(2023, 1, 2): bar(55.0)}
        (found,) = value_points([year(date(2022, 12, 31), net_income=1.0)], bars, fx=1.0)
        assert (found.price_date, found.price) == (date(2022, 12, 30), 50.0)

    def test_no_price_if_the_last_trading_day_is_too_far_back(self):
        end = date(2022, 12, 31)
        inside = date(2022, 12, 31 - FISCAL_PRICE_MAX_GAP_DAYS)
        outside = date(2022, 12, 30 - FISCAL_PRICE_MAX_GAP_DAYS)
        (near,) = value_points([year(end, net_income=1.0)], {inside: bar(50.0)}, fx=1.0)
        (far,) = value_points([year(end, net_income=1.0)], {outside: bar(50.0)}, fx=1.0)
        assert near.price == 50.0
        assert (far.price, far.price_date) == (None, None)

    def test_per_share_figures_in_trading_currency(self):
        fiscal = year(ENDS[0], net_income=100.0, fcf=50.0, equity=400.0, shares=10.0)
        (found,) = value_points([fiscal], {ENDS[0]: bar(30.0)}, fx=2.0)
        assert found.shares == 10.0
        assert (found.earnings_per_share, found.fcf_per_share, found.book_per_share) == (
            20.0,
            10.0,
            80.0,
        )

    def test_shares_follow_later_splits(self):
        """Yahoo bereinigt die Kurse um den Split 2:1, die Bilanz von 2021 nicht."""
        bars = {
            ENDS[0]: bar(50.0),
            date(2022, 6, 1): bar(26.0, split=2.0),
            ENDS[1]: bar(30.0),
        }
        years = [
            year(ENDS[0], net_income=100.0, shares=10.0),
            year(ENDS[1], net_income=100.0, shares=20.0),
        ]
        before, after = value_points(years, bars, fx=1.0)
        assert (before.shares, before.earnings_per_share) == (20.0, 5.0)
        assert (after.shares, after.earnings_per_share) == (20.0, 5.0)

    def test_without_exchange_rate_only_the_price_remains(self):
        fiscal = year(ENDS[0], net_income=100.0, fcf=50.0, equity=400.0, shares=10.0)
        (found,) = value_points([fiscal], {ENDS[0]: bar(30.0)}, fx=None)
        assert found.price == 30.0
        assert (found.earnings_per_share, found.fcf_per_share, found.book_per_share) == (
            None,
            None,
            None,
        )

    def test_no_per_share_figures_without_shares(self):
        (found,) = value_points([year(ENDS[0], net_income=100.0)], {ENDS[0]: bar(30.0)}, fx=1.0)
        assert found.earnings_per_share is None

    def test_years_without_figures_are_left_out(self):
        """Yahoo liefert oft eine fuenfte, leere Spalte."""
        years = [year(ENDS[0]), year(ENDS[1], net_income=1.0)]
        assert [p.fiscal_year_end for p in value_points(years, {}, fx=1.0)] == [ENDS[1]]

    def test_oldest_year_first(self):
        years = [year(end, net_income=1.0) for end in reversed(ENDS)]
        assert [p.fiscal_year_end for p in value_points(years, {}, fx=1.0)] == ENDS


class TestValueLine:
    def test_value_is_basis_times_the_median_multiple(self):
        points = [
            point(ENDS[0], 10.0, 1.0),
            point(ENDS[1], 12.0, 1.0),
            point(ENDS[2], 20.0, 2.0),
            point(ENDS[3], 15.0, 1.0),
        ]
        line = value_line(points, "earnings")
        assert line is not None
        # Multiples 10, 12, 10, 15 -> Median 11
        assert (line.basis, line.multiple, line.multiple_years) == ("earnings", 11.0, 4)
        assert line.values == tuple(zip(ENDS, [11.0, 11.0, 22.0, 11.0], strict=True))

    def test_too_short_history_leaves_the_line_empty(self):
        points = [point(end, 10.0, 1.0) for end in ENDS[: VALUE_LINE_MIN_YEARS - 1]]
        assert value_line(points, "earnings") is None

    def test_losses_have_no_multiple_and_no_value(self):
        points = [
            point(ENDS[0], 10.0, 1.0),
            point(ENDS[1], 12.0, -1.0),
            point(ENDS[2], 20.0, 2.0),
            point(ENDS[3], 15.0, 1.0),
        ]
        line = value_line(points, "earnings")
        assert line is not None
        assert (line.multiple, line.multiple_years) == (10.0, 3)
        assert [end for end, _ in line.values] == [ENDS[0], ENDS[2], ENDS[3]]
        assert line.values == ((ENDS[0], 10.0), (ENDS[2], 20.0), (ENDS[3], 10.0))
        assert value_line(points[1:], "earnings") is None

    def test_years_without_price_still_get_a_value(self):
        points = [point(ENDS[0], None, 3.0)] + [point(end, 10.0, 1.0) for end in ENDS[1:]]
        line = value_line(points, "earnings")
        assert line is not None
        assert line.multiple_years == 3
        assert line.values[0] == (ENDS[0], 30.0)

    @pytest.mark.parametrize(("basis", "multiple"), [("fcf", 5.0), ("book", 2.0)])
    def test_other_bases(self, basis, multiple):
        points = [point(end, 10.0, None, fcf=2.0, book=5.0) for end in ENDS]
        line = value_line(points, basis)
        assert line is not None
        assert line.multiple == multiple
        assert value_line(points, "earnings") is None


def _decomposition_bars() -> dict[date, PriceBar]:
    return {
        date(2021, 12, 31): bar(100.0),
        date(2022, 6, 1): bar(105.0, dividend=5.0),
        date(2023, 12, 29): bar(121.0),
    }


class TestReturnDecomposition:
    START = date(2021, 12, 31)
    END = date(2023, 12, 29)

    def _points(self, *, eps_start: float = 1.0, eps_end: float = 11 / 9) -> list[ValuePoint]:
        return [
            point(self.START, 100.0, eps_start, shares=10.0),
            point(self.END, 121.0, eps_end, shares=9.0),
        ]

    def test_parts_add_up_to_the_total_return_per_year(self):
        found = return_decomposition(self._points(), _decomposition_bars())
        assert found is not None
        years = (self.END - self.START).days / 365.25
        growth = 110 / 100 * 121 / 105  # Dividende am 01.06.2022 wieder angelegt
        assert found.years == pytest.approx(years)
        assert found.total == pytest.approx(growth ** (1 / years) - 1)
        parts = found.dividends + found.earnings_growth + found.share_count + found.valuation
        assert parts == pytest.approx(found.total, abs=1e-12)
        assert (found.start, found.end) == (self.START, self.END)

    def test_parts_follow_their_logarithms(self):
        found = return_decomposition(self._points(), _decomposition_bars())
        assert found is not None
        logs = {
            "dividends": math.log((110 / 100 * 121 / 105) / (121 / 100)),
            "earnings_growth": math.log(11 / 10),  # Gewinn 10 -> 11
            "share_count": -math.log(9 / 10),  # Rueckkauf: 10 -> 9 Aktien
            "valuation": math.log((121 / (11 / 9)) / (100 / 1)),  # KGV 100 -> 99
        }
        scale = found.dividends / logs["dividends"]
        for name, log in logs.items():
            assert getattr(found, name) == pytest.approx(log * scale)
        assert found.valuation < 0 < found.share_count

    def test_ends_are_the_outer_years_with_profit(self):
        points = [point(date(2020, 12, 31), 90.0, -1.0), *self._points()]
        points.append(point(date(2024, 12, 31), 130.0, -2.0))
        found = return_decomposition(points, _decomposition_bars())
        assert found is not None
        assert (found.start, found.end) == (self.START, self.END)

    def test_none_without_two_years_with_profit(self):
        assert return_decomposition(self._points(eps_end=-1.0), _decomposition_bars()) is None

    def test_none_if_less_than_a_year_apart(self):
        points = [
            point(date(2023, 3, 31), 100.0, 1.0),
            point(date(2023, 12, 29), 121.0, 1.0),
        ]
        bars = {date(2023, 3, 31): bar(100.0), date(2023, 12, 29): bar(121.0)}
        assert return_decomposition(points, bars) is None

    def test_none_without_continuous_prices(self):
        """Ohne den Kurs am Anfang keine Gesamtrendite."""
        bars = _decomposition_bars()
        del bars[self.START]
        assert return_decomposition(self._points(), bars) is None


class TestMonthlyCloses:
    def test_last_trading_day_of_each_month_since_the_start(self):
        bars = {
            date(2024, 1, 15): bar(9.0),
            date(2024, 1, 30): bar(10.0),
            date(2024, 1, 31): bar(11.0),
            date(2024, 2, 28): bar(12.0),
            date(2024, 2, 29): bar(13.0),
            date(2024, 3, 15): bar(14.0),
        }
        assert monthly_closes(bars, since=date(2024, 1, 31)) == (
            (date(2024, 1, 31), 11.0),
            (date(2024, 2, 29), 13.0),
            (date(2024, 3, 15), 14.0),
        )


class TestValueHistory:
    def test_points_lines_decomposition_and_closes(self):
        bars = {end: bar(10.0 * (i + 1)) for i, end in enumerate(ENDS)}
        bars[date(2023, 6, 30)] = bar(25.0)
        years = [
            year(end, net_income=10.0 * (i + 1), fcf=5.0, equity=100.0, shares=10.0)
            for i, end in enumerate(ENDS)
        ]
        found = value_history(years, bars, fx=1.0)
        assert [p.fiscal_year_end for p in found.points] == ENDS
        assert [line.basis for line in found.lines] == ["earnings", "fcf", "book"]
        assert found.decomposition is not None
        assert (found.decomposition.start, found.decomposition.end) == (ENDS[0], ENDS[-1])
        assert [day for day, _ in found.closes] == [*ENDS[:2], date(2023, 6, 30), *ENDS[2:]]

    def test_empty_without_fiscal_years(self):
        found = value_history([], {date(2024, 1, 2): bar(10.0)}, fx=1.0)
        assert (found.points, found.lines, found.decomposition, found.closes) == ((), (), None, ())


class FakeSource:
    def __init__(self, inputs: dict[str, ValueInputs]):
        self.inputs = inputs
        self.asked: list[str] = []

    def value_inputs(self, symbol: str) -> ValueInputs | None:
        self.asked.append(symbol)
        return self.inputs.get(symbol)


class TestService:
    """Auf Anfrage aus dem Speicher: ein Titel, mit seinem Faktor Berichts- -> Handelswaehrung."""

    def test_history_of_one_symbol_with_its_exchange_rate(self):
        inputs = ValueInputs(
            years=(year(ENDS[0], net_income=10.0, shares=10.0),),
            bars={ENDS[0]: bar(20.0)},
            fx=2.0,
        )
        source = FakeSource({"A.DE": inputs})
        found = ValueHistoryService(source).value_history("A.DE")
        assert found is not None
        assert [p.earnings_per_share for p in found.points] == [2.0]
        assert source.asked == ["A.DE"]

    def test_unknown_symbol(self):
        assert ValueHistoryService(FakeSource({})).value_history("X.DE") is None

    def test_empty_without_fiscal_years(self):
        inputs = ValueInputs(years=(), bars={ENDS[0]: bar(20.0)}, fx=1.0)
        found = ValueHistoryService(FakeSource({"A.DE": inputs})).value_history("A.DE")
        assert found == ValueHistory()
