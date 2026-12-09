"""Settings von depot-gateway (D8.3): NATS und der Schluessel der Signaturen, seit D9.1 die
Datenbank (Schema ``bank``, Rolle ``va_bank``), seit D9.2 Produktnummer und Schluessel fuer FinTS,
seit D9.3a der Schalter der Testbank."""

from __future__ import annotations

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from va_depot_gateway.adapters.state import valid_state_key
from va_platform.service import RpcServiceSettings
from va_platform.signing import MIN_KEY_LENGTH

# Produktnummer der FinTS-Registrierung (HKVVB: hoechstens 25 Zeichen)
PRODUCT_ID_PATTERN = r"^[A-Za-z0-9]{1,25}$"


class DepotGatewaySettings(RpcServiceSettings):
    """``BANK_RPC_KEY``: gemeinsamer Schluessel mit dem web-api, nur diese beiden haben ihn.
    ``DATABASE_URL`` (D9.1): die Rolle ``va_bank``, die nur das Schema ``bank`` sieht. Ohne beides
    startet der Dienst nicht (Exit 2).

    D9.2: ``DEPOT_GATEWAY_FINTS_PRODUCT_ID`` ist die eigene Produktnummer der FinTS-Registrierung
    (bankanbindung.md, DKB), ``DEPOT_GATEWAY_STATE_KEY`` der Fernet-Schluessel fuer den Zustand
    der Bankverbindungen. Fehlt eins, gibt es keine Bank in ``bank.sources``, nur Dateien.
    Ungueltige Werte verhindern den Start.

    D9.3a: ``DEPOT_GATEWAY_FAKE_BANK`` bietet mit dem Schluessel fuer den Zustand die Testbank
    ``fake-bank`` an (``adapters.fake``), fuer Tests und den E2E-Stack. Als einziges Feld steht
    er bewusst nicht in ``docker-compose.yml`` (ein Test prueft das)."""

    bank_rpc_key: SecretStr = Field(min_length=MIN_KEY_LENGTH)
    depot_gateway_fints_product_id: str | None = Field(default=None, pattern=PRODUCT_ID_PATTERN)
    depot_gateway_state_key: SecretStr | None = None
    depot_gateway_fake_bank: bool = False

    @field_validator("depot_gateway_state_key")
    @classmethod
    def _fernet_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not valid_state_key(value.get_secret_value()):
            msg = "DEPOT_GATEWAY_STATE_KEY ist kein Fernet-Schluessel (32 Byte Base64)"
            raise ValueError(msg)
        return value


class SpikeSettings(BaseSettings):
    """D9.5a: Das Spike-Werkzeug (``python -m va_depot_gateway.spike``) braucht nur die
    Produktnummer. Fehlt ``DEPOT_GATEWAY_FINTS_PRODUCT_ID``, fragt es verdeckt danach."""

    model_config = SettingsConfigDict(env_ignore_empty=True)  # leer heißt „nicht gesetzt“

    depot_gateway_fints_product_id: str | None = Field(default=None, pattern=PRODUCT_ID_PATTERN)


def load_settings() -> DepotGatewaySettings:
    """Aus der Umgebung; fehlt ``BANK_RPC_KEY`` oder ``DATABASE_URL``, wirft pydantic (Exit 2)."""
    return DepotGatewaySettings()  # type: ignore[call-arg] - Pflichtfelder aus der Umgebung
