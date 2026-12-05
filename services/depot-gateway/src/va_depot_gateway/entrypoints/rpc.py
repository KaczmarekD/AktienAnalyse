"""Request/Reply fuer das web-api (D8.3): ``bank.sources`` und ``bank.file.parse``.

Eine Datei liest ihr Adapter sofort (``DepotSource.start``), ohne ``SyncRunner``: Es gibt keine
Freigabe und keinen Zustand, der Dienst behaelt nichts. Danach schliesst ``cancel`` den Abruf,
auch nach einem Fehler.

Nichts aus der Datei erscheint im Log, weder Inhalt noch Ablehnungen oder Warnungen (sie zitieren
Zellen). Wirft ein Adapter, nennt das Log nur den Typ der Ausnahme und die Antwort ``internal``
einen festen Text: Der Text einer Ausnahme kann Zellen oder spaeter eine PIN enthalten (BANK-04).
Deshalb faengt jeder Handler selbst und gibt nichts an ``answer_request`` weiter.
"""

from __future__ import annotations

import logging
import uuid
from typing import TYPE_CHECKING

from va_contracts.rpc.v1 import (
    BankFileParseReplyV1,
    BankFileParseRequestV1,
    BankSourcesReplyV1,
    BankSourcesRequestV1,
    RpcErrorCode,
    RpcErrorV1,
)
from va_depot_gateway.application.ports import (
    HoldingsResult,
    SyncFailed,
    SyncHandle,
    SyncRequest,
    SyncStep,
)

if TYPE_CHECKING:
    from collections.abc import Iterable

    from va_depot_gateway.application.ports import DepotSource

log = logging.getLogger(__name__)

UNKNOWN_FORMAT = "Unbekanntes Dateiformat"
UNREADABLE = "Die Datei ist nicht lesbar"
FAILED = "Die Datei konnte nicht gelesen werden"


class BankRpc:
    """Die Anfragen an depot-gateway; ``sources`` sind die Adapter, die der Dienst anbietet."""

    def __init__(self, sources: Iterable[DepotSource]) -> None:
        self._sources = {source.info.id: source for source in sources}

    def sources(self, request: BankSourcesRequestV1) -> BankSourcesReplyV1:
        del request
        return BankSourcesReplyV1(sources=[source.info for source in self._sources.values()])

    def parse_file(self, request: BankFileParseRequestV1) -> BankFileParseReplyV1:
        source = self._sources.get(request.source)
        if source is None or source.info.kind != "file":
            return _error("not_found", UNKNOWN_FORMAT)
        handle = SyncHandle(sync_id=uuid.uuid4().hex)
        try:
            step = source.start(handle, SyncRequest(content=request.content))
        except Exception as e:
            # Nur der Typ: ohne Text und Traceback
            log.error("%s: Datei nicht gelesen (%s)", request.source, type(e).__name__)
            return _error("internal", FAILED)
        finally:
            _close(source, handle)
        return _reply(request.source, step)


def _reply(source: str, step: SyncStep) -> BankFileParseReplyV1:
    match step:
        case HoldingsResult(statements=(statement,)):
            return BankFileParseReplyV1(statement=statement)
        case SyncFailed(reason="parse_error", text=text):
            return _error("invalid", text or UNREADABLE)
        case _:
            log.error("%s: unerwartete Antwort des Adapters (%s)", source, type(step).__name__)
            return _error("internal", FAILED)


def _close(source: DepotSource, handle: SyncHandle) -> None:
    try:
        source.cancel(handle)
    except Exception as e:
        log.error("%s: Abruf nicht geschlossen (%s)", source.info.id, type(e).__name__)


def _error(code: RpcErrorCode, message: str) -> BankFileParseReplyV1:
    return BankFileParseReplyV1(error=RpcErrorV1(code=code, message=message))
