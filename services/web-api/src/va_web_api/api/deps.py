"""Gemeinsames der Router: Lesemodell (P4.9), 404, IDs im Pfad (S05)."""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request
from fastapi.dependencies.models import Dependant

from ..ports import ReadModel

# S05: Jede ID ist ein bigint aus einer Sequenz, also 1 bis 2^63-1
MAX_ID = 2**63 - 1
_INTEGER = re.compile(r"[+-]?\d+")


def read_model(request: Request) -> ReadModel:
    """Aus den Tabellen oder, mit NATS, aus den Projektionen (``main.create_app``)."""
    return request.app.state.reader


Reader = Annotated[ReadModel, Depends(read_model)]

NOT_FOUND: dict[int | str, dict[str, Any]] = {404: {"description": "Nicht gefunden"}}


def not_found(what: str) -> HTTPException:
    return HTTPException(status_code=404, detail=f"{what} nicht gefunden")


def etag(version: int) -> str:
    """``ETag`` einer Version (Profile, seit D3.2 Depotstaende)."""
    return f'"{version}"'


def if_match_version(if_match: str | None, *, missing: str) -> int:
    """Die Version aus ``If-Match``: ohne 428 (``missing`` erklaert, welche), ohne Zahl 400."""
    if if_match is None:
        raise HTTPException(status_code=428, detail=f"If-Match fehlt: {missing}")
    value = if_match.strip().removeprefix("W/").strip('"')
    if not value.isdigit():
        raise HTTPException(status_code=400, detail='If-Match muss eine Version sein, z. B. "3"')
    return int(value)


def path_ids(request: Request) -> None:
    """S05 (UI-Sichtung 12/2026): Eine ganzzahlige ID im Pfad ausserhalb von 1 bis 2^63-1 ist
    404 statt 500 (``bigint out of range`` in Postgres, positive IDs im Contract).

    Gilt fuer jeden Pfadparameter vom Typ ``int``, auch in Abhaengigkeiten; ``main.create_app``
    bindet sie nach der Anmeldung ein. Was keine Zahl ist, prueft weiter FastAPI (422).
    """
    route = request.scope.get("route")
    dependant = getattr(route, "dependant", None)
    if not isinstance(dependant, Dependant):
        return
    for name in _int_path_params(dependant):
        text = str(request.path_params.get(name, "")).strip()
        if not _INTEGER.fullmatch(text):
            continue
        digits = text.lstrip("+-").lstrip("0")
        # Laenge zuerst: int() lehnt sehr lange Ziffernfolgen selbst mit ValueError ab
        if text.startswith("-") or not digits or len(digits) > 19 or int(digits) > MAX_ID:
            raise HTTPException(status_code=404, detail="Nicht gefunden")


def _int_path_params(dependant: Dependant) -> Iterator[str]:
    for param in dependant.path_params:
        if param.field_info.annotation is int:
            yield param.alias
    for sub in dependant.dependencies:
        yield from _int_path_params(sub)
