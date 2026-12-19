"""Seiten des Datenexports (D10.3): ``walk`` liest die Listen eines Eintrags der Reihe nach und in
Haeppchen, ``fill_page`` fuellt daraus eine Seite bis zu einer Groesse in Bytes.

- Alle Seiten zusammen sind das Ganze: jede Zeile genau einmal, in derselben Reihenfolge.
- Jede Seite bleibt in der Grenze; nur eine Zeile, die allein groesser ist, darf darueber.
- Gezaehlt werden Bytes, nicht Zeichen. Ein Eintrag ohne Zeilen fehlt nicht.
- ``walk`` liest nicht weiter, als die Seite braucht.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from pydantic import Field

from va_contracts.base import Contract
from va_contracts.export import ExportCursorV1
from va_platform.paging import MAX_PAGE_BYTES, fill_page, walk

SECTIONS = ("notes", "numbers")
BATCH = 3


class Entry(Contract):
    name: str
    notes: list[str] = Field(default_factory=list)
    numbers: list[int] = Field(default_factory=list)


class Source:
    """Eintraege mit zwei Listen; zaehlt, was gelesen wurde."""

    def __init__(self, entries: dict[int, dict[str, list]]) -> None:
        self.entries = entries
        self.read = 0

    def rows(self, after: ExportCursorV1 | None = None) -> Iterator[tuple[ExportCursorV1, Entry]]:
        for id_, lists in self.entries.items():
            if after is not None and id_ < after.id:
                continue

            def read(section: str, offset: int, lists: dict = lists) -> list:
                found = lists.get(section, [])[offset : offset + BATCH]
                self.read += len(found)
                return found

            for at, item in walk(id_, SECTIONS, read, after):
                lines = {} if item is None else {at.section: [item]}
                yield at, Entry(name=f"Eintrag {id_}", **lines)


def _pages(source: Source, max_bytes: int) -> list[list[Entry]]:
    pages, after = [], None
    while True:
        page, after = fill_page(source.rows(after), max_bytes=max_bytes)
        pages.append(page)
        if after is None:
            return pages
        assert len(pages) < 1000


def _joined(pages: list[list[Entry]]) -> list[dict]:
    """Die Seiten wieder zusammengesetzt, wie es das web-api macht."""
    whole: list[dict] = []
    for entry in (e for page in pages for e in page):
        if not whole or whole[-1]["name"] != entry.name:
            whole.append({"name": entry.name, "notes": [], "numbers": []})
        whole[-1]["notes"] += entry.notes
        whole[-1]["numbers"] += entry.numbers
    return whole


ENTRIES = {
    1: {"notes": [f"Notiz {n}" for n in range(10)], "numbers": list(range(7))},
    2: {},  # ohne Zeilen
    4: {"numbers": [1]},
    9: {"notes": ["ä" * 50, "letzte"]},
}
WHOLE = [
    {"name": f"Eintrag {id_}", "notes": lists.get("notes", []), "numbers": lists.get("numbers", [])}
    for id_, lists in ENTRIES.items()
]


def test_without_a_limit_everything_is_one_page():
    page, following = fill_page(Source(ENTRIES).rows(), max_bytes=None)
    assert following is None
    assert [e.model_dump() for e in page] == WHOLE


@pytest.mark.parametrize("max_bytes", [1, 60, 100, 137, 250, 400, 10_000])
def test_all_pages_together_are_the_whole(max_bytes):
    pages = _pages(Source(ENTRIES), max_bytes)
    assert _joined(pages) == WHOLE
    assert (len(pages) == 1) == (max_bytes == 10_000)


@pytest.mark.parametrize("max_bytes", [250, 400])
def test_a_page_stays_within_its_bytes(max_bytes):
    """Auch mit Umlauten (zwei Bytes je Zeichen) und mit den Koepfen der Eintraege."""
    for page in _pages(Source(ENTRIES), max_bytes):
        size = sum(len(e.model_dump_json().encode()) + 1 for e in page)
        assert size <= max_bytes


def test_a_single_larger_row_still_gets_its_page():
    pages = _pages(Source({1: {"notes": ["klein", "x" * 500, "klein"]}}), 100)
    assert [[len(n) for e in page for n in e.notes] for page in pages] == [[5], [500], [5]]


def test_a_page_reads_no_further_than_it_needs():
    source = Source({1: {"numbers": list(range(1000))}})
    page, following = fill_page(source.rows(), max_bytes=100)
    assert following is not None
    assert following.section == "numbers"
    assert following.offset == len(page[0].numbers)
    assert source.read <= following.offset + 1 + BATCH


def test_a_vanished_entry_is_skipped():
    """``after`` nennt einen Eintrag, den es nicht mehr gibt: weiter mit dem naechsten."""
    after = ExportCursorV1(id=3, section="notes", offset=5)
    page, _ = fill_page(Source(ENTRIES).rows(after), max_bytes=None)
    assert [e.name for e in page] == ["Eintrag 4", "Eintrag 9"]


def test_the_page_leaves_room_below_max_payload():
    """NATS nimmt 1 MiB; dazwischen liegen Huelle, ``next`` und Spielraum."""
    assert MAX_PAGE_BYTES == 900_000
