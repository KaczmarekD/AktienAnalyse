"""Settings von depot-gateway (D8.3): NATS und der Schluessel der Signaturen, seit D9.1 die
Datenbank (Schema ``bank``, Rolle ``va_bank``)."""

from __future__ import annotations

from pydantic import Field, SecretStr

from va_platform.service import RpcServiceSettings
from va_platform.signing import MIN_KEY_LENGTH


class DepotGatewaySettings(RpcServiceSettings):
    """``BANK_RPC_KEY``: gemeinsamer Schluessel mit dem web-api, nur diese beiden haben ihn.
    ``DATABASE_URL`` (D9.1): die Rolle ``va_bank``, die nur das Schema ``bank`` sieht. Ohne beides
    startet der Dienst nicht (Exit 2)."""

    bank_rpc_key: SecretStr = Field(min_length=MIN_KEY_LENGTH)


def load_settings() -> DepotGatewaySettings:
    """Aus der Umgebung; fehlt ``BANK_RPC_KEY`` oder ``DATABASE_URL``, wirft pydantic (Exit 2)."""
    return DepotGatewaySettings()  # type: ignore[call-arg] - Pflichtfelder aus der Umgebung
