"""Termine der Depotberichte (D7.1, BER-02, BER-04; docs/architecture/depot/berichte.md).

Reine Funktionen ueber ``ReportScheduleV1``:

- ``occurs_on``: ist der Tag ein Termin des Abos? Handelstage sind Montag bis Freitag.
- ``next_due``/``previous_due``: der naechste bzw. vorige Termin als Zeitpunkt in UTC. Die Uhrzeit
  gilt in der Zeitzone des Abos, ueber die Zeitumstellung bleibt sie dieselbe Ortszeit. Eine
  Uhrzeit in der Luecke der Umstellung (02:30 am letzten Sonntag im Maerz) zaehlt mit dem Versatz
  davor (PEP 495, ``fold = 0``), es bleibt bei einem Termin je Tag.
- ``latest_due``: der Termin, der gerade faellig ist, hoechstens ``REPORT_GRACE`` zurueck; ein
  aelterer faellt aus, der naechste Bericht deckt seinen Zeitraum mit ab (BER-04).
- ``report_period``: ab dem letzten verschickten Bericht, ohne einen ab dem vorigen Termin des
  Rhythmus (vor dem ersten Termin ab einem Starttag: eine Intervall-Laenge), hoechstens
  ``MAX_PERIOD`` zurueck.
"""

from __future__ import annotations

import calendar
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

if TYPE_CHECKING:
    from va_contracts.reports import ReportScheduleV1

MAX_PERIOD = timedelta(days=92)  # BER-04
# Ein Termin gilt noch so lange nach seiner Zeit (Neustart der NAS); danach faellt er aus
REPORT_GRACE = timedelta(hours=6)
QUARTER_END_MONTHS = (3, 6, 9, 12)
# Weiter sucht keine Rechnung: der seltenste Termin (quartalsweise) liegt darin mehrfach
SEARCH_DAYS = 400
# Ohne vorigen Termin (der erste ab dem Starttag von "alle N Tage"): so weit zurueck je Art
FIRST_PERIOD = {
    "daily": timedelta(days=1),
    "weekly": timedelta(days=7),
    "monthly": timedelta(days=31),
    "quarterly": timedelta(days=92),
}


def last_trading_day(year: int, month: int) -> date:
    """Der letzte Montag bis Freitag des Monats."""
    day = date(year, month, calendar.monthrange(year, month)[1])
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


def _month_rule(schedule: ReportScheduleV1, day: date) -> bool:
    if schedule.last_trading_day:
        return day == last_trading_day(day.year, day.month)
    return day.day == schedule.day


def occurs_on(schedule: ReportScheduleV1, day: date) -> bool:
    """Ist ``day`` (in der Zeitzone des Abos) ein Termin?"""
    match schedule.kind:
        case "daily":
            return day.weekday() < 5
        case "weekly":
            return day.weekday() == schedule.weekday
        case "every_n_days":
            assert schedule.anchor is not None
            assert schedule.every_days is not None
            offset = (day - schedule.anchor).days
            return offset >= 0 and offset % schedule.every_days == 0
        case "monthly":
            return _month_rule(schedule, day)
        case "quarterly":
            return day.month in QUARTER_END_MONTHS and _month_rule(schedule, day)


def _at(schedule: ReportScheduleV1, day: date) -> datetime:
    """Der Termin an diesem Tag als Zeitpunkt in UTC."""
    local = datetime.combine(day, schedule.at, tzinfo=ZoneInfo(schedule.timezone))
    return local.astimezone(UTC)


def _local_day(schedule: ReportScheduleV1, moment: datetime) -> date:
    return moment.astimezone(ZoneInfo(schedule.timezone)).date()


def next_due(schedule: ReportScheduleV1, after: datetime) -> datetime:
    """Der erste Termin nach ``after`` (``after`` selbst zaehlt nicht)."""
    start = _local_day(schedule, after) - timedelta(days=1)
    for offset in range(SEARCH_DAYS):
        day = start + timedelta(days=offset)
        if occurs_on(schedule, day) and (due := _at(schedule, day)) > after:
            return due
    msg = f"Kein Termin in {SEARCH_DAYS} Tagen nach {after.isoformat()}"
    raise ValueError(msg)


def previous_due(schedule: ReportScheduleV1, before: datetime) -> datetime:
    """Der letzte Termin vor ``before`` (``before`` selbst zaehlt nicht)."""
    start = _local_day(schedule, before) + timedelta(days=1)
    for offset in range(SEARCH_DAYS):
        day = start - timedelta(days=offset)
        if occurs_on(schedule, day) and (due := _at(schedule, day)) < before:
            return due
    msg = f"Kein Termin in {SEARCH_DAYS} Tagen vor {before.isoformat()}"
    raise ValueError(msg)


def latest_due(
    schedule: ReportScheduleV1, now: datetime, grace: timedelta = REPORT_GRACE
) -> datetime | None:
    """Der Termin, der jetzt faellig ist: der juengste bis ``now``, hoechstens ``grace`` alt."""
    try:
        due = previous_due(schedule, now + timedelta(microseconds=1))
    except ValueError:
        return None
    return due if now - due <= grace else None


def report_period(
    schedule: ReportScheduleV1, due: datetime, *, last_sent: datetime | None
) -> tuple[datetime, datetime]:
    """Zeitraum des Berichts zum Termin ``due``: ab ``last_sent`` (Ende des letzten verschickten
    Berichts), sonst ab dem vorigen Termin; hoechstens ``MAX_PERIOD`` zurueck."""
    if last_sent is not None:
        start = last_sent
    else:
        try:
            start = previous_due(schedule, due)
        except ValueError:  # der erste Termin ab dem Starttag
            days = schedule.every_days
            start = due - (timedelta(days=days) if days else FIRST_PERIOD[schedule.kind])
    return max(start, due - MAX_PERIOD), due
