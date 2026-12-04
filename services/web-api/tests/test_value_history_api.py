"""``/instruments/{symbol}/value-history`` (F3.2b): Wertlinie eines Titels ueber market-data.

Ohne Datenbank und ohne NATS, mit einem Fake fuer das Request/Reply. Ohne market-data antwortet
der Endpunkt mit 503, ein unbekannter Titel mit 404.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from va_contracts.value_history import LineValueV1, ValueHistoryV1, ValueLineV1, ValuePointV1
from va_web_api.main import create_app
from va_web_api.ports import RemoteUnavailable
from va_web_api.settings import WebApiSettings

# Die Tests pruefen den Endpunkt, nicht die Anmeldung (die prueft test_authz.py)
SETTINGS = WebApiSettings(
    database_url=SecretStr("postgresql+psycopg://x:x@127.0.0.1:1/none"),
    auth_required=False,
)

END = date(2024, 12, 31)
HISTORY = ValueHistoryV1(
    points=[ValuePointV1(fiscal_year_end=END, price=40.0, earnings_per_share=4.0)],
    lines=[
        ValueLineV1(
            basis="earnings",
            multiple=11.0,
            multiple_years=3,
            values=[LineValueV1(fiscal_year_end=END, value=44.0)],
        )
    ],
)


@dataclass
class FakeValueHistories:
    down: bool = False
    asked: list[str] = field(default_factory=list)

    def value_history(self, symbol: str) -> ValueHistoryV1 | None:
        if self.down:
            raise RemoteUnavailable("market-data")
        self.asked.append(symbol)
        return {"SAP.DE": HISTORY, "NEU.DE": ValueHistoryV1()}.get(symbol)


@pytest.fixture
def values() -> FakeValueHistories:
    return FakeValueHistories()


@pytest.fixture
def client(values: FakeValueHistories):
    with TestClient(create_app(SETTINGS)) as c:
        c.app.state.value_histories = values  # type: ignore[attr-defined]
        yield c


def test_the_history_of_a_title(client, values):
    response = client.get("/api/v1/instruments/SAP.DE/value-history")
    assert response.status_code == 200
    body = response.json()
    assert body["points"][0]["fiscal_year_end"] == "2024-12-31"
    assert body["points"][0]["earnings_per_share"] == 4.0
    assert (body["lines"][0]["basis"], body["lines"][0]["multiple"]) == ("earnings", 11.0)
    assert (body["decomposition"], body["closes"]) == (None, [])
    assert values.asked == ["SAP.DE"]


def test_without_fiscal_years_it_is_empty(client):
    body = client.get("/api/v1/instruments/NEU.DE/value-history").json()
    assert (body["points"], body["lines"], body["decomposition"]) == ([], [], None)


def test_unknown_title(client):
    assert client.get("/api/v1/instruments/UNBEKANNT.DE/value-history").status_code == 404


def test_a_symbol_has_at_most_40_characters(client, values):
    assert client.get(f"/api/v1/instruments/{'X' * 41}/value-history").status_code == 422
    assert values.asked == []


def test_market_data_down(client, values):
    values.down = True
    assert client.get("/api/v1/instruments/SAP.DE/value-history").status_code == 503


def test_without_nats_there_is_no_value_history():
    with TestClient(create_app(SETTINGS)) as c:
        assert c.get("/api/v1/instruments/SAP.DE/value-history").status_code == 503
