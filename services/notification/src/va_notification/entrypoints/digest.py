"""notification versendet die Depotberichte (D7.5, BER-06, BER-11; docs/architecture/depot/berichte.md).

``priv.va.portfolio.digest.prepared`` kommt ueber den Consumer ``notification-private``
(``VA_PRIVATE``). ``DigestHandler`` rendert den Bericht, speichert ihn im Schema ``digest`` und
schickt ihn an den Empfaenger aus dem Event (die Mail-Adresse des Kontos, BER-06):

- Ist der Slot schon verschickt (erneute Zustellung, Wiederholung nach einem Fehler weiter
  hinten), geht keine zweite Mail raus, nur ``va.notification.digest.sent`` noch einmal.
- Scheitert Rendern oder Versand, steht der Versuch mit der Art des Fehlers in
  ``digest_delivery``, und ``va.digest.run.failed`` (Stufe ``notification``) geht an das web-api,
  das den Slot hoechstens dreimal wiederholt. Keine erneute Zustellung: sonst kaemen Mails doppelt.
- Die Folge-Events gehen ueber die Outbox in ``digest`` (eigener ``ReliableBus``), ohne Inhalte.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from va_contracts.events.v1 import (
    DIGEST_PREPARED,
    DIGEST_RUN_FAILED,
    DIGEST_SENT,
    DigestRunFailedV1,
    DigestSentV1,
)
from va_platform.bus import follow_up

from ..domain.digest import render_digest

if TYPE_CHECKING:
    from va_contracts import Envelope
    from va_contracts.events.v1 import DigestPreparedV1
    from va_platform.bus import EventBus

    from ..application.ports import DigestStore, ReportSender

log = logging.getLogger(__name__)

CONSUMER = "notification-private"
SOURCE = "va/notification"


def _utcnow() -> datetime:
    return datetime.now(UTC)


class DigestHandler:
    def __init__(
        self,
        bus: EventBus,
        *,
        store: DigestStore,
        sender: ReportSender,
        version: str,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._bus = bus
        self._store = store
        self._sender = sender
        self._version = version
        self._clock = clock

    def subscribe(self) -> None:
        self._bus.subscribe(DIGEST_PREPARED, CONSUMER, self)

    def __call__(self, env: Envelope[DigestPreparedV1]) -> None:
        prepared = env.data
        done = self._store.delivered(prepared.slot_id)
        if done is not None:
            log.info("Depotbericht (Slot %s) schon verschickt, keine zweite Mail", prepared.slot_id)
            self._sent(env, done)
            return
        now = self._clock()
        try:
            mail = render_digest(prepared, now=now, version=self._version)
            digest_id = self._store.save(prepared, mail, at=now)
        except Exception as error:
            log.warning("Depotbericht (Slot %s) nicht gerendert", prepared.slot_id, exc_info=True)
            self._failed(env, type(error).__name__)
            return
        attachment = (
            None
            if mail.csv_filename is None or mail.csv_bytes is None
            else (mail.csv_filename, mail.csv_bytes)
        )
        try:
            self._sender.send(
                mail.subject,
                mail.html,
                attachment,
                recipient=prepared.recipient,
                text=mail.text,
            )
        except Exception as error:
            reason = type(error).__name__
            log.warning("Depotbericht (Slot %s) nicht verschickt: %s", prepared.slot_id, reason)
            self._store.record_delivery(
                digest_id, recipient=prepared.recipient, ok=False, error=reason, at=self._clock()
            )
            self._failed(env, reason)
            return
        try:
            self._store.record_delivery(
                digest_id, recipient=prepared.recipient, ok=True, error=None, at=self._clock()
            )
        except Exception:
            # Die Mail ist raus: Wirft das, stellte der Bus erneut zu, und sie ginge zweimal raus
            log.warning("Versand von Bericht %s nicht vermerkt", digest_id, exc_info=True)
        log.info("Depotbericht verschickt (Slot %s, Bericht %s)", prepared.slot_id, digest_id)
        self._sent(env, digest_id)

    def _sent(self, env: Envelope[DigestPreparedV1], digest_id: int) -> None:
        prepared = env.data
        data = DigestSentV1(
            digest_id=digest_id,
            subscription_id=prepared.subscription_id,
            slot_id=prepared.slot_id,
            attempt=prepared.attempt,
            owner_user_id=prepared.user_id,
        )
        self._bus.publish(follow_up(env, DIGEST_SENT, data, source=SOURCE))

    def _failed(self, env: Envelope[DigestPreparedV1], reason: str) -> None:
        prepared = env.data
        data = DigestRunFailedV1(
            subscription_id=prepared.subscription_id,
            slot_id=prepared.slot_id,
            attempt=prepared.attempt,
            stage="notification",
            reason=reason[:200],
        )
        self._bus.publish(follow_up(env, DIGEST_RUN_FAILED, data, source=SOURCE))
