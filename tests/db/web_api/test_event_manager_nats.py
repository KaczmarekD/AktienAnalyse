"""Der Event-Consumer des web-api ueber NATS (P4.4): Datenbank und NATS sind echt.

Ein Event, das ueber JetStream kommt, landet in der Projektion, und die Meldung traegt die
Stream-Sequenz (Grundlage fuer ``resumeFrom`` in P4.5). Ohne ``TEST_DATABASE_URL`` oder
``TEST_NATS_URL`` uebersprungen.
"""

from __future__ import annotations

import time
from typing import Any

from sqlalchemy import Engine, text

from va_contracts import new_envelope
from va_contracts.bank import BankSyncV1
from va_contracts.events.v1 import (
    BANK_SYNC_PROGRESSED,
    DIGEST_RUN_FAILED,
    RUN_REQUESTED,
    BankSyncProgressedV1,
    DigestRunFailedV1,
    RunOptionsV1,
    ScreeningRunRequestedV1,
)
from va_platform.nats import NatsBus
from va_web_api.events import EventMessage, open_event_consumer


class Recorder:
    def __init__(self) -> None:
        self.messages: list[EventMessage] = []

    def publish(self, message: EventMessage) -> None:
        self.messages.append(message)


def _status(engine: Engine) -> list[Any]:
    with engine.connect() as conn:
        return list(conn.execute(text("SELECT run_id, status FROM web.run_status")).all())


def test_event_from_nats_lands_in_the_projection(engine, web_engine, nats_url):
    recorder = Recorder()
    consumer = open_event_consumer(nats_url, web_engine, recorder)
    sender = NatsBus(nats_url)
    sender.start()
    try:
        data = ScreeningRunRequestedV1(run_id=5, trigger="manual", options=RunOptionsV1())
        sender.publish(new_envelope(RUN_REQUESTED, data, source="va/test"))
        consumer.settle(timeout=20)
        deadline = time.monotonic() + 5
        while not recorder.messages and time.monotonic() < deadline:
            time.sleep(0.05)
    finally:
        sender.close()
        consumer.close()

    assert [tuple(r) for r in _status(engine)] == [(5, "requested")]
    [message] = recorder.messages
    assert (message.topic, message.type) == ("runs", RUN_REQUESTED.type)
    assert message.seq is not None
    assert message.seq >= 1


def test_the_progress_of_a_bank_sync_goes_to_its_owner(web_engine, nats_url):
    """D9.3a: ``live.va.bank.sync.progressed`` von depot-gateway (Core-NATS) an ``user:<id>``."""
    from datetime import UTC, datetime

    recorder = Recorder()
    consumer = open_event_consumer(nats_url, web_engine, recorder)
    sender = NatsBus(nats_url, consumers=(), streams=())
    sender.start()
    try:
        sync = BankSyncV1(
            sync_id="b" * 32,
            connection_id=4,
            state="started",
            changed_at=datetime(2026, 12, 6, 9, tzinfo=UTC),
        )
        data = BankSyncProgressedV1(user_id=9, sync=sync)
        deadline = time.monotonic() + 10
        # Core-NATS ohne Wiederholung: senden, bis das Abo steht und die Meldung ankommt
        while not recorder.messages and time.monotonic() < deadline:
            sender.publish(new_envelope(BANK_SYNC_PROGRESSED, data, source="va/depot-gateway"))
            time.sleep(0.2)
    finally:
        sender.close()
        consumer.close()
    message = recorder.messages[0]
    assert (message.topic, message.type, message.seq) == ("user:9", BANK_SYNC_PROGRESSED.type, None)
    assert message.data["sync_id"] == "b" * 32


def test_a_handler_gets_its_event_before_the_projections(web_engine, nats_url):
    """D7.3: ``va.digest.run.failed`` geht an den ``ReportScheduler`` (Schema identity)."""
    seen: list[Any] = []
    consumer = open_event_consumer(
        nats_url, web_engine, Recorder(), handlers={DIGEST_RUN_FAILED.type: seen.append}
    )
    sender = NatsBus(nats_url)
    sender.start()
    try:
        data = DigestRunFailedV1(
            subscription_id=4, slot_id=17, attempt=1, stage="portfolio", reason="boom"
        )
        sender.publish(new_envelope(DIGEST_RUN_FAILED, data, source="va/portfolio"))
        consumer.settle(timeout=20)
        deadline = time.monotonic() + 5
        while not seen and time.monotonic() < deadline:
            time.sleep(0.05)
    finally:
        sender.close()
        consumer.close()
    [envelope] = seen
    assert envelope.data == data
