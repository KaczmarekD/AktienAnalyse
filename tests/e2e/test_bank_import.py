"""Datei in fremdem Format im ganzen Stack (D8.4): von aussen ueber nginx wie das UI.

Das web-api laesst die Datei von depot-gateway lesen, ueber NATS und signiert mit
``BANK_RPC_KEY`` (beide Container bekommen ihn aus derselben ``.env``), portfolio gleicht ab
und uebernimmt. Faellt der Schluessel bei einem der beiden weg, antwortet depot-gateway nicht
und hier steht 503.

Nur Aktien aus DAX und MDAX: Ihre Stammdaten kennt der Stack aus der Replay-Fixture, eine neue
ISIN loeste market-data bei FIRDS und OpenFIGI auf. Anleihen rechnet ``test_statement_import``
in portfolio nach. Depots brauchen eine echte Sitzung, ohne Konto wird uebersprungen.
"""

from __future__ import annotations

import base64
import time
from typing import TYPE_CHECKING

import pytest

from .conftest import credentials, get_json

if TYPE_CHECKING:
    from collections.abc import Iterator

    import httpx

SOURCE = "file-portfolio-performance"
SAP, ALLIANZ = "DE0007164600", "DE0008404005"
# Vermoegensaufstellung von Portfolio Performance, deutsch, wie "Daten exportieren" sie schreibt
FILE = (
    "Bestand;Name;ISIN;WKN;Kurs;Kursdatum;Marktwert;Einstandspreis\r\n"
    '"";Summe;;;;;5.155,00;4.957,90\r\n'
    f"12;SAP SE;{SAP};716460;180,25;2026-12-03;2.163,00;1.957,90\r\n"
    f"8;Allianz SE;{ALLIANZ};840400;374,00;2026-12-03;2.992,00;3.000,00\r\n"
).encode()


@pytest.fixture
def depot(ui: httpx.Client) -> Iterator[int]:
    if credentials() is None:
        pytest.skip("ohne E2E_USERNAME/E2E_PASSWORD (make local-e2e setzt beide)")
    response = ui.post(
        "/api/v1/depots", json={"name": f"E2E Portfolio Performance {time.time_ns()}"}
    )
    assert response.status_code == 201, response.text
    depot_id = response.json()["id"]
    yield depot_id
    ui.post(f"/api/v1/depots/{depot_id}/archive", json={})


def test_the_file_formats_of_depot_gateway(ui):
    if credentials() is None:
        pytest.skip("ohne E2E_USERNAME/E2E_PASSWORD (make local-e2e setzt beide)")
    sources = get_json(ui, "/api/v1/bank/sources")
    assert SOURCE in [source["id"] for source in sources]


def test_a_portfolio_performance_file_becomes_a_snapshot(ui, depot):
    body = {
        "filename": "Vermoegensaufstellung.csv",
        "content_base64": base64.b64encode(FILE).decode(),
        "source": SOURCE,
    }
    preview = ui.post(f"/api/v1/depots/{depot}/import/preview", json=body)
    assert preview.status_code == 200, preview.text
    data = preview.json()
    assert [(e["isin"], e["status"]) for e in data["entries"]] == [
        (SAP, "new"),
        (ALLIANZ, "new"),
    ]
    assert data["rejected"] == []
    assert data["as_of"] == "2026-12-03"
    assert data["entries"][0]["after"]["cost_basis_eur"] == "1957.90"

    imported = ui.post(
        f"/api/v1/depots/{depot}/import",
        json=body,
        headers={"If-Match": f'"{data["base_version"]}"'},
    )
    assert imported.status_code == 200, imported.text
    assert (imported.json()["version"], imported.json()["source"]) == (1, "import")
    [entry] = get_json(ui, f"/api/v1/depots/{depot}/history")
    assert (entry["version"], entry["source"], entry["positions"]) == (1, "import", 2)
