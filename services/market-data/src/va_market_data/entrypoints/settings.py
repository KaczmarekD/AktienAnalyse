"""Settings von market-data (P5.1a): nur was der Abruf braucht. Der Batch erbt sie."""

from __future__ import annotations

from pathlib import Path
from typing import Literal, Self

from pydantic import Field, FilePath, SecretStr, model_validator

from va_platform.service import ServiceSettings

from ..adapters.eqs import IMAP_PORT, ImapAccess


class MarketDataSettings(ServiceSettings):
    universe: Literal["DAX_MDAX", "DAX_ONLY"] = "DAX_MDAX"
    # Fallback, wenn eine Gesellschaft ihre effektive Steuerquote nicht hergibt (ROIC)
    default_tax_rate: float = Field(default=0.27, ge=0, le=0.6)
    # Pfad zu einer Replay-Fixture (tests/fixtures/replay/): Universum und Fundamentaldaten
    # kommen dann aus der Datei statt von iShares, Deka, OpenFIGI und Yahoo. Nur lokal (U5).
    replay_source: FilePath | None = None
    # Von Hand gepflegtes Sicherheitsnetz des Universums, im Image unter /app/data
    fallback_csv: Path = Path("data/dax_mdax_fallback.csv")
    # D6.6: GDELT als Ersatzquelle der News (nur Aktien ohne Treffer bei yfinance); aus, falls
    # GDELT dauerhaft drosselt oder seine Antworten aendert
    news_gdelt: bool = True
    # D6.7: eigenes Postfach mit den Mail-Alarmen von EQS (IMAP ueber TLS, nur lesen). Ohne Host,
    # Nutzer, Passwort und die Kennung des eigenen Mail-Anbieters (authserv-id im Kopf
    # Authentication-Results) bleibt die Quelle aus
    eqs_imap_host: str | None = None
    eqs_imap_port: int = Field(default=IMAP_PORT, ge=1, le=65535)
    eqs_imap_user: str | None = None
    eqs_imap_password: SecretStr | None = None
    eqs_imap_folder: str = Field(default="INBOX", min_length=1)
    eqs_authserv_id: str | None = None

    @model_validator(mode="after")
    def _eqs_all_or_nothing(self) -> Self:
        values = (
            self.eqs_imap_host,
            self.eqs_imap_user,
            self.eqs_imap_password,
            self.eqs_authserv_id,
        )
        if any(value is not None for value in values) and None in values:
            raise ValueError(
                "EQS_IMAP_HOST, EQS_IMAP_USER, EQS_IMAP_PASSWORD und EQS_AUTHSERV_ID nur zusammen"
            )
        return self

    def eqs_access(self) -> ImapAccess | None:
        """D6.7: der Zugang zum Postfach der EQS-Alarme; ohne ihn ``None``."""
        if (
            self.eqs_imap_host is None
            or self.eqs_imap_user is None
            or self.eqs_imap_password is None
            or self.eqs_authserv_id is None
        ):
            return None
        return ImapAccess(
            host=self.eqs_imap_host,
            user=self.eqs_imap_user,
            password=self.eqs_imap_password,
            authserv_id=self.eqs_authserv_id,
            folder=self.eqs_imap_folder,
            port=self.eqs_imap_port,
        )
