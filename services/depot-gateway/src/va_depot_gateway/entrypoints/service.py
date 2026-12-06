"""depot-gateway als eigener Dienst (D8.3, ADR-0014): ``python -m va_depot_gateway``.

Ohne Stream und Consumer (``va_platform.service.rpc_main``): Der Dienst beantwortet nur Anfragen
und nur mit gueltiger Signatur (``BANK_RPC_KEY``, ``va_platform.signing``). Eine Nachricht, die
JetStream an ``rpc.va.bank.…`` zustellt, bleibt so ohne Wirkung.

- ``bank.sources`` und ``bank.file.parse`` (D8.3): Dateien in fremdem Format, nichts wird
  gespeichert.
- ``bank.connections.*`` (D9.1): die Bankverbindungen im Schema ``bank`` (Rolle ``va_bank``).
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
from va_depot_gateway.adapters.postgres.store import PostgresConnectionStore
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


def default_sources() -> tuple[DepotSource, ...]:
    """Die Quellen des Dienstes; in D8 nur Dateien, Banken kommen mit D9."""
    return (PortfolioPerformanceCsv(),)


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
    sources = default_sources()
    rpc = BankRpc(sources)

    def wired(bus: NatsBus, engine: Engine) -> None:
        connections = Connections(PostgresConnectionStore(engine), [s.info for s in sources])
        wire(bus, rpc, ConnectionRpc(connections), key)

    return wired


def main() -> int:
    return rpc_main(NAME, load_settings, setup)
