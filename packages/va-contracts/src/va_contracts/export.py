"""Blaettern im Datenexport (D10.3, NUT-12): portfolio und depot-gateway schicken ihn in Seiten.

Weil nie etwas geloescht wird, waechst der Export eines Nutzers ohne Grenze; eine Antwort ueber
NATS hat hoechstens ``max_payload`` (1 MiB). Wie eine Seite entsteht, steht in
``va_platform.paging``.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import Field

from .base import Contract, PositiveId


class ExportCursorV1(Contract):
    """Bis hierhin ist der Export geschickt: vom Depot bzw. der Verbindung ``id`` alle Listen vor
    ``section`` und deren erste ``offset`` Zeilen. Der Aufrufer reicht ihn unveraendert zurueck;
    der Besitzer prueft ``id`` wie jede andere."""

    id: PositiveId
    section: Annotated[str, Field(min_length=1, max_length=40)]
    offset: int = Field(ge=0, le=2**63 - 1)
