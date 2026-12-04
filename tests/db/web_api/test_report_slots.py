"""Slots der Depotberichte im Schema identity (D7.3, BER-04, BER-05).

Mit der Rolle ``va_identity``:
- Kandidaten sind nur aktive Abos aktiver Konten mit Mail-Adresse, mit der juengsten Version.
- Ein Slot je Abo, Art und Termin; Slot, erster Zustand und Anfrage in der Outbox entstehen in
  einer Transaktion, ein zweiter Versuch fuer denselben Termin aendert nichts.
- Zustaende nur zu bekannten Slots des genannten Abos, verschickt und gescheitert nur auf eine
  Anfrage desselben Versuchs, jeder einmal.
- Das Ende des letzten verschickten Berichts, der juengste Zustand je Slot, offene Anfragen.
- Nur anfuegen; der Datenexport enthaelt die Slots mit allen Zustaenden.
- Ueber den ``ReportScheduler``: ein doppelter Takt ergibt einen Slot und ein Event.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from va_contracts.reports import ReportScheduleV1
from va_web_api.adapters.postgres.identity_store import PostgresIdentityStore
from va_web_api.adapters.postgres.report_store import PostgresSubscriptionStore
from va_web_api.adapters.postgres.slot_store import PostgresSlotStore
from va_web_api.reports.slots import ReportScheduler, request_envelope
from va_web_api.reports.subscriptions import SubscriptionSettings

if TYPE_CHECKING:
    from va_contracts.reports import SlotKind

MONDAY = datetime(2026, 12, 7, 6, 0, tzinfo=UTC)  # 7 Uhr in Berlin
T0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
HASH = "scrypt$1024$8$1$c2FsdA$aGFzaA"
DAILY = SubscriptionSettings(
    depot_ids=(3,), schedule=ReportScheduleV1(kind="daily"), modules=("overview", "news")
)
PERIOD = (MONDAY - timedelta(days=3), MONDAY)


def _user(identity: PostgresIdentityStore, name: str, email: str | None) -> int:
    return identity.create_user(
        username=name, role="user", password_hash=HASH, display_name=None, email=email, at=T0
    )


@pytest.fixture
def identity(identity_engine: Engine) -> PostgresIdentityStore:
    return PostgresIdentityStore(identity_engine)


@pytest.fixture
def subscriptions(identity_engine: Engine) -> PostgresSubscriptionStore:
    return PostgresSubscriptionStore(identity_engine)


@pytest.fixture
def store(identity_engine: Engine) -> PostgresSlotStore:
    return PostgresSlotStore(identity_engine)


@pytest.fixture
def anna_sub(identity, subscriptions) -> int:
    anna = _user(identity, "anna", "anna@example.com")
    return subscriptions.create(anna, DAILY, "active", T0).id


def _open(
    store: PostgresSlotStore, sub_id: int, due: datetime = MONDAY, kind: SlotKind = "scheduled"
) -> Any:
    [target] = store.targets(sub_id)
    period = (due - timedelta(days=3), due)
    return store.open_slot(
        sub_id,
        kind,
        due,
        period,
        due + timedelta(minutes=30),
        lambda slot_id: request_envelope(target, kind, period, 1, slot_id),
    )


def _outbox(engine: Engine) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                text("SELECT subject, payload FROM identity.outbox ORDER BY created_at, id")
            ).all()
        )


class TestTargets:
    def test_only_active_subscriptions_of_active_accounts_with_an_address(
        self, identity, subscriptions, store
    ):
        anna = _user(identity, "anna", "anna@example.com")
        ben = _user(identity, "ben", "ben@example.com")
        cleo = _user(identity, "cleo", None)
        active = subscriptions.create(anna, DAILY, "active", T0)
        paused = subscriptions.create(anna, DAILY, "active", T0)
        subscriptions.add_version(paused.id, 2, DAILY, "paused", T0 + timedelta(hours=1))
        ended = subscriptions.create(anna, DAILY, "active", T0)
        subscriptions.add_version(ended.id, 2, DAILY, "ended", T0 + timedelta(hours=1))
        disabled = subscriptions.create(ben, DAILY, "active", T0)
        identity.set_status(ben, "disabled", reason="test", at=T0 + timedelta(hours=2))
        no_address = subscriptions.create(cleo, DAILY, "paused", T0)
        assert no_address  # ohne Adresse kann es nicht aktiv sein (D7.2), hier zur Sicherheit
        [target] = store.targets()
        assert (target.subscription_id, target.user_id, target.recipient) == (
            active.id,
            anna,
            "anna@example.com",
        )
        assert target.settings == DAILY
        assert target.changed_at == T0
        assert store.targets(disabled.id) == []
        assert [t.subscription_id for t in store.targets(active.id)] == [active.id]

    def test_the_newest_version_and_address_count(self, identity, subscriptions, store, anna_sub):
        later = T0 + timedelta(days=1)
        weekly = SubscriptionSettings((), ReportScheduleV1(kind="weekly", weekday=4), ("news",))
        subscriptions.add_version(anna_sub, 2, weekly, "active", later)
        [user_id] = [t.user_id for t in store.targets(anna_sub)]
        identity.add_email_confirmation(
            user_id,
            email="anna@example.org",
            token_hash="t" * 64,
            expires_at=later + timedelta(days=1),
            at=later,
            envelope=None,
        )
        assert identity.confirm_email("t" * 64, at=later)
        [target] = store.targets(anna_sub)
        assert (target.settings, target.changed_at, target.recipient) == (
            weekly,
            later,
            "anna@example.org",
        )


class TestSlots:
    def test_slot_state_and_request_in_one_go(self, engine, store, anna_sub):
        slot = _open(store, anna_sub)
        assert slot is not None
        assert (slot.subscription_id, slot.kind, slot.due_at) == (anna_sub, "scheduled", MONDAY)
        assert (slot.period_from, slot.period_to) == PERIOD
        [status] = store.statuses(created_since=MONDAY)
        assert (status.slot, status.state, status.attempt) == (slot, "requested", 1)
        [(subject, payload)] = _outbox(engine)
        assert subject == "priv.va.digest.run.requested"
        assert payload["data"]["slot_id"] == slot.id
        assert payload["data"]["recipient"] == "anna@example.com"
        assert payload["data"]["user_id"] == store.targets(anna_sub)[0].user_id

    def test_a_second_slot_for_the_same_due_changes_nothing(self, engine, store, anna_sub):
        first = _open(store, anna_sub)
        assert _open(store, anna_sub) is None
        assert store.slots(anna_sub) == [first]
        assert len(_outbox(engine)) == 1

    def test_a_failing_request_leaves_nothing(self, engine, store, anna_sub):
        def broken(_slot_id: int) -> Any:
            raise ValueError("kaputt")

        with pytest.raises(ValueError, match="kaputt"):
            store.open_slot(anna_sub, "scheduled", MONDAY, PERIOD, MONDAY, broken)
        assert store.slots(anna_sub) == []
        assert _outbox(engine) == []

    def test_the_kind_is_checked(self, store, anna_sub):
        with pytest.raises(DBAPIError):
            store.open_slot(
                anna_sub,
                "weekly",  # type: ignore[arg-type]
                MONDAY,
                PERIOD,
                MONDAY,
                lambda _id: None,  # type: ignore[arg-type, return-value]
            )


class TestEvents:
    def test_states_of_known_slots_only_once(self, store, anna_sub, identity, subscriptions):
        slot = _open(store, anna_sub)
        at = MONDAY + timedelta(hours=1)
        assert store.add_event(slot.id, "failed", 1, at, stage="portfolio", reason="boom")
        assert not store.add_event(slot.id, "failed", 1, at)  # wiederholtes Event
        assert not store.add_event(slot.id + 99, "failed", 1, at)  # unbekannter Slot
        assert not store.add_event(slot.id, "failed", 2, at)  # Versuch nie angefordert
        ben = _user(identity, "ben", "ben@example.com")
        other = subscriptions.create(ben, DAILY, "active", T0)
        assert not store.add_event(slot.id, "sent", 1, at, subscription_id=other.id)
        [status] = store.statuses(created_since=MONDAY)
        assert (status.state, status.attempt, status.stage, status.reason) == (
            "failed",
            1,
            "portfolio",
            "boom",
        )

    def test_a_retry_with_its_request(self, engine, store, anna_sub):
        slot = _open(store, anna_sub)
        at = MONDAY + timedelta(hours=1)
        store.add_event(slot.id, "failed", 1, at)
        [target] = store.targets(anna_sub)
        request = request_envelope(target, "scheduled", PERIOD, 2, slot.id)
        assert store.add_event(slot.id, "requested", 2, at, request=request)
        assert not store.add_event(slot.id, "requested", 2, at, request=request)
        assert [p["data"]["attempt"] for _, p in _outbox(engine)] == [1, 2]

    def test_last_sent_and_waiting(self, store, anna_sub):
        monday = _open(store, anna_sub)
        tuesday = _open(store, anna_sub, MONDAY + timedelta(days=1))
        assert store.last_sent(anna_sub, before=MONDAY + timedelta(days=2)) is None
        store.add_event(monday.id, "sent", 1, MONDAY + timedelta(hours=1))
        assert store.last_sent(anna_sub, before=MONDAY + timedelta(days=2)) == MONDAY
        assert store.last_sent(anna_sub, before=MONDAY - timedelta(seconds=1)) is None
        assert store.first_start(anna_sub, before=MONDAY + timedelta(days=2)) == PERIOD[0]
        assert store.first_start(anna_sub, before=MONDAY) is None
        waiting = store.waiting(before=MONDAY + timedelta(days=2))
        assert [s.slot.id for s in waiting] == [tuesday.id]
        assert store.waiting(before=MONDAY) == []

    def test_last_sent_and_first_start_by_kind(self, store, anna_sub):
        """D7.7: Eine Sofortmeldung verschiebt den Zeitraum der regulaeren Berichte nicht."""
        regular = ("scheduled", "manual")
        alert = _open(store, anna_sub, MONDAY - timedelta(days=1), "alert")
        monday = _open(store, anna_sub)
        store.add_event(alert.id, "sent", 1, MONDAY)
        later = MONDAY + timedelta(days=2)
        assert store.last_sent(anna_sub, before=later) == MONDAY - timedelta(days=1)
        assert store.last_sent(anna_sub, before=later, kinds=regular) is None
        assert store.first_start(anna_sub, before=later) == alert.period_from
        assert store.first_start(anna_sub, before=later, kinds=regular) == monday.period_from
        store.add_event(monday.id, "sent", 1, MONDAY + timedelta(hours=1))
        assert store.last_sent(anna_sub, before=later, kinds=regular) == MONDAY
        assert store.last_sent(anna_sub, before=later, kinds=("alert",)) == alert.period_to

    def test_only_appending(self, engine, store, anna_sub):
        _open(store, anna_sub)
        for statement in (
            "UPDATE identity.report_slot SET due_at = now()",
            "UPDATE identity.report_slot_event SET state = 'sent'",
            "DELETE FROM identity.report_slot_event",
            "DELETE FROM identity.report_slot",
        ):
            with pytest.raises(DBAPIError), engine.begin() as conn:
                conn.execute(text(statement))


def test_the_export_has_all_states(identity, store, anna_sub):
    slot = _open(store, anna_sub)
    store.add_event(slot.id, "failed", 1, MONDAY + timedelta(hours=1), stage="notification")
    user_id = store.targets(anna_sub)[0].user_id
    rows = identity.export(user_id)["report_slots"]
    assert [(r["slot_id"], r["state"], r["attempt"]) for r in rows] == [
        (slot.id, "requested", 1),
        (slot.id, "failed", 1),
    ]
    assert rows[0]["period_to"] == MONDAY
    assert "recipient" not in rows[0]


def test_the_scheduler_ticks_twice_and_requests_once(engine, store, anna_sub):
    """BER-05 ueber die Datenbank: auch zwei Scheduler im selben Takt."""
    now = MONDAY + timedelta(minutes=30)
    first = ReportScheduler(store, clock=lambda: now).tick()
    second = ReportScheduler(PostgresSlotStore(engine), clock=lambda: now).tick()
    assert len(first) == 1
    assert second == []
    [(subject, payload)] = _outbox(engine)
    assert subject == "priv.va.digest.run.requested"
    assert payload["data"]["period_to"].startswith("2026-12-07T06:00")
