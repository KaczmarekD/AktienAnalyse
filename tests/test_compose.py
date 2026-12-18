"""Compose: der lokale Stack und der E2E-Stack ueber der NAS-Definition (U1, U5).

Hintergrund: docs/architecture/umgebungen.md.

``docker compose config`` fuehrt die Dateien zusammen, wie ``up`` es taete, und braucht dafuer
nur die CLI, keinen Docker-Daemon. Es laeuft in einem temporaeren Ordner mit einer Dummy-.env,
die wie eine echte aussieht: Gmail, Healthcheck und Datenbank im LAN sind gesetzt. Lokal
muessen sie trotzdem aus sein.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

ROOT = Path(__file__).resolve().parents[1]
NAS = "docker-compose.yml"
LOCAL = "docker-compose.local.yml"
E2E = "docker-compose.e2e.yml"
E2E_ENV = "docker/e2e.env"
REAL_LOOKING_ENV = """
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
HEALTHCHECK_URL=https://hc-ping.com/00000000-0000-0000-0000-000000000000
DB_LAN_BIND=192.168.1.10
UI_LAN_BIND=192.168.1.10
UI_SERVER_NAMES=nas nas.fritz.box 192.168.1.10
BANK_RPC_KEY=0f3c9a7e1b5d2c8f4a6e0b9d3c7f1a5e2b8d4c0f6a9e3b7d1c5f8a2e4b0d6c9f
MARKET_DATA_RPC_KEY=1a5e2b8d4c0f6a9e3b7d1c5f8a2e4b0d6c9f0f3c9a7e1b5d2c8f4a6e0b9d3c7f
SCORING_RPC_KEY=2b8d4c0f6a9e3b7d1c5f8a2e4b0d6c9f0f3c9a7e1b5d2c8f4a6e0b9d3c7f1a5e
NOTIFICATION_RPC_KEY=3b7d1c5f8a2e4b0d6c9f0f3c9a7e1b5d2c8f4a6e0b9d3c7f1a5e2b8d4c0f6a9e
PORTFOLIO_RPC_KEY=4b0d6c9f0f3c9a7e1b5d2c8f4a6e0b9d3c7f1a5e2b8d4c0f6a9e3b7d1c5f8a2e
"""
# Variablen, die Compose sonst aus der Umgebung des Testlaufs uebernaehme
_COMPOSE_INPUTS = (
    "COMPOSE_FILE",
    "COMPOSE_PROFILES",
    "COMPOSE_PROJECT_NAME",
    "POSTGRES_PASSWORD",
    "VA_APP_PASSWORD",
    "VA_READ_PASSWORD",
    "VA_PROFILES_PASSWORD",
    "VA_IDENTITY_PASSWORD",
    "DB_LAN_BIND",
    "REG",
    "VERSION",
    "LOCAL_DB_PORT",
    "UI_LAN_BIND",
    "UI_SERVER_NAMES",
    "E2E_APP_IMAGE",
    "E2E_FRONTEND_IMAGE",
    "E2E_FIXTURE",
    "UI_ORIGINS",
    "UI_RP_ID",  # D11.2
    "UI_RP_NAME",  # D11.2
    "SECOND_FACTOR",  # D11.2
    "UI_TRUSTED_PROXY",
    "UI_FORWARDED_ALLOW_IPS",
    "NATS_MARKET_DATA_PASSWORD",
    "NATS_SCORING_PASSWORD",
    "NATS_NOTIFICATION_PASSWORD",
    "NATS_WEB_API_PASSWORD",
    "NATS_BATCH_PASSWORD",
    "NATS_PORTFOLIO_PASSWORD",
    "NATS_DEPOT_GATEWAY_PASSWORD",
    "BANK_RPC_KEY",
    "MARKET_DATA_RPC_KEY",
    "SCORING_RPC_KEY",
    "NOTIFICATION_RPC_KEY",
    "PORTFOLIO_RPC_KEY",
    "E2E_DEPOT_GATEWAY_IMAGE",
    "FINTS_PRODUCT_ID",
    "BANK_STATE_KEY",
    "VA_UID",
    "VA_GID",
)
# D1.5: je NATS-Nutzer sein Passwort aus der .env
NATS_PASSWORDS = {
    "market-data": "NATS_MARKET_DATA_PASSWORD",
    "scoring": "NATS_SCORING_PASSWORD",
    "notification": "NATS_NOTIFICATION_PASSWORD",
    "portfolio": "NATS_PORTFOLIO_PASSWORD",  # D3.1
    "web-api": "NATS_WEB_API_PASSWORD",
    "batch": "NATS_BATCH_PASSWORD",
    "depot-gateway": "NATS_DEPOT_GATEWAY_PASSWORD",  # D8.3
}
# D10.1: je Dienst sein Schluessel der Signaturen aus der .env, beim Dienst als RPC_KEY, beim
# web-api als WEB_API_<DIENST>_RPC_KEY
RPC_KEYS = {
    "market-data": "MARKET_DATA_RPC_KEY",
    "scoring": "SCORING_RPC_KEY",
    "notification": "NOTIFICATION_RPC_KEY",
    "portfolio": "PORTFOLIO_RPC_KEY",
}


def _nats_user(url: str) -> str | None:
    return urlsplit(url).username


def _config(
    directory: Path,
    *files: str,
    env: str | None = None,
    env_file: str | None = None,
    extra_env: dict[str, str] | None = None,
    profiles: tuple[str, ...] = ("run", "ui"),
) -> dict[str, Any]:
    """``env``: Inhalt der .env; ohne Angabe .env.example mit echt wirkenden Werten.

    ``env_file``: statt einer .env diese Datei aus dem Repo mit ``--env-file`` (E2E-Stack, der
    ohne .env auskommen muss, etwa in der CI).
    """
    if shutil.which("docker") is None:
        if os.environ.get("CI"):
            pytest.fail("docker CLI fehlt in der CI")
        pytest.skip("docker CLI nicht installiert")
    for name in files:
        shutil.copy(ROOT / name, directory / name)
    args = ["docker", "compose", "--project-directory", str(directory)]
    if env_file is None:
        if env is None:
            env = (ROOT / ".env.example").read_text(encoding="utf-8") + REAL_LOOKING_ENV
        (directory / ".env").write_text(env, encoding="utf-8")
    else:
        target = directory / env_file
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / env_file, target)
        args += ["--env-file", str(target)]
    for name in files:
        args += ["-f", str(directory / name)]
    environ = {k: v for k, v in os.environ.items() if k not in _COMPOSE_INPUTS}
    environ |= extra_env or {}
    result = subprocess.run(  # feste Argumente, keine Shell
        [*args, *(f"--profile={name}" for name in profiles), "config", "--format", "json"],
        capture_output=True,
        text=True,
        check=False,
        env=environ,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.fixture(scope="module")
def local(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    return _config(tmp_path_factory.mktemp("local"), NAS, LOCAL)


@pytest.fixture(scope="module")
def local_dev_env(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """Mit der .env aus .env.local.example, wie auf dem Entwicklungsrechner."""
    env = (ROOT / ".env.local.example").read_text(encoding="utf-8")
    return _config(tmp_path_factory.mktemp("local-dev"), NAS, LOCAL, env=env)


@pytest.fixture(scope="module")
def e2e(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """Der E2E-Stack (U5.2): ohne .env, nur mit docker/e2e.env, wie in der CI."""
    return _config(tmp_path_factory.mktemp("e2e"), NAS, LOCAL, E2E, env_file=E2E_ENV)


@pytest.fixture(scope="module")
def nas(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    return _config(tmp_path_factory.mktemp("nas"), NAS)


@pytest.fixture(scope="module")
def nas_nats(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """Die NAS mit dem Profil ``nats`` (P4.7): Erst dann laeuft der Worker."""
    return _config(tmp_path_factory.mktemp("nas-nats"), NAS, profiles=("nats",))


@pytest.fixture(scope="module")
def local_nats(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """Wie ``make local-up``: lokal mit dem Profil ``nats``."""
    return _config(
        tmp_path_factory.mktemp("local-nats"), NAS, LOCAL, profiles=("run", "ui", "nats")
    )


def _mounts(service: dict[str, Any]) -> dict[str, str]:
    """Ziel im Container -> Quelle auf dem Host (mit /)."""
    return {v["target"]: str(v["source"]).replace("\\", "/") for v in service.get("volumes", [])}


class TestLocalStack:
    def test_batch_is_built_from_the_working_tree(self, local):
        batch = local["services"]["value-analyzer"]
        assert batch["image"] == "value-analyzer:local"
        assert batch["build"]["target"] == "runtime"

    def test_batch_runs_only_on_demand(self, local):
        batch = local["services"]["value-analyzer"]
        assert batch["profiles"] == ["run"]  # make local-up startet ihn nicht, also kein Cron
        assert batch["restart"] == "no"

    def test_depot_gateway_is_built_from_the_working_tree(self, local):
        """D8.3: depot-gateway steht nicht im App-Image, lokal also aus seiner eigenen Stufe."""
        gateway = local["services"]["depot-gateway"]
        assert gateway["image"] == "va-depot-gateway:local"
        assert gateway["build"]["target"] == "depot-gateway"
        assert gateway["restart"] == "no"
        assert "ports" not in gateway

    def test_mail_and_healthcheck_never_leave_the_machine(self, local):
        env = local["services"]["value-analyzer"]["environment"]
        assert (env["SMTP_HOST"], env["SMTP_PORT"], env["SMTP_PLAIN"]) == (
            "mailpit",
            "1025",
            "true",
        )
        assert env["HEALTHCHECK_URL"] == ""

    def test_ports_bind_to_localhost_only(self, local):
        published = {
            (name, port["published"], port.get("host_ip"))
            for name, service in local["services"].items()
            for port in service.get("ports", [])
        }
        assert published == {
            ("db", "5432", "127.0.0.1"),
            ("nats", "4222", "127.0.0.1"),  # P4.1: fuer make run/api aus der .venv
            ("mailpit", "8025", "127.0.0.1"),
            ("mailpit", "1025", "127.0.0.1"),
            ("pgweb", "8081", "127.0.0.1"),
            ("web-api", "8000", "127.0.0.1"),
            ("frontend", "8080", "127.0.0.1"),
        }

    def test_names_do_not_collide_with_the_nas_definition(self, local, nas):
        # Ein alter Stack aus docker-compose.yml auf demselben Rechner blockiert sonst den Start
        assert local["name"] == "value-analyzer-local"
        names = {s.get("container_name") for s in local["services"].values()} - {None}
        assert not names & {s.get("container_name") for s in nas["services"].values()}

    def test_helpers_have_fixed_versions(self, local):
        images = {name: local["services"][name]["image"] for name in ("mailpit", "pgweb")}
        assert images["mailpit"].startswith("axllent/mailpit:v")
        assert images["pgweb"].startswith("sosedoff/pgweb:0.")
        assert not any(image.endswith(":latest") for image in images.values())

    def test_pgweb_only_reads(self, local):
        pgweb = local["services"]["pgweb"]
        assert "--readonly" in pgweb["command"]
        url = pgweb["environment"]["PGWEB_DATABASE_URL"]
        assert url.startswith("postgres://va_read:")
        assert "@db:5432/value_analyzer" in url

    def test_database_and_logs_are_separate_from_the_nas(self, local):
        db = _mounts(local["services"]["db"])
        assert db["/var/lib/postgresql"].endswith("/.local/pgdata")
        nats = _mounts(local["services"]["nats"])
        assert nats["/data"].endswith("/.local/natsdata")
        # D1.5: lokal dieselben NATS-Nutzer wie auf der NAS
        assert nats["/etc/nats/nats.conf"].replace("\\", "/").endswith("/docker/nats/nats.conf")
        # Der Batch ueber NATS (EVENT_BUS=nats) als Nutzer batch
        assert _nats_user(local["services"]["value-analyzer"]["environment"]["NATS_URL"]) == "batch"
        batch = _mounts(local["services"]["value-analyzer"])
        assert batch["/app/logs"].endswith("/.local/logs")
        assert batch["/app/data"].endswith("/data")


class TestLocalWebApi:
    """P3.1/U4: das web-api lokal unter localhost:8000, bis P3.6 es hinter nginx stellt."""

    def test_runs_from_the_local_image_with_uvicorn(self, local):
        api = local["services"]["web-api"]
        assert api["image"] == "value-analyzer:local"
        # Eigener Einstiegspunkt: kein Migrationslauf mit der Owner-Rolle. Seit P5.4 wie auf der
        # NAS ohne src: Vorschau, Profile und Reports beantworten die Services ueber NATS
        assert api["entrypoint"][:3] == ["python", "-m", "uvicorn"]
        assert "va_web_api.main:create_app" in api["entrypoint"]

    def test_swagger_only_locally(self, local, e2e, nas):
        """S11: Swagger laedt vom CDN; nur der lokale Stack zeigt es (127.0.0.1:8000)."""
        assert local["services"]["web-api"]["environment"]["WEB_API_DOCS"] == "true"
        assert e2e["services"]["web-api"]["environment"]["WEB_API_DOCS"] == "false"
        assert "WEB_API_DOCS" not in nas["services"]["web-api"]["environment"]

    def test_gets_only_its_own_roles(self, local):
        env = local["services"]["web-api"]["environment"]
        # keine Zugangsdaten des Batches: lesen (va_read) und Projektionen (va_web, P4.4), dazu
        # NATS. Seit P5.4 speichert scoring die Profile selbst, va_profiles braucht es nicht mehr.
        # D1.1: Konten und Sitzungen mit va_identity; lokal ohne HTTPS, also Cookie ohne Secure
        assert set(env) == {
            "TZ",
            "WEB_API_DATABASE_URL",
            "WEB_API_NATS_URL",
            "WEB_API_PROJECTIONS_DATABASE_URL",
            "WEB_API_IDENTITY_DATABASE_URL",
            "WEB_API_SCHEDULE",
            "WEB_API_OTEL_TRACES_EXPORTER",  # P5.5, Standard none
            "WEB_API_COOKIE_SECURE",
            "WEB_API_AUTH_REQUIRED",  # D1.4: lokal mit Login-Seite, also mit Sitzungspflicht
            "WEB_API_ALLOWED_ORIGINS",  # D1.5, leer: dieselbe Herkunft
            "WEB_API_WEBAUTHN_RP_ID",  # D11.2: lokal localhost
            "WEB_API_WEBAUTHN_RP_NAME",  # D11.2, aus docker-compose.yml
            "WEB_API_SECOND_FACTOR",  # D11.2
            "FORWARDED_ALLOW_IPS",  # D1.5: uvicorn glaubt X-Forwarded-For nur von nginx
            "WEB_API_WATCHDOG_FETCH_MINUTES",  # D2.2: mit der Abdeckung erhoehen
            "WEB_API_PRICE_SCHEDULE",  # D2.3: Termin der Tageskurse
            "WEB_API_NEWS_SCHEDULE",  # D6.3: Termine der News
            "WEB_API_BANK_RPC_KEY",  # D8.4: Anfragen an depot-gateway
            *(f"WEB_API_{name}" for name in RPC_KEYS.values()),  # D10.1: an alle Dienste
            "WEB_API_DOCS",  # S11: Swagger nur lokal
        }
        assert env["WEB_API_DATABASE_URL"].startswith("postgresql+psycopg://va_read:")
        assert env["WEB_API_PROJECTIONS_DATABASE_URL"].startswith("postgresql+psycopg://va_web:")
        assert env["WEB_API_IDENTITY_DATABASE_URL"].startswith("postgresql+psycopg://va_identity:")
        assert _nats_user(env["WEB_API_NATS_URL"]) == "web-api"
        assert env["WEB_API_SCHEDULE"] == ""  # lokal keine Wochenlaeufe von selbst
        assert env["WEB_API_COOKIE_SECURE"] == "false"
        assert env["WEB_API_AUTH_REQUIRED"] == "true"

    def test_second_factor_only_over_localhost(self, local, e2e, nas):
        """D11.2: Schluessel lokal und im Wegwerf-Stack nur ueber localhost (sicherer Kontext ohne
        HTTPS), die RP-ID passt zu einer erlaubten Origin; auf der NAS aus der .env, ohne sie aus."""
        from va_web_api.settings import WebApiSettings

        # Mit der Liste gilt nur noch, was darin steht: jede Adresse, unter der das UI laeuft
        ui = {
            "local": ("http://localhost:8080", "http://127.0.0.1:8080", "http://localhost:4200"),
            "e2e": ("http://localhost:18080", "http://127.0.0.1:18080"),
        }
        for name, stack in (("local", local), ("e2e", e2e)):
            env = stack["services"]["web-api"]["environment"]
            assert env["WEB_API_WEBAUTHN_RP_ID"] == "localhost"
            settings = WebApiSettings(
                database_url="postgresql+psycopg://x:x@127.0.0.1:1/none",  # type: ignore[arg-type]
                webauthn_rp_id=env["WEB_API_WEBAUTHN_RP_ID"],
                webauthn_rp_name=env["WEB_API_WEBAUTHN_RP_NAME"],
                allowed_origins=env["WEB_API_ALLOWED_ORIGINS"],
                second_factor=env["WEB_API_SECOND_FACTOR"],
            )
            assert settings.second_factor_policy.enabled
            assert set(ui[name]) <= settings.origins, name
        env = nas["services"]["web-api"]["environment"]
        assert env["WEB_API_WEBAUTHN_RP_ID"] == ""
        assert env["WEB_API_WEBAUTHN_RP_NAME"] == "Value-Analyzer"
        assert env["WEB_API_SECOND_FACTOR"] == "optional"

    def test_e2e_cookie_without_https(self, e2e):
        """D1.1: Der E2E-Stack spricht HTTP mit nginx, das Cookie darf dort nicht Secure sein."""
        env = e2e["services"]["web-api"]["environment"]
        assert env["WEB_API_COOKIE_SECURE"] == "false"
        assert env["WEB_API_IDENTITY_DATABASE_URL"].startswith("postgresql+psycopg://va_identity:")

    def test_e2e_offers_the_fake_bank(self, e2e):
        """D9.4a: Der Wegwerf-Stack ruft bei der Testbank ab (Schalter und ein Wegwerf-Schluessel
        fuer den Zustand); nur er, nie die NAS oder der lokale Stack (siehe oben)."""
        env = e2e["services"]["depot-gateway"]["environment"]
        assert env["DEPOT_GATEWAY_FAKE_BANK"] == "true"
        assert env["DEPOT_GATEWAY_STATE_KEY"]
        assert env["DEPOT_GATEWAY_FINTS_PRODUCT_ID"] == ""  # keine echte Bank

    def test_e2e_with_login(self, e2e):
        """D1.4: Der E2E-Stack prueft die Anmeldung mit; der Test legt seinen Admin selbst an."""
        assert e2e["services"]["web-api"]["environment"]["WEB_API_AUTH_REQUIRED"] == "true"
        env = (ROOT / "docker" / "e2e.env").read_text(encoding="utf-8")
        assert "E2E_USERNAME=" in env
        assert "E2E_PASSWORD=" in env
        script = (ROOT / "docker" / "e2e.sh").read_text(encoding="utf-8")
        assert "va_web_api.admin create-user" in script

    def test_e2e_web_api_runs_the_full_stack(self, e2e):
        """P5.2: Der E2E-Stack prueft die Zielarchitektur: NATS, Projektionen, Services."""
        api = e2e["services"]["web-api"]
        env = api["environment"]
        assert _nats_user(env["WEB_API_NATS_URL"]) == "web-api"
        assert env["WEB_API_PROJECTIONS_DATABASE_URL"].startswith("postgresql+psycopg://va_web:")
        # Ohne src: laeuft mit dem App-Image wie mit dem Image des web-api (P5.1)
        assert "va_web_api.main:create_app" in api["entrypoint"]

    def test_nas_web_api_runs_with_nats_and_plans_the_week(self, nas):
        """P5.4: Auf der NAS ist NATS Standard; das web-api plant den Wochenlauf statt Cron."""
        env = nas["services"]["web-api"]["environment"]
        assert _nats_user(env["WEB_API_NATS_URL"]) == "web-api"
        assert env["WEB_API_PROJECTIONS_DATABASE_URL"].startswith("postgresql+psycopg://va_web:")
        assert env["WEB_API_SCHEDULE"] == "30 7 * * 6"  # CRON_SCHEDULE aus der .env


class TestLocalFrontend:
    """P3.6: nginx mit dem Build aus dem Arbeitsstand unter localhost:8080."""

    def test_is_built_from_the_working_tree(self, local):
        frontend = local["services"]["frontend"]
        assert frontend["image"] == "va-frontend:local"
        assert str(frontend["build"]["context"]).replace("\\", "/").endswith("/frontend")

    def test_starts_only_on_demand(self, local):
        # Der Node-Build braucht viel Platz; zum Entwickeln gibt es make ui (ng serve)
        assert local["services"]["frontend"]["profiles"] == ["ui"]

    def test_the_e2e_stack_trusts_the_gateway_like_the_nas(self, e2e):
        """S03: Der E2E-Test steht an der Stelle des DSM-Proxys (Sperre je Geraet)."""
        assert e2e["services"]["frontend"]["environment"]["VA_TRUSTED_PROXY"] == "gateway"

    def test_trusts_no_proxy(self, local):
        """S03: Lokal kommt der Browser direkt; sein X-Forwarded-For zaehlt nie."""
        assert local["services"]["frontend"]["environment"]["VA_TRUSTED_PROXY"] == "none"

    def test_answers_only_for_local_names(self, local):
        # Die Namen der NAS aus der .env gelten lokal nicht
        env = local["services"]["frontend"]["environment"]
        assert env["VA_SERVER_NAMES"] == "localhost 127.0.0.1"


class TestLocalDevEnv:
    """Die .env fuer make run/dry aus der .venv darf den Container nicht verbiegen."""

    def test_container_uses_its_own_paths_and_database(self, local_dev_env):
        env = local_dev_env["services"]["value-analyzer"]["environment"]
        assert (env["DATA_DIR"], env["LOGS_DIR"]) == ("/app/data", "/app/logs")
        assert "@db:5432/value_analyzer" in env["DATABASE_URL"]
        assert "@db:5432/value_analyzer" in env["DATABASE_OWNER_URL"]
        assert (env["SMTP_HOST"], env["SMTP_PORT"]) == ("mailpit", "1025")

    def test_pgweb_gets_the_read_password(self, local_dev_env):
        url = local_dev_env["services"]["pgweb"]["environment"]["PGWEB_DATABASE_URL"]
        assert url.startswith("postgres://va_read:lokalread@db:5432/")


class TestNasDefinition:
    """Die NAS nutzt ``docker-compose.yml`` allein - U1 darf daran nichts aendern."""

    def test_image_comes_from_ghcr(self, nas):
        batch = nas["services"]["value-analyzer"]
        assert batch["image"] == "ghcr.io/kaczmarekd/value-analyzer:latest"
        assert "build" not in batch
        # P5.4: kein Cron mehr, der Batch laeuft nur auf Wunsch (make docker-run, Regression)
        assert batch["profiles"] == ["run"]

    def test_services_on_the_nas(self, tmp_path):
        # P5.4: die Zielarchitektur ohne Profil: Migration, NATS, drei Services, web-api, UI
        nas = _config(tmp_path, NAS, profiles=())
        assert set(nas["services"]) == {
            "db",
            "migrate",
            "nats",
            "market-data",
            "scoring",
            "notification",
            "portfolio",  # D3.1
            "depot-gateway",  # D8.3
            "web-api",
            "frontend",
        }

    def test_migration_runs_once_before_everything(self, nas):
        migrate = nas["services"]["migrate"]
        assert migrate["image"] == nas["services"]["value-analyzer"]["image"]
        assert migrate["entrypoint"] == ["python", "-m", "src.db.migrate"]
        assert migrate["restart"] == "no"
        env = migrate["environment"]
        assert env["DATABASE_OWNER_URL"].startswith("postgresql+psycopg://va_owner:")
        for variable in (
            "VA_PROFILES_PASSWORD",
            "VA_WEB_PASSWORD",
            "VA_MARKET_DATA_PASSWORD",
            "VA_SCORING_PASSWORD",
            "VA_NOTIFICATION_PASSWORD",
            "VA_IDENTITY_PASSWORD",  # D1.1
            "VA_PORTFOLIO_PASSWORD",  # D3.1
            "VA_BANK_PASSWORD",  # D9.1
            "VA_APP_PASSWORD",  # S12: nur fuer die Pruefung auf Platzhalter
            "VA_READ_PASSWORD",
        ):
            assert variable in env
        for name in (
            "market-data",
            "scoring",
            "notification",
            "portfolio",
            "depot-gateway",  # D9.1: mit Datenbank
            "web-api",
        ):
            assert nas["services"][name]["depends_on"]["migrate"]["condition"] == (
                "service_completed_successfully"
            )

    def test_nats_with_jetstream_and_its_own_data(self, nas):
        # P4.1: fester Stand, Daten unter ./natsdata, nur im Docker-Netz erreichbar
        nats = nas["services"]["nats"]
        assert nats["image"] == "nats:2.15.1-alpine"
        assert _mounts(nats)["/data"].endswith("/natsdata")
        assert "ports" not in nats
        assert "healthcheck" in nats

    def test_nats_with_one_user_per_service(self, nas):
        """D1.5 (nutzer.md Regel 11): JetStream und die Nutzer stehen in docker/nats/nats.conf,
        die Passwoerter kommen aus der .env und nur in den Container von NATS."""
        nats = nas["services"]["nats"]
        assert nats["command"] == ["-c", "/etc/nats/nats.conf"]
        conf = _mounts(nats)["/etc/nats/nats.conf"].replace("\\", "/")
        assert conf.endswith("/docker/nats/nats.conf")
        assert set(nats["environment"]) == set(NATS_PASSWORDS.values())
        for service in (
            "market-data",
            "scoring",
            "notification",
            "portfolio",
            "web-api",
            "depot-gateway",
        ):
            for variable in NATS_PASSWORDS.values():
                assert variable not in nas["services"][service]["environment"]

    def test_web_api_trusts_only_nginx_for_the_client_address(self, nas):
        """D1.5 (Regel 10): uvicorn glaubt X-Forwarded-For nur aus dem Docker-Netz, nginx nur
        dem Proxy davor; das UI bleibt ohne LAN-Bindung nur fuer den DSM-Proxy erreichbar."""
        env = nas["services"]["web-api"]["environment"]
        assert env["FORWARDED_ALLOW_IPS"] == "172.16.0.0/12,192.168.0.0/16,10.0.0.0/8"
        frontend = nas["services"]["frontend"]["environment"]
        assert frontend["VA_TRUSTED_PROXY"] == "gateway"  # S03: nur das Gateway, nicht /12

    def test_with_https_the_session_is_required(self, nas):
        """D1.5: Der Uebergang endet, es gilt der Standard (Sitzungspflicht, Secure-Cookie)."""
        env = nas["services"]["web-api"]["environment"]
        assert "WEB_API_AUTH_REQUIRED" not in env
        assert "WEB_API_COOKIE_SECURE" not in env
        assert env["WEB_API_ALLOWED_ORIGINS"] == ""  # UI_ORIGINS, leer: dieselbe Herkunft

    def test_mail_healthcheck_and_lan_come_from_the_env(self, nas):
        env = nas["services"]["value-analyzer"]["environment"]
        assert env["SMTP_HOST"] == "smtp.gmail.com"
        assert env["HEALTHCHECK_URL"].startswith("https://hc-ping.com/")
        assert "SMTP_PLAIN" not in env
        [port] = nas["services"]["db"]["ports"]
        assert port["host_ip"] == "192.168.1.10"

    def test_web_api_has_no_port_and_only_its_roles(self, nas):
        api = nas["services"]["web-api"]
        assert "ports" not in api  # nur hinter nginx erreichbar
        # P5.4: das eigene Image (P5.1), der Einstieg steht darin
        assert api["image"] == "ghcr.io/kaczmarekd/va-web-api:latest"
        assert api.get("entrypoint") is None
        env = api["environment"]
        assert set(env) == {
            "TZ",
            "WEB_API_DATABASE_URL",
            "WEB_API_NATS_URL",
            "WEB_API_PROJECTIONS_DATABASE_URL",
            "WEB_API_IDENTITY_DATABASE_URL",  # D1.1: Konten und Sitzungen
            "WEB_API_SCHEDULE",
            "WEB_API_OTEL_TRACES_EXPORTER",  # P5.5, Standard none
            "WEB_API_ALLOWED_ORIGINS",  # D1.5: UI_ORIGINS, hinter dem DSM-Proxy
            "WEB_API_WEBAUTHN_RP_ID",  # D11.2: UI_RP_ID, leer: kein zweiter Faktor
            "WEB_API_WEBAUTHN_RP_NAME",  # D11.2: Name im Dialog des Browsers
            "WEB_API_SECOND_FACTOR",  # D11.2: Pflicht je Rolle
            "FORWARDED_ALLOW_IPS",  # D1.5: Vertrauenskette der Proxys
            "WEB_API_WATCHDOG_FETCH_MINUTES",  # D2.2: mit der Abdeckung erhoehen
            "WEB_API_PRICE_SCHEDULE",  # D2.3: Termin der Tageskurse
            "WEB_API_NEWS_SCHEDULE",  # D6.3: Termine der News
            "WEB_API_BANK_RPC_KEY",  # D8.4: Anfragen an depot-gateway
            *(f"WEB_API_{name}" for name in RPC_KEYS.values()),  # D10.1: an alle Dienste
        }
        assert env["WEB_API_DATABASE_URL"].startswith("postgresql+psycopg://va_read:")
        assert env["WEB_API_PROJECTIONS_DATABASE_URL"].startswith("postgresql+psycopg://va_web:")
        assert env["WEB_API_IDENTITY_DATABASE_URL"].startswith("postgresql+psycopg://va_identity:")
        assert env["WEB_API_OTEL_TRACES_EXPORTER"] == "none"

    def test_depot_gateway_with_its_own_role_without_port(self, nas):
        """D8.3 (ADR-0014): eigenes Image, eigener NATS-Nutzer, kein Port. Den Schluessel der
        Signaturen hat sonst nur das web-api (seit D8.4). Seit D9.1 mit Datenbank, aber nur mit
        der Rolle va_bank (Schema bank), nie mit der des Besitzers."""
        gateway = nas["services"]["depot-gateway"]
        assert gateway["image"] == "ghcr.io/kaczmarekd/va-depot-gateway:latest"
        assert gateway.get("entrypoint") is None
        assert "ports" not in gateway
        assert gateway["depends_on"]["nats"]["condition"] == "service_healthy"
        assert gateway["depends_on"]["db"]["condition"] == "service_healthy"
        assert set(gateway["depends_on"]) == {"db", "nats", "migrate"}
        env = gateway["environment"]
        assert set(env) == {
            "TZ",
            "DATABASE_URL",
            "NATS_URL",
            "BANK_RPC_KEY",
            "DEPOT_GATEWAY_FINTS_PRODUCT_ID",
            "DEPOT_GATEWAY_STATE_KEY",
            "OTEL_TRACES_EXPORTER",
        }
        assert env["DATABASE_URL"].startswith("postgresql+psycopg://va_bank:")
        assert env["DATABASE_URL"].endswith("@db:5432/value_analyzer")
        assert _nats_user(env["NATS_URL"]) == "depot-gateway"
        assert len(env["BANK_RPC_KEY"]) >= 32
        assert "VA_BANK_PASSWORD" in nas["services"]["db"]["environment"]

    def test_the_placeholder_key_does_not_start_it(self):
        """Der Platzhalter in .env.example ist kuerzer als ein gueltiger Schluessel: Wer ihn nicht
        ersetzt, bekommt Exit 2 statt eines Schluessels, der im Repo steht."""
        from va_platform.signing import MIN_KEY_LENGTH

        lines = (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
        [value] = [line.split("=", 1)[1] for line in lines if line.startswith("BANK_RPC_KEY=")]
        assert 0 < len(value) < MIN_KEY_LENGTH

    @pytest.mark.parametrize("service", sorted(RPC_KEYS))
    def test_each_service_and_the_web_api_share_its_key(self, nas, service):
        """D10.1: Jeder Dienst beantwortet nur Anfragen mit seinem Schluessel. Ihn hat sonst nur
        das web-api (wie beim Schluessel von depot-gateway, siehe unten); kein anderer Dienst
        kann so in seinem Namen fragen."""
        variable = RPC_KEYS[service]
        key = nas["services"][service]["environment"]["RPC_KEY"]
        assert len(key) >= 32
        assert nas["services"]["web-api"]["environment"][f"WEB_API_{variable}"] == key
        holders = {
            name
            for name, other in nas["services"].items()
            for value in (other.get("environment") or {}).values()
            if key in str(value) and "run" not in other.get("profiles", [])
        }
        assert holders == {service, "web-api"}

    def test_the_placeholder_keys_do_not_start_the_services(self):
        """D10.1: wie bei ``BANK_RPC_KEY``: Wer die Platzhalter nicht ersetzt, bekommt Exit 2."""
        from va_platform.signing import MIN_KEY_LENGTH

        lines = (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
        for variable in RPC_KEYS.values():
            [value] = [line.split("=", 1)[1] for line in lines if line.startswith(f"{variable}=")]
            assert 0 < len(value) < MIN_KEY_LENGTH

    def test_e2e_signs_every_request(self, e2e):
        """D10.1: Der Wegwerf-Stack laeuft mit Schluesseln aus ``docker/e2e.env``, sonst
        antworteten die Dienste dem web-api nicht."""
        api = e2e["services"]["web-api"]["environment"]
        for service, variable in RPC_KEYS.items():
            key = e2e["services"][service]["environment"]["RPC_KEY"]
            assert len(key) >= 32
            assert api[f"WEB_API_{variable}"] == key

    def test_only_depot_gateway_and_web_api_get_the_bank_key(self, nas):
        """D8.4: Das web-api signiert, depot-gateway prueft. Ausgenommen der Batch (Profil run, nur
        auf Wunsch): Er bekommt die ganze .env und hat ohnehin alle Rechte in NATS (Nutzer batch)
        und in der Datenbank."""
        key = nas["services"]["depot-gateway"]["environment"]["BANK_RPC_KEY"]
        holders = {
            name
            for name, service in nas["services"].items()
            for value in (service.get("environment") or {}).values()
            if key in str(value) and "run" not in service.get("profiles", [])
        }
        assert holders == {"depot-gateway", "web-api"}
        assert nas["services"]["web-api"]["environment"]["WEB_API_BANK_RPC_KEY"] == key

    def test_fints_is_off_until_both_values_are_set(self, nas):
        """D9.2: Ohne eigene Produktnummer und Schluessel bietet depot-gateway keine Bank an; die
        .env.example laesst beides leer."""
        env = nas["services"]["depot-gateway"]["environment"]
        assert env["DEPOT_GATEWAY_FINTS_PRODUCT_ID"] == ""
        assert env["DEPOT_GATEWAY_STATE_KEY"] == ""

    def test_the_eqs_mailbox_only_for_market_data(self, tmp_path):
        """D6.7: Das Postfach der EQS-Alarme liest nur market-data; ohne Werte in der .env bleibt
        es aus (leer heisst Standard, also keins)."""
        password = "eqs-postfach-passwort-1234"
        env = (
            (ROOT / ".env.example").read_text(encoding="utf-8")
            + REAL_LOOKING_ENV
            + "EQS_IMAP_HOST=imap.example.net\nEQS_IMAP_USER=eqs@example.net\n"
            + f"EQS_IMAP_PASSWORD={password}\nEQS_AUTHSERV_ID=mx.example.net\n"
        )
        nas = _config(tmp_path, NAS, env=env)
        market = nas["services"]["market-data"]["environment"]
        assert market["EQS_IMAP_PASSWORD"] == password
        assert (market["EQS_IMAP_HOST"], market["EQS_AUTHSERV_ID"]) == (
            "imap.example.net",
            "mx.example.net",
        )
        holders = {
            name
            for name, service in nas["services"].items()
            for value in (service.get("environment") or {}).values()
            if password in str(value) and "run" not in service.get("profiles", [])
        }
        assert holders == {"market-data"}

    def test_the_eqs_mailbox_is_off_by_default(self, nas):
        env = nas["services"]["market-data"]["environment"]
        for name in ("EQS_IMAP_HOST", "EQS_IMAP_USER", "EQS_IMAP_PASSWORD", "EQS_AUTHSERV_ID"):
            assert env[name] == "", name

    def test_the_fake_bank_never_on_the_nas(self, nas):
        """D9.3a: Die Testbank (``DEPOT_GATEWAY_FAKE_BANK``) gibt es nur in Tests, nie auf der
        NAS und nie im lokalen Stack: Ihre PIN steht im Code, ihre Bestaende sind erfunden."""
        for name in (NAS, LOCAL):
            assert "FAKE_BANK" not in (ROOT / name).read_text(encoding="utf-8"), name
        for service in nas["services"].values():
            assert "DEPOT_GATEWAY_FAKE_BANK" not in (service.get("environment") or {})

    def test_only_depot_gateway_gets_the_state_key(self, tmp_path):
        """D9.2: Den Zustand der Bankverbindungen entschluesselt nur depot-gateway (ausgenommen
        der Batch mit der ganzen .env, siehe oben)."""
        key = "kM2mB0yq9a8qkq6Zr2v7nJx0rT5ZfX1Q3hW8yLdP4sE="
        env = (
            (ROOT / ".env.example").read_text(encoding="utf-8")
            + REAL_LOOKING_ENV
            + f"FINTS_PRODUCT_ID=9FA6681DEC0CF3046BFC2F8A6\nBANK_STATE_KEY={key}\n"
        )
        nas = _config(tmp_path, NAS, env=env)
        gateway = nas["services"]["depot-gateway"]["environment"]
        assert gateway["DEPOT_GATEWAY_STATE_KEY"] == key
        assert gateway["DEPOT_GATEWAY_FINTS_PRODUCT_ID"] == "9FA6681DEC0CF3046BFC2F8A6"
        holders = {
            name
            for name, service in nas["services"].items()
            for value in (service.get("environment") or {}).values()
            if key in str(value) and "run" not in service.get("profiles", [])
        }
        assert holders == {"depot-gateway"}

    def test_tracing_is_one_switch_for_all_services(self, nas):
        """P5.5: OTEL_TRACES_EXPORTER aus der .env gilt fuer jeden Dienst, der einen Run sieht."""
        for name in ("market-data", "scoring", "notification"):
            assert nas["services"][name]["environment"]["OTEL_TRACES_EXPORTER"] == ""

    def test_db_creates_the_profiles_role_on_first_start(self, nas):
        env = nas["services"]["db"]["environment"]
        assert "VA_PROFILES_PASSWORD" in env

    def test_db_creates_the_identity_role_on_first_start(self, nas):
        """D1.1: In einer bestehenden Datenbank legt migrate die Rolle an, sonst db/init."""
        assert "VA_IDENTITY_PASSWORD" in nas["services"]["db"]["environment"]

    def test_frontend_from_ghcr_on_8080_in_the_lan(self, nas):
        frontend = nas["services"]["frontend"]
        assert frontend["image"] == "ghcr.io/kaczmarekd/va-frontend:latest"
        assert "build" not in frontend
        [port] = frontend["ports"]
        assert (port["published"], port["target"], port["host_ip"]) == (
            "8080",
            8080,
            "192.168.1.10",
        )
        assert frontend["environment"]["VA_SERVER_NAMES"] == "nas nas.fritz.box 192.168.1.10"
        assert "web-api" in frontend["depends_on"]

    def test_ui_stays_local_without_lan_bind(self, tmp_path):
        env = (ROOT / ".env.example").read_text(encoding="utf-8")
        nas = _config(tmp_path, NAS, env=env)
        [port] = nas["services"]["frontend"]["ports"]
        assert port["host_ip"] == "127.0.0.1"

    def test_data_stays_in_pgdata(self, nas):
        assert _mounts(nas["services"]["db"])["/var/lib/postgresql"].endswith("/pgdata")


class TestE2eStack:
    """U5.2: Wegwerf-Stack fuer make local-e2e und die CI, mit Replay-Daten statt Yahoo."""

    def test_own_project_and_names(self, e2e, local, nas):
        # Laeuft neben dem lokalen Stack und kollidiert mit keinem anderen
        assert e2e["name"] == "value-analyzer-e2e"
        names = {s.get("container_name") for s in e2e["services"].values()}
        assert None not in names
        assert all(n.startswith("value-analyzer-e2e") for n in names)
        others = {
            s.get("container_name")
            for s in [*local["services"].values(), *nas["services"].values()]
        }
        assert not names & others

    def test_services(self, e2e):
        # pgweb braucht der Test nicht; seit P5.2 der ganze Stack mit den drei Services
        assert set(e2e["services"]) == {
            "db",
            "value-analyzer",
            "web-api",
            "frontend",
            "mailpit",
            "nats",
            "market-data",
            "scoring",
            "notification",
            "portfolio",  # D3.1
            "depot-gateway",  # D8.3
            "migrate",
        }

    def test_market_data_replays_the_fixture(self, e2e):
        service = e2e["services"]["market-data"]
        fixture = service["environment"]["REPLAY_SOURCE"]
        assert fixture.startswith("/app/e2e/")
        assert (ROOT / "tests/fixtures/replay" / fixture.removeprefix("/app/e2e/")).is_file()
        assert _mounts(service)["/app/e2e"].endswith("/tests/fixtures/replay")
        assert "profiles" not in service

    def test_notification_mails_only_to_mailpit(self, e2e):
        service = e2e["services"]["notification"]
        env = service["environment"]
        assert (env["SMTP_HOST"], env["SMTP_PORT"], env["SMTP_PLAIN"]) == (
            "mailpit",
            "1025",
            "true",
        )
        assert env["HEALTHCHECK_URL"] == ""
        assert {"SMTP_USER", "SMTP_PASSWORD", "MAIL_TO"} <= set(env)
        assert "profiles" not in service

    def test_depot_gateway_from_its_own_image(self, e2e):
        """D8.3: im Stack mit seinem NATS-Nutzer und Schluessel; CI: va-depot-gateway:ci. Das
        web-api hat denselben Schluessel (D8.4)."""
        gateway = e2e["services"]["depot-gateway"]
        assert gateway["image"] == "va-depot-gateway:local"
        assert "profiles" not in gateway
        assert _nats_user(gateway["environment"]["NATS_URL"]) == "depot-gateway"
        key = gateway["environment"]["BANK_RPC_KEY"]
        assert len(key) >= 32
        assert e2e["services"]["web-api"]["environment"]["WEB_API_BANK_RPC_KEY"] == key

    def test_nats_is_thrown_away_too(self, e2e):
        nats = e2e["services"]["nats"]
        assert "/data" not in _mounts(nats)
        # D1.5: mit denselben NATS-Nutzern wie auf der NAS
        assert "/etc/nats/nats.conf" in _mounts(nats)
        assert any(str(t).startswith("/data") for t in nats["tmpfs"])
        assert "ports" not in nats

    def test_database_is_thrown_away(self, e2e):
        db = e2e["services"]["db"]
        assert "/var/lib/postgresql" not in _mounts(db)  # nie .local/pgdata oder pgdata
        assert any(str(t).startswith("/var/lib/postgresql") for t in db["tmpfs"])
        assert _mounts(db)["/docker-entrypoint-initdb.d"].endswith("/db/init")  # Rollen wie sonst
        assert "ports" not in db

    def test_batch_replays_the_fixture(self, e2e):
        batch = e2e["services"]["value-analyzer"]
        fixture = batch["environment"]["REPLAY_SOURCE"]
        assert fixture.startswith("/app/e2e/")
        assert (ROOT / "tests/fixtures/replay" / fixture.removeprefix("/app/e2e/")).is_file()
        [mount] = batch["volumes"]
        assert (mount["target"], mount.get("read_only")) == ("/app/e2e", True)
        assert str(mount["source"]).replace("\\", "/").endswith("/tests/fixtures/replay")

    def test_mail_and_healthcheck_stay_local(self, e2e):
        env = e2e["services"]["value-analyzer"]["environment"]
        assert (env["SMTP_HOST"], env["SMTP_PORT"], env["SMTP_PLAIN"]) == (
            "mailpit",
            "1025",
            "true",
        )
        assert env["HEALTHCHECK_URL"] == ""

    def test_needs_no_env_file(self, e2e):
        # Kein .env des Rechners im Container: Der Stack laeuft gleich, lokal und in der CI
        batch = e2e["services"]["value-analyzer"]
        assert "env_file" not in batch
        assert {"SMTP_USER", "SMTP_PASSWORD", "MAIL_TO"} <= set(batch["environment"])

    def test_ports_bind_to_localhost_only(self, e2e):
        published = {
            (name, port["published"], port.get("host_ip"))
            for name, service in e2e["services"].items()
            for port in service.get("ports", [])
        }
        # Das web-api nur hinter nginx, wie auf der NAS
        assert published == {("mailpit", "18025", "127.0.0.1"), ("frontend", "18080", "127.0.0.1")}

    def test_frontend_serves_the_angular_build_of_the_working_tree(self, e2e):
        frontend = e2e["services"]["frontend"]
        assert frontend["image"] == "va-frontend:e2e"
        assert frontend["build"]["target"] == "prebuilt"  # ohne Node im Docker (Platz auf C:)
        dist = str(frontend["build"]["additional_contexts"]["dist"]).replace("\\", "/")
        assert dist.endswith("/frontend/dist/va-frontend/browser")
        assert "profiles" not in frontend
        assert frontend["environment"]["VA_SERVER_NAMES"] == "localhost 127.0.0.1"

    def test_batch_and_web_api_share_the_local_image(self, e2e):
        services = e2e["services"]
        assert services["value-analyzer"]["image"] == services["web-api"]["image"]
        assert services["web-api"]["image"] == "value-analyzer:local"

    def test_ci_uses_the_images_under_test(self, tmp_path):
        images = {
            "E2E_APP_IMAGE": "value-analyzer:ci",
            "E2E_FRONTEND_IMAGE": "va-frontend:ci",
            "E2E_WEB_API_IMAGE": "va-web-api:ci",
            "E2E_MARKET_DATA_IMAGE": "va-market-data:ci",
            "E2E_SCORING_IMAGE": "va-scoring:ci",
            "E2E_NOTIFICATION_IMAGE": "va-notification:ci",
            "E2E_PORTFOLIO_IMAGE": "va-portfolio:ci",
            "E2E_DEPOT_GATEWAY_IMAGE": "va-depot-gateway:ci",
        }
        ci = _config(tmp_path, NAS, LOCAL, E2E, env_file=E2E_ENV, extra_env=images)
        services = ci["services"]
        assert services["value-analyzer"]["image"] == "value-analyzer:ci"
        assert services["web-api"]["image"] == "va-web-api:ci"
        assert services["frontend"]["image"] == "va-frontend:ci"
        for name in ("market-data", "scoring", "notification", "portfolio", "depot-gateway"):
            assert services[name]["image"] == f"va-{name}:ci"

    def test_locally_everything_runs_from_the_app_image(self, e2e):
        for name in ("web-api", "market-data", "scoring", "notification", "portfolio"):
            assert e2e["services"][name]["image"] == "value-analyzer:local"


SERVICES = {
    "market-data": "va_market_data",
    "scoring": "va_scoring",
    "notification": "va_notification",
    "portfolio": "va_portfolio",  # D3.1
}


class TestServices:
    """P5.1: Ein Container je Service aus seinem eigenen Image, nur mit dem Profil nats."""

    def test_the_nas_starts_them_without_a_profile(self, nas):
        # P5.4: NATS und die Services sind Standard, kein Profil nats mehr
        for name in SERVICES:
            assert name in nas["services"]
            assert "profiles" not in nas["services"][name]
        assert "worker" not in nas["services"]

    def test_each_runs_its_own_image(self, nas_nats):
        for name in SERVICES:
            service = nas_nats["services"][name]
            assert service["image"] == f"ghcr.io/kaczmarekd/va-{name}:latest"
            assert service.get("entrypoint") is None  # der Einstieg steht im Image
            assert "ports" not in service
            assert set(service["depends_on"]) == {"db", "nats", "migrate"}

    def test_each_gets_only_its_variables(self, nas_nats):
        for name in SERVICES:
            env = nas_nats["services"][name]["environment"]
            # P5.3: eine Rolle je Service, nur im eigenen Schema
            role = "va_" + name.replace("-", "_")
            assert env["DATABASE_URL"].startswith(f"postgresql+psycopg://{role}:")
            # D1.5: ein NATS-Nutzer je Service
            assert _nats_user(env["NATS_URL"]) == name
            assert env["NATS_URL"].endswith("@nats:4222")
            assert "DATABASE_OWNER_URL" not in env
            assert "POSTGRES_PASSWORD" not in env
            has_smtp = any(key.startswith("SMTP_") for key in env)
            assert has_smtp == (name == "notification"), name

    def test_the_database_creates_the_service_roles(self, nas_nats):
        env = nas_nats["services"]["db"]["environment"]
        for variable in (
            "VA_MARKET_DATA_PASSWORD",
            "VA_SCORING_PASSWORD",
            "VA_NOTIFICATION_PASSWORD",
        ):
            assert variable in env

    def test_notification_mails_and_pings_like_the_batch(self, nas_nats):
        env = nas_nats["services"]["notification"]["environment"]
        assert env["SMTP_HOST"] == "smtp.gmail.com"
        assert env["HEALTHCHECK_URL"].startswith("https://hc-ping.com/")

    def test_local_services_run_from_the_app_image(self, local_nats):
        for name, module in SERVICES.items():
            service = local_nats["services"][name]
            assert service["image"] == "value-analyzer:local"
            assert service["entrypoint"] == ["python", "-m", module]
            assert service["container_name"] == f"value-analyzer-local-{name}"

    def test_local_mail_stays_on_the_machine(self, local_nats):
        env = local_nats["services"]["notification"]["environment"]
        assert (env["SMTP_HOST"], env["SMTP_PORT"], env["SMTP_PLAIN"]) == (
            "mailpit",
            "1025",
            "true",
        )
        assert env["HEALTHCHECK_URL"] == ""
        assert env["DATA_DIR"] == "/app/data"

    def test_the_e2e_stack_runs_them_without_a_worker(self, e2e):
        for name in SERVICES:
            assert name in e2e["services"]  # P5.2: der ganze Stack
        assert "worker" not in e2e["services"]


# S01 (UI-Sichtung 12/2026): Container aus unseren Images laufen ohne root und ohne Rechte, ihr
# Dateisystem ist nur lesbar. Postgres und NATS starten als root und wechseln selbst den Nutzer
# (gosu) bzw. schreiben in ihr Datenverzeichnis: Sie bekommen nur no-new-privileges.
HARDENED = (
    "migrate",
    "value-analyzer",
    "market-data",
    "scoring",
    "notification",
    "portfolio",
    "depot-gateway",
    "web-api",
    "frontend",
)
# Mit Bind-Mount aus dem Checkout: laufen als dessen Besitzer (VA_UID/VA_GID), sonst als va
CHECKOUT_USERS = ("value-analyzer", "market-data", "notification")
NO_NEW_PRIVILEGES = "no-new-privileges:true"


class TestHardening:
    @pytest.fixture(params=["nas", "local", "e2e"])
    def stack(self, request: pytest.FixtureRequest) -> dict[str, Any]:
        return request.getfixturevalue(request.param)

    @pytest.mark.parametrize("name", HARDENED)
    def test_our_containers_run_without_rights_and_read_only(self, stack, name):
        service = stack["services"][name]
        assert NO_NEW_PRIVILEGES in service["security_opt"]
        assert service["cap_drop"] == ["ALL"]
        assert "cap_add" not in service
        assert service["read_only"] is True
        assert "/tmp" in service["tmpfs"]  # Cache von yfinance (XDG_CACHE_HOME), nginx

    @pytest.mark.parametrize("name", ["db", "nats"])
    def test_database_and_nats_gain_no_privileges(self, stack, name):
        assert NO_NEW_PRIVILEGES in stack["services"][name]["security_opt"]

    def test_nginx_writes_its_configuration_into_a_tmpfs(self, stack):
        """envsubst schreibt default.conf beim Start, als nginx (101)."""
        assert "/etc/nginx/conf.d:uid=101,gid=101" in stack["services"]["frontend"]["tmpfs"]

    @pytest.mark.parametrize("name", HARDENED)
    def test_only_the_checkout_users_set_a_user(self, nas, name):
        """Alle anderen laufen als va aus dem Image (USER 10001:10001)."""
        user = nas["services"][name].get("user")
        if name in CHECKOUT_USERS:
            assert user == "10001:10001"
        else:
            assert user is None

    def test_the_checkout_owner_comes_from_the_env(self, tmp_path):
        """Auf der NAS gehoert der Checkout dem Admin, der ihn geklont hat (``id -u``/``id -g``):
        Nur so koennen Batch und notification in data/ und logs/ schreiben."""
        env = (ROOT / ".env.example").read_text(encoding="utf-8") + REAL_LOOKING_ENV
        config = _config(tmp_path, NAS, env=env + "VA_UID=1026\nVA_GID=100\n")
        for name in CHECKOUT_USERS:
            assert config["services"][name]["user"] == "1026:100"
        assert config["services"]["web-api"].get("user") is None

    def test_the_env_example_names_the_checkout_owner(self):
        lines = (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
        assert "VA_UID=" in lines
        assert "VA_GID=" in lines


class TestPlaceholders:
    """S12 (UI-Sichtung 12/2026): Jeder Platzhalter aus .env.example (``bitte-aendern…``) kommt
    in einen Container, der ihn beim Start ablehnt (``va_platform.placeholders``). migrate laeuft
    vor allen anderen und prueft alle Passwoerter der Datenbank."""

    CHECKING = (
        "migrate",
        "market-data",
        "scoring",
        "notification",
        "portfolio",
        "depot-gateway",
        "web-api",
    )
    # Nur der Batch nutzt ihn (Profil run); src.main und src.worker pruefen ihn selbst
    BATCH_ONLY = frozenset({"NATS_BATCH_PASSWORD"})

    def test_every_placeholder_reaches_a_check(self, tmp_path):
        lines = []
        unique: dict[str, str] = {}
        for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
            name, sep, value = line.partition("=")
            if sep and not name.startswith("#") and value.startswith("bitte-aendern"):
                value = f"bitte-aendern-{name.lower().replace('_', '-')}"  # je Variable eindeutig
                unique[name] = value
            lines.append(f"{name}{sep}{value}")
        assert len(unique) > 20
        config = _config(tmp_path, NAS, env="\n".join(lines) + "\n")
        for name, value in unique.items():
            if name in self.BATCH_ONLY:
                continue
            holders = [
                service
                for service in self.CHECKING
                for given in (config["services"][service].get("environment") or {}).values()
                if given is not None and (given == value or f":{value}@" in given)
            ]
            assert holders, f"{name} erreicht keinen Container, der ihn prueft"
        assert "VA_APP_PASSWORD" in config["services"]["migrate"]["environment"]
        assert "VA_READ_PASSWORD" in config["services"]["migrate"]["environment"]
