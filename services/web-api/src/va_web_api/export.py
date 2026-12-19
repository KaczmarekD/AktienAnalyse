"""``/me/export`` als Strom (D10.3, NUT-12): die Seiten von portfolio und depot-gateway werden
nacheinander zu einer JSON-Datei, ohne dass der ganze Export im Speicher liegt.

Kein halber Export: Die erste Seite jedes Dienstes kommt vor dem Antworten (``started``), ein
Ausfall ist dann wie bisher 503 oder 502. Faellt ein Dienst danach aus, ist der Status schon
geschickt. Dann endet die Antwort ohne Abschluss (``ExportAborted``): Der Browser meldet einen
Fehler, und was bis dahin kam, ist kein gueltiges JSON.
"""

from __future__ import annotations

import json
import logging
from itertools import chain
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping

    from pydantic import BaseModel

log = logging.getLogger(__name__)


class ExportAborted(RuntimeError):
    """Ein Dienst ist mitten im Export ausgefallen; die Verbindung wird abgebrochen."""


def started[T](parts: Iterable[T]) -> Iterator[T]:
    """Holt das erste Stueck sofort: Was schon dort scheitert, scheitert vor der Antwort."""
    iterator = iter(parts)
    try:
        first = next(iterator)
    except StopIteration:
        return iter(())
    return chain([first], iterator)


def json_list(parts: Iterable[BaseModel], *, head: str) -> Iterator[str]:
    """Die Eintraege als JSON-Liste. ``head`` ist das Feld mit dem Kopf (``id``), alle anderen
    Felder sind Listen. Aufeinanderfolgende Stuecke mit demselben Kopf sind ein Eintrag: Ihre
    Zeilen schliessen aneinander an, in der Reihenfolge der Felder."""
    current: int | None = None
    names: list[str] = []
    place = 0  # die offene Liste
    filled = False  # hat sie schon eine Zeile?
    yield "["
    for part in parts:
        data = part.model_dump(mode="json")
        id_ = data[head]["id"]
        out: list[str] = []
        if id_ != current:
            if current is not None:
                out.append(_closed(names, place) + ",")
            names = [name for name in data if name != head]
            place, filled = 0, False
            out.append(f'{{"{head}":{_json(data[head])},"{names[0]}":[')
            current = id_
        for n, name in enumerate(names):
            rows = data[name]
            if not rows:
                continue
            if n < place:
                msg = f"Export: Zeilen fuer {name} nach {names[place]}"
                raise RuntimeError(msg)
            while place < n:
                place, filled = place + 1, False
                out.append(f'],"{names[place]}":[')
            out.append("," if filled else "")
            out.append(_json(rows)[1:-1])
            filled = True
        yield "".join(out)
    yield ("" if current is None else _closed(names, place)) + "]"


def _closed(names: list[str], place: int) -> str:
    """Schliesst die offene Liste und den Eintrag; was nie Zeilen hatte, steht leer da."""
    return "]" + "".join(f',"{name}":[]' for name in names[place + 1 :]) + "}"


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def export_stream(data: BaseModel, lists: Mapping[str, Iterable[str]]) -> Iterator[str]:
    """``data`` als JSON, die Felder aus ``lists`` (fertiges JSON in Stuecken) am Ende."""
    yield data.model_dump_json(exclude=set(lists)).removesuffix("}")
    try:
        for name, chunks in lists.items():
            yield f',"{name}":'
            yield from chunks
    except Exception as e:
        # Nur der Typ: Der Text einer Ausnahme kann Notizen oder Bankdaten zitieren
        log.error("Datenexport abgebrochen (%s)", type(e).__name__)
        msg = "Datenexport abgebrochen"
        raise ExportAborted(msg) from None
    yield "}"
