"""depot-gateway als eigener Dienst (D8.3, ADR-0014): ``python -m va_depot_gateway``.

Ohne Datenbank, Stream und Consumer (``va_platform.service.stateless_main``): Der Dienst
beantwortet nur ``bank.sources`` und ``bank.file.parse`` und nur mit gueltiger Signatur
(``BANK_RPC_KEY``, ``va_platform.signing``). Eine Nachricht, die JetStream an
``rpc.va.bank.…`` zustellt, bleibt so ohne Wirkung. Er speichert nichts.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from va_contracts.rpc.v1 import BANK_FILE_PARSE, BANK_SOURCES
from va_depot_gateway.adapters.files import PortfolioPerformanceCsv
from va_depot_gateway.entrypoints.rpc import BankRpc
from va_depot_gateway.entrypoints.settings import DepotGatewaySettings, load_settings
from va_platform.service import stateless_main
from va_platform.signing import RpcKey

if TYPE_CHECKING:
    from collections.abc import Callable

    from va_depot_gateway.application.ports import DepotSource
    from va_platform.nats import NatsBus

NAME = "depot-gateway"
QUEUE = "depot-gateway"


def default_sources() -> tuple[DepotSource, ...]:
    """Die Quellen des Dienstes; in D8 nur Dateien, Banken kommen mit D9."""
    return (PortfolioPerformanceCsv(),)


def wire(bus: NatsBus, rpc: BankRpc, key: RpcKey) -> None:
    """Beide Befehle nur mit Signatur."""
    bus.serve(BANK_SOURCES, rpc.sources, queue=QUEUE, key=key)
    bus.serve(BANK_FILE_PARSE, rpc.parse_file, queue=QUEUE, key=key)


def setup(settings: DepotGatewaySettings) -> Callable[[NatsBus], None]:
    key = RpcKey(settings.bank_rpc_key.get_secret_value())
    rpc = BankRpc(default_sources())

    def wired(bus: NatsBus) -> None:
        wire(bus, rpc, key)

    return wired


def main() -> int:
    return stateless_main(NAME, load_settings, setup)
