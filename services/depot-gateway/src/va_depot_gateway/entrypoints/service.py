"""depot-gateway als eigener Dienst (D8.3, ADR-0014): ``python -m va_depot_gateway``.

Ohne Consumer (``va_platform.service.rpc_main``): Der Dienst beantwortet nur Anfragen und nur mit
gueltiger Signatur (``BANK_RPC_KEY``, ``va_platform.signing``). Eine Nachricht, die JetStream an
``rpc.va.bank.…`` zustellt, bleibt so ohne Wirkung.

- ``bank.sources`` und ``bank.file.parse`` (D8.3): Dateien in fremdem Format, nichts wird
  gespeichert.
- ``bank.connections.*`` (D9.1): die Bankverbindungen im Schema ``bank`` (Rolle ``va_bank``).
- Quellen (D9.2): Dateien immer, die DKB über FinTS nur mit eigener Produktnummer und Schlüssel
  für den Zustand (``DEPOT_GATEWAY_FINTS_PRODUCT_ID``, ``DEPOT_GATEWAY_STATE_KEY``), seit D9.3a
  die Testbank nur mit ``DEPOT_GATEWAY_FAKE_BANK`` und dem Schlüssel.
- ``bank.sync.*`` (D9.3a): Abrufe bei der Bank (``BankSyncs``). Die Schritte der Adapter laufen
  in einem eigenen Pool (``SYNC_WORKERS``), ein Takt (``TICK``) prüft Fristen und fragt bei der
  Freigabe in der App nach. Gesendet werden der Fortschritt (flüchtig) und der Bestand (in
  ``VA_PRIVATE``, den der Dienst deshalb beim Start prüft).
"""

from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any

from va_contracts.envelope import new_envelope
from va_contracts.events.v1 import BANK_SYNC_PROGRESSED, HOLDINGS_FETCHED
from va_contracts.rpc.v1 import (
    BANK_CONNECTIONS_ACCOUNTS,
    BANK_CONNECTIONS_CREATE,
    BANK_CONNECTIONS_END,
    BANK_CONNECTIONS_EXPORT,
    BANK_CONNECTIONS_LIST,
    BANK_CONNECTIONS_RENAME,
    BANK_FILE_PARSE,
    BANK_SOURCES,
    BANK_SYNC_ANSWER,
    BANK_SYNC_CANCEL,
    BANK_SYNC_START,
    BANK_SYNC_STATUS,
)
from va_depot_gateway.adapters.fake import FakeBankSource
from va_depot_gateway.adapters.files import PortfolioPerformanceCsv
from va_depot_gateway.adapters.fints import DKB, FintsDepotSource
from va_depot_gateway.adapters.postgres.store import PostgresConnectionStore
from va_depot_gateway.adapters.state import StateCipher
from va_depot_gateway.application.bank_syncs import BankSyncs
from va_depot_gateway.application.connections import Connections
from va_depot_gateway.entrypoints.rpc import BankRpc, ConnectionRpc, SyncRpc
from va_depot_gateway.entrypoints.settings import DepotGatewaySettings, load_settings
from va_platform.nats import PRIVATE_STREAM
from va_platform.service import rpc_main
from va_platform.signing import RpcKey

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy import Engine

    from va_contracts.base import Contract
    from va_contracts.events.v1 import EventSpec
    from va_depot_gateway.application.ports import DepotSource
    from va_platform.nats import NatsBus

log = logging.getLogger(__name__)

NAME = "depot-gateway"
QUEUE = "depot-gateway"
SOURCE = "va/depot-gateway"
SYNC_WORKERS = 4  # gleichzeitige Schritte der Adapter (je Schritt höchstens eine Anfrage)
TICK = 1.0  # Sekunden zwischen zwei Takten


def state_cipher(settings: DepotGatewaySettings) -> StateCipher | None:
    key = settings.depot_gateway_state_key
    return None if key is None else StateCipher(key.get_secret_value())


