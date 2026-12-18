"""Vorschau eines Depotberichts über NATS (D7.6, ``RemoteDigests.preview``).

portfolio stellt die Teile zusammen, notification rendert sie. Seit F05 (UI-Sichtung 12/2026)
nennt die Anfrage an notification die Bausteine des Abos: Fehlt der Markt, weil noch kein Ranking
da ist, sagt die Vorschau das wie die Mail.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from va_contracts.digest import DigestDepotV1
from va_contracts.rpc.v1 import (
    DIGESTS_PREPARE,
    DIGESTS_RENDER,
    DigestPrepareReplyV1,
    DigestPrepareRequestV1,
    DigestRenderReplyV1,
    DigestRenderRequestV1,
)
from va_web_api.rpc import RemoteDigests

PERIOD = (datetime(2026, 12, 10, 6, 0, tzinfo=UTC), datetime(2026, 12, 17, 9, 0, tzinfo=UTC))


class Caller:
    """portfolio und notification: merkt sich die Anfragen."""

    def __init__(self) -> None:
        self.requests: list[Any] = []

    def call(self, spec: Any, request: Any) -> Any:
        self.requests.append(request)
        if spec is DIGESTS_PREPARE:
            depot = DigestDepotV1(depot_id=3, name="DKB", kind="depot", version=1)
            return DigestPrepareReplyV1(depots=[depot], market=None)
        assert spec is DIGESTS_RENDER
        return DigestRenderReplyV1(subject="Depotbericht", html="<p>Bericht</p>")


def test_the_preview_tells_notification_the_modules():
    caller = Caller()
    rendered = RemoteDigests(lambda: caller).preview(
        2,
        depot_ids=[3],
        modules=["overview", "market"],
        period=PERIOD,
        timezone="Europe/Berlin",
    )
    assert rendered.html == "<p>Bericht</p>"
    prepare, render = caller.requests
    assert isinstance(prepare, DigestPrepareRequestV1)
    assert isinstance(render, DigestRenderRequestV1)
    assert render.modules == ["overview", "market"]
    assert render.market is None
