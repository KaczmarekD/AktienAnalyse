"""portfolio am privaten Stream (D9.3b, BANK-08): Bestaende aus Abrufen bei der Bank.

Der Consumer ``portfolio-bank`` (``VA_PRIVATE``, nur ``priv.va.bank.holdings.fetched``) liefert
die Bestaende, die depot-gateway nach einem Abruf schickt. Je Depotkonto, mit dem ein aktives
Depot desselben Nutzers verknuepft ist, wird daraus ein Depotstand mit Herkunft ``bank``
(``DepotService.bank_fetched``). Ein eigener Consumer statt eines zweiten Filters an
``portfolio-private``: Den darf portfolio nur mit genau einem Filter anlegen (D7.3,
``ConsumerSpec.exact_filter``).

Seit D9.3c mit den Salden der Verrechnungskonten: Hat ein Depot die Kasse vom
Verrechnungskonto eingeschaltet, ersetzt dessen Saldo die Kasse.

Ueber den ``ReliableBus`` (Inbox): ein Abruf einmal, Hoechstalter 24 h am Event. Im Log nur IDs
und Zahlen, nie Positionen, Betraege, Gruende oder Warnungen der Bank.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from va_contracts.events.v1 import HOLDINGS_FETCHED

from .rpc import to_statement

if TYPE_CHECKING:
    from va_contracts import Envelope
    from va_contracts.events.v1 import HoldingsFetchedV1
    from va_platform.bus import EventBus

    from ..application.depots import DepotService

log = logging.getLogger(__name__)

CONSUMER = "portfolio-bank"


class HoldingsFetchedHandler:
    def __init__(self, bus: EventBus, service: DepotService) -> None:
        self._bus = bus
        self._service = service

    def subscribe(self) -> None:
        self._bus.subscribe(HOLDINGS_FETCHED, CONSUMER, self)

    def __call__(self, env: Envelope[HoldingsFetchedV1]) -> None:
        fetched = env.data
        saved = self._service.bank_fetched(
            fetched.user_id,
            fetched.connection_id,
            sync_id=fetched.sync_id,
            fetched_at=fetched.fetched_at,
            accounts=[(a.account_id, to_statement(a.statement)) for a in fetched.accounts],
            balances={b.account_id: (b.currency, b.amount) for b in fetched.balances},
        )
        log.info(
            "Abruf %s: %d Depotkonten, %d Salden, %d Depotstaende von der Bank",
            fetched.sync_id,
            len(fetched.accounts),
            len(fetched.balances),
            len(saved),
        )
