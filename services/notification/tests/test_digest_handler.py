"""notification versendet die Depotberichte (D7.5, BER-06, BER-11).

``DigestHandler`` mit einem Speicher und einem Versand im Speicher:
- Bericht gerendert, gespeichert, an den Empfaenger aus dem Event verschickt (mit CSV), dann
  ``va.notification.digest.sent`` mit den IDs.
- Ist der Slot schon verschickt, keine zweite Mail, nur ``digest.sent`` noch einmal.
- Scheitert der Versand, steht der Versuch mit der Art des Fehlers da, und
  ``va.digest.run.failed`` (Stufe ``notification``) geht raus, ohne Adresse.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest

from va_contracts import new_envelope
from va_contracts.digest import DigestDepotV1, DigestOverviewV1, DigestPositionV1
from va_contracts.events.v1 import (
    DIGEST_PREPARED,
    DIGEST_RUN_FAILED,
    DIGEST_SENT,
    DigestPreparedV1,
)
from va_notification.application.ports import DigestRecord
from va_notification.entrypoints.digest import DigestHandler
from va_platform.bus import InProcessBus

NOW = datetime(2026, 12, 7, 6, 2, tzinfo=UTC)


def prepared(**changes: Any) -> DigestPreparedV1:
    """Ein Depot mit einer Position (fuer die CSV) und eine Beobachtungsliste."""
    depot = DigestDepotV1(
        depot_id=3,
        name="DKB",
        kind="depot",
        version=4,
        overview=DigestOverviewV1(
            value_eur=Decimal("2336.40"),
            positions=[
                DigestPositionV1(
                    isin="DE0007164600", quantity=Decimal(10), value_eur=Decimal("2336.40")
                )
            ],
        ),
    )
    watchlist = DigestDepotV1(depot_id=5, name="Ideen", kind="watchlist", version=2, news=[])
    values: dict[str, Any] = {
        "subscription_id": 4,
        "slot_id": 17,
        "kind": "scheduled",
        "attempt": 1,
        "user_id": 2,
        "depot_ids": [],
        "period_from": datetime(2026, 11, 30, 6, 0, tzinfo=UTC),
        "period_to": datetime(2026, 12, 7, 6, 0, tzinfo=UTC),
        "modules": ["overview", "news"],
        "recipient": "anna@example.com",
        "timezone": "Europe/Berlin",
        "prepared_at": datetime(2026, 12, 7, 6, 1, tzinfo=UTC),
        "depots": [depot, watchlist],
        **changes,
    }
    return DigestPreparedV1(**values)


class MemoryDigests:
    def __init__(self) -> None:
        self.records: dict[int, DigestRecord] = {}
        self.attempts: dict[tuple[int, int], int] = {}
        self.deliveries: list[tuple[int, str, bool, str | None]] = []

    def delivered(self, slot_id: int) -> int | None:
        ok = {d for d, _, success, _ in self.deliveries if success}
        found = [i for i, r in self.records.items() if r.slot_id == slot_id and i in ok]
        return min(found, default=None)

    def save(self, prepared: Any, mail: Any, *, at: datetime) -> int:
        key = (prepared.slot_id, prepared.attempt)
        if key not in self.attempts:
            digest_id = len(self.records) + 1
            self.attempts[key] = digest_id
            self.records[digest_id] = DigestRecord(
                digest_id,
                prepared.user_id,
                prepared.subscription_id,
                prepared.slot_id,
                prepared.period_from,
                prepared.period_to,
                mail.subject,
                at,
                False,
                mail.csv_filename,
                mail.html,
            )
        return self.attempts[key]

    def record_delivery(
        self, digest_id: int, *, recipient: str, ok: bool, error: str | None, at: datetime
    ) -> None:
        del at
        self.deliveries.append((digest_id, recipient, ok, error))
        if ok:
            self.records[digest_id] = replace(self.records[digest_id], delivered=True)

    def digests(self, user_id: int, *, limit: int) -> list[DigestRecord]:
        return [r for r in self.records.values() if r.user_id == user_id][:limit]

    def digest(self, digest_id: int) -> DigestRecord | None:
        return self.records.get(digest_id)


class Outbox:
    def __init__(self, fail: Exception | None = None) -> None:
        self.sent: list[dict[str, Any]] = []
        self.fail = fail

    def send(self, subject: str, html_body: str, attachment=None, *, recipient=None, text=None):
        if self.fail is not None:
            raise self.fail
        self.sent.append(
            {"subject": subject, "attachment": attachment, "recipient": recipient, "text": text}
        )


def _wired(sender: Outbox, store: MemoryDigests) -> tuple[InProcessBus, list[Any]]:
    bus = InProcessBus(max_deliver=1)
    seen: list[Any] = []
    bus.subscribe(DIGEST_SENT, "web-api", seen.append)
    bus.subscribe(DIGEST_RUN_FAILED, "web-api-failed", seen.append)
    DigestHandler(bus, store=store, sender=sender, version="test", clock=lambda: NOW).subscribe()
    return bus, seen


def _envelope(**changes: Any):
    return new_envelope(DIGEST_PREPARED, prepared(**changes), source="va/portfolio")


def test_rendered_stored_and_sent_to_the_account_address():
    store, sender = MemoryDigests(), Outbox()
    bus, seen = _wired(sender, store)
    cause = _envelope()
    bus.publish(cause)
    [mail] = sender.sent
    assert mail["recipient"] == "anna@example.com"
    assert mail["subject"] == "Depotbericht 07.12.2026"
    assert mail["attachment"][0] == "depotbericht-2026-12-07.csv"
    assert "Keine Anlageempfehlung" in mail["text"]
    [record] = store.records.values()
    assert (record.slot_id, record.user_id, record.delivered) == (17, 2, True)
    [sent] = seen
    assert sent.type == DIGEST_SENT.type
    assert sent.causationid == cause.id
    assert (sent.data.digest_id, sent.data.slot_id, sent.data.owner_user_id) == (record.id, 17, 2)
    assert "anna" not in sent.model_dump_json()


def test_a_delivered_slot_gets_no_second_mail():
    store, sender = MemoryDigests(), Outbox()
    bus, seen = _wired(sender, store)
    bus.publish(_envelope())
    bus.publish(_envelope(attempt=2))  # Wiederholung nach einem Fehler weiter hinten
    assert len(sender.sent) == 1
    assert [e.type for e in seen] == [DIGEST_SENT.type, DIGEST_SENT.type]
    assert seen[1].data.digest_id == seen[0].data.digest_id


@pytest.mark.parametrize("error", [ConnectionRefusedError(), TimeoutError("smtp")])
def test_a_failed_send_reports_the_kind_of_error(error):
    store, sender = MemoryDigests(), Outbox(fail=error)
    bus, seen = _wired(sender, store)
    bus.publish(_envelope())
    [(digest_id, recipient, ok, reason)] = store.deliveries
    assert (recipient, ok, reason) == ("anna@example.com", False, type(error).__name__)
    [failed] = seen
    assert failed.type == DIGEST_RUN_FAILED.type
    assert (failed.data.stage, failed.data.reason, failed.data.attempt) == (
        "notification",
        type(error).__name__,
        1,
    )
    assert "anna" not in failed.model_dump_json()
    assert store.delivered(17) is None
    assert digest_id in store.records


def test_without_positions_no_attachment():
    store, sender = MemoryDigests(), Outbox()
    bus, _ = _wired(sender, store)
    watchlist = prepared().depots[1:]
    bus.publish(_envelope(depots=watchlist))
    [mail] = sender.sent
    assert mail["attachment"] is None


def test_a_failed_bookkeeping_after_sending_sends_no_second_mail():
    """Die Mail ist raus, nur der Vermerk scheitert: digest.sent trotzdem, kein Fehler an den Bus
    (sonst stellte er erneut zu, und die Mail ginge zweimal raus)."""

    class Flaky(MemoryDigests):
        def record_delivery(self, digest_id, *, recipient, ok, error, at):
            raise ConnectionError

    store, sender = Flaky(), Outbox()
    bus, seen = _wired(sender, store)
    bus.publish(_envelope())
    assert len(sender.sent) == 1
    assert [e.type for e in seen] == [DIGEST_SENT.type]
