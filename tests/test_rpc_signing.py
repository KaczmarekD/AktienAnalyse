"""D10.1: Jede Anfrage an einen Dienst ist signiert, mit dem Schluessel genau dieses Dienstes.

NATS prueft die Antwortadresse nicht: Ein Dienst kann JetStream eine Nachricht aus seinem eigenen
Stream an ``rpc.va.<anderer>.…`` zustellen lassen (offen aus D1.5). Seit D8.3 beantwortet
depot-gateway deshalb nur signierte Anfragen, seit D10.1 alle Dienste. Den Schluessel eines
Dienstes haben nur er und das web-api; das web-api waehlt ihn nach dem Namen der RPC.

Hier: Jeder Dienst bedient alle seine RPCs mit seinem Schluessel, keine RPC bleibt ohne, und jede
gehoert genau einem Dienst. Die Wirkung ueber NATS pruefen ``packages/va-platform/tests/
test_nats_rpc.py`` (Signatur) und die Tests unter ``tests/db/`` (die Dienste mit Schluessel).
"""

from __future__ import annotations

from typing import Any
from unittest.mock import Mock

import pytest

from va_contracts.rpc.v1 import RPCS, RpcSpec
from va_market_data.entrypoints import service as market_data
from va_notification.entrypoints import service as notification
from va_platform.signing import RpcKey
from va_portfolio.entrypoints import service as portfolio
from va_scoring.entrypoints import service as scoring
from va_web_api.rpc import OWNERS, owner_of


class RecordingBus:
    """Merkt sich je RPC den Schluessel, mit dem sie bedient wird."""

    def __init__(self) -> None:
        self.served: dict[RpcSpec[Any, Any], RpcKey | None] = {}

    def serve(
        self, spec: RpcSpec[Any, Any], handler: Any, *, queue: str, key: RpcKey | None = None
    ) -> None:
        assert spec not in self.served, f"{spec.name} zweimal bedient"
        self.served[spec] = key

    def publish(self, envelope: Any) -> None:  # Profil-Events von scoring
        pass


def _specs(owner: str) -> set[RpcSpec[Any, Any]]:
    return {spec for spec in RPCS.values() if owner_of(spec) == owner}


def _served(owner: str, key: RpcKey) -> dict[RpcSpec[Any, Any], RpcKey | None]:
    bus = RecordingBus()
    if owner == "scoring":
        scoring.serve(bus, Mock(), key=key)  # type: ignore[arg-type]
    elif owner == "notification":
        notification.serve(bus, Mock(), key=key)  # type: ignore[arg-type]
    elif owner == "marketdata":
        market_data.serve(bus, Mock(), Mock(), key=key)  # type: ignore[arg-type]
    else:
        portfolio.serve(bus, Mock(), digests=Mock(), key=key)  # type: ignore[arg-type]
    return bus.served


@pytest.mark.parametrize("owner", ["scoring", "notification", "marketdata", "portfolio"])
def test_every_rpc_of_a_service_is_served_with_its_key(owner):
    key = RpcKey(owner * 10)
    served = _served(owner, key)
    assert set(served) == _specs(owner)
    assert all(given is key for given in served.values())


def test_every_rpc_belongs_to_exactly_one_service():
    """Eine RPC ohne bekannten Besitzer bekaeme vom web-api keine Signatur (503)."""
    assert {owner_of(spec) for spec in RPCS.values()} == set(OWNERS)
    assert set(OWNERS) == {"scoring", "notification", "marketdata", "portfolio", "bank"}


def test_the_owner_comes_from_the_name_not_the_subject():
    """``portfolio.depots.list`` gehoert portfolio, ``marketdata.securities.search``
    market-data; ein Name ohne Punkt gehoert niemandem."""
    [spec] = [s for s in RPCS.values() if s.name == "portfolio.depots.list"]
    assert owner_of(spec) == "portfolio"
    assert owner_of(RpcSpec("unbekannt", Mock, Mock)) is None  # type: ignore[arg-type]
