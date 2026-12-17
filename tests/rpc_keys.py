"""D10.1: Schluessel der Signaturen fuer Tests mit NATS, je Dienst einer wie in der ``.env``.

Ein Dienst beantwortet nur Anfragen mit seinem Schluessel (``RPC_KEY``), das web-api signiert mit
dem des Besitzers (``WEB_API_<DIENST>_RPC_KEY``), der Worker prueft die von scoring und
notification (``SCORING_RPC_KEY``, ``NOTIFICATION_RPC_KEY``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pydantic import SecretStr

from va_platform.nats import RPC_TIMEOUT, NatsBus
from va_platform.signing import RpcKey
from va_web_api.rpc import KEY_SETTINGS

if TYPE_CHECKING:
    from va_contracts import Contract
    from va_contracts.rpc.v1 import RpcReplyV1, RpcSpec

SECRETS = {
    "marketdata": "test-market-data-rpc-schluessel-0000000",
    "scoring": "test-scoring-rpc-schluessel-000000000000",
    "notification": "test-notification-rpc-schluessel-0000000",
    "portfolio": "test-portfolio-rpc-schluessel-0000000000",
}


def service_key(owner: str) -> SecretStr:
    """``rpc_key`` der Settings eines Dienstes (``marketdata``, ``scoring`` …)."""
    return SecretStr(SECRETS[owner])


def worker_keys() -> dict[str, Any]:
    """Felder von ``src.config.Settings`` fuer ``src.worker``."""
    return {
        "scoring_rpc_key": service_key("scoring"),
        "notification_rpc_key": service_key("notification"),
    }


def web_api_keys() -> dict[str, Any]:
    """Felder von ``WebApiSettings``: alle Dienste ausser depot-gateway."""
    return {KEY_SETTINGS[owner]: SecretStr(secret) for owner, secret in SECRETS.items()}


class SignedBus(NatsBus):
    """``NatsBus``, der jede Anfrage mit dem Schluessel eines Dienstes signiert (wie das web-api)."""

    def __init__(self, url: str, owner: str, **kwargs: Any) -> None:
        super().__init__(url, **kwargs)
        self._owner_key = RpcKey(SECRETS[owner])

    def call[Q: Contract, R: RpcReplyV1](
        self,
        spec: RpcSpec[Q, R],
        request: Q,
        *,
        timeout: float = RPC_TIMEOUT,
        key: RpcKey | None = None,
    ) -> R:
        return super().call(spec, request, timeout=timeout, key=key or self._owner_key)
