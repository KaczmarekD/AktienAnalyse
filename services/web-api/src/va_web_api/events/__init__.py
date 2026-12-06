"""Eventmanager des web-api (P4.4, docs/architecture/web-api-realtime.md, ADR-0006).

Jedes Event in zwei Schritten:

1. Inbox-Eintrag und alle Projektionen seines Typs in einer Transaktion (Schema ``web``). Wirft
   eine Projektion, ist nichts gespeichert, und die Exception geht an den Bus: JetStream stellt
   erneut zu. Ein schon verarbeitetes Event aendert nichts mehr.
2. Erst nach dem Commit gehen die Meldungen an den ``Broadcaster``, je Topic eine. Wer daraufhin
   per REST nachlaedt, sieht den neuen Stand. Bis zum WebSocket-Hub (P4.5) protokolliert der
   ``LoggingBroadcaster`` nur.

``open_event_consumer`` haengt den Eventmanager an den provisionierten NATS-Consumer
``web-api`` (``va.>``). Die Handler des ``NatsBus`` laufen in Threads, der Eventmanager ist
deshalb synchron.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from pydantic import BaseModel

from va_contracts.events.v1 import (
    ANALYSIS_COMPLETED,
    BANK_SYNC_PROGRESSED,
    DEPOT_CHANGED,
    DIGEST_SENT,
    EVENTS,
    FETCH_PROGRESSED,
    NEWS_MATCHED,
    PROFILE_ACTIVATED,
    PROFILE_SAVED,
    REPORT_SENT,
    RUN_FAILED,
    RUN_REQUESTED,
    SCORING_RUN_COMPLETED,
    SNAPSHOT_COMPLETED,
)
from va_platform.db import session_scope
from va_platform.messaging import Inbox
from va_platform.nats import (
    MAX_DELIVER,
    PRIVATE_STREAM,
    STREAM_NAME,
    NatsBus,
    current_sequence,
)

from ..adapters.postgres.models import WebInbox
from ..projections import register

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from sqlalchemy import Engine
    from sqlalchemy.orm import Session

    from va_contracts import Envelope
    from va_contracts.events.v1 import EventSpec
    from va_platform.bus import DeadLetter

log = logging.getLogger(__name__)

CONSUMER = "web-api"  # der provisionierte Consumer mit va.>

type Projection = Callable[[Session, Envelope[Any]], None]

# Topics des WebSocket-Protokolls (web-api-realtime.md) je Event-Typ
TOPICS: dict[str, tuple[str, ...]] = {
    RUN_REQUESTED.type: ("runs",),
    SNAPSHOT_COMPLETED.type: ("runs",),
    SCORING_RUN_COMPLETED.type: ("runs", "ranking"),
    REPORT_SENT.type: ("runs",),
    RUN_FAILED.type: ("runs",),
    PROFILE_SAVED.type: ("profiles",),
    PROFILE_ACTIVATED.type: ("profiles",),
}


@dataclass(frozen=True)
class EventMessage:
    """Eine Aenderung fuer die Clients. Der WebSocket-Hub (P4.5) bildet sie aufs Protokoll ab."""

    topic: str
    type: str
    seq: int | None  # Stream-Sequenz aus JetStream, Grundlage fuer resumeFrom
    data: dict[str, Any]


class Broadcaster(Protocol):
    def publish(self, message: EventMessage) -> None: ...


class LoggingBroadcaster:
    """Bis zum WebSocket-Hub (P4.5): meldet nur ins Log."""

    def publish(self, message: EventMessage) -> None:
        log.debug("Topic %s: %s (seq %s)", message.topic, message.type, message.seq)


def topics_for(envelope: Envelope[Any]) -> tuple[str, ...]:
    if envelope.type == SCORING_RUN_COMPLETED.type and envelope.data.run_id is None:
        return ("ranking",)  # ein Rescore hat keinen Run
    if envelope.type in (
        DEPOT_CHANGED.type,
        ANALYSIS_COMPLETED.type,
        NEWS_MATCHED.type,
        DIGEST_SENT.type,
    ):
        # D3.2: nur an die Tabs des Besitzers (Topic user:<id>, D1.3); die laden per REST nach.
        # D5.2: ebenso ein neuer Lauf der Analyse mit Hinweisen, D6.4 neue News zu einem Depot,
        # D7.6 ein verschickter Depotbericht
        return (f"user:{envelope.data.owner_user_id}",)
    return TOPICS.get(envelope.type, ())


class EventManager:
    """Drehscheibe im web-api: Event -> Projektionen (eine Transaktion) -> Broadcaster."""

    def __init__(
        self, engine: Engine, broadcaster: Broadcaster, *, consumer: str = CONSUMER
    ) -> None:
        self._engine = engine
        self._broadcaster = broadcaster
        self._consumer = consumer
        self._inbox = Inbox(WebInbox)
        self._projections: defaultdict[str, list[Projection]] = defaultdict(list)

    def projection(self, spec: EventSpec[Any]) -> Callable[[Projection], Projection]:
        """Registriert eine Projektion fuer einen Event-Typ (als Dekorator nutzbar)."""

        def register(fn: Projection) -> Projection:
            self._projections[spec.type].append(fn)
            return fn

        return register

    def dispatch(self, envelope: Envelope[Any], seq: int | None = None) -> bool:
        """``True``, wenn das Event neu war und projiziert wurde; ``False`` bei einer Wiederholung."""
        with session_scope(self._engine) as session:
            if not self._inbox.claim(session, envelope.id, self._consumer):
                log.info("%s (%s) schon verarbeitet, uebersprungen", envelope.type, envelope.id)
                return False
            for project in self._projections.get(envelope.type, ()):
                project(session, envelope)
        # Erst nach dem Commit: Wer daraufhin per REST nachlaedt, sieht den neuen Stand
        data = plain(envelope.data)
        for topic in topics_for(envelope):
            try:
                self._broadcaster.publish(EventMessage(topic, envelope.type, seq, data))
            except Exception:
                log.warning("Meldung an Topic %s nicht verteilt", topic, exc_info=True)
        return True

    def record_dead_letter(self, dead: DeadLetter) -> None:
        """Nach ``max_deliver`` Versuchen aufgegeben: in der Inbox vermerken (events.md)."""
        with session_scope(self._engine) as session:
            self._inbox.record_dead_letter(
                session,
                dead.envelope.id,
                self._consumer,
                f"{type(dead.error).__name__}: {dead.error}",
            )


def plain(data: Any) -> dict[str, Any]:
    """Payload eines Events als einfaches Dict (fuer Meldungen und den WebSocket)."""
    if isinstance(data, BaseModel):
        return data.model_dump(mode="json")
    return dict(data)


type Handler = Callable[[Envelope[Any]], object]


def sync_progress(broadcaster: Broadcaster) -> Callable[[Envelope[Any]], None]:
    """D9.3a: der Fortschritt eines Abrufs bei der Bank, fluechtig (ohne seq) und nur an die Tabs
    des Besitzers (``user:<id>``); ohne Bild der Freigabe, das liefert ``GET /bank/syncs/{id}``."""

    def deliver(env: Envelope[Any]) -> None:
        data = env.data
        broadcaster.publish(EventMessage(f"user:{data.user_id}", env.type, None, plain(data.sync)))

    return deliver


def event_handler(
    manager: EventManager, handlers: Mapping[str, Handler] | None = None
) -> Callable[[Envelope[Any]], None]:
    """Ein Event an den Eventmanager; vorher an den Handler seines Typs aus ``handlers``.

    Seit D7.3 fuer das Schema ``identity`` (``va.digest.run.failed`` an den ``ReportScheduler``),
    ausserhalb der Transaktion in ``web``. Er muss idempotent sein: Wirft der Eventmanager danach,
    stellt JetStream erneut zu, und der Handler sieht das Event noch einmal. Wirft der Handler,
    bleibt auch die Inbox in ``web`` leer.
    """
    extra = dict(handlers or {})

    def handle(env: Envelope[Any]) -> None:
        handler = extra.get(env.type)
        if handler is not None:
            handler(env)
        manager.dispatch(env, current_sequence())

    return handle


def open_event_consumer(
    nats_url: str,
    engine: Engine,
    broadcaster: Broadcaster,
    *,
    handlers: Mapping[str, Handler] | None = None,
) -> NatsBus:
    """Startet den Consumer ``web-api``: alle dauerhaften Events gehen an den Eventmanager.

    ``engine`` schreibt mit der Rolle ``va_web``; ``handlers`` je Event-Typ siehe
    ``event_handler``. Der Aufrufer schliesst den Bus am Ende.
    """
    manager = EventManager(engine, broadcaster)
    register(manager)

    def dead_letter(dead: DeadLetter) -> None:
        try:
            manager.record_dead_letter(dead)
        except Exception:
            log.exception("Dead Letter %s nicht vermerkt", dead.envelope.id)

    handle = event_handler(manager, handlers)

    def progress(env: Envelope[Any]) -> None:
        # Fluechtig (P4.5): an den Projektionen vorbei direkt an die Clients, ohne seq
        broadcaster.publish(EventMessage("runs", env.type, None, plain(env.data)))

    # D1.5: Mit dem NATS-Nutzer web-api nur der eigene Consumer. D1.6: Der Bus sendet auch die
    # Bestaetigungsmails (VA_PRIVATE), liest dort aber nichts
    bus = NatsBus(
        nats_url,
        max_deliver=MAX_DELIVER,
        on_dead_letter=dead_letter,
        consumers=(CONSUMER,),
        streams=(STREAM_NAME, PRIVATE_STREAM),
    )
    bus.start()
    try:
        for spec in EVENTS.values():
            if not spec.volatile and not spec.private:
                bus.subscribe(spec, CONSUMER, handle)
        bus.subscribe(FETCH_PROGRESSED, CONSUMER, progress)
        bus.subscribe(BANK_SYNC_PROGRESSED, CONSUMER, sync_progress(broadcaster))
    except BaseException:
        bus.close()
        raise
    return bus