def default_sources(settings: DepotGatewaySettings | None = None) -> tuple[DepotSource, ...]:
    """Die Quellen des Dienstes: Dateien, mit Produktnummer und Schlüssel auch die DKB (D9.2),
    mit Schalter und Schlüssel die Testbank (D9.3a)."""
    sources: list[DepotSource] = [PortfolioPerformanceCsv()]
    if settings is not None:
        cipher = state_cipher(settings)
        product_id = settings.depot_gateway_fints_product_id
        if cipher is not None and product_id:
            sources.append(FintsDepotSource(DKB, product_id=product_id, cipher=cipher))
        if cipher is not None and settings.depot_gateway_fake_bank:
            sources.append(FakeBankSource(cipher))
    return tuple(sources)


def wire(
    bus: NatsBus, rpc: BankRpc, connections: ConnectionRpc, syncs: SyncRpc, key: RpcKey
) -> None:
    """Alle Befehle nur mit Signatur."""
    bus.serve(BANK_SOURCES, rpc.sources, queue=QUEUE, key=key)
    bus.serve(BANK_FILE_PARSE, rpc.parse_file, queue=QUEUE, key=key)
    bus.serve(BANK_CONNECTIONS_LIST, connections.list, queue=QUEUE, key=key)
    bus.serve(BANK_CONNECTIONS_CREATE, connections.create, queue=QUEUE, key=key)
    bus.serve(BANK_CONNECTIONS_RENAME, connections.rename, queue=QUEUE, key=key)
    bus.serve(BANK_CONNECTIONS_END, connections.end, queue=QUEUE, key=key)
    bus.serve(BANK_CONNECTIONS_ACCOUNTS, connections.accounts, queue=QUEUE, key=key)
    bus.serve(BANK_CONNECTIONS_EXPORT, connections.export, queue=QUEUE, key=key)
    bus.serve(BANK_SYNC_START, syncs.start, queue=QUEUE, key=key)
    bus.serve(BANK_SYNC_ANSWER, syncs.answer, queue=QUEUE, key=key)
    bus.serve(BANK_SYNC_CANCEL, syncs.cancel, queue=QUEUE, key=key)
    bus.serve(BANK_SYNC_STATUS, syncs.status, queue=QUEUE, key=key)


def publisher[T: Contract](bus: NatsBus, spec: EventSpec[T]) -> Callable[[T], None]:
    def publish(data: T) -> None:
        bus.publish(new_envelope(spec, data, source=SOURCE))

    return publish


def run_ticks(bus: Any, syncs: BankSyncs, *, every: float = TICK) -> threading.Thread:
    """Der Takt der Abrufe in einem eigenen Thread, bis der Bus schließt."""
    stop = threading.Event()

    def loop() -> None:
        while not bus.closing and not stop.wait(every):
            try:
                syncs.tick()
            except Exception as error:  # nur der Typ: nichts aus einem Abruf im Log
                log.warning("Takt der Abrufe scheitert mit %s", type(error).__name__)

    thread = threading.Thread(target=loop, name="bank-sync-tick", daemon=True)
    thread.start()
    return thread


def setup(settings: DepotGatewaySettings) -> Callable[[NatsBus, Engine], None]:
    key = RpcKey(settings.bank_rpc_key.get_secret_value())
    sources = default_sources(settings)
    cipher = state_cipher(settings)
    rpc = BankRpc(sources)

    def wired(bus: NatsBus, engine: Engine) -> None:
        store = PostgresConnectionStore(engine)
        connections = Connections(store, [s.info for s in sources])
        pool = ThreadPoolExecutor(max_workers=SYNC_WORKERS, thread_name_prefix="bank-sync")
        syncs = BankSyncs(
            store,
            sources,
            account_keys=None if cipher is None else cipher.account_keys(),
            progress=publisher(bus, BANK_SYNC_PROGRESSED),
            holdings=publisher(bus, HOLDINGS_FETCHED),
            executor=pool.submit,
        )
        wire(bus, rpc, ConnectionRpc(connections), SyncRpc(syncs), key)
        run_ticks(bus, syncs)

    return wired


def main() -> int:
    # D9.3a: Der Bestand geht nach VA_PRIVATE; der Bus prüft den Stream beim Start
    return rpc_main(NAME, load_settings, setup, streams=(PRIVATE_STREAM,))
