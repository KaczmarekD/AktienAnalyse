"""portfolio am privaten Stream (D7.4): Depotberichte zusammenstellen.

Der Consumer ``portfolio-private`` (``VA_PRIVATE``, nur ``priv.va.digest.run.requested``) liefert
die Anfragen des web-api. ``DigestRequestedHandler`` baut den Bericht (``DigestBuilder``) und
schickt ``priv.va.portfolio.digest.prepared`` ueber die Outbox des ``ReliableBus`` (eine Anfrage
einmal, Hoechstalter 24 h am Event).

Scheitert das Zusammenstellen, geht ``va.digest.run.failed`` (Stufe ``portfolio``) an das web-api,
das den Slot hoechstens dreimal wiederholt; die Anfrage selbst gilt als erledigt. Der Grund nennt
nur die Art des Fehlers, nie Inhalte (das Event liegt in ``VA_EVENTS``). Ein Bericht ueber
``MAX_DIGEST_BYTES`` geht nicht raus: NATS nimmt hoechstens 1 MB, und eine Nachricht, die nicht
rausgeht, hielte die ganze Outbox auf.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from va_contracts.events.v1 import (
    DIGEST_PREPARED,
    DIGEST_RUN_FAILED,
    DIGEST_RUN_REQUESTED,
    DigestRunFailedV1,
)
from va_platform.bus import follow_up

from ..application.digest import NoDepots

if TYPE_CHECKING:
    from va_contracts import Envelope
    from va_contracts.events.v1 import DigestRunRequestedV1
    from va_platform.bus import EventBus

    from ..application.digest import DigestBuilder

log = logging.getLogger(__name__)

CONSUMER = "portfolio-private"
SOURCE = "va/portfolio"
MAX_DIGEST_BYTES = 900_000  # unter max_payload von NATS (1 MB), mit Platz fuer die Huelle


class DigestRequestedHandler:
    def __init__(self, bus: EventBus, builder: DigestBuilder) -> None:
        self._bus = bus
        self._builder = builder

    def subscribe(self) -> None:
        self._bus.subscribe(DIGEST_RUN_REQUESTED, CONSUMER, self)

    def __call__(self, env: Envelope[DigestRunRequestedV1]) -> None:
        request = env.data
        try:
            prepared = follow_up(env, DIGEST_PREPARED, self._builder.build(request), source=SOURCE)
        except NoDepots:
            self._fail(env, "no_depots")
            return
        except Exception as error:
            log.warning(
                "Depotbericht (Slot %s) nicht zusammengestellt", request.slot_id, exc_info=True
            )
            self._fail(env, type(error).__name__)
            return
        if len(prepared.model_dump_json().encode()) > MAX_DIGEST_BYTES:
            self._fail(env, "too_large")
            return
        log.info(
            "Depotbericht zusammengestellt (Slot %s, %s Depots)",
            request.slot_id,
            len(prepared.data.depots),
        )
        self._bus.publish(prepared)

    def _fail(self, env: Envelope[DigestRunRequestedV1], reason: str) -> None:
        request = env.data
        failure = DigestRunFailedV1(
            subscription_id=request.subscription_id,
            slot_id=request.slot_id,
            attempt=request.attempt,
            stage="portfolio",
            reason=reason[:200],
        )
        self._bus.publish(follow_up(env, DIGEST_RUN_FAILED, failure, source=SOURCE))
