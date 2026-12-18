"""Regeln der nginx-Konfiguration des frontend-Containers (P3.6, ADR-0007).

Statisch geprueft, ohne Docker. Den laufenden Container pruefen die E2E-Tests (U5.2,
``docker/e2e.sh`` in der CI und mit ``make local-e2e``): nginx -t, Routen, /api ueber nginx,
Sicherheits-Header, return 444.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
CONF = FRONTEND / "nginx" / "default.conf.template"


def _conf() -> str:
    # Kommentare raus, damit nur wirksame Direktiven zaehlen
    return "\n".join(
        line.split("#", 1)[0] for line in CONF.read_text(encoding="utf-8").splitlines()
    )


def _server_blocks() -> list[str]:
    return [
        block for block in re.split(r"\n(?=server\s*\{)", _conf()) if block.startswith("server")
    ]


def test_unknown_hosts_get_no_answer():
    # DNS-Rebinding: nur bekannte Hostnamen bekommen eine Antwort
    [default] = [b for b in _server_blocks() if "default_server" in b]
    assert "return 444;" in default
    assert "listen 8080 default_server;" in default


def test_known_hosts_come_from_the_environment():
    [app] = [b for b in _server_blocks() if "default_server" not in b]
    assert "server_name ${VA_SERVER_NAMES};" in app


def test_api_goes_to_the_web_api_resolved_per_request():
    conf = _conf()
    # Variable + resolver: nginx startet auch, wenn das web-api noch nicht laeuft
    assert "resolver 127.0.0.11" in conf
    # ^~: Vorrang vor den Regex-Abschnitten fuer statische Dateien
    assert re.search(r"location \^~ /api/ \{[^}]*proxy_pass http://\$web_api", conf)
    assert 'set $web_api "web-api:8000";' in conf


def test_websocket_goes_to_the_web_api_with_upgrade():
    """P4.5: Upgrade-Header, Host mit Port fuer die Origin-Pruefung, lange Timeouts."""
    match = re.search(r"location = /ws \{(.*?)\n    \}", _conf(), re.S)
    assert match is not None
    block = match.group(1)
    assert "proxy_pass http://$web_api;" in block
    assert "proxy_set_header Upgrade $http_upgrade;" in block
    assert 'proxy_set_header Connection "upgrade";' in block
    assert "proxy_set_header Host $http_host;" in block
    timeout = re.search(r"proxy_read_timeout (\d+)s;", block)
    assert timeout is not None
    assert int(timeout.group(1)) > 60  # Uvicorn pingt alle 20 s


def test_angular_routes_fall_back_to_index_html():
    assert "try_files $uri $uri/ /index.html;" in _conf()


def test_security_headers():
    conf = _conf()
    for header in (
        'X-Content-Type-Options "nosniff"',
        'X-Frame-Options "DENY"',
        'Referrer-Policy "same-origin"',
        "Content-Security-Policy",
    ):
        assert f"add_header {header}" in conf, header
    csp = re.search(r'Content-Security-Policy "([^"]+)"', conf)
    assert csp
    assert "default-src 'self'" in csp.group(1)
    assert "script-src 'self'" in csp.group(1)
    assert "connect-src 'self'" in csp.group(1)


def test_production_build_needs_no_inline_script():
    # Die CSP erlaubt nur Skripte von 'self'. Angulars Critical-CSS-Inlining laedt das
    # Stylesheet mit media="print" und schaltet es per Inline-Skript um. Blockiert die CSP das,
    # greifen die globalen Styles nie (gefunden vom Browser-Test, U5.3).
    angular = json.loads((FRONTEND / "angular.json").read_text(encoding="utf-8"))
    build = angular["projects"]["va-frontend"]["architect"]["build"]
    production = build["configurations"]["production"]
    assert production["optimization"]["styles"]["inlineCritical"] is False


def test_index_html_is_never_cached():
    # expires statt add_header: Ein add_header in der location verwuerfe die Sicherheits-Header
    block = re.search(r"location = /index.html \{([^}]*)\}", _conf())
    assert block
    assert "expires -1;" in block.group(1)


class TestTrustChain:
    """D1.5 (nutzer.md Regel 10): Die Client-Adresse kommt nur vom DSM-Proxy, sonst sperrte die
    Sperre je IP alle gemeinsam, und ein Angreifer koennte ``X-Forwarded-For`` faelschen."""

    def test_the_real_address_only_from_the_trusted_proxy(self):
        conf = _conf()
        assert re.findall(r"set_real_ip_from ([^;]+);", conf) == ["${VA_TRUSTED_PROXY}"]
        assert "real_ip_header X-Forwarded-For;" in conf

    def test_not_recursive_so_the_last_address_counts(self):
        """Haengt der DSM-Proxy die echte Adresse an einen gefaelschten Kopf an, zaehlt sie."""
        assert "real_ip_recursive on" not in _conf()

    def test_the_web_api_gets_exactly_this_address(self):
        """Ueberschreiben statt anhaengen: Nichts vom Client reist bis zum web-api durch."""
        conf = _conf()
        assert "$proxy_add_x_forwarded_for" not in conf
        for location in ("location ^~ /api/", "location = /ws"):
            block = re.search(re.escape(location) + r" \{(.*?)\n    \}", conf, re.S)
            assert block is not None, location
            assert "proxy_set_header X-Forwarded-For $remote_addr;" in block.group(1)


def test_no_add_header_inside_locations():
    # nginx erbt add_header nur, wenn die location selbst keins setzt
    for location in re.findall(r"location [^{]+\{([^}]*)\}", _conf()):
        assert "add_header" not in location


def _app_server() -> str:
    [app] = [b for b in _server_blocks() if "default_server" not in b]
    return app


class TestHardeningHeaders:
    """S06, S07 (UI-Sichtung 12/2026): Kopfzeilen fuer jede Antwort, im ``server``-Block."""

    @pytest.mark.parametrize(
        "header",
        [
            # Keine Kamera, kein Mikrofon, kein Standort, keine Zahlung, kein USB. WebAuthn (D11)
            # bleibt beim Standard 'self'
            'Permissions-Policy "camera=(), microphone=(), geolocation=(), payment=(), usb=()"',
            'Cross-Origin-Opener-Policy "same-origin"',
            'Cross-Origin-Resource-Policy "same-origin"',
        ],
    )
    def test_for_every_answer(self, header):
        assert f"add_header {header} always;" in _app_server()

    def test_webauthn_is_not_switched_off(self):
        """D11 (zweiter Faktor) braucht ``publickey-credentials-*`` im eigenen Ursprung."""
        assert "publickey-credentials" not in _conf()

    def test_the_api_is_never_stored(self):
        """S06: Antworten mit persoenlichen Daten (``/me/export``, Depots, Berichte) bleiben in
        keinem Cache. Ueber eine Variable im ``server``-Block: Ein ``add_header`` in der
        ``location`` verloere die anderen Kopfzeilen."""
        conf = _conf()
        mapping = re.search(r"map \$uri \$va_cache_control \{([^}]*)\}", conf)
        assert mapping is not None
        assert re.search(r'~\^/api/\s+"no-store";', mapping.group(1))
        assert re.search(r'default\s+"";', mapping.group(1))  # leer: nginx setzt keinen Kopf
        assert "add_header Cache-Control $va_cache_control always;" in _app_server()

    def test_the_csp_stays_as_it_is(self):
        csp = re.search(r'Content-Security-Policy "([^"]+)"', _conf())
        assert csp is not None
        assert csp.group(1) == (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; "
            "form-action 'self'"
        )


class TestAccessLog:
    """S10: Das Token aus dem Bestaetigungslink (``/confirm-email?token=…``) gehoert in kein Log
    (nutzer.md Regel 7). Das Log nennt deshalb nur Pfade, auch beim Referer: Die Seite laedt ihre
    Dateien mit dem vollen Link als Referer (``Referrer-Policy: same-origin``); ein Fragment
    schickt der Browser nie mit."""

    def _format(self) -> str:
        match = re.search(r"log_format va_no_query ((?:'[^']*'\s*)+);", _conf())
        assert match is not None
        return match.group(1)

    def test_every_server_logs_with_its_own_format(self):
        """Auch der Default-Server (unbekannter Host): Das ``access_log`` mit ``$request`` aus der
        ``nginx.conf`` des Images gilt sonst dort."""
        for block in _server_blocks():
            assert re.findall(r"access_log ([^;]+);", block) == [
                "/var/log/nginx/access.log va_no_query"
            ]

    @pytest.mark.parametrize(
        "variable",
        ["$request ", '$request"', "$request_uri", "$args", "$query_string", "$http_referer"],
    )
    def test_no_query_string_and_no_raw_referer(self, variable):
        assert variable not in self._format()

    def test_still_the_client_address_first(self):
        """Das Runbook prueft an ihr die Proxy-Kette (die Adresse des Geraets, nicht 172.x.0.1)."""
        assert self._format().startswith("'$remote_addr ")

    def test_path_and_referer_without_query(self):
        conf = _conf()
        assert re.search(r'map \$request_uri \$va_log_path \{\s*"~\^\(\?<\w+>\[\^\?\]\*\)"', conf)
        assert re.search(
            r'map \$http_referer \$va_log_referer \{\s*"~\^\(\?<\w+>\[\^\?\]\+\)"', conf
        )
        assert "$va_log_path" in self._format()
        assert "$va_log_referer" in self._format()


ENVSH = FRONTEND / "nginx" / "16-va-trusted-proxy.envsh"
# /proc/net/route eines Containers im Docker-Netz 172.20.0.0/16: Gateway 172.20.0.1
ROUTE = (
    "Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT\n"
    "eth0\t00000000\t010014AC\t0003\t0\t0\t0\t00000000\t0\t0\t0\n"
    "eth0\t000014AC\t00000000\t0001\t0\t0\t0\t0000FFFF\t0\t0\t0\n"
)


def _trusted_proxy(tmp_path: Path, value: str | None, route: str = ROUTE) -> str:
    """Fuehrt das Skript aus wie ``docker-entrypoint.sh`` (gesourct) und gibt den Wert danach."""
    shell = shutil.which("sh")
    if shell is None:
        pytest.skip("keine POSIX-Shell")
    route_file = tmp_path / "route"
    route_file.write_text(route, encoding="utf-8", newline="\n")
    env = {"PATH": os.environ.get("PATH", ""), "VA_ROUTE_FILE": route_file.as_posix()}
    if value is not None:
        env["VA_TRUSTED_PROXY"] = value
    script = ENVSH.as_posix()
    result = subprocess.run(  # feste Argumente, keine Benutzereingabe
        [shell, "-c", f'set -e; . "{script}"; printf %s "$VA_TRUSTED_PROXY"'],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    return result.stdout


class TestTrustedProxy:
    """S03: nginx glaubt ``X-Forwarded-For`` nur dem tatsaechlichen Proxy. Vorher galt das ganze
    Netz 172.16.0.0/12: Lokal (kein Proxy davor) kam jeder Browser darueber und konnte seine
    Adresse vorgeben, die Sperre je Adresse lief ins Leere."""

    def test_gateway_is_the_default_on_the_nas(self):
        dockerfile = (FRONTEND / "Dockerfile").read_text(encoding="utf-8")
        assert 'ENV VA_TRUSTED_PROXY="gateway"' in dockerfile

    def test_the_image_runs_the_script_before_envsubst(self):
        """``.envsh`` sourct docker-entrypoint.sh nur, wenn es ausfuehrbar ist; 20 ist envsubst."""
        dockerfile = (FRONTEND / "Dockerfile").read_text(encoding="utf-8")
        assert (
            "COPY --chmod=0755 nginx/16-va-trusted-proxy.envsh /docker-entrypoint.d/" in dockerfile
        )

    def test_gateway_means_the_default_route_of_the_container(self, tmp_path):
        """Auf der NAS kommt der DSM-Proxy ueber 127.0.0.1:8080 und damit vom Gateway des
        Docker-Netzes an, wie alles vom Rechner selbst. Andere Container im Netz nicht."""
        assert _trusted_proxy(tmp_path, "gateway") == "172.20.0.1"
        assert _trusted_proxy(tmp_path, None) == "172.20.0.1"

    def test_none_trusts_nobody(self, tmp_path):
        """Lokal steht kein Proxy vor nginx: Die Adresse kommt nie aus dem Kopf."""
        assert _trusted_proxy(tmp_path, "none") == "127.0.0.1"

    def test_without_a_default_route_nobody(self, tmp_path):
        route = ROUTE.splitlines(keepends=True)
        assert _trusted_proxy(tmp_path, "gateway", route[0] + route[2]) == "127.0.0.1"

    def test_an_explicit_network_stays(self, tmp_path):
        assert _trusted_proxy(tmp_path, "172.30.0.1") == "172.30.0.1"
        assert _trusted_proxy(tmp_path, "10.0.0.0/8") == "10.0.0.0/8"
