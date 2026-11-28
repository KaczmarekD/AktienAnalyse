"""Scheduler der News im web-api (D6.3, docs/architecture/depot/news.md).

Alle vier Stunden von 6 bis 22 Uhr (``WEB_API_NEWS_SCHEDULE``, ``Europe/Berlin``) schickt das web-api
``marketdata.news.requested`` ueber seine Outbox, wie die Tageskurse: Die Zeile in
``web.news_request`` (Termin eindeutig) und das Event entstehen in einer Transaktion, je Termin
genau eine Anfrage, auch nach einem Neustart.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy.dialects.postgresql import insert

from va_contracts import new_envelope, parse_envelope
from va_contracts.events.v1 import NEWS_REQUESTED, NewsRequestedV1
from va_platform.db import session_scope
from va_platform.messaging import Outbox, drain_outbox

from ..adapters.postgres.models import NewsRequest, WebOutbox

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy import Engine

    from va_contracts import Envelope

    from .schedule import Schedule

    type Publish = Callable[[Envelope[Any]], None]

log = logging.getLogger(__name__)

SOURCE = "va/web-api"


def _utcnow() -> datetime:
    return datetime.now(UTC)


class NewsScheduler:
    """Wie ``PriceScheduler``: ``engine`` schreibt mit der Rolle ``va_web``, ``publisher`` liefert
    die Sende-Funktion des Busses, solange keiner da ist ``None``."""

    def __init__(
        self,
        engine: Engine,
        schedule: Schedule | None,
        *,
        clock: Callable[[], datetime] = _utcnow,
        publisher: Callable[[], Publish | None] = lambda: None,
    ) -> None:
        self._engine = engine
        self._schedule = schedule
        self._clock = clock
        self._publisher = publisher
        self._outbox = Outbox(WebOutbox)

    def tick(self) -> datetime | None:
        """Stoesst einen faelligen Termin an; gibt ihn zurueck, sonst ``None``."""
        if self._schedule is None:
            return None
        now = self._clock()
        slot = self._schedule.due(now)
        requested = None if slot is None else self._request(slot, now)
        self._flush()
        return requested

    def _request(self, slot: datetime, now: datetime) -> datetime | None:
        with session_scope(self._engine) as session:
            created = session.execute(
                insert(NewsRequest)
                .values(slot=slot, requested_at=now)
                .on_conflict_do_nothing(index_elements=["slot"])
                .returning(NewsRequest.slot)
            ).scalar()
            if created is None:
                return None
            data = NewsRequestedV1(slot=slot)
            self._outbox.add(session, new_envelope(NEWS_REQUESTED, data, source=SOURCE))
        log.info("News angefordert (Termin %s)", slot.isoformat())
        return slot

    def _flush(self) -> None:
        publish = self._publisher()
        if publish is None:
            return
        try:
            drain_outbox(
                self._engine,
                self._outbox,
                lambda message: publish(parse_envelope(message.payload)),
            )
        except Exception:
            log.warning("Outbox nicht geleert, der naechste Takt versucht es erneut", exc_info=True)
