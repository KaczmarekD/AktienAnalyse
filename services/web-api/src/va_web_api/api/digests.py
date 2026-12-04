"""``/digests``: Archiv der Depotberichte (D7.6, BER-08; docs/architecture/depot/berichte.md).

Nur mit echter Sitzung wie die Depots; der Nutzer kommt immer aus der Sitzung, notification gibt
nur dessen Berichte heraus. Ein fremder oder unbekannter Bericht ist 404, ohne notification 503.
Das HTML zeigt das UI abgeschottet (``iframe`` mit ``sandbox``).
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from ..models import DigestDocument, DigestSummary
from ..rpc import RemoteDigests
from .auth import DepotOwner
from .deps import NOT_FOUND, not_found

router = APIRouter(tags=["digests"])

UNAVAILABLE: dict[int | str, dict[str, Any]] = {503: {"description": "notification fehlt"}}


def _digests(request: Request) -> RemoteDigests:
    digests = getattr(request.app.state, "digests", None)
    if digests is None:
        raise HTTPException(status_code=503, detail="Berichte sind nicht eingerichtet")
    return digests


Digests = Annotated[RemoteDigests, Depends(_digests)]


@router.get("/digests", responses=UNAVAILABLE)
def list_digests(
    user: DepotOwner, digests: Digests, limit: Annotated[int, Query(ge=1, le=100)] = 50
) -> list[DigestSummary]:
    """Die eigenen Depotberichte, neueste zuerst."""
    return [
        DigestSummary.model_validate(d.model_dump()) for d in digests.digests(user.id, limit=limit)
    ]


@router.get("/digests/{digest_id}", responses={**NOT_FOUND, **UNAVAILABLE})
def get_digest(user: DepotOwner, digests: Digests, digest_id: int) -> DigestDocument:
    found = digests.digest(user.id, digest_id)
    if found is None:
        raise not_found("Bericht")
    return DigestDocument.model_validate(found.model_dump())
