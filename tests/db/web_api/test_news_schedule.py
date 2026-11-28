"""Scheduler der News im web-api (D6.3, news.md#ablauf).

Alle vier Stunden von 6 bis 22 Uhr ``Europe/Berlin`` schickt das web-api
``marketdata.news.requested`` ueber seine Outbox. ``web.news_request`` haelt fest, welcher Termin
schon angestossen ist: je Termin genau einmal, auch nach einem Neustart.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy import Engine, text

from va_contracts import Envelope, parse_envelope
from va_contracts.events.v1 import NEWS_REQUESTED
from va_web_api.runs import NewsScheduler, Schedule
from va_web_api.settings import WebApiSettings

TEN_BERLIN = datetime(2026, 11, 28, 9, 0, tzinfo=UTC)  # Winterzeit: UTC+1
SCHEDULE = Schedule("0 6-22/4 * * *", "Europe/Berlin")


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def _outbox(engine: Engine) -> list[Envelope[Any]]:
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT payload::text FROM web.outbox ORDER BY created_at, id"))
        return [parse_envelope(row[0].encode()) for row in rows]


@pytest.fixture
def clock() -> Clock:
    return Clock(TEN_BERLIN + timedelta(minutes=1))


def test_a_due_slot_requests_news_once(web_engine, engine, clock):
    scheduler = NewsScheduler(web_engine, SCHEDULE, clock=clock)
    assert scheduler.tick() == TEN_BERLIN
    [event] = _outbox(engine)
    assert (event.type, event.data.slot) == (NEWS_REQUESTED.type, TEN_BERLIN)
    clock.now += timedelta(minutes=5)
    assert scheduler.tick() is None
    assert len(_outbox(engine)) == 1


def test_a_restart_does_not_request_again(web_engine, engine, clock):
    NewsScheduler(web_engine, SCHEDULE, clock=clock).tick()
    assert NewsScheduler(web_engine, SCHEDULE, clock=clock).tick() is None
    assert len(_outbox(engine)) == 1


def test_not_at_night(web_engine, engine):
    two_at_night = Clock(datetime(2026, 11, 28, 1, 1, tzinfo=UTC))
    assert NewsScheduler(web_engine, SCHEDULE, clock=two_at_night).tick() is None
    assert _outbox(engine) == []


def test_the_default_is_every_four_hours_from_six_to_ten():
    settings = WebApiSettings(database_url=SecretStr("postgresql+psycopg://x:x@127.0.0.1:1/none"))
    schedule = settings.news_fetch_schedule
    assert schedule is not None
    assert schedule.expression == "0 6-22/4 * * *"


def test_the_events_go_out_through_the_publisher(web_engine, clock):
    sent: list[Envelope[Any]] = []
    NewsScheduler(web_engine, SCHEDULE, clock=clock, publisher=lambda: sent.append).tick()
    assert [e.type for e in sent] == [NEWS_REQUESTED.type]
