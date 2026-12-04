"""Scheduler und Slots der Depotberichte (D7.3, BER-04, BER-05), ohne Datenbank.

``ReportScheduler`` mit ``MemorySlotStore``; die Abfragen gegen Postgres prueft
``tests/db/web_api/test_report_slots.py``. Abo: taeglich (Handelstage) um 7 Uhr in Berlin, im
Dezember 6 Uhr UTC; der 07.12.2026 ist ein Montag.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from va_contracts import new_envelope
from va_contracts.events.v1 import (
    ALERT_RAISED,
    DIGEST_RUN_FAILED,
    DIGEST_RUN_REQUESTED,
    DIGEST_SENT,
    AlertRaisedV1,
    DigestRunFailedV1,
    DigestRunRequestedV1,
    DigestSentV1,
)
from va_contracts.reports import ReportScheduleV1
from va_web_api.reports.memory import MemorySlotStore
from va_web_api.reports.slots import (
    ANSWER_TIMEOUT,
    MAX_ATTEMPTS,
    RETRY_DELAY,
    ReportScheduler,
    SlotTarget,
)
from va_web_api.reports.subscriptions import SubscriptionSettings

MONDAY = datetime(2026, 12, 7, 6, 0, tzinfo=UTC)  # 7 Uhr in Berlin
FRIDAY = datetime(2026, 12, 4, 6, 0, tzinfo=UTC)
DAY = timedelta(days=1)
DAILY = SubscriptionSettings(
    depot_ids=(3,),
    schedule=ReportScheduleV1(kind="daily"),
    modules=("overview", "hints"),
)


def _target(sub_id: int = 4, **changes) -> SlotTarget:
    values = {
        "subscription_id": sub_id,
        "user_id": 2,
        "settings": DAILY,
        "changed_at": datetime(2026, 12, 1, 10, 0, tzinfo=UTC),
        "recipient": "anna@example.com",
        **changes,
    }
    return SlotTarget(**values)


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock(MONDAY + timedelta(minutes=30))


@pytest.fixture
def store() -> MemorySlotStore:
    return MemorySlotStore([_target()])


@pytest.fixture
def scheduler(store, clock) -> ReportScheduler:
    return ReportScheduler(store, clock=clock)


def _requests(store: MemorySlotStore) -> list[DigestRunRequestedV1]:
    assert all(e.type == DIGEST_RUN_REQUESTED.type for e in store.outbox)
    return [e.data for e in store.outbox]


def _failed(slot_id: int, attempt: int, *, sub_id: int = 4):
    data = DigestRunFailedV1(
        subscription_id=sub_id, slot_id=slot_id, attempt=attempt, stage="portfolio", reason="boom"
    )
    return new_envelope(DIGEST_RUN_FAILED, data, source="va/portfolio")


class TestDue:
    def test_a_due_subscription_gets_one_slot_and_one_request(self, scheduler, store, clock):
        [slot_id] = scheduler.tick()
        slot = store.slots[slot_id]
        assert (slot.subscription_id, slot.kind, slot.due_at) == (4, "scheduled", MONDAY)
        assert (slot.period_from, slot.period_to) == (FRIDAY, MONDAY)  # vom vorigen Termin an
        [request] = _requests(store)
        assert request == DigestRunRequestedV1(
            subscription_id=4,
            slot_id=slot_id,
            kind="scheduled",
            attempt=1,
            user_id=2,
            depot_ids=[3],
            period_from=FRIDAY,
            period_to=MONDAY,
            modules=["overview", "hints"],
            recipient="anna@example.com",
            timezone="Europe/Berlin",
        )
        assert store.outbox[0].source == "va/web-api"

    def test_a_second_tick_adds_nothing(self, scheduler, store, clock):
        """BER-05: Auch wenn der Takt doppelt feuert, gibt es je Termin einen Slot."""
        scheduler.tick()
        clock.now += timedelta(minutes=1)
        assert scheduler.tick() == []
        assert ReportScheduler(store, clock=clock).tick() == []
        assert len(store.slots) == len(store.outbox) == 1

    def test_nothing_after_the_grace(self, scheduler, store, clock):
        clock.now = MONDAY + timedelta(hours=6, minutes=1)
        assert scheduler.tick() == []
        assert store.outbox == []

    def test_nothing_before_the_time(self, scheduler, store, clock):
        clock.now = MONDAY - timedelta(minutes=1)
        assert scheduler.tick() == []

    def test_a_due_before_the_latest_change_does_not_count(self, store, clock):
        """Neu, geaendert oder fortgesetzt um 7:15: kein Bericht fuer den Termin um 7 Uhr."""
        store.target_list = [_target(changed_at=MONDAY + timedelta(minutes=15))]
        scheduler = ReportScheduler(store, clock=clock)
        assert scheduler.tick() == []
        clock.now += DAY
        [slot_id] = scheduler.tick()
        assert store.slots[slot_id].due_at == MONDAY + DAY

    def test_no_target_no_slot(self, clock):
        """Pausiert, beendet, Konto deaktiviert oder ohne Adresse: Das liest der Speicher gar
        nicht erst als Kandidat (Postgres: ``targets``)."""
        store = MemorySlotStore()
        assert ReportScheduler(store, clock=clock).tick() == []

    def test_one_broken_subscription_does_not_stop_the_others(self, store, clock):
        store.target_list = [_target(3, recipient="x"), _target(4)]
        [slot_id] = ReportScheduler(store, clock=clock).tick()
        assert store.slots[slot_id].subscription_id == 4


class TestPeriod:
    def test_the_period_starts_at_the_last_sent_report(self, scheduler, store, clock):
        """BER-04: ab dem letzten verschickten Bericht; ein Bericht, der nicht ankam, zaehlt nicht,
        der naechste deckt seinen Zeitraum mit ab."""
        [monday] = scheduler.tick()
        assert store.add_event(monday, "sent", 1, clock.now)
        clock.now += DAY
        [tuesday] = scheduler.tick()
        assert (store.slots[tuesday].period_from, store.slots[tuesday].period_to) == (
            MONDAY,
            MONDAY + DAY,
        )
        clock.now += DAY  # der Dienstag kam nicht an
        [wednesday] = scheduler.tick()
        assert store.slots[wednesday].period_from == MONDAY
        assert store.slots[wednesday].period_to == MONDAY + 2 * DAY

    def test_without_any_sent_report_from_the_first_slot(self, scheduler, store, clock):
        """BER-04 auch ganz am Anfang: Scheitert der erste Bericht, deckt der zweite ihn ab."""
        scheduler.tick()  # Montag (Freitag bis Montag), kommt nie an
        clock.now += DAY
        [tuesday] = scheduler.tick()
        assert (store.slots[tuesday].period_from, store.slots[tuesday].period_to) == (
            FRIDAY,
            MONDAY + DAY,
        )


class TestRetry:
    def test_no_retry_for_a_slot_created_late(self, store, clock):
        """Erst 5 h nach dem Termin angelegt (Neustart): Wiederholungen bis 6 h nach dem Termin."""
        clock.now = MONDAY + timedelta(hours=5)
        scheduler = ReportScheduler(store, clock=clock)
        [slot_id] = scheduler.tick()
        assert scheduler.record(_failed(slot_id, 1))
        clock.now = MONDAY + timedelta(hours=6, minutes=1)
        assert scheduler.tick() == []

    def test_retries_after_a_failure_at_most_three_times(self, scheduler, store, clock):
        [slot_id] = scheduler.tick()
        for attempt in range(1, MAX_ATTEMPTS + 1):
            clock.now += timedelta(minutes=1)
            assert scheduler.record(_failed(slot_id, attempt))
            clock.now += RETRY_DELAY - timedelta(seconds=1)
            assert scheduler.tick() == []  # noch zu frueh
            clock.now += timedelta(seconds=1)
            assert scheduler.tick() == ([slot_id] if attempt < MAX_ATTEMPTS else [])
        requests = _requests(store)
        assert [r.attempt for r in requests] == [1, 2, 3]
        assert {(r.slot_id, r.period_from, r.period_to) for r in requests} == {
            (slot_id, FRIDAY, MONDAY)
        }
        assert store.events[slot_id][-1].state == "failed"

    def test_no_retry_for_an_old_slot(self, scheduler, store, clock):
        """Nach ``REPORT_GRACE`` deckt der naechste Termin den Zeitraum ab."""
        [slot_id] = scheduler.tick()
        clock.now = MONDAY + timedelta(hours=6, minutes=31)
        assert scheduler.record(_failed(slot_id, 1))
        clock.now += RETRY_DELAY
        assert scheduler.tick() == []

    def test_no_retry_when_the_subscription_is_no_target_anymore(self, scheduler, store, clock):
        [slot_id] = scheduler.tick()
        assert scheduler.record(_failed(slot_id, 1))
        store.target_list = []  # pausiert, oder das Konto hat keine Adresse mehr
        clock.now += RETRY_DELAY
        assert scheduler.tick() == []

    def test_a_retry_goes_to_the_current_address(self, scheduler, store, clock):
        [slot_id] = scheduler.tick()
        assert scheduler.record(_failed(slot_id, 1))
        store.target_list = [_target(recipient="anna@example.org")]
        clock.now += RETRY_DELAY
        scheduler.tick()
        assert [r.recipient for r in _requests(store)] == [
            "anna@example.com",
            "anna@example.org",
        ]

    @pytest.mark.parametrize("reason", ["no_depots", "too_large"])
    def test_no_retry_for_a_final_reason(self, scheduler, store, clock, reason):
        """D7.4: keine eigenen Depots oder zu gross: eine Wiederholung aendert nichts."""
        [slot_id] = scheduler.tick()
        data = DigestRunFailedV1(
            subscription_id=4, slot_id=slot_id, attempt=1, stage="portfolio", reason=reason
        )
        assert scheduler.record(new_envelope(DIGEST_RUN_FAILED, data, source="va/portfolio"))
        clock.now += RETRY_DELAY
        assert scheduler.tick() == []


class TestSent:
    def test_a_sent_digest_closes_the_slot_and_starts_the_next_period(
        self, scheduler, store, clock
    ):
        """D7.5: ``va.notification.digest.sent`` vermerkt den Slot; der naechste Bericht beginnt
        am Ende seines Zeitraums, und nach 24 h gilt er nicht als ohne Antwort."""
        [monday] = scheduler.tick()
        data = DigestSentV1(
            digest_id=9, subscription_id=4, slot_id=monday, attempt=1, owner_user_id=2
        )
        envelope = new_envelope(DIGEST_SENT, data, source="va/notification")
        assert scheduler.record(envelope)
        assert not scheduler.record(envelope)  # wiederholt: nichts Neues
        assert store.events[monday][-1].state == "sent"
        clock.now += DAY
        [tuesday] = scheduler.tick()
        assert store.slots[tuesday].period_from == MONDAY
        assert store.events[monday][-1].state == "sent"  # kein timeout

    def test_a_foreign_sent_is_ignored(self, scheduler, store):
        [slot_id] = scheduler.tick()
        data = DigestSentV1(
            digest_id=9, subscription_id=5, slot_id=slot_id, attempt=1, owner_user_id=2
        )
        assert not scheduler.record(new_envelope(DIGEST_SENT, data, source="va/notification"))


class TestRecord:
    def test_record_is_idempotent(self, scheduler, store):
        [slot_id] = scheduler.tick()
        assert scheduler.record(_failed(slot_id, 1))
        assert not scheduler.record(_failed(slot_id, 1))
        assert [e.state for e in store.events[slot_id]] == ["requested", "failed"]
        assert store.events[slot_id][-1].stage == "portfolio"

    @pytest.mark.parametrize(
        ("slot_id", "attempt", "sub_id"),
        [(99, 1, 4), (1, 1, 5), (1, 2, 4)],
        ids=["unknown slot", "other subscription", "attempt never requested"],
    )
    def test_record_ignores_what_does_not_fit(self, scheduler, store, slot_id, attempt, sub_id):
        scheduler.tick()
        assert not scheduler.record(_failed(slot_id, attempt, sub_id=sub_id))
        assert [e.state for e in store.events[1]] == ["requested"]

    def test_other_events_are_ignored(self, scheduler, store):
        scheduler.tick()
        envelope = new_envelope(DIGEST_RUN_REQUESTED, _requests(store)[0], source="va/test")
        assert not scheduler.record(envelope)


class TestTimeout:
    def test_a_request_without_answer_fails_after_24_hours(self, scheduler, store, clock):
        [slot_id] = scheduler.tick()
        clock.now += ANSWER_TIMEOUT - timedelta(minutes=1)
        scheduler.tick()
        assert store.events[slot_id][-1].state == "requested"
        clock.now += timedelta(minutes=1)
        scheduler.tick()
        latest = store.events[slot_id][-1]
        assert (latest.state, latest.attempt, latest.stage, latest.reason) == (
            "failed",
            1,
            "web-api",
            "timeout",
        )
        clock.now += RETRY_DELAY
        scheduler.tick()
        assert [r.slot_id for r in _requests(store)].count(slot_id) == 1  # keine Wiederholung


class TestSendNow:
    def test_a_manual_slot_starts_at_the_last_sent_report(self, scheduler, store, clock):
        """D7.6: „Jetzt senden“ deckt die Zeit seit dem letzten verschickten Bericht ab, auf die
        Minute; derselbe noch einmal in dieser Minute ist zu frueh."""
        from va_web_api.reports.slots import NotActive, TooSoon

        [monday] = scheduler.tick()
        assert store.add_event(monday, "sent", 1, clock.now)
        clock.now = MONDAY + timedelta(hours=2, minutes=3, seconds=40)
        slot = scheduler.request_now(4)
        assert (slot.kind, slot.due_at) == ("manual", MONDAY + timedelta(hours=2, minutes=3))
        assert (slot.period_from, slot.period_to) == (MONDAY, slot.due_at)
        assert store.outbox[-1].data.kind == "manual"
        with pytest.raises(TooSoon):
            scheduler.request_now(4)
        clock.now += timedelta(minutes=1)
        assert scheduler.request_now(4).id != slot.id
        store.target_list = []
        with pytest.raises(NotActive):
            scheduler.request_now(4)

    def test_the_period_until_now(self, scheduler, store, clock):
        assert scheduler.period(4, DAILY.schedule) == (MONDAY, clock.now)


ALERTING = SubscriptionSettings(
    depot_ids=(3,),
    schedule=ReportScheduleV1(kind="daily"),
    modules=("overview", "hints"),
    alerts=True,
)
MIDNIGHT = MONDAY - timedelta(hours=7)  # Montag 0 Uhr in Berlin


def _alert(depot_id: int = 3, user_id: int = 2, *, at: datetime | None = None):
    data = AlertRaisedV1(depot_id=depot_id, owner_user_id=user_id, analysis_run_id=11, critical=1)
    envelope = new_envelope(ALERT_RAISED, data, source="va/portfolio")
    return envelope.model_copy(update={"time": at or MONDAY + timedelta(hours=3)})


class TestAlert:
    """D7.7 (BER-10): ``va.portfolio.alert.raised`` ergibt je Abo mit Sofortmeldung, das das Depot
    umfasst, hoechstens einen Slot ``alert`` am Tag (Ortszeit des Abos), mit Hinweisen und News."""

    @pytest.fixture
    def store(self) -> MemorySlotStore:
        return MemorySlotStore([_target(settings=ALERTING)])

    @pytest.fixture
    def clock(self) -> Clock:
        return Clock(MONDAY + timedelta(hours=3, minutes=1))

    def test_an_alert_gets_a_slot_with_hints_and_news(self, scheduler, store, clock):
        [slot_id] = scheduler.alert(_alert())
        slot = store.slots[slot_id]
        assert (slot.subscription_id, slot.kind, slot.due_at) == (4, "alert", MIDNIGHT)
        assert (slot.period_from, slot.period_to) == (MONDAY, clock.now)  # vom vorigen Termin an
        [request] = _requests(store)
        assert (request.kind, request.modules, request.depot_ids) == (
            "alert",
            ["hints", "news"],
            [3],
        )

    def test_at_most_one_alert_a_day(self, scheduler, store, clock):
        assert len(scheduler.alert(_alert())) == 1
        clock.now += timedelta(hours=8)
        assert scheduler.alert(_alert(at=clock.now)) == []
        clock.now += DAY
        [tuesday] = scheduler.alert(_alert(at=clock.now))
        assert store.slots[tuesday].due_at == MIDNIGHT + DAY

    def test_the_day_of_the_alert_in_the_time_zone_of_the_subscription(self, scheduler, store):
        """Kurz vor Mitternacht ausgeloest, kurz danach verarbeitet: zaehlt fuer den Montag."""
        late = MIDNIGHT + DAY - timedelta(minutes=10)
        [slot_id] = scheduler.alert(_alert(at=late))
        assert store.slots[slot_id].due_at == MIDNIGHT

    def test_only_subscriptions_that_want_alerts(self, scheduler, store):
        store.target_list = [_target(settings=DAILY)]
        assert scheduler.alert(_alert()) == []

    def test_only_the_owner_and_the_depots_of_the_subscription(self, scheduler, store):
        assert scheduler.alert(_alert(user_id=5)) == []
        assert scheduler.alert(_alert(depot_id=8)) == []
        all_depots = SubscriptionSettings(
            depot_ids=(), schedule=ALERTING.schedule, modules=ALERTING.modules, alerts=True
        )
        store.target_list = [_target(settings=all_depots)]
        assert len(scheduler.alert(_alert(depot_id=8))) == 1
        assert _requests(store)[0].depot_ids == []

    def test_each_subscription_of_the_depot(self, scheduler, store):
        store.target_list = [_target(4, settings=ALERTING), _target(6, settings=ALERTING)]
        assert len(scheduler.alert(_alert())) == 2
        assert {s.subscription_id for s in store.slots.values()} == {4, 6}

    def test_an_alert_does_not_move_the_period_of_the_regular_reports(
        self, scheduler, store, clock
    ):
        [alert] = scheduler.alert(_alert())
        assert store.add_event(alert, "sent", 1, clock.now)
        clock.now = MONDAY + DAY + timedelta(minutes=30)
        [tuesday] = scheduler.tick()
        assert store.slots[tuesday].period_from == MONDAY  # nicht ab der Sofortmeldung
        assert scheduler.period(4, DAILY.schedule) == (MONDAY, clock.now)

    def test_an_alert_covers_the_time_since_the_last_mail_of_any_kind(
        self, scheduler, store, clock
    ):
        [first] = scheduler.alert(_alert())
        assert store.add_event(first, "sent", 1, clock.now)
        sent_at = store.slots[first].period_to
        clock.now += DAY
        [second] = scheduler.alert(_alert(at=clock.now))
        assert (store.slots[second].period_from, store.slots[second].period_to) == (
            sent_at,
            clock.now,
        )

    def test_a_retry_keeps_hints_and_news(self, scheduler, store, clock):
        """Der Termin einer Sofortmeldung ist Mitternacht; wiederholt wird ab dem Anlegen."""
        [slot_id] = scheduler.alert(_alert())
        assert scheduler.record(_failed(slot_id, 1))
        clock.now += RETRY_DELAY
        assert slot_id in scheduler.tick()  # dazu der regulaere Bericht von Montag
        [retry] = [r for r in _requests(store) if r.slot_id == slot_id and r.attempt == 2]
        assert (retry.kind, retry.modules) == ("alert", ["hints", "news"])

    def test_no_retry_once_alerts_are_off(self, scheduler, store, clock):
        [slot_id] = scheduler.alert(_alert())
        assert scheduler.record(_failed(slot_id, 1))
        store.target_list = [_target(settings=DAILY)]
        clock.now += RETRY_DELAY
        assert slot_id not in scheduler.tick()

    def test_other_events_are_ignored(self, scheduler, store):
        assert scheduler.alert(_failed(1, 1)) == []
        assert store.slots == {}

    def test_an_old_alert_is_dropped(self, scheduler, store, clock):
        """Nach einem Ausfall des web-api: ein Anlass aelter als ein Tag gilt mit dem naechsten
        Bericht, sonst kaemen mehrere gleiche Sofortmeldungen auf einmal."""
        assert scheduler.alert(_alert(at=clock.now - timedelta(hours=25))) == []
        assert store.slots == {}

    def test_a_mail_since_the_alert_covers_it(self, scheduler, store, clock):
        [monday] = scheduler.tick()  # der regulaere Bericht von Montag, 7 Uhr
        assert store.add_event(monday, "sent", 1, clock.now)
        assert scheduler.alert(_alert(at=MONDAY - timedelta(hours=1))) == []  # davor ausgeloest
        assert len(scheduler.alert(_alert(at=MONDAY + timedelta(hours=3)))) == 1

    def test_a_failure_is_redelivered(self, scheduler, store, monkeypatch):
        """Ein Fehler bei einem Abo laesst das Event erneut zustellen; die anderen Abos haben
        ihren Slot schon, ein zweites Mal aendert nichts."""
        store.target_list = [_target(4, settings=ALERTING), _target(6, settings=ALERTING)]
        open_slot = store.open_slot

        def flaky(subscription_id, *args):
            if subscription_id == 4:
                raise RuntimeError("Verbindung verloren")
            return open_slot(subscription_id, *args)

        monkeypatch.setattr(store, "open_slot", flaky)
        with pytest.raises(RuntimeError):
            scheduler.alert(_alert())
        assert {s.subscription_id for s in store.slots.values()} == {6}
        monkeypatch.setattr(store, "open_slot", open_slot)
        assert len(scheduler.alert(_alert())) == 1
        assert sorted(s.subscription_id for s in store.slots.values()) == [4, 6]
