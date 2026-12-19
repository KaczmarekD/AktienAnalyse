"""Seiten des Datenexports (D10.3): portfolio und depot-gateway schicken ihn in Teilen.

Weil nie etwas geloescht wird, waechst der Export eines Nutzers ohne Grenze, eine Nachricht ueber
NATS hat hoechstens ``max_payload`` (1 MiB). Der Export ist eine feste Folge von Zeilen: je Depot
(bzw. Verbindung) der Kopf, dann Liste fuer Liste. ``walk`` liest die Zeilen eines Eintrags,
``fill_page`` nimmt davon, was auf eine Seite passt. ``ExportCursorV1`` nennt die letzte Zeile
einer Seite; die naechste beginnt dahinter. Das geht ohne Luecken, weil die Tabellen nur wachsen
und jede Liste in der Reihenfolge des Anfuegens steht.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from va_contracts.base import Contract
from va_contracts.export import ExportCursorV1

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Sequence

# JSON einer Seite, mit Abstand zu ``max_payload`` (1 MiB). Eine einzelne Zeile muss der Besitzer
# darunter halten, denn sie wird nie geteilt (portfolio: ``MAX_NOTES_BYTES`` je Depotstand)
MAX_PAGE_BYTES = 900_000


def walk[T](
    id_: int,
    sections: Sequence[str],
    read: Callable[[str, int], Sequence[T]],
    after: ExportCursorV1 | None = None,
) -> Iterator[tuple[ExportCursorV1, T | None]]:
    """Die Zeilen eines Eintrags hinter ``after``; zuerst sein Kopf (``None``), ausser ``after``
    steht schon in ihm. ``read(section, offset)`` liest die naechsten Zeilen einer Liste, leer am
    Ende; es laeuft erst, wenn jemand die Zeilen braucht."""
    inside = after is not None and after.id == id_
    first = 0
    offset = 0
    if after is not None and inside:
        first, offset = sections.index(after.section), after.offset
    else:
        yield ExportCursorV1(id=id_, section=sections[0], offset=0), None
    for section in sections[first:]:
        while rows := read(section, offset):
            for row in rows:
                offset += 1
                yield ExportCursorV1(id=id_, section=section, offset=offset), row
        offset = 0


def fill_page[M: Contract](
    rows: Iterable[tuple[ExportCursorV1, M]], *, max_bytes: int | None
) -> tuple[list[M], ExportCursorV1 | None]:
    """Eine Seite aus ``rows`` und wo die naechste beginnt (``None``: nichts mehr da).

    Jede Zeile ist der Kopf ihres Eintrags mit hoechstens dieser einen Zeile in der Liste
    ``section``; Zeilen desselben Eintrags kommen zusammen. Mindestens eine Zeile kommt immer mit,
    sonst ginge es nie weiter. ``max_bytes=None``: alles auf eine Seite."""
    page: list[tuple[M, dict[str, list[Any]]]] = []
    last: ExportCursorV1 | None = None
    size = head = 0
    for at, part in rows:
        items = getattr(part, at.section)
        new = last is None or last.id != at.id
        if new:
            head = _size(part.model_copy(update={at.section: []}))
        # Komma je Zeile und je Eintrag; ein neuer Eintrag bringt seinen Kopf mit
        added = _size(part) + 1 - (0 if new else head)
        if last is not None and max_bytes is not None and size + added > max_bytes:
            return _merged(page), last
        if new:
            page.append((part, {}))
        page[-1][1].setdefault(at.section, []).extend(items)
        size += added
        last = at
    return _merged(page), None


def _size(part: Contract) -> int:
    return len(part.model_dump_json().encode())


def _merged[M: Contract](page: list[tuple[M, dict[str, list[Any]]]]) -> list[M]:
    return [part.model_copy(update=lists) for part, lists in page]
