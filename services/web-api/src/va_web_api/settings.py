"""Settings des web-api: nur was das web-api braucht, mit eigenem Praefix ``WEB_API_``.

Die Zugangsdaten des Batches (``DATABASE_URL``, SMTP) sieht das web-api nie. Es liest mit der
Rolle ``va_read`` (U4, docs/architecture/umgebungen.md) und speichert Scoring-Profile mit der
Rolle ``va_profiles`` (P3.3), die nur in die Profil-Tabellen anfuegen darf. Die Projektionen
(P4.4) schreibt es mit der Rolle ``va_web`` ins Schema ``web``, gespeist aus NATS. Mit derselben
Rolle legt es seit P4.7 Runs in ``batch.run`` an (Start aus dem UI, Scheduler, Watchdog). Konten
und Sitzungen (D1.1) liegen im Schema ``identity`` und gehen nur ueber die Rolle ``va_identity``.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Self

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from va_platform.tracing import Exporter

from .identity.domain import SessionPolicy
from .identity.second_factor import (
    SecondFactorMode,
    SecondFactorPolicy,
    matching_origins,
    origin_problem,
    rp_id_problem,
)
from .runs import Schedule, WatchdogLimits


class WebApiSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="WEB_API_",
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # postgresql+psycopg://va_read:<pw>@db:5432/value_analyzer
    database_url: SecretStr = Field(min_length=1)
    # postgresql+psycopg://va_profiles:<pw>@db:5432/value_analyzer - ohne: Speichern ergibt 503
    profiles_database_url: SecretStr | None = None
    # P4.4: Event-Consumer fuer die Projektionen. Nur mit beidem, sonst laeuft die App ohne.
    # nats://nats:4222
    nats_url: str | None = None
    # postgresql+psycopg://va_web:<pw>@db:5432/value_analyzer
    projections_database_url: SecretStr | None = None
    # P4.5: erlaubte Herkunft fuer den WebSocket, durch Komma getrennt (kein JSON), etwa
    # "http://nas:8080, http://nas.fritz.box:8080". Leer: nur dieselbe Herkunft wie der Host.
    # Seit D1.2 gilt die Liste auch fuer jede schreibende REST-Anfrage: alle Namen eintragen, unter
    # denen das UI aufgerufen wird.
    allowed_origins: str = ""
    # P4.7: Cron-Ausdruck fuer geplante Runs, ausgewertet in schedule_timezone. Leer: aus. Bis
    # P5.4 startet der Cron im Batch-Container die Wochenlaeufe; beides zugleich gaebe zwei Runs.
    schedule: str = ""
    schedule_timezone: str = "Europe/Berlin"
    # D2.3: Tageskurse an Handelstagen nach Xetra-Schluss, in schedule_timezone. Leer: aus
    price_schedule: str = "30 22 * * 1-5"
    # D6.3: News der Abdeckung alle vier Stunden von 6 bis 22 Uhr, in schedule_timezone. Leer: aus
    news_schedule: str = "0 6-22/4 * * *"
    # P4.7: So lange darf eine Stufe dauern, dann meldet der Watchdog den Run als gescheitert
    watchdog_fetch_minutes: float = Field(default=45, gt=0)
    watchdog_scoring_minutes: float = Field(default=5, gt=0)
    watchdog_report_minutes: float = Field(default=5, gt=0)
    # P5.5: "console" schreibt die Spans der Runs ins Log; die Services haben dasselbe Feld
    otel_traces_exporter: Exporter = "none"
    # D1.1: Konten und Sitzungen (Schema identity, Rolle va_identity). Ohne: Anmelden ergibt 503
    # postgresql+psycopg://va_identity:<pw>@db:5432/value_analyzer
    identity_database_url: SecretStr | None = None
    # D1.1: Sitzungs-Cookie nur ueber HTTPS (Name __Host-va_session). False nur lokal und im
    # E2E-Stack, die HTTP sprechen; dann heisst es va_session
    cookie_secure: bool = True
    # D1.1: Sitzung endet nach so vielen Stunden ohne Aktivitaet, spaetestens nach so vielen Tagen
    session_idle_hours: float = Field(default=12, gt=0)
    session_max_days: float = Field(default=30, gt=0)
    # D1.2: Jeder Endpunkt verlangt eine Sitzung. False nur als Uebergang, bis es die Login-Seite
    # (D1.4) und HTTPS (D1.5) gibt: Dann gilt ADR-0007, als waere ein Admin angemeldet
    auth_required: bool = True
    # S11 (UI-Sichtung 12/2026): Swagger unter /api/docs laedt von einem CDN. Nur lokal mit
    # make api (WEB_API_DOCS=true); die API-Beschreibung (openapi.json) gibt es immer
    docs: bool = False
    # D8.4: Schluessel der Signaturen an depot-gateway (BANK_RPC_KEY, mindestens 32 Zeichen).
    # Ohne oder zu kurz: keine Dateien in fremdem Format (503), das eigene Format geht weiter
    bank_rpc_key: SecretStr | None = None
    # D10.1: je Dienst sein Schluessel der Signaturen (in Compose aus <DIENST>_RPC_KEY, mindestens
    # 32 Zeichen). Ohne oder zu kurz antworten die Endpunkte des Dienstes mit 503
    scoring_rpc_key: SecretStr | None = None
    notification_rpc_key: SecretStr | None = None
    market_data_rpc_key: SecretStr | None = None
    portfolio_rpc_key: SecretStr | None = None
    # D11 (ADR-0015): RP-ID der Sicherheitsschluessel, der Name, unter dem das UI erreichbar ist
    # (auf der NAS ``<name>``, lokal ``localhost``). Leer: kein zweiter Faktor; ein Konto mit
    # Schluessel meldet sich dann nicht an (503, MFA-09). Aendert sie sich, gelten alle Schluessel
    # nicht mehr
    webauthn_rp_id: str | None = None
    # D11: Name im Dialog des Browsers
    webauthn_rp_name: str = Field(default="Value-Analyzer", min_length=1, max_length=64)
    # D11 (MFA-03): wer einen Schluessel braucht: ``optional``, ``admins`` oder ``all``. Eine
    # Pflicht ohne RP-ID verhindert den Start
    second_factor: SecondFactorMode = "optional"

    @field_validator(
        "webauthn_rp_id",
        mode="before",
    )
    @classmethod
    def _blank_rp_id_is_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value.strip() if isinstance(value, str) else value

    @field_validator(
        "bank_rpc_key",
        "scoring_rpc_key",
        "notification_rpc_key",
        "market_data_rpc_key",
        "portfolio_rpc_key",
        mode="before",
    )
    @classmethod
    def _blank_is_none(cls, value: object) -> object:
        # leer wie nicht gesetzt (etwa eine leere Variable bei ``make api``); docker-compose.yml
        # verlangt ihn und bricht ohne Eintrag in der .env ab
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def _schedule_is_valid(self) -> Self:
        _ = self.run_schedule  # ungueltiger Ausdruck oder Zeitzone: ValueError beim Start
        _ = self.prices_schedule
        _ = self.news_fetch_schedule
        return self

    @model_validator(mode="after")
    def _second_factor_is_valid(self) -> Self:
        # MFA-09: lieber nicht starten als still ohne zweiten Faktor oder mit Schluesseln, die an
        # keiner erlaubten Adresse gelten; die Meldung nennt die Variable
        rp_id = self.webauthn_rp_id
        if rp_id is None:
            if self.second_factor != "optional":
                msg = (
                    f"WEB_API_SECOND_FACTOR={self.second_factor} braucht WEB_API_WEBAUTHN_RP_ID"
                    " (in Compose UI_RP_ID)"
                )
                raise ValueError(msg)
            return self
        problem = rp_id_problem(rp_id)
        if problem is not None:
            msg = f"WEB_API_WEBAUTHN_RP_ID ist {problem}"
            raise ValueError(msg)
        matching = matching_origins(rp_id, self.origins)
        if not matching:
            msg = (
                "WEB_API_ALLOWED_ORIGINS (in Compose UI_ORIGINS) nennt keine Origin mit dem Host"
                " aus WEB_API_WEBAUTHN_RP_ID"
            )
            raise ValueError(msg)
        for origin in sorted(matching):
            problem = origin_problem(origin)
            if problem is not None:
                msg = f"WEB_API_ALLOWED_ORIGINS: {origin} ist {problem}"
                raise ValueError(msg)
        return self

    @property
    def prices_schedule(self) -> Schedule | None:
        expression = self.price_schedule.strip()
        return Schedule(expression, self.schedule_timezone) if expression else None

    @property
    def news_fetch_schedule(self) -> Schedule | None:
        expression = self.news_schedule.strip()
        return Schedule(expression, self.schedule_timezone) if expression else None

    @property
    def run_schedule(self) -> Schedule | None:
        expression = self.schedule.strip()
        return Schedule(expression, self.schedule_timezone) if expression else None

    @property
    def watchdog_limits(self) -> WatchdogLimits:
        return WatchdogLimits(
            fetch=timedelta(minutes=self.watchdog_fetch_minutes),
            scoring=timedelta(minutes=self.watchdog_scoring_minutes),
            report=timedelta(minutes=self.watchdog_report_minutes),
        )

    @property
    def session_policy(self) -> SessionPolicy:
        return SessionPolicy(
            idle=timedelta(hours=self.session_idle_hours),
            absolute=timedelta(days=self.session_max_days),
        )

    @property
    def second_factor_policy(self) -> SecondFactorPolicy:
        return SecondFactorPolicy(mode=self.second_factor, rp_id=self.webauthn_rp_id)

    @property
    def cookie_name(self) -> str:
        # __Host-: nur mit Secure, Pfad / und ohne Domain; der Browser bindet es an genau diesen Host
        return "__Host-va_session" if self.cookie_secure else "va_session"

    @property
    def login_cookie_name(self) -> str:
        """Ticket der Anmeldung in zwei Schritten (D11.2), wie das Sitzungs-Cookie gebunden."""
        return "__Host-va_login" if self.cookie_secure else "va_login"

    @property
    def origins(self) -> frozenset[str]:
        return frozenset(
            part.strip().rstrip("/").lower()
            for part in self.allowed_origins.split(",")
            if part.strip()
        )
