"""Request/Reply fuer das web-api (D8.3): ``bank.sources`` und ``bank.file.parse``, seit D9.1
die Bankverbindungen (``ConnectionRpc``, ``bank.connections.*``).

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

from va_contracts.bank import (
    BankAccountV1,
    BankConnectionExportV1,
    BankConnectionV1,
    BankLabelV1,
    BankStatusV1,
)
from va_contracts.rpc.v1 import (
    BankAccountsReplyV1,
    BankConnectionCreateRequestV1,
    BankConnectionRefRequestV1,
    BankConnectionRenameRequestV1,
    BankConnectionReplyV1,
    BankConnectionsReplyV1,
    BankConnectionsRequestV1,
    BankExportReplyV1,
    BankExportRequestV1,
    BankFileParseReplyV1,
    BankFileParseRequestV1,
    BankSourcesReplyV1,
    BankSourcesRequestV1,
    RpcErrorCode,
    RpcErrorV1,
    RpcReplyV1,
)
from va_depot_gateway.application.ports import (
    HoldingsResult,
    SyncFailed,
    SyncHandle,
    SyncRequest,
    SyncStep,
)
from va_depot_gateway.domain.connections import (
    ConnectionEnded,
    ConnectionNotFound,
    ConnectionRejected,
    DuplicateConnection,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from va_depot_gateway.application.connections import Connections
    from va_depot_gateway.application.ports import DepotSource
    from va_depot_gateway.domain.connections import Account, Connection, ConnectionHistory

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


# --- D9.1: Bankverbindungen ----------------------------------------------------------------

NOT_FOUND = "Bankverbindung nicht gefunden"
ENDED = "Die Bankverbindung ist beendet"
DUPLICATE = "Für diesen Anmeldenamen besteht bei dieser Bank schon eine Bankverbindung"
INTERNAL = "Die Bankverbindungen sind gerade nicht lesbar"


class ConnectionRpc:
    """Die Bankverbindungen eines Nutzers (D9.1). Jede Anfrage nennt ihn, ``Connections`` prueft
    den Besitz. Wie ``BankRpc`` faengt jeder Handler selbst, die Umwandlung in den Contract
    eingeschlossen: Der Text einer Ausnahme der Datenbank nennt die Parameter, der eines
    ``ValidationError`` die Eingabe, beide also den Anmeldenamen; das Log nennt nur den Typ."""

    def __init__(self, connections: Connections) -> None:
        self._connections = connections

    def list(self, request: BankConnectionsRequestV1) -> BankConnectionsReplyV1:
        try:
            found = self._connections.list(request.user_id)
            return BankConnectionsReplyV1(connections=[_connection(c) for c in found])
        except Exception as e:
            return _failed(BankConnectionsReplyV1, "bank.connections.list", e)

    def create(self, request: BankConnectionCreateRequestV1) -> BankConnectionReplyV1:
        return self._one(
            "bank.connections.create",
            lambda: self._connections.create(
                request.user_id,
                source=request.source,
                login_name=request.login_name,
                label=request.label,
            ),
        )

    def rename(self, request: BankConnectionRenameRequestV1) -> BankConnectionReplyV1:
        return self._one(
            "bank.connections.rename",
            lambda: self._connections.rename(
                request.user_id, request.connection_id, label=request.label
            ),
        )

    def end(self, request: BankConnectionRefRequestV1) -> BankConnectionReplyV1:
        return self._one(
            "bank.connections.end",
            lambda: self._connections.end(request.user_id, request.connection_id),
        )

    def accounts(self, request: BankConnectionRefRequestV1) -> BankAccountsReplyV1:
        try:
            found = self._connections.accounts(request.user_id, request.connection_id)
            return BankAccountsReplyV1(accounts=[_account(a) for a in found])
        except ConnectionNotFound:
            return BankAccountsReplyV1(error=RpcErrorV1(code="not_found", message=NOT_FOUND))
        except Exception as e:
            return _failed(BankAccountsReplyV1, "bank.connections.accounts", e)

    def export(self, request: BankExportRequestV1) -> BankExportReplyV1:
        try:
            histories = self._connections.export(request.user_id)
            return BankExportReplyV1(connections=[_history(h) for h in histories])
        except Exception as e:
            return _failed(BankExportReplyV1, "bank.connections.export", e)

    @staticmethod
    def _one(name: str, work: Callable[[], Connection]) -> BankConnectionReplyV1:
        try:
            return BankConnectionReplyV1(connection=_connection(work()))
        except ConnectionNotFound:
            error = RpcErrorV1(code="not_found", message=NOT_FOUND)
        except ConnectionEnded:
            error = RpcErrorV1(code="archived", message=ENDED)
        except DuplicateConnection:
            error = RpcErrorV1(code="conflict", message=DUPLICATE)
        except ConnectionRejected as e:
            error = RpcErrorV1(code="invalid", message=str(e))
        except Exception as e:
            return _failed(BankConnectionReplyV1, name, e)
        return BankConnectionReplyV1(error=error)


def _failed[R: RpcReplyV1](reply: type[R], name: str, error: Exception) -> R:
    # Nur der Typ: ohne Text und Traceback (Parameter der Datenbank)
    log.error("%s: Anfrage nicht beantwortet (%s)", name, type(error).__name__)
    return reply(error=RpcErrorV1(code="internal", message=INTERNAL))


def _connection(connection: Connection) -> BankConnectionV1:
    return BankConnectionV1(
        id=connection.id,
        source=connection.source,
        login_name=connection.login_name,
        label=connection.label,
        status=connection.status,
        created_at=connection.created_at,
        status_at=connection.status_at,
    )


def _account(account: Account) -> BankAccountV1:
    return BankAccountV1(
        id=account.id,
        masked=account.masked,
        kind=account.kind,
        first_seen_at=account.first_seen_at,
    )


def _history(history: ConnectionHistory) -> BankConnectionExportV1:
    return BankConnectionExportV1(
        connection=_connection(history.connection),
        labels=[BankLabelV1(label=label.label, at=label.at) for label in history.labels],
        statuses=[BankStatusV1(status=s.status, at=s.at) for s in history.statuses],
        accounts=[_account(a) for a in history.accounts],
    )
