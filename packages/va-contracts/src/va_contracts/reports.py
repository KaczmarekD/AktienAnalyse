"""Depotberichte (D7, docs/architecture/depot/berichte.md): Termine der Abos.

``ReportScheduleV1`` beschreibt, wann ein Abo faellig ist (BER-02). Die Rechnung steht im web-api
(``va_web_api.reports.schedule``); hier nur Felder und Grenzen, damit API, Events und Speicher
dasselbe Format haben. Seit D7.3 auch Art und Stufen eines Slots (ein Bericht zu einem Termin).
"""

from __future__ import annotations

from datetime import date, time
from typing import Literal, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, field_validator, model_validator

from .base import Contract

# täglich an Handelstagen (Mo bis Fr), wöchentlich, alle N Tage, monatlich, quartalsweise
ScheduleKind = Literal["daily", "weekly", "every_n_days", "monthly", "quarterly"]
MAX_EVERY_DAYS = 90
# D7.2: Bausteine eines Berichts (BER-03): Überblick, Hinweise, Scores, News, Fälligkeiten, Markt
ReportModule = Literal["overview", "hints", "scores", "news", "maturities", "market"]
REPORT_MODULES: tuple[ReportModule, ...] = (
    "overview",
    "hints",
    "scores",
    "news",
    "maturities",
    "market",
)
# D7.2: aktiv, pausiert, beendet (beendet heißt inaktiv, nicht gelöscht; BER-09)
SubscriptionStatus = Literal["active", "paused", "ended"]
MAX_MONTH_DAY = 28  # jeder Monat hat ihn; das Monatsende deckt ``last_trading_day`` ab
MAX_TIMEZONE = 64  # Laenge eines Namens der Zeitzonen-Datenbank
# D7.3: Art eines Slots: nach Termin, Sofortmeldung (D7.7), „Jetzt senden“ (D7.6)
SlotKind = Literal["scheduled", "alert", "manual"]
# D7.3: Stufen der Kette, die scheitern koennen (``va.digest.run.failed``)
DigestStage = Literal["web-api", "portfolio", "notification"]
MAX_DIGEST_ATTEMPTS = 3  # Versuche je Slot (BER-05): der erste und zwei Wiederholungen


class ReportScheduleV1(Contract):
    """Wann ein Depotbericht faellig ist, in der Zeitzone ``timezone`` um ``at``.

    - ``weekly``: ``weekday`` (0 = Montag).
    - ``every_n_days``: alle ``every_days`` Tage ab ``anchor``.
    - ``monthly``/``quarterly``: am Tag ``day`` (1 bis 28) oder am letzten Handelstag
      (``last_trading_day``); quartalsweise in den letzten Monaten der Quartale.
    Handelstage sind Montag bis Freitag, Feiertage kennt der Termin nicht.
    """

    kind: ScheduleKind
    at: time = time(7, 0)
    timezone: str = Field(default="Europe/Berlin", max_length=MAX_TIMEZONE)
    weekday: int | None = Field(default=None, ge=0, le=6)
    every_days: int | None = Field(default=None, ge=1, le=MAX_EVERY_DAYS)
    anchor: date | None = None
    day: int | None = Field(default=None, ge=1, le=MAX_MONTH_DAY)
    last_trading_day: bool = False

    @field_validator("timezone")
    @classmethod
    def _known_zone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        # OSError: ein Name, den das Dateisystem nicht kennt oder nicht mag (zu lang)
        except (ZoneInfoNotFoundError, ValueError, OSError) as error:
            msg = f"Unbekannte Zeitzone: {value}"
            raise ValueError(msg) from error
        return value

    @model_validator(mode="after")
    def _fields_of_the_kind(self) -> Self:
        if self.kind == "weekly" and self.weekday is None:
            msg = "wöchentlich braucht einen Wochentag"
            raise ValueError(msg)
        if self.kind == "every_n_days" and (self.every_days is None or self.anchor is None):
            msg = "alle N Tage braucht die Zahl der Tage und einen Starttag"
            raise ValueError(msg)
        if self.kind in ("monthly", "quarterly") and (self.day is None) == (
            not self.last_trading_day
        ):
            msg = "monatlich und quartalsweise brauchen genau eins: einen Tag oder den letzten Handelstag"
            raise ValueError(msg)
        return self


__all__ = [
    "MAX_EVERY_DAYS",
    "MAX_MONTH_DAY",
    "REPORT_MODULES",
    "ReportModule",
    "ReportScheduleV1",
    "ScheduleKind",
    "SubscriptionStatus",
]
