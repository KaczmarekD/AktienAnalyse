"""Termine der Depotberichte (D7.1, BER-02, BER-04; docs/architecture/depot/berichte.md).

- Arten: täglich an Handelstagen (Mo bis Fr), wöchentlich an einem Wochentag, alle N Tage ab einem
  Starttag, monatlich am Tag 1 bis 28 oder am letzten Handelstag, quartalsweise in den letzten
  Monaten der Quartale (März, Juni, September, Dezember) mit derselben Tagesregel.
- Uhrzeit in der Zeitzone des Abos; über die Zeitumstellung bleibt sie dieselbe Ortszeit.
  Feiertage kennt der Termin nicht (wie die Tageskurse).
- Ein verpasster Termin gilt nur innerhalb von ``REPORT_GRACE``; danach übernimmt der nächste
  den ganzen Zeitraum (BER-04).
- Zeitraum: ab dem letzten verschickten Bericht, ohne einen ab dem vorigen Termin des Rhythmus,
  höchstens ``MAX_PERIOD`` (92 Tage) zurück.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

import pytest
from pydantic import ValidationError

from va_contracts.reports import ReportScheduleV1
from va_web_api.reports.schedule import (
    MAX_PERIOD,
    REPORT_GRACE,
    latest_due,
    next_due,
    occurs_on,
    previous_due,
    report_period,
)


def _utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)


def _days(schedule: ReportScheduleV1, start: date, count: int) -> list[date]:
    return [d for i in range(count) if occurs_on(schedule, d := start + timedelta(days=i))]


class TestContract:
    def test_defaults(self):
        schedule = ReportScheduleV1(kind="daily")
        assert (schedule.at, schedule.timezone) == (time(7, 0), "Europe/Berlin")

    @pytest.mark.parametrize(
        "fields",
        [
            {"kind": "weekly"},  # ohne Wochentag
            {"kind": "weekly", "weekday": 7},
            {"kind": "every_n_days", "every_days": 3},  # ohne Starttag
            {"kind": "every_n_days", "every_days": 0, "anchor": "2026-12-01"},
            {"kind": "every_n_days", "every_days": 91, "anchor": "2026-12-01"},
            {"kind": "monthly"},  # weder Tag noch letzter Handelstag
            {"kind": "monthly", "day": 29},
            {"kind": "monthly", "day": 5, "last_trading_day": True},
            {"kind": "quarterly", "day": 0},
            {"kind": "daily", "timezone": "Mars/Olympus"},
            {"kind": "daily", "timezone": "A" * 300},  # zu lang
            {"kind": "daily", "timezone": "../../etc/passwd"},
        ],
    )
    def test_invalid(self, fields):
        with pytest.raises(ValidationError):
            ReportScheduleV1.model_validate(fields)


class TestOccursOn:
    def test_daily_only_on_trading_days(self):
        schedule = ReportScheduleV1(kind="daily")
        # 30.11.2026 ist ein Montag
        assert _days(schedule, date(2026, 11, 30), 7) == [
            date(2026, 11, 30) + timedelta(days=i) for i in range(5)
        ]

    def test_weekly(self):
        schedule = ReportScheduleV1(kind="weekly", weekday=2)
        assert _days(schedule, date(2026, 11, 30), 14) == [date(2026, 12, 2), date(2026, 12, 9)]

    def test_a_chosen_day_may_be_a_weekend(self):
        """BER-02 (F04 der UI-Sichtung 12/2026): Nur „täglich“ und „letzter Handelstag“ meinen
        Handelstage. Ein gewählter Wochentag, ein Monatstag und „alle N Tage“ gelten auch am
        Wochenende, etwa für einen Rückblick am Samstag wie den Marktbericht."""
        saturday = ReportScheduleV1(kind="weekly", weekday=5)
        assert _days(saturday, date(2026, 12, 14), 7) == [date(2026, 12, 19)]
        assert next_due(saturday, _utc(2026, 12, 17, 9, 0)) == _utc(2026, 12, 19, 6, 0)
        fifth = ReportScheduleV1(kind="monthly", day=5)
        assert _days(fifth, date(2026, 12, 1), 31) == [date(2026, 12, 5)]  # ein Samstag
        every = ReportScheduleV1(kind="every_n_days", every_days=1, anchor=date(2026, 12, 18))
        assert date(2026, 12, 19) in _days(every, date(2026, 12, 18), 3)

    def test_every_n_days_across_the_year(self):
        schedule = ReportScheduleV1(kind="every_n_days", every_days=3, anchor=date(2026, 12, 28))
        assert _days(schedule, date(2026, 12, 20), 15) == [
            date(2026, 12, 28),
            date(2026, 12, 31),
            date(2027, 1, 3),
        ]

    def test_monthly_day_in_a_leap_year(self):
        schedule = ReportScheduleV1(kind="monthly", day=28)
        assert _days(schedule, date(2028, 2, 1), 31) == [date(2028, 2, 28)]

    @pytest.mark.parametrize(
        ("year", "month", "expected"),
        [
            (2026, 2, date(2026, 2, 27)),  # 28.02. ist ein Samstag
            (2026, 10, date(2026, 10, 30)),  # 31.10. ist ein Samstag
            (2026, 5, date(2026, 5, 29)),  # 31.05. ist ein Sonntag
            (2026, 8, date(2026, 8, 31)),  # ein Montag
        ],
    )
    def test_monthly_last_trading_day(self, year, month, expected):
        schedule = ReportScheduleV1(kind="monthly", last_trading_day=True)
        start = date(year, month, 1)
        assert _days(schedule, start, 31) == [expected]

    def test_quarterly_at_the_end_of_each_quarter(self):
        schedule = ReportScheduleV1(kind="quarterly", last_trading_day=True)
        assert _days(schedule, date(2026, 1, 1), 365) == [
            date(2026, 3, 31),
            date(2026, 6, 30),
            date(2026, 9, 30),
            date(2026, 12, 31),
        ]


class TestNextDue:
    def test_after_friday_comes_monday(self):
        schedule = ReportScheduleV1(kind="daily", at=time(7, 0))
        friday = _utc(2026, 12, 4, 6, 0)  # 07:00 in Berlin (Winterzeit)
        assert next_due(schedule, friday) == _utc(2026, 12, 7, 6, 0)
        assert next_due(schedule, friday - timedelta(minutes=1)) == friday

    def test_the_same_local_time_across_the_switch_to_summer_time(self):
        schedule = ReportScheduleV1(kind="daily", at=time(7, 0))
        friday = _utc(2026, 3, 27, 6, 0)  # 07:00 MEZ
        assert next_due(schedule, friday) == _utc(2026, 3, 30, 5, 0)  # 07:00 MESZ

    def test_a_time_in_the_gap_of_the_switch_is_still_one_due(self):
        schedule = ReportScheduleV1(
            kind="every_n_days", every_days=1, anchor=date(2026, 3, 1), at=time(2, 30)
        )
        due = next_due(schedule, _utc(2026, 3, 28, 12, 0))
        assert due.date() == date(2026, 3, 29)
        assert next_due(schedule, due).date() == date(2026, 3, 30)

    def test_another_time_zone(self):
        schedule = ReportScheduleV1(kind="weekly", weekday=0, at=time(9, 0), timezone="UTC")
        assert next_due(schedule, _utc(2026, 12, 2)) == _utc(2026, 12, 7, 9, 0)


class TestLatestDue:
    def test_within_the_grace(self):
        schedule = ReportScheduleV1(kind="daily", at=time(7, 0))
        due = _utc(2026, 12, 4, 6, 0)
        assert latest_due(schedule, due + timedelta(minutes=10)) == due
        assert latest_due(schedule, due) == due

    def test_too_late_is_skipped(self):
        schedule = ReportScheduleV1(kind="daily", at=time(7, 0))
        due = _utc(2026, 12, 4, 6, 0)
        assert latest_due(schedule, due + REPORT_GRACE + timedelta(minutes=1)) is None

    def test_previous_due(self):
        schedule = ReportScheduleV1(kind="weekly", weekday=0, at=time(7, 0))
        monday = _utc(2026, 12, 7, 6, 0)
        assert previous_due(schedule, monday) == _utc(2026, 11, 30, 6, 0)


class TestPeriod:
    SCHEDULE = ReportScheduleV1(kind="weekly", weekday=0, at=time(7, 0))
    DUE = _utc(2026, 12, 7, 6, 0)

    def test_from_the_last_sent_report(self):
        last = _utc(2026, 11, 16, 6, 0)  # ein Bericht fiel aus: nichts fehlt
        assert report_period(self.SCHEDULE, self.DUE, last_sent=last) == (last, self.DUE)

    def test_the_first_report_covers_one_interval(self):
        assert report_period(self.SCHEDULE, self.DUE, last_sent=None) == (
            _utc(2026, 11, 30, 6, 0),
            self.DUE,
        )

    def test_the_first_of_every_n_days_has_no_previous_due(self):
        schedule = ReportScheduleV1(
            kind="every_n_days", every_days=3, anchor=date(2026, 12, 7), at=time(7, 0)
        )
        assert report_period(schedule, self.DUE, last_sent=None) == (
            self.DUE - timedelta(days=3),
            self.DUE,
        )

    def test_at_most_92_days(self):
        last = self.DUE - timedelta(days=200)
        assert report_period(self.SCHEDULE, self.DUE, last_sent=last) == (
            self.DUE - MAX_PERIOD,
            self.DUE,
        )
