"""depot-gateway als eigener Dienst (D8.3, ADR-0014): ``python -m va_depot_gateway``.

Ohne Stream und Consumer (``va_platform.service.rpc_main``): Der Dienst beantwortet nur Anfragen
und nur mit gueltiger Signatur (``BANK_RPC_KEY``, ``va_platform.signing``). Eine Nachricht, die
JetStream an ``rpc.va.bank.…`` zustellt, bleibt so ohne Wirkung.

- ``bank.sources`` und ``bank.file.parse`` (D8.3): Dateien in fremdem Format, nichts wird
  gespeichert.
- ``bank.connections.*`` (D9.1): die Bankverbindungen im Schema ``bank`` (Rolle ``va_bank``).
- Quellen (D9.2): Dateien immer, die DKB über FinTS nur mit eigener Produktnummer und Schlüssel
  für den Zustand (``DEPOT_GATEWAY_FINTS_PRODUCT_ID``, ``DEPOT_GATEWAY_STATE_KEY``). Abrufe bei
  der Bank kommen mit D9.3.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from va_contracts.rpc.v1 import (
    BANK_CONNECTIONS_ACCOUNTS,
    BANK_CONNECTIONS_CREATE,
    BANK_CONNECTIONS_END,
    BANK_CONNECTIONS_EXPORT,
    BANK_CONNECTIONS_LIST,
    BANK_CONNECTIONS_RENAME,
    BANK_FILE_PARSE,
    BANK_SOURCES,
)
from va_depot_gateway.adapters.files import PortfolioPerformanceCsv
from va_depot_gateway.adapters.fints import DKB, FintsDepotSource
from va_depot_gateway.adapters.postgres.store import PostgresConnectionStore
from va_depot_gateway.adapters.state import StateCipher
from va_depot_gateway.application.connections import Connections
from va_depot_gateway.entrypoints.rpc import BankRpc, ConnectionRpc
from va_depot_gateway.entrypoints.settings import DepotGatewaySettings, load_settings
from va_platform.service import rpc_main
from va_platform.signing import RpcKey

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy import Engine

    from va_depot_gateway.application.ports import DepotSource
    from va_platform.nats import NatsBus

NAME = "depot-gateway"
QUEUE = "depot-gateway"


def default_sources(settings: DepotGatewaySettings | None = None) -> tuple[DepotSource, ...]:
    """Die Quellen des Dienstes: Dateien, mit Produktnummer und Schlüssel auch die DKB (D9.2)."""
    sources: list[DepotSource] = [PortfolioPerformanceCsv()]
    if settings is not None:
        product_id = settings.depot_gateway_fints_product_id
        state_key = settings.depot_gateway_state_key
        if product_id and state_key is not None:
            cipher = StateCipher(state_key.get_secret_value())
            sources.append(FintsDepotSource(DKB, product_id=product_id, cipher=cipher))
    return tuple(sources)


def wire(bus: NatsBus, rpc: BankRpc, connections: ConnectionRpc, key: RpcKey) -> None:
    """Alle Befehle nur mit Signatur."""
    bus.serve(BANK_SOURCES, rpc.sources, queue=QUEUE, key=key)
    bus.serve(BANK_FILE_PARSE, rpc.parse_file, queue=QUEUE, key=key)
    bus.serve(BANK_CONNECTIONS_LIST, connections.list, queue=QUEUE, key=key)
    bus.serve(BANK_CONNECTIONS_CREATE, connections.create, queue=QUEUE, key=key)
    bus.serve(BANK_CONNECTIONS_RENAME, connections.rename, queue=QUEUE, key=key)
    bus.serve(BANK_CONNECTIONS_END, connections.end, queue=QUEUE, key=key)
    bus.serve(BANK_CONNECTIONS_ACCOUNTS, connections.accounts, queue=QUEUE, key=key)
    bus.serve(BANK_CONNECTIONS_EXPORT, connections.export, queue=QUEUE, key=key)


def setup(settings: DepotGatewaySettings) -> Callable[[NatsBus, Engine], None]:
    key = RpcKey(settings.bank_rpc_key.get_secret_value())
    sources = default_sources(settings)
    rpc = BankRpc(sources)

    def wired(bus: NatsBus, engine: Engine) -> None:
        connections = Connections(PostgresConnectionStore(engine), [s.info for s in sources])
        wire(bus, rpc, ConnectionRpc(connections), key)

    return wired


def main() -> int:
    return rpc_main(NAME, load_settings, setup)
