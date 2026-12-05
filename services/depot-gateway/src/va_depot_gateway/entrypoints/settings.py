"""Settings von depot-gateway (D8.3): NATS und der Schluessel der Signaturen, keine Datenbank."""

from __future__ import annotations

from pydantic import Field, SecretStr

from va_platform.service import BusSettings
from va_platform.signing import MIN_KEY_LENGTH


class DepotGatewaySettings(BusSettings):
    """``BANK_RPC_KEY``: gemeinsamer Schluessel mit dem web-api, nur diese beiden haben ihn.
    Ohne ihn startet der Dienst nicht (Exit 2)."""

    bank_rpc_key: SecretStr = Field(min_length=MIN_KEY_LENGTH)


def load_settings() -> DepotGatewaySettings:
    """Aus der Umgebung; fehlt ``BANK_RPC_KEY``, wirft pydantic (Exit 2)."""
    return DepotGatewaySettings()  # type: ignore[call-arg] - Pflichtfelder aus der Umgebung
