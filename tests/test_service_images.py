"""Ein Image je Service (P5.1, ADR-0004): Stufen im Dockerfile und Schritte der CI.

Jedes Service-Image installiert mit ``uv sync --package`` nur sein Paket (dazu ``va-platform`` und
``va-contracts``). Ob es startet und nichts anderes enthaelt, prueft die CI am fertigen Image;
hier steht, dass Dockerfile und Workflow es so vorsehen. Gelesen wird als Text, ohne Docker.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = (ROOT / "Dockerfile").read_text(encoding="utf-8")
WORKFLOW = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

SERVICES = {
    "market-data": ("va-market-data", '["python", "-m", "va_market_data"]'),
    "scoring": ("va-scoring", '["python", "-m", "va_scoring"]'),
    "notification": ("va-notification", '["python", "-m", "va_notification"]'),
    "portfolio": ("va-portfolio", '["python", "-m", "va_portfolio"]'),  # D3.1
    "web-api": (
        "va-web-api",
        '["python", "-m", "uvicorn", "--factory", "va_web_api.main:create_app", '
        '"--host", "0.0.0.0", "--port", "8000"]',
    ),
    "depot-gateway": ("va-depot-gateway", '["python", "-m", "va_depot_gateway"]'),  # D8.3
}


def _stage(name: str) -> str:
    """Der Text einer Stufe, von ``FROM … AS name`` bis zur naechsten ``FROM``-Zeile."""
    match = re.search(
        rf"^FROM \S+ AS {re.escape(name)}\n(.*?)(?=^FROM |\Z)", DOCKERFILE, re.M | re.S
    )
    assert match, f"Stufe {name} fehlt im Dockerfile"
    return match.group(1)


class TestDockerfile:
    def test_services_share_a_slim_base_without_cron(self):
        base = _stage("service-base")
        assert "tzdata" in base
        assert "cron" not in base

    @pytest.mark.parametrize("stage", sorted(SERVICES))
    def test_each_service_installs_only_its_package(self, stage):
        package, entrypoint = SERVICES[stage]
        text = _stage(stage)
        assert re.search(rf"^FROM service-base AS {stage}$", DOCKERFILE, re.M)
        syncs = re.findall(r"uv sync [^\n]*(?:\\\n[^\n]*)*", text)
        assert syncs, f"{stage}: kein uv sync"
        assert all(f"--package {package}" in sync for sync in syncs)
        assert all("--locked" in sync and "--no-dev" in sync for sync in syncs)
        assert f"ENTRYPOINT {entrypoint}" in text
        # Kein Batch-Code: src/ gehoert nur ins App-Image
        assert "COPY src/" not in text

    def test_market_data_brings_the_fallback_csv(self):
        assert "COPY data/ ./data/" in _stage("market-data")

    def test_the_app_image_stays(self):
        assert re.search(r"^FROM base AS runtime$", DOCKERFILE, re.M)

    def test_no_cron_anymore(self):
        """P5.4: Den Wochenlauf plant das web-api, im App-Image gibt es keinen Cron mehr."""
        assert "cron" not in _stage("base")
        entrypoint = (ROOT / "entrypoint.sh").read_text(encoding="utf-8")
        assert "/etc/cron.d" not in entrypoint  # kein Crontab
        assert not re.search(r"^\s*cron\b", entrypoint, re.M)  # kein Start des Daemons
        assert "python -m src.db.migrate" in entrypoint
        assert 'exec "$@"' in entrypoint


class TestWithoutRoot:
    """S01 (UI-Sichtung 12/2026): Kein Image laeuft als root. Code und Pakete gehoeren weiter
    root, der Nutzer va (10001) darf sie nur lesen."""

    USER = "USER 10001:10001"

    @pytest.mark.parametrize("stage", ["base", "service-base"])
    def test_the_bases_create_the_user(self, stage):
        text = _stage(stage)
        assert "groupadd --system --gid 10001 va" in text
        assert "useradd --system --uid 10001 --gid va" in text
        # yfinance cacht Zeitzonen und Cookie; das Dateisystem ist sonst nur lesbar (read_only)
        assert "ENV XDG_CACHE_HOME=/tmp/.cache" in text

    @pytest.mark.parametrize("stage", ["base", *sorted(SERVICES)])
    def test_every_image_ends_without_root(self, stage):
        """Das letzte ``USER`` vor dem Einstieg ist va; ``runtime`` erbt es von ``base``."""
        text = _stage(stage)
        users = re.findall(r"^USER (\S+)$", text, re.M)
        assert users, f"{stage}: kein USER"
        assert users[-1] == "10001:10001"
        assert text.index(self.USER) < text.index("ENTRYPOINT")
        # uv sync installiert nach /usr/local und braucht root: erst danach wechseln
        syncs = [m.start() for m in re.finditer("uv sync --locked", text)]  # ohne Kommentare
        assert all(text.index(self.USER) > start for start in syncs)

    def test_the_app_image_may_write_only_data_and_logs(self):
        base = _stage("base")
        assert "chown va:va /app/data /app/logs" in base
        assert "chown -R" not in base
        assert base.index("chown va:va") < base.index("VOLUME")
        assert "USER" not in _stage("runtime")

    @pytest.mark.parametrize("stage", ["j4125-check", "j4125-check-depot-gateway"])
    def test_the_j4125_check_runs_as_in_operation(self, stage):
        """apt braucht root, geprueft wird wieder als va."""
        text = _stage(stage)
        assert text.index("USER root") < text.index("apt-get")
        assert re.findall(r"^USER (\S+)$", text, re.M)[-1] == "10001:10001"

    def test_the_smoke_test_checks_the_finished_images(self):
        """Die CI startet jedes Image wie Compose: ohne Rechte, Dateisystem nur lesbar."""
        smoke = (ROOT / "docker" / "service_smoke.sh").read_text(encoding="utf-8")
        assert "os.getuid() != 0" in smoke
        assert "--read-only" in smoke
        assert "--cap-drop ALL" in smoke
        assert "value-analyzer" in smoke  # auch das App-Image (Batch, migrate)


class TestWorkflow:
    @pytest.mark.parametrize("stage", sorted(SERVICES))
    def test_ci_builds_every_service_image(self, stage):
        assert f"target: {stage}" in WORKFLOW or f"--target {stage}" in WORKFLOW

    def test_ci_checks_the_images(self):
        # Import, nichts Fremdes im Image, Start ohne Konfiguration endet mit Exit 2
        assert "docker/service_smoke.sh" in WORKFLOW

    @pytest.mark.parametrize("package", [p for p, _ in SERVICES.values()])
    def test_ci_pushes_every_service_image(self, package):
        push = WORKFLOW[WORKFLOW.index("Image nach GHCR schieben") :]
        assert package in push


class TestSmokeScript:
    def test_checks_import_isolation_and_exit_code(self):
        script = (ROOT / "docker" / "service_smoke.sh").read_text(encoding="utf-8")
        assert "import" in script
        assert "exit 2" in script or "!= 2" in script or "-ne 2" in script
        for module in (
            "va_market_data",
            "va_scoring",
            "va_notification",
            "va_portfolio",
            "va_web_api",
            "va_depot_gateway",  # D8.3
        ):
            assert module in script


class TestDepotGatewayImage:
    """D8.3: depot-gateway hat ein eigenes Image und steht nicht im App-Image (Batch, Worker,
    Migration). Seit D9.2 bringt es Pakete mit, die das App-Image nicht hat, und bekommt eine
    eigene J4125-Pruefung (make check-j4125, CI)."""

    LOCK = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    def _packages(self) -> dict[str, dict[str, Any]]:
        return {package["name"]: package for package in self.LOCK["package"]}

    def _closure(self, roots: list[tuple[str, tuple[str, ...]]]) -> set[str]:
        """Alle Pakete, die ``roots`` (Name, Extras) zur Laufzeit brauchen, ohne Dev-Gruppen."""
        packages, seen, todo = self._packages(), set[str](), list(roots)
        while todo:
            name, extras = todo.pop()
            name = _normalized(name)
            package = packages[name]
            wanted = [*package.get("dependencies", [])]
            for extra in extras:
                wanted += package.get("optional-dependencies", {}).get(extra, [])
            if name in seen and not extras:
                continue
            seen.add(name)
            todo += [(d["name"], tuple(d.get("extra", ()))) for d in wanted]
        return seen

    def _app_image(self) -> set[str]:
        return self._closure([_requirement(r) for r in self.PYPROJECT["project"]["dependencies"]])

    def test_not_in_the_app_image(self):
        assert "va-depot-gateway" not in self._app_image()
        assert ("va-depot-gateway", ()) in [
            _requirement(r) for r in self.PYPROJECT["dependency-groups"]["dev"]
        ]

    def test_its_own_packages_get_their_own_j4125_check(self):
        """D9.2: python-fints steht nicht im App-Image, dessen Pruefung deckt es nicht ab. Das
        Image von depot-gateway hat deshalb eine eigene Stufe mit derselben Emulation (run.sh),
        die Makefile und CI bauen und starten. cryptography steht seit D11.1 (ueber fido2) auch
        im App-Image."""
        gateway = self._closure([("va-depot-gateway", ())]) - {"va-depot-gateway"}
        assert "fints" in gateway - self._app_image()
        assert "cryptography" in gateway & self._app_image()
        stage = DOCKERFILE[DOCKERFILE.index("FROM depot-gateway AS j4125-check-depot-gateway") :]
        stage = stage[: stage.index("\nFROM ", 1)]
        assert "check_depot_gateway.py" in stage
        assert "run.sh" in stage
        assert "avx2_probe.py" in stage
        assert "qemu-user" in stage
        makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
        check = makefile[makefile.index("check-j4125:") :]
        assert "--target j4125-check-depot-gateway" in check[: check.index("\n\n")]
        assert "target: j4125-check-depot-gateway" in WORKFLOW
        assert "docker run --rm va-depot-gateway:j4125-check" in WORKFLOW

    def test_app_check_covers_webauthn(self):
        """D11.1: fido2 und cryptography stehen im App-Image; dessen Pruefung rechnet die
        Signaturen der Sicherheitsschluessel."""
        assert {"fido2", "cryptography"} <= self._app_image()
        script = (ROOT / "docker" / "j4125-check" / "check_imports.py").read_text(encoding="utf-8")
        for needle in ("fido2.cose", "SECP256R1", "ed25519", "verify("):
            assert needle in script

    def test_its_check_covers_the_bank(self):
        script = (ROOT / "docker" / "j4125-check" / "check_depot_gateway.py").read_text(
            encoding="utf-8"
        )
        for needle in ("cpuid", "Fernet", "FinTS3Parser", "parse_mt535", "default_sources"):
            assert needle in script


def _requirement(spec: str) -> tuple[str, tuple[str, ...]]:
    """``psycopg[binary]>=3.3`` -> (``psycopg``, (``binary``,))."""
    match = re.match(r"\s*([A-Za-z0-9._-]+)\s*(?:\[([^\]]*)\])?", spec)
    assert match, spec
    extras = tuple(e.strip() for e in (match.group(2) or "").split(",") if e.strip())
    return _normalized(match.group(1)), extras


def _normalized(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


class TestFullStackE2e:
    """P5.2: Die CI startet den ganzen Stack und loest den Lauf ueber die API aus."""

    SCRIPT = (ROOT / "docker" / "e2e.sh").read_text(encoding="utf-8")

    def test_the_run_starts_through_the_api(self):
        assert "docker/e2e_run.py" in self.SCRIPT
        assert "python -m src.main" not in self.SCRIPT  # kein Batch-Lauf mehr

    def test_the_schema_is_migrated_first(self):
        """P5.4: Der Dienst migrate laeuft vor den Services (depends_on in Compose)."""
        assert "migrate" in self.SCRIPT
        assert "--entrypoint python value-analyzer" not in self.SCRIPT

    def test_the_services_are_started(self):
        for name in ("nats", "market-data", "scoring", "notification", "web-api", "depot-gateway"):
            assert name in self.SCRIPT

    def test_ci_passes_the_service_images(self):
        e2e = WORKFLOW[WORKFLOW.index("E2E (ganze Kette") :]
        for variable, image in (
            ("E2E_WEB_API_IMAGE", "va-web-api:ci"),
            ("E2E_MARKET_DATA_IMAGE", "va-market-data:ci"),
            ("E2E_SCORING_IMAGE", "va-scoring:ci"),
            ("E2E_NOTIFICATION_IMAGE", "va-notification:ci"),
            ("E2E_DEPOT_GATEWAY_IMAGE", "va-depot-gateway:ci"),  # D8.3
        ):
            assert f"{variable}: {image}" in e2e

    def test_the_run_helper_waits_for_the_end(self):
        helper = (ROOT / "docker" / "e2e_run.py").read_text(encoding="utf-8")
        assert "/api/v1/runs" in helper
        assert "finished_at" in helper
