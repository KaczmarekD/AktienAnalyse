"""Datenexport in Seiten (D10.3, NUT-12): ``portfolio.depots.export`` mit ``paged``.

- Alle Seiten zusammen sind derselbe Export wie ohne Seiten, mit jeder Liste und jedem Depot,
  auch archivierten und leeren.
- Ohne ``paged`` kommt alles in einer Antwort, ohne ``next``.
- ``after`` mit einem fremden Depot zeigt nichts Fremdes.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from va_contracts.export import ExportCursorV1
from va_contracts.portfolio import DepotExportV1
from va_contracts.rpc.v1 import DEPOTS_EXPORT, DepotExportReplyV1, DepotExportRequestV1
from va_contracts.securities import valid_isin
from va_portfolio.adapters.memory import MemoryDepotStore
from va_portfolio.application.depots import EXPORT_SECTIONS, DepotService
from va_portfolio.domain.depots import BankLink, DepotError, HoldingLine, bank_import
from va_portfolio.domain.holdings_file import RejectedRow
from va_portfolio.entrypoints import rpc

ANNA, BEN = 1, 2
SAP = "DE0007164600"
T0 = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)


def _filled(store: MemoryDepotStore, depot_id: int) -> None:
    """Jede Liste des Exports mit mehreren Zeilen."""
    service = DepotService(store, clock=lambda: T0)
    for version in range(5):
        lines = [HoldingLine(SAP, Decimal(version + 1), note="Notiz ä")]
        service.save(ANNA, depot_id, version, lines, [])
    for n in range(3):
        at = T0 + timedelta(minutes=n)
        store.save_hint_params(depot_id, version=n + 1, params={"a02_cash": 0.1}, by=ANNA, at=at)
        store.save_target(depot_id, version=n + 1, shares={"equity": 1.0}, by=ANNA, at=at)
        store.save_ack(
            depot_id,
            key=f"HIN-K01:{n}",
            user_id=ANNA,
            run_id=1,
            measured=0.2,
            severity="info",
            at=at,
        )
        store.save_read_marker(depot_id, user_id=ANNA, read_until=at, at=at)
        store.links.append(BankLink(depot_id, 1, 2 + n, None, at, ANNA))
        store.save_bank_import(
            bank_import(
                depot_id,
                f"{n:032x}",
                fetched_at=at,
                created_at=at,
                outcome="rejected",
                rejected=[RejectedRow(2, "unbekannt")],
            )
        )


@pytest.fixture
def store() -> MemoryDepotStore:
    return MemoryDepotStore()


@pytest.fixture
def depots(store) -> list[int]:
    """Zwei gefuellte Depots, dazwischen ein leeres archiviertes und eines von Ben."""
    service = DepotService(store, clock=lambda: T0)
    first = service.create(ANNA, "depot", "DKB", None).depot.id
    empty = service.create(ANNA, "depot", "Leer", None).depot.id
    foreign = service.create(BEN, "depot", "Bens", None).depot.id
    last = service.create(ANNA, "depot", "Zweites", None).depot.id
    service.archive(ANNA, empty)
    _filled(store, first)
    _filled(store, last)
    return [first, empty, foreign, last]


def _isin(n: int) -> str:
    body = f"DE{n:09d}"
    return next(body + d for d in "0123456789" if valid_isin(body + d))


def _call(store: MemoryDepotStore, **request):
    handler = rpc.handlers(DepotService(store, clock=lambda: T0))[DEPOTS_EXPORT]
    reply = handler(DepotExportRequestV1(**{"user_id": ANNA, **request}))
    assert isinstance(reply, DepotExportReplyV1)
    assert reply.error is None
    return reply


def _joined(parts: list[DepotExportV1]) -> list[dict]:
    whole: list[dict] = []
    for part in (p.model_dump() for p in parts):
        if not whole or whole[-1]["depot"]["id"] != part["depot"]["id"]:
            whole.append(part)
            continue
        for section in EXPORT_SECTIONS:
            whole[-1][section] += part[section]
    return whole


def test_the_sections_are_the_lists_of_the_contract():
    """Eine neue Liste im Contract ohne Abschnitt fehlte still im Export."""
    assert ("depot", *EXPORT_SECTIONS) == tuple(DepotExportV1.model_fields)


def test_without_pages_everything_at_once(store, depots):
    reply = _call(store)
    assert reply.next is None
    first, empty, _, last = depots
    assert [d.depot.id for d in reply.depots] == [first, empty, last]
    for depot in (reply.depots[0], reply.depots[2]):
        assert [len(getattr(depot, s)) for s in EXPORT_SECTIONS] == [5, 3, 3, 3, 3, 3, 3]
        assert [v.version for v in depot.versions] == [1, 2, 3, 4, 5]
        assert [i.sync_id for i in depot.bank_imports] == [f"{n:032x}" for n in range(3)]


@pytest.mark.parametrize("page_bytes", [1, 900, 2500, 1_000_000])
def test_all_pages_together_are_the_export(store, depots, monkeypatch, page_bytes):
    monkeypatch.setattr(rpc, "MAX_PAGE_BYTES", page_bytes)
    parts, after, pages = [], None, 0
    while True:
        reply = _call(store, paged=True, after=after)
        parts += reply.depots
        pages += 1
        after = reply.next
        if after is None:
            break
    assert _joined(parts) == [d.model_dump() for d in _call(store).depots]
    assert (pages == 1) == (page_bytes == 1_000_000)


def test_a_foreign_cursor_shows_nothing_foreign(store, depots):
    first, _, foreign, _ = depots
    after = ExportCursorV1(id=first, section="versions", offset=0)
    reply = _call(store, user_id=BEN, paged=True, after=after)
    assert [d.depot.id for d in reply.depots] == [foreign]
    after = ExportCursorV1(id=foreign, section="versions", offset=0)
    assert foreign not in [d.depot.id for d in _call(store, paged=True, after=after).depots]


def test_the_largest_state_still_fits_one_message(store):
    """Ein Depotstand wird nie geteilt. Groesser als eine NATS-Nachricht liesse er sich speichern
    (als Datei in cp1252 ist er kleiner), aber nie wieder exportieren."""
    service = DepotService(store, clock=lambda: T0)
    depot_id = service.create(ANNA, "depot", "D" * 100, "B" * 500).depot.id
    big = Decimal("999999999999.12345678")

    def lines(note: str) -> list[HoldingLine]:
        return [
            HoldingLine(
                _isin(n), big, unit="nominal", cost_basis_eur=Decimal("999999999999.99"), note=note
            )
            for n in range(1000)
        ]

    with pytest.raises(DepotError, match="Notizen"):
        service.save(ANNA, depot_id, 0, lines("ä" * 400), [])
    with pytest.raises(DepotError, match="Notizen"):
        service.save(ANNA, depot_id, 0, lines('"' * 400), [])  # als JSON zwei Zeichen
    service.save(ANNA, depot_id, 0, lines("ä" * 326), [])
    reply = _call(store, paged=True)
    while not reply.depots[0].versions:
        reply = _call(store, paged=True, after=reply.next)
    assert len(reply.depots[0].versions[0].lines) == 1000
    assert len(reply.model_dump_json().encode()) < 1_000_000  # max_payload: 1 MiB
