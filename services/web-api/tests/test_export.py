"""``/me/export`` als Strom (D10.3): Aus den Seiten von portfolio und depot-gateway wird eine
JSON-Datei, ohne dass der ganze Export im Speicher liegt.

- ``json_list`` setzt die Stuecke eines Eintrags wieder zusammen; das Ergebnis ist dasselbe JSON
  wie ohne Seiten.
- ``started`` holt das erste Stueck sofort: Ein Fehler kommt vor der Antwort (502, 503).
- Faellt ein Dienst spaeter aus, bricht die Verbindung ab. Der Browser meldet einen Fehler, und
  was schon da ist, ist kein gueltiges JSON. Im Log nur der Typ der Ausnahme.
"""

from __future__ import annotations

import json
import logging
import socket
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime

import httpx
import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from va_contracts.bank import BankConnectionExportV1
from va_contracts.portfolio import DepotExportV1
from va_web_api.export import ExportAborted, export_stream, json_list, started
from va_web_api.models import BankConnectionExport, DataExport, DepotExport

T0 = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)
NOTE = "Notiz aus dem Depot"


class Head(BaseModel):
    id: int
    name: str = "DKB"


class Part(BaseModel):
    depot: Head
    versions: list[int] = Field(default_factory=list)
    targets: list[str] = Field(default_factory=list)
    acks: list[str] = Field(default_factory=list)


def _list(*parts: Part) -> list[dict]:
    return json.loads("".join(json_list(iter(parts), head="depot")))


def _data() -> DataExport:
    return DataExport(
        exported_at=T0,
        account=[{"username": "anna", "created_at": T0}],
        profiles=[],
        statuses=[],
        credentials=[],
        sessions=[],
        logins=[],
        email_confirmations=[],
    )


class TestList:
    def test_empty(self):
        assert _list() == []

    def test_whole_entries(self):
        parts = [
            Part(depot=Head(id=1), versions=[1, 2], acks=["ä"]),
            Part(depot=Head(id=2)),
            Part(depot=Head(id=3), targets=["a"]),
        ]
        assert _list(*parts) == [p.model_dump() for p in parts]

    def test_an_entry_over_several_pages(self):
        """Der Kopf zaehlt beim ersten Stueck; die Zeilen kommen dazu, auch in spaeteren Listen."""
        found = _list(
            Part(depot=Head(id=1, name="vorher"), versions=[1]),
            Part(depot=Head(id=1, name="nachher"), versions=[2, 3], targets=["a"]),
            Part(depot=Head(id=1, name="nachher"), targets=["b"]),
            Part(depot=Head(id=2), acks=["c"]),
        )
        assert found == [
            {
                "depot": {"id": 1, "name": "vorher"},
                "versions": [1, 2, 3],
                "targets": ["a", "b"],
                "acks": [],
            },
            {"depot": {"id": 2, "name": "DKB"}, "versions": [], "targets": [], "acks": ["c"]},
        ]

    def test_rows_out_of_order_are_refused(self):
        """Nach ``targets`` liesse sich ``versions`` nicht mehr ergaenzen; still fehlen darf
        nichts."""
        parts = [Part(depot=Head(id=1), targets=["a"]), Part(depot=Head(id=1), versions=[1])]
        with pytest.raises(RuntimeError, match="versions"):
            _list(*parts)

    def test_it_asks_for_the_next_part_only_when_needed(self):
        asked = []

        def parts() -> Iterator[Part]:
            for n in range(3):
                asked.append(n)
                yield Part(depot=Head(id=1), versions=[n])

        chunks = json_list(parts(), head="depot")
        next(chunks)
        assert len(asked) < 3


class TestStream:
    def test_the_same_fields_as_the_model(self):
        depots = iter([Part(depot=Head(id=1), versions=[1])])
        body = "".join(
            export_stream(
                _data(), {"depots": json_list(depots, head="depot"), "bank_connections": iter("[]")}
            )
        )
        found = json.loads(body)
        assert set(found) == set(DataExport.model_fields)
        assert found["depots"][0]["versions"] == [1]
        assert found["bank_connections"] == []
        assert found["account"] == [{"username": "anna", "created_at": "2026-12-19T10:00:00Z"}]

    def test_started_raises_before_the_answer(self):
        def broken() -> Iterator[int]:
            raise LookupError
            yield 1

        with pytest.raises(LookupError):
            started(broken())
        assert list(started(iter([1, 2]))) == [1, 2]
        assert list(started(iter(()))) == []

    def test_a_late_failure_aborts_and_logs_only_the_type(self, caplog):
        with pytest.raises(ExportAborted) as raised, caplog.at_level(logging.DEBUG):
            list(export_stream(_data(), {"depots": _failing()}))
        assert NOTE not in caplog.text
        assert "RuntimeError" in caplog.text
        assert raised.value.__suppress_context__  # der Traceback von uvicorn zitiert nichts


@pytest.mark.parametrize(
    ("model", "contract"),
    [(DepotExport, DepotExportV1), (BankConnectionExport, BankConnectionExportV1)],
)
def test_the_lists_stand_in_the_order_of_the_contract(model, contract):
    """``json_list`` schreibt Liste nach Liste; die Seiten kommen in der Reihenfolge des Contracts
    (``EXPORT_SECTIONS`` der Dienste). Sonst braeche erst ein Export ueber zwei Seiten ab."""
    assert tuple(model.model_fields) == tuple(contract.model_fields)


def _failing() -> Iterator[str]:
    yield '[{"depot":{"id":1}'
    raise RuntimeError(NOTE)


def test_the_browser_sees_the_abort(caplog):
    """Ueber eine echte Verbindung: kein Ende der Antwort, also ein Fehler statt einer halben
    Datei, die fertig aussieht. Auch der Traceback von uvicorn zitiert nichts."""
    caplog.set_level(logging.DEBUG)
    app = FastAPI()

    @app.get("/export")
    def export() -> StreamingResponse:
        return StreamingResponse(
            export_stream(_data(), {"depots": _failing()}), media_type="application/json"
        )

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_config=None))
        thread = threading.Thread(target=server.run, args=([listener],), daemon=True)
        thread.start()
        deadline = time.monotonic() + 20
        while not server.started:
            assert time.monotonic() < deadline
            time.sleep(0.02)
        url = f"http://127.0.0.1:{listener.getsockname()[1]}/export"
        try:
            with pytest.raises(httpx.RemoteProtocolError):
                httpx.get(url)
        finally:
            server.should_exit = True
            thread.join(timeout=20)
    assert "Traceback" in caplog.text
    assert "ExportAborted" in caplog.text
    assert NOTE not in caplog.text
