"""Vorschau, Profil-Befehle (P4.8), Profile und Reports lesen (P4.9) ueber Request/Reply.

Die Befehle sind die entfernte Form der Ports ``ScoringPreview`` und ``ProfileCommands``. Beide
Richtungen liegen deshalb hier, das Format steht neutral in ``va_contracts.rpc.v1``:

- ``RemoteScoring`` setzt die Ports im web-api um: Anfrage senden, Antwort zurueck in die Typen und
  Exceptions der Ports. Ohne Verbindung oder ohne Antwort gibt es ``ScoringUnavailable`` (503).
- ``scoring_handlers`` ist die Gegenseite: Aus beliebigen Umsetzungen der Ports werden die Handler
  fuer ``NatsBus.serve``. Der Worker (``src.worker``) bedient sie mit dem Code aus P3.3, die Tests
  mit ihren Fakes. Nach Speichern und Aktivieren meldet ``notify`` das Profil-Event.
- ``RemoteReads`` (P4.9): Profile und Reports fuer das ``ReadModel`` aus den Projektionen. Die
  Gegenseite steht seit P5.1a bei ihren Besitzern (``va_scoring``, ``va_notification``).
- ``RemoteDepots`` (D3.2): Depots bei portfolio, die Fehlercodes werden Ausnahmen des Ports.
- ``RemoteBank`` (D8.4): depot-gateway, jede Anfrage signiert mit ``BANK_RPC_KEY``; seit D9.1
  auch die Bankverbindungen.
- ``KeyedCaller`` (D10.1): signiert fuer die uebrigen Remote-Ports jede Anfrage mit dem Schluessel
  des Dienstes, dem die RPC gehoert (``owner_of``); ohne Schluessel geht keine raus.
- Den Server fuer scoring stellt seit P5.1a scoring selbst (``va_scoring.entrypoints.rpc``).
  ``scoring_handlers`` bleibt als Server fuer beliebige Umsetzungen der Ports, etwa die Fakes
  der API-Tests.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any, Protocol

from va_contracts import new_envelope
from va_contracts.events.v1 import (
    PROFILE_ACTIVATED,
    PROFILE_SAVED,
    ProfileActivatedV1,
    ProfileSavedV1,
)
from va_contracts.rpc.v1 import (
    BANK_CONNECTIONS_ACCOUNTS,
    BANK_CONNECTIONS_CREATE,
    BANK_CONNECTIONS_END,
    BANK_CONNECTIONS_EXPORT,
    BANK_CONNECTIONS_LIST,
    BANK_CONNECTIONS_RENAME,
    BANK_FILE_PARSE,
    BANK_SOURCES,
    BANK_SYNC_ANSWER,
    BANK_SYNC_CANCEL,
    BANK_SYNC_START,
    BANK_SYNC_STATUS,
    DEPOTS_ANALYSIS,
    DEPOTS_ARCHIVE,
    DEPOTS_BANK_IMPORTS,
    DEPOTS_BANK_LINK,
    DEPOTS_CASH_ACCOUNTS,
    DEPOTS_COMPARISON,
    DEPOTS_CREATE,
    DEPOTS_EXPORT,
    DEPOTS_GET,
    DEPOTS_HINTS,
    DEPOTS_LIST,
    DEPOTS_NEWS,
    DEPOTS_RESTORE,
    DEPOTS_SETTINGS,
    DEPOTS_UPDATE,
    DIGESTS_GET,
    DIGESTS_LIST,
    DIGESTS_PREPARE,
    DIGESTS_RENDER,
    HINT_ACK,
    HINT_PARAMS_SAVE,
    HINTS_CATALOG,
    HOLDINGS_FILE,
    HOLDINGS_GET,
    HOLDINGS_HISTORY,
    HOLDINGS_IMPORT,
    HOLDINGS_IMPORT_PREVIEW,
    HOLDINGS_SAVE,
    HOLDINGS_STATEMENT_IMPORT,
    HOLDINGS_STATEMENT_PREVIEW,
    NEWS_READ,
    PROFILE_ACTIVATE,
    PROFILE_GET,
    PROFILE_LIST,
    PROFILE_SAVE,
    REPORT_CSV,
    REPORT_GET,
    SCORING_FACTORS,
    SCORING_PREVIEW,
    SECURITIES_RESOLVE,
    SECURITIES_SEARCH,
    SECURITY_NEWS,
    TARGET_SAVE,
    VALUE_HISTORY,
    ActivateReplyV1,
    ActivateRequestV1,
    BankConnectionCreateRequestV1,
    BankConnectionRefRequestV1,
    BankConnectionRenameRequestV1,
    BankConnectionReplyV1,
    BankConnectionsRequestV1,
    BankExportRequestV1,
    BankFileParseRequestV1,
    BankImportsRequestV1,
    BankLinkRequestV1,
    BankSourcesRequestV1,
    BankSyncAnswerRequestV1,
    BankSyncRefRequestV1,
    BankSyncReplyV1,
    BankSyncStartRequestV1,
    CashAccountsRequestV1,
    ComparisonRequestV1,
    DepotCreateRequestV1,
    DepotExportRequestV1,
    DepotListRequestV1,
    DepotNewsRequestV1,
    DepotRefRequestV1,
    DepotReplyV1,
    DepotUpdateRequestV1,
    DigestDocumentV1,
    DigestPrepareRequestV1,
    DigestRenderRequestV1,
    DigestRequestV1,
    DigestsRequestV1,
    DigestSummaryV1,
    FactorsReplyV1,
    FactorsRequestV1,
    FactorV1,
    HintAckRequestV1,
    HintCatalogRequestV1,
    HintParamsSaveRequestV1,
    HoldingsFileRequestV1,
    HoldingsGetRequestV1,
    HoldingsImportRequestV1,
    HoldingsSaveRequestV1,
    NewsReadRequestV1,
    PreviewBasisV1,
    PreviewReplyV1,
    PreviewRequestV1,
    ProfileGetRequestV1,
    ProfilesRequestV1,
    ReportRequestV1,
    RpcErrorV1,
    RpcReplyV1,
    SaveVersionReplyV1,
    SaveVersionRequestV1,
    SecurityNewsRequestV1,
    SecurityResolveRequestV1,
    SecuritySearchRequestV1,
    StatementImportRequestV1,
    StatementPreviewRequestV1,
    TargetSaveRequestV1,
    ValueHistoryRequestV1,
)
from va_platform.nats import RpcUnavailable

from .models import Factor, ProfileDetail, ProfileSummary, Report
from .ports import (
    BankConnectionConflict,
    BankConnectionEnded,
    BankConnectionInvalid,
    BankConnectionNotFound,
    BankFailed,
    BankFileInvalid,
    BankSyncConflict,
    BankSyncLimited,
    BankSyncNotFound,
    BankUnavailable,
    DepotAccountLinked,
    DepotArchived,
    DepotConflict,
    DepotInvalid,
    DepotNotFound,
    MarketDataUnavailable,
    NoPreviewData,
    NotificationUnavailable,
    PortfolioUnavailable,
    PreviewBasis,
    ProfileConflict,
    RankedTitle,
    RemoteUnavailable,
    ScoringUnavailable,
    UnknownProfile,
    UnknownSource,
    UnknownVersion,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping, Sequence
    from datetime import datetime

    from pydantic import SecretStr

    from va_contracts import Contract, Envelope
    from va_contracts.bank import (
        BankAccountV1,
        BankConnectionExportV1,
        BankConnectionV1,
        BankSyncV1,
        HoldingsStatementV1,
        SourceInfoV1,
    )
    from va_contracts.export import ExportCursorV1
    from va_contracts.portfolio import (
        BankImportV1,
        CashLineV1,
        DepotAnalysisV1,
        DepotComparisonV1,
        DepotExportV1,
        DepotHintsV1,
        DepotKind,
        DepotNewsV1,
        DepotSettingsV1,
        DepotV1,
        HintParamsV1,
        HintRuleV1,
        HistoryEntryV1,
        HoldingLineV1,
        HoldingsV1,
        ImportPreviewV1,
        SecurityNewsV1,
        TargetAllocationV1,
    )
    from va_contracts.profile import ProfileParamsV1
    from va_contracts.reports import ReportModule
    from va_contracts.rpc.v1 import BankExportReplyV1, DepotExportReplyV1, RpcSpec
    from va_contracts.securities import SecurityHitV1, SecurityV1
    from va_contracts.value_history import ValueHistoryV1
    from va_platform.signing import RpcKey

    from .ports import ProfileCommands, ScoringPreview

log = logging.getLogger(__name__)

SOURCE = "va/scoring"  # Absender der Profil-Events: scoring, auch wenn der Worker sie schickt


class RpcCaller(Protocol):
    """``NatsBus.call``; ``RpcUnavailable`` wird hier zu ``ScoringUnavailable``."""

    def call[Q: Contract, R: RpcReplyV1](self, spec: RpcSpec[Q, R], request: Q) -> R: ...


class RemoteScoring:
    """``ScoringPreview`` und ``ProfileCommands`` ueber NATS. ``bus`` liefert die Verbindung,
    solange keine steht ``None``."""

    def __init__(self, bus: Callable[[], RpcCaller | None]) -> None:
        self._bus = bus

    def factors(self) -> list[Factor]:
        reply = self._call(SCORING_FACTORS, FactorsRequestV1())
        return [Factor.model_validate(f.model_dump()) for f in reply.factors]

    def preview(self, params: ProfileParamsV1) -> PreviewBasis:
        reply = self._call(SCORING_PREVIEW, PreviewRequestV1(params=params))
        if reply.error is not None and reply.error.code == "no_data":
            raise NoPreviewData
        _raise(reply)
        assert reply.basis is not None
        data = reply.basis.model_dump()
        for key in ("current", "preview"):
            data[key] = [RankedTitle(**title) for title in data[key]]
        return PreviewBasis(**data)

    def save_version(
        self, profile_id: int, params: ProfileParamsV1, *, based_on: int, comment: str | None
    ) -> int:
        request = SaveVersionRequestV1(
            profile_id=profile_id, params=params, based_on=based_on, comment=comment
        )
        reply = self._call(PROFILE_SAVE, request)
        error = reply.error
        if error is not None and error.code == "unknown_profile":
            raise UnknownProfile(profile_id)
        if error is not None and error.code == "conflict":
            raise ProfileConflict(error.newest if error.newest is not None else based_on + 1)
        _raise(reply)
        assert reply.version is not None
        return reply.version

    def activate(self, profile_id: int, version: int) -> None:
        reply = self._call(
            PROFILE_ACTIVATE, ActivateRequestV1(profile_id=profile_id, version=version)
        )
        error = reply.error
        if error is not None and error.code == "unknown_profile":
            raise UnknownProfile(profile_id)
        if error is not None and error.code == "unknown_version":
            raise UnknownVersion(version)
        _raise(reply)

    def _call[Q: Contract, R: RpcReplyV1](self, spec: RpcSpec[Q, R], request: Q) -> R:
        return _request(self._bus, spec, request, ScoringUnavailable)


def _request[Q: Contract, R: RpcReplyV1](
    bus_of: Callable[[], RpcCaller | None],
    spec: RpcSpec[Q, R],
    request: Q,
    unavailable: type[RemoteUnavailable],
) -> R:
    bus = bus_of()
    if bus is None:
        raise unavailable(spec.name)
    try:
        return bus.call(spec, request)
    except RpcUnavailable as e:
        raise unavailable(spec.name) from e


class _Page(Protocol):
    @property
    def next(self) -> ExportCursorV1 | None: ...


def _pages[P: _Page](page: Callable[[ExportCursorV1 | None], P]) -> Iterator[P]:
    """D10.3: alle Seiten des Datenexports nacheinander, jede erst, wenn sie gebraucht wird."""
    after: ExportCursorV1 | None = None
    while True:
        reply = page(after)
        yield reply
        if reply.next is None:
            return
        if reply.next == after:  # sonst liefe der Export endlos
            msg = "Der Datenexport kommt nicht voran"
            raise RuntimeError(msg)
        after = reply.next


# D10.1: Wem eine RPC gehoert, steht vorn in ihrem Namen (``portfolio.depots.list``). Jeder
# Dienst prueft Anfragen mit seinem eigenen Schluessel; depot-gateway (``bank``) ueber RemoteBank
OWNERS = ("scoring", "notification", "marketdata", "portfolio", "bank")
# Feld in ``WebApiSettings`` je Dienst (``WEB_API_<DIENST>_RPC_KEY``), depot-gateway hat
# ``bank_rpc_key`` (D8.4)
KEY_SETTINGS = {
    "scoring": "scoring_rpc_key",
    "notification": "notification_rpc_key",
    "marketdata": "market_data_rpc_key",
    "portfolio": "portfolio_rpc_key",
}


def owner_of(spec: RpcSpec[Any, Any]) -> str | None:
    """Der Dienst, dem die RPC gehoert; ``None`` fuer einen unbekannten Namen."""
    owner = spec.name.split(".", 1)[0]
    return owner if owner in OWNERS else None


class KeyedCaller:
    """D10.1: ``RpcCaller`` der Remote-Ports, der jede Anfrage mit dem Schluessel ihres Besitzers
    signiert. Ohne Verbindung oder ohne dessen Schluessel geht nichts raus (``RpcUnavailable``,
    also 503); ein Dienst beantwortet ohnehin nur Anfragen mit seinem Schluessel."""

    def __init__(self, bus: Callable[[], SignedCaller | None], keys: Mapping[str, RpcKey]) -> None:
        self._bus = bus
        self._keys = dict(keys)

    def call[Q: Contract, R: RpcReplyV1](self, spec: RpcSpec[Q, R], request: Q) -> R:
        owner = owner_of(spec)
        key = None if owner is None else self._keys.get(owner)
        bus = self._bus()
        if bus is None or key is None:
            raise RpcUnavailable(spec.name)
        return bus.call(spec, request, key=key)


class RemoteReads:
    """Profile und Reports per Request/Reply (P4.9): die Teile des ``ReadModel``, die nicht in den
    Projektionen des web-api liegen. Nicht gefunden ist eine leere Antwort (404)."""

    def __init__(self, bus: Callable[[], RpcCaller | None]) -> None:
        self._bus = bus

    def list_profiles(self) -> list[ProfileSummary]:
        reply = _request(self._bus, PROFILE_LIST, ProfilesRequestV1(), ScoringUnavailable)
        _raise(reply)
        return [ProfileSummary.model_validate(p.model_dump()) for p in reply.profiles]

    def get_profile(self, profile_id: int) -> ProfileDetail | None:
        request = ProfileGetRequestV1(profile_id=profile_id)
        reply = _request(self._bus, PROFILE_GET, request, ScoringUnavailable)
        _raise(reply)
        profile = reply.profile
        return None if profile is None else ProfileDetail.model_validate(profile.model_dump())

    def get_report(self, report_id: int) -> Report | None:
        request = ReportRequestV1(report_id=report_id)
        reply = _request(self._bus, REPORT_GET, request, NotificationUnavailable)
        _raise(reply)
        report = reply.report
        return None if report is None else Report.model_validate(report.model_dump())

    def get_report_csv(self, report_id: int) -> tuple[str, bytes] | None:
        request = ReportRequestV1(report_id=report_id)
        reply = _request(self._bus, REPORT_CSV, request, NotificationUnavailable)
        _raise(reply)
        if reply.filename is None or reply.content is None:
            return None
        return reply.filename, reply.content


class RemoteSecurities:
    """Wertpapiere suchen und aufloesen bei market-data (D2.1, ``SecurityDirectory``)."""

    def __init__(self, bus: Callable[[], RpcCaller | None]) -> None:
        self._bus = bus

    def search(self, query: str) -> list[SecurityHitV1]:
        request = SecuritySearchRequestV1(query=query)
        reply = _request(self._bus, SECURITIES_SEARCH, request, MarketDataUnavailable)
        _raise(reply)
        return list(reply.hits)

    def resolve(self, isin: str, symbol: str | None = None) -> SecurityV1 | None:
        request = SecurityResolveRequestV1(isin=isin, symbol=symbol)
        reply = _request(self._bus, SECURITIES_RESOLVE, request, MarketDataUnavailable)
        _raise(reply)
        return reply.security


class RemoteValueHistories:
    """Wertlinie eines Titels bei market-data (F3.2b, ``ValueHistories``)."""

    def __init__(self, bus: Callable[[], RpcCaller | None]) -> None:
        self._bus = bus

    def value_history(self, symbol: str) -> ValueHistoryV1 | None:
        request = ValueHistoryRequestV1(symbol=symbol)
        reply = _request(self._bus, VALUE_HISTORY, request, MarketDataUnavailable)
        _raise(reply)
        return reply.history


class RemoteDepots:
    """Depots bei portfolio (D3.2, ``DepotDirectory``). Fehler der Antwort werden Ausnahmen des
    Ports; jede Anfrage nennt den Nutzer, portfolio prueft den Besitz noch einmal."""

    def __init__(self, bus: Callable[[], RpcCaller | None]) -> None:
        self._bus = bus

    def _call[Q: Contract, R: RpcReplyV1](self, spec: RpcSpec[Q, R], request: Q) -> R:
        reply = _request(self._bus, spec, request, PortfolioUnavailable)
        error = reply.error
        if error is None:
            return reply
        if error.code == "not_found":
            raise DepotNotFound(error.message)
        if error.code == "archived":
            raise DepotArchived(error.message)
        if error.code == "conflict":
            raise DepotConflict(error.newest, error.message)
        if error.code == "invalid":
            raise DepotInvalid(error.message)
        msg = f"portfolio: {error.code}: {error.message}"
        raise RuntimeError(msg)

    def _depot(self, spec: RpcSpec[Any, DepotReplyV1], request: Contract) -> DepotV1:
        depot = self._call(spec, request).depot
        if depot is None:  # pragma: no cover - portfolio antwortet mit Depot oder Fehler
            msg = f"{spec.name}: Antwort ohne Depot"
            raise RuntimeError(msg)
        return depot

    def list(self, user_id: int, *, include_archived: bool) -> list[DepotV1]:
        request = DepotListRequestV1(user_id=user_id, include_archived=include_archived)
        return list(self._call(DEPOTS_LIST, request).depots)

    def create(
        self, user_id: int, *, kind: DepotKind, name: str, description: str | None
    ) -> DepotV1:
        request = DepotCreateRequestV1(
            user_id=user_id, kind=kind, name=name, description=description
        )
        return self._depot(DEPOTS_CREATE, request)

    def get(self, user_id: int, depot_id: int) -> DepotV1:
        return self._depot(DEPOTS_GET, DepotRefRequestV1(user_id=user_id, depot_id=depot_id))

    def update(self, user_id: int, depot_id: int, *, name: str, description: str | None) -> DepotV1:
        request = DepotUpdateRequestV1(
            user_id=user_id, depot_id=depot_id, name=name, description=description
        )
        return self._depot(DEPOTS_UPDATE, request)

    def archive(self, user_id: int, depot_id: int) -> DepotV1:
        return self._depot(DEPOTS_ARCHIVE, DepotRefRequestV1(user_id=user_id, depot_id=depot_id))

    def restore(self, user_id: int, depot_id: int) -> DepotV1:
        return self._depot(DEPOTS_RESTORE, DepotRefRequestV1(user_id=user_id, depot_id=depot_id))

    def link_bank(
        self,
        user_id: int,
        depot_id: int,
        *,
        connection_id: int | None,
        account_id: int | None,
        cash_account_id: int | None,
    ) -> DepotV1:
        """D9.3b: ``conflict`` heisst hier: Das Konto haengt an einem anderen Depot (seit D9.3c
        auch das Verrechnungskonto als Kasse)."""
        request = BankLinkRequestV1(
            user_id=user_id,
            depot_id=depot_id,
            connection_id=connection_id,
            account_id=account_id,
            cash_account_id=cash_account_id,
        )
        try:
            return self._depot(DEPOTS_BANK_LINK, request)
        except DepotConflict as e:
            raise DepotAccountLinked(e.message) from e

    def cash_accounts(self, user_id: int, connection_id: int) -> list[int]:
        request = CashAccountsRequestV1(user_id=user_id, connection_id=connection_id)
        return list(self._call(DEPOTS_CASH_ACCOUNTS, request).account_ids)

    def bank_imports(
        self, user_id: int, depot_id: int, *, sync_id: str | None, limit: int
    ) -> list[BankImportV1]:
        request = BankImportsRequestV1(
            user_id=user_id, depot_id=depot_id, sync_id=sync_id, limit=limit
        )
        return list(self._call(DEPOTS_BANK_IMPORTS, request).imports)

    def holdings(self, user_id: int, depot_id: int, version: int | None) -> HoldingsV1:
        request = HoldingsGetRequestV1(user_id=user_id, depot_id=depot_id, version=version)
        holdings = self._call(HOLDINGS_GET, request).holdings
        if holdings is None:  # pragma: no cover - portfolio antwortet mit Stand oder Fehler
            raise DepotNotFound(str(depot_id))
        return holdings

    def save(
        self,
        user_id: int,
        depot_id: int,
        *,
        base_version: int,
        lines: list[HoldingLineV1],
        cash: list[CashLineV1],
    ) -> HoldingsV1:
        request = HoldingsSaveRequestV1(
            user_id=user_id, depot_id=depot_id, base_version=base_version, lines=lines, cash=cash
        )
        holdings = self._call(HOLDINGS_SAVE, request).holdings
        if holdings is None:  # pragma: no cover
            raise DepotNotFound(str(depot_id))
        return holdings

    def history(self, user_id: int, depot_id: int) -> list[HistoryEntryV1]:
        request = DepotRefRequestV1(user_id=user_id, depot_id=depot_id)
        return list(self._call(HOLDINGS_HISTORY, request).entries)

    def export(self, user_id: int) -> Iterator[DepotExportV1]:
        def page(after: ExportCursorV1 | None) -> DepotExportReplyV1:
            request = DepotExportRequestV1(user_id=user_id, paged=True, after=after)
            return self._call(DEPOTS_EXPORT, request)

        for reply in _pages(page):
            yield from reply.depots

    def preview_import(self, user_id: int, depot_id: int, content: bytes) -> ImportPreviewV1:
        request = HoldingsFileRequestV1(user_id=user_id, depot_id=depot_id, content=content)
        preview = self._call(HOLDINGS_IMPORT_PREVIEW, request).preview
        if preview is None:  # pragma: no cover - portfolio antwortet mit Abgleich oder Fehler
            raise DepotNotFound(str(depot_id))
        return preview

    def import_file(
        self, user_id: int, depot_id: int, *, base_version: int, content: bytes
    ) -> HoldingsV1:
        request = HoldingsImportRequestV1(
            user_id=user_id, depot_id=depot_id, base_version=base_version, content=content
        )
        holdings = self._call(HOLDINGS_IMPORT, request).holdings
        if holdings is None:  # pragma: no cover
            raise DepotNotFound(str(depot_id))
        return holdings

    def preview_statement(
        self, user_id: int, depot_id: int, statement: HoldingsStatementV1
    ) -> ImportPreviewV1:
        request = StatementPreviewRequestV1(
            user_id=user_id,
            depot_id=depot_id,
            statement=_for_portfolio(statement),
            cash_accounts=len(statement.cash),
        )
        preview = self._call(HOLDINGS_STATEMENT_PREVIEW, request).preview
        if preview is None:  # pragma: no cover - portfolio antwortet mit Abgleich oder Fehler
            raise DepotNotFound(str(depot_id))
        return preview

    def import_statement(
        self,
        user_id: int,
        depot_id: int,
        *,
        base_version: int,
        statement: HoldingsStatementV1,
        file_sha256: str,
    ) -> HoldingsV1:
        request = StatementImportRequestV1(
            user_id=user_id,
            depot_id=depot_id,
            statement=_for_portfolio(statement),
            cash_accounts=len(statement.cash),
            base_version=base_version,
            file_sha256=file_sha256,
        )
        holdings = self._call(HOLDINGS_STATEMENT_IMPORT, request).holdings
        if holdings is None:  # pragma: no cover
            raise DepotNotFound(str(depot_id))
        return holdings

    def holdings_file(self, user_id: int, depot_id: int, version: int | None) -> tuple[str, bytes]:
        request = HoldingsGetRequestV1(user_id=user_id, depot_id=depot_id, version=version)
        reply = self._call(HOLDINGS_FILE, request)
        if reply.filename is None or reply.content is None:  # pragma: no cover
            raise DepotNotFound(str(depot_id))
        return reply.filename, reply.content

    def analysis(self, user_id: int, depot_id: int) -> DepotAnalysisV1 | None:
        request = DepotRefRequestV1(user_id=user_id, depot_id=depot_id)
        return self._call(DEPOTS_ANALYSIS, request).analysis

    def hints(self, user_id: int, depot_id: int) -> DepotHintsV1 | None:
        request = DepotRefRequestV1(user_id=user_id, depot_id=depot_id)
        return self._call(DEPOTS_HINTS, request).hints

    def _settings(self, spec: RpcSpec[Any, Any], request: Contract) -> DepotSettingsV1:
        settings = self._call(spec, request).settings
        if settings is None:  # pragma: no cover - portfolio antwortet mit Einstellungen oder Fehler
            msg = f"{spec.name}: Antwort ohne Einstellungen"
            raise RuntimeError(msg)
        return settings

    def settings(self, user_id: int, depot_id: int) -> DepotSettingsV1:
        request = DepotRefRequestV1(user_id=user_id, depot_id=depot_id)
        return self._settings(DEPOTS_SETTINGS, request)

    def save_hint_params(
        self, user_id: int, depot_id: int, *, base_version: int, params: HintParamsV1
    ) -> DepotSettingsV1:
        request = HintParamsSaveRequestV1(
            user_id=user_id, depot_id=depot_id, base_version=base_version, params=params
        )
        return self._settings(HINT_PARAMS_SAVE, request)

    def save_target(
        self, user_id: int, depot_id: int, *, base_version: int, target: TargetAllocationV1
    ) -> DepotSettingsV1:
        request = TargetSaveRequestV1(
            user_id=user_id, depot_id=depot_id, base_version=base_version, target=target
        )
        return self._settings(TARGET_SAVE, request)

    def acknowledge(self, user_id: int, depot_id: int, key: str) -> DepotHintsV1 | None:
        request = HintAckRequestV1(user_id=user_id, depot_id=depot_id, key=key)
        return self._call(HINT_ACK, request).hints

    def catalog(self) -> list[HintRuleV1]:
        return self._call(HINTS_CATALOG, HintCatalogRequestV1()).rules

    def comparison(self, user_id: int, depot_id: int, isin: str) -> DepotComparisonV1 | None:
        request = ComparisonRequestV1(user_id=user_id, depot_id=depot_id, isin=isin)
        return self._call(DEPOTS_COMPARISON, request).comparison

    def news(
        self,
        user_id: int,
        depot_id: int,
        *,
        isin: str | None,
        kinds: Sequence[str],
        since: datetime | None,
        limit: int,
    ) -> DepotNewsV1 | None:
        request = DepotNewsRequestV1(
            user_id=user_id,
            depot_id=depot_id,
            isin=isin,
            kinds=list(kinds),  # type: ignore[arg-type] - die Arten prueft schon die Route
            since=since,
            limit=limit,
        )
        return self._call(DEPOTS_NEWS, request).news

    def security_news(
        self,
        user_id: int,
        isin: str,
        *,
        kinds: Sequence[str],
        since: datetime | None,
        limit: int,
    ) -> SecurityNewsV1 | None:
        request = SecurityNewsRequestV1(
            user_id=user_id,
            isin=isin,
            kinds=list(kinds),  # type: ignore[arg-type]
            since=since,
            limit=limit,
        )
        return self._call(SECURITY_NEWS, request).news

    def mark_read(self, user_id: int, depot_id: int, read_until: datetime | None) -> datetime:
        request = NewsReadRequestV1(user_id=user_id, depot_id=depot_id, read_until=read_until)
        until = self._call(NEWS_READ, request).read_until
        assert until is not None  # sonst antwortet portfolio mit einem Fehler
        return until


def _raise(reply: RpcReplyV1) -> None:
    """Uebrige Fehler (``invalid``, ``internal``) sind Bugs: 500 wie im Prozess."""
    if reply.error is not None:
        msg = f"scoring: {reply.error.code}: {reply.error.message}"
        raise RuntimeError(msg)


def scoring_handlers(
    preview: ScoringPreview,
    commands: ProfileCommands,
    *,
    notify: Callable[[Envelope[Any]], None] | None = None,
) -> dict[RpcSpec[Any, Any], Callable[[Any], RpcReplyV1]]:
    """Die Handler fuer ``NatsBus.serve`` (Queue ``scoring``), gebaut aus Umsetzungen der Ports.

    ``notify`` bekommt nach Speichern und Aktivieren das Profil-Event. Es geht ohne Outbox raus:
    Kein Read-Model haengt daran, ein verlorenes Event heisst nur, dass ein anderer Tab die neue
    Version erst beim naechsten Laden sieht.
    """

    def announce(envelope: Envelope[Any]) -> None:
        if notify is None:
            return
        try:
            notify(envelope)
        except Exception:
            log.warning("%s nicht gemeldet", envelope.type, exc_info=True)

    def factors(request: FactorsRequestV1) -> FactorsReplyV1:  # noqa: ARG001 - ohne Felder
        return FactorsReplyV1(
            factors=[FactorV1.model_validate(f.model_dump()) for f in preview.factors()]
        )

    def run_preview(request: PreviewRequestV1) -> PreviewReplyV1:
        try:
            basis = preview.preview(request.params)
        except NoPreviewData:
            return PreviewReplyV1(
                error=RpcErrorV1(code="no_data", message="Noch kein Bewertungslauf")
            )
        return PreviewReplyV1(basis=PreviewBasisV1.model_validate(asdict(basis)))

    def save(request: SaveVersionRequestV1) -> SaveVersionReplyV1:
        try:
            version = commands.save_version(
                request.profile_id,
                request.params,
                based_on=request.based_on,
                comment=request.comment,
            )
        except UnknownProfile:
            error = RpcErrorV1(code="unknown_profile", message=f"Profil {request.profile_id}")
            return SaveVersionReplyV1(error=error)
        except ProfileConflict as e:
            error = RpcErrorV1(code="conflict", message="nicht die neueste", newest=e.newest)
            return SaveVersionReplyV1(error=error)
        saved = ProfileSavedV1(profile_id=request.profile_id, version=version)
        announce(new_envelope(PROFILE_SAVED, saved, source=SOURCE))
        return SaveVersionReplyV1(version=version)

    def activate(request: ActivateRequestV1) -> ActivateReplyV1:
        try:
            commands.activate(request.profile_id, request.version)
        except UnknownProfile:
            error = RpcErrorV1(code="unknown_profile", message=f"Profil {request.profile_id}")
            return ActivateReplyV1(error=error)
        except UnknownVersion:
            error = RpcErrorV1(code="unknown_version", message=f"Version {request.version}")
            return ActivateReplyV1(error=error)
        activated = ProfileActivatedV1(profile_id=request.profile_id, version=request.version)
        announce(new_envelope(PROFILE_ACTIVATED, activated, source=SOURCE))
        return ActivateReplyV1()

    return {
        SCORING_FACTORS: factors,
        SCORING_PREVIEW: run_preview,
        PROFILE_SAVE: save,
        PROFILE_ACTIVATE: activate,
    }


def _for_portfolio(statement: HoldingsStatementV1) -> HoldingsStatementV1:
    """Nur was portfolio braucht (D8.4): ohne Namen, WKN, Marktwerte, Kursdatum, Kaufposten,
    Depot- und Kontonummern und Guthaben (von der Kasse nur ihre Anzahl, ``cash_accounts``).
    portfolio bewertet mit eigenen Kursen; so ist die Anfrage auch nie groesser als die Antwort
    von depot-gateway, die schon durch NATS passte."""
    return statement.model_copy(
        update={
            "account_ref": None,
            "cash": [],
            "holdings": [
                holding.model_copy(
                    update={
                        "wkn": None,
                        "name": None,
                        "price_date": None,
                        "market_value": None,
                        "market_value_currency": None,
                        "lots": [],
                    }
                )
                for holding in statement.holdings
            ],
        }
    )


class SignedCaller(Protocol):
    """``NatsBus.call`` mit Schluessel (D8.3); ``LocalCaller`` ebenso."""

    def call[Q: Contract, R: RpcReplyV1](
        self, spec: RpcSpec[Q, R], request: Q, *, key: RpcKey | None = None
    ) -> R: ...


class RemoteBank:
    """depot-gateway (D8.4, ``BankGateway``): jede Anfrage signiert mit ``BANK_RPC_KEY``.

    Ohne Verbindung oder ohne Antwort ``BankUnavailable`` (503); ohne gueltige Signatur antwortet
    depot-gateway nicht, das sieht hier gleich aus. Die Datei steht in keinem Log.
    """

    def __init__(self, bus: Callable[[], SignedCaller | None], key: RpcKey) -> None:
        self._bus = bus
        self._key = key

    def _call[Q: Contract, R: RpcReplyV1](self, spec: RpcSpec[Q, R], request: Q) -> R:
        bus = self._bus()
        if bus is None:
            raise BankUnavailable(spec.name)
        try:
            return bus.call(spec, request, key=self._key)
        except RpcUnavailable as e:
            raise BankUnavailable(spec.name) from e

    def sources(self) -> list[SourceInfoV1]:
        reply = self._call(BANK_SOURCES, BankSourcesRequestV1())
        if reply.error is not None:
            raise BankFailed(reply.error.message)
        return list(reply.sources)

    def parse_file(self, source: str, content: bytes) -> HoldingsStatementV1:
        reply = self._call(BANK_FILE_PARSE, BankFileParseRequestV1(source=source, content=content))
        error = reply.error
        if error is not None and error.code == "not_found":
            raise UnknownSource(source)
        if error is not None and error.code == "invalid":
            raise BankFileInvalid(error.message)
        if error is not None or reply.statement is None:
            raise BankFailed(error.message if error is not None else "Antwort ohne Bestand")
        return reply.statement

    # --- D9.1: Bankverbindungen ---------------------------------------------------------

    def connections(self, user_id: int) -> list[BankConnectionV1]:
        reply = self._call(BANK_CONNECTIONS_LIST, BankConnectionsRequestV1(user_id=user_id))
        _raise_connection_error(reply.error)
        return list(reply.connections)

    def create_connection(
        self, user_id: int, *, source: str, login_name: str, label: str
    ) -> BankConnectionV1:
        request = BankConnectionCreateRequestV1(
            user_id=user_id, source=source, login_name=login_name, label=label
        )
        return _connection_of(self._call(BANK_CONNECTIONS_CREATE, request))

    def rename_connection(
        self, user_id: int, connection_id: int, *, label: str
    ) -> BankConnectionV1:
        request = BankConnectionRenameRequestV1(
            user_id=user_id, connection_id=connection_id, label=label
        )
        return _connection_of(self._call(BANK_CONNECTIONS_RENAME, request))

    def end_connection(self, user_id: int, connection_id: int) -> BankConnectionV1:
        request = BankConnectionRefRequestV1(user_id=user_id, connection_id=connection_id)
        return _connection_of(self._call(BANK_CONNECTIONS_END, request))

    def accounts(self, user_id: int, connection_id: int) -> list[BankAccountV1]:
        request = BankConnectionRefRequestV1(user_id=user_id, connection_id=connection_id)
        reply = self._call(BANK_CONNECTIONS_ACCOUNTS, request)
        _raise_connection_error(reply.error)
        return list(reply.accounts)

    def export(self, user_id: int) -> Iterator[BankConnectionExportV1]:
        def page(after: ExportCursorV1 | None) -> BankExportReplyV1:
            request = BankExportRequestV1(user_id=user_id, paged=True, after=after)
            reply = self._call(BANK_CONNECTIONS_EXPORT, request)
            _raise_connection_error(reply.error)
            return reply

        for reply in _pages(page):
            yield from reply.connections

    # --- D9.3a: Abrufe ------------------------------------------------------------------
    # Die PIN und die TAN reisen als ``SecretStr`` (``repr`` zeigt ``**********``), nur das JSON
    # fuer NATS traegt sie; nichts davon steht in einem Log oder einer Antwort.

    def start_sync(
        self,
        user_id: int,
        connection_id: int,
        *,
        pin: SecretStr,
        cash_account_ids: Sequence[int] = (),
    ) -> BankSyncV1:
        request = BankSyncStartRequestV1(
            user_id=user_id,
            connection_id=connection_id,
            pin=pin,
            cash_account_ids=list(cash_account_ids),
        )
        return _sync_of(self._call(BANK_SYNC_START, request), BankConnectionNotFound)

    def sync(self, user_id: int, sync_id: str) -> BankSyncV1:
        request = BankSyncRefRequestV1(user_id=user_id, sync_id=sync_id)
        return _sync_of(self._call(BANK_SYNC_STATUS, request), BankSyncNotFound)

    def answer_sync(self, user_id: int, sync_id: str, *, tan: SecretStr | None) -> BankSyncV1:
        request = BankSyncAnswerRequestV1(user_id=user_id, sync_id=sync_id, tan=tan)
        return _sync_of(self._call(BANK_SYNC_ANSWER, request), BankSyncNotFound)

    def cancel_sync(self, user_id: int, sync_id: str) -> BankSyncV1:
        request = BankSyncRefRequestV1(user_id=user_id, sync_id=sync_id)
        return _sync_of(self._call(BANK_SYNC_CANCEL, request), BankSyncNotFound)


def _sync_of(reply: BankSyncReplyV1, missing: type[LookupError]) -> BankSyncV1:
    """D9.3a: die Fehler eines Abrufs als Ausnahmen des Ports; ``missing`` fuer ``not_found``
    (beim Start die Verbindung, sonst der Abruf)."""
    error = reply.error
    if error is not None:
        match error.code:
            case "not_found":
                raise missing
            case "conflict":
                raise BankSyncConflict(error.message)
            case "rate_limited":
                raise BankSyncLimited(error.message)
            case _:
                _raise_connection_error(error)
    if reply.sync is None:  # pragma: no cover - depot-gateway antwortet mit Abruf
        raise BankFailed("Antwort ohne Abruf")
    return reply.sync


def _raise_connection_error(error: RpcErrorV1 | None) -> None:
    """D9.1: die Fehler von depot-gateway als Ausnahmen des Ports."""
    if error is None:
        return
    match error.code:
        case "not_found":
            raise BankConnectionNotFound
        case "archived":
            raise BankConnectionEnded
        case "conflict":
            raise BankConnectionConflict(error.message)
        case "invalid":
            raise BankConnectionInvalid(error.message)
        case _:
            raise BankFailed(error.message)


def _connection_of(reply: BankConnectionReplyV1) -> BankConnectionV1:
    _raise_connection_error(reply.error)
    if reply.connection is None:  # pragma: no cover - depot-gateway antwortet mit Verbindung
        raise BankFailed("Antwort ohne Bankverbindung")
    return reply.connection


class NoDepots(LookupError):
    """D7.6: keine eigenen aktiven Depots fuer die Vorschau."""


@dataclass(frozen=True)
class RenderedDigest:
    subject: str
    html: str


class RemoteDigests:
    """D7.6: Vorschau (portfolio stellt zusammen, notification rendert) und Archiv der
    Depotberichte. Jede Anfrage nennt den Nutzer aus der Sitzung."""

    def __init__(self, bus: Callable[[], RpcCaller | None]) -> None:
        self._bus = bus

    def preview(
        self,
        user_id: int,
        *,
        depot_ids: list[int],
        modules: list[ReportModule],
        period: tuple[datetime, datetime],
        timezone: str,
    ) -> RenderedDigest:
        prepare = DigestPrepareRequestV1(
            user_id=user_id,
            depot_ids=depot_ids,
            modules=modules,
            period_from=period[0],
            period_to=period[1],
        )
        parts = _request(self._bus, DIGESTS_PREPARE, prepare, PortfolioUnavailable)
        if parts.error is not None and parts.error.code == "not_found":
            raise NoDepots(parts.error.message)
        _raise(parts)
        render = DigestRenderRequestV1(
            period_from=period[0],
            period_to=period[1],
            timezone=timezone,
            depots=parts.depots,
            market=parts.market,
            modules=modules,  # F05: nennt einen gewaehlten Baustein, der fehlt
        )
        reply = _request(self._bus, DIGESTS_RENDER, render, NotificationUnavailable)
        _raise(reply)
        assert reply.subject is not None
        assert reply.html is not None
        return RenderedDigest(reply.subject, reply.html)

    def digests(self, user_id: int, *, limit: int) -> list[DigestSummaryV1]:
        request = DigestsRequestV1(user_id=user_id, limit=limit)
        reply = _request(self._bus, DIGESTS_LIST, request, NotificationUnavailable)
        _raise(reply)
        return list(reply.digests)

    def digest(self, user_id: int, digest_id: int) -> DigestDocumentV1 | None:
        request = DigestRequestV1(user_id=user_id, digest_id=digest_id)
        reply = _request(self._bus, DIGESTS_GET, request, NotificationUnavailable)
        _raise(reply)
        return reply.digest
