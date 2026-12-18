"""Request/Reply von portfolio (D3.1): Depots lesen und aendern fuer das web-api; seit D3.2
auch der Datenexport aller eigenen Depots (``portfolio.depots.export``).

Seit D3.5 Datei im eigenen Format: Abgleich (``holdings.import.preview``), Uebernahme
(``holdings.import``) und die Positionen als Datei (``holdings.file``). Im Abgleich sind Notizen
auf ``PREVIEW_NOTE`` Zeichen gekuerzt: 1000 geaenderte Positionen mit langen Notizen vorher und
nachher passten sonst nicht durch NATS (1 MB). Uebernommen wird die volle Notiz. Seit F27 traegt
jede ISIN im Abgleich ihren Anzeigenamen (ebenso gekuerzt), die Hinweise die Namen ihrer
Gegenstaende, auch erledigter Positionen.

Seit D3.4 traegt jedes Depot seine Bewertung (``DepotValuationV1``), ``depots.get`` dazu jede
Position; der Export nicht.

Seit D6.4 die News je Depot (``depots.news``) und die Marke "gelesen bis" (``depots.news.read``).

Seit D9.3b die Verknuepfung mit einem Depotkonto der Bank (``depots.bank_link``); jedes Depot
traegt sie (``bank_link``), der Export alle ihre Zeilen, ein Stand von der Bank seinen Zeitpunkt
(``as_of``). Seit D9.3c mit dem Verrechnungskonto als Kasse; ``depots.cash_accounts`` nennt dem
web-api vor einem Abruf die eingeschalteten Verrechnungskonten einer Verbindung.

Fehler gehen als Antwort zurueck: ``not_found`` (kein Depot dieses Nutzers), ``archived``,
``invalid`` (Eingabe), ``conflict`` mit der neuesten Version (beim Depotkonto ohne Version: es
haengt schon an einem anderen Depot). Ein unerwarteter Fehler wird beim Transport zu
``internal`` (``va_platform.nats.answer_request``).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import asdict
from typing import TYPE_CHECKING, Any

from va_contracts.portfolio import (
    BankImportV1,
    BankLinkEntryV1,
    CashLineV1,
    ComparisonCandidateV1,
    DepotAnalysisV1,
    DepotBankLinkV1,
    DepotComparisonV1,
    DepotExportV1,
    DepotHintsV1,
    DepotNewsItemV1,
    DepotNewsLinkV1,
    DepotNewsV1,
    DepotSettingsV1,
    DepotV1,
    DepotValuationV1,
    HintAckV1,
    HintParamsV1,
    HintParamsVersionV1,
    HintRuleV1,
    HintV1,
    HistoryEntryV1,
    HoldingLineV1,
    HoldingsV1,
    ImportEntryV1,
    ImportPreviewV1,
    NewsReadMarkerV1,
    PositionScoreV1,
    PositionValueV1,
    RejectedRowV1,
    SecurityNewsV1,
    TargetAllocationV1,
    TargetVersionV1,
)
from va_contracts.rpc.v1 import (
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
    DIGESTS_PREPARE,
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
    SECURITY_NEWS,
    TARGET_SAVE,
    BankImportsReplyV1,
    CashAccountsReplyV1,
    DepotAnalysisReplyV1,
    DepotComparisonReplyV1,
    DepotExportReplyV1,
    DepotHintsReplyV1,
    DepotListReplyV1,
    DepotNewsReplyV1,
    DepotReplyV1,
    DepotSettingsReplyV1,
    DigestPrepareReplyV1,
    DigestPrepareRequestV1,
    HintCatalogReplyV1,
    HistoryReplyV1,
    HoldingsFileReplyV1,
    HoldingsReplyV1,
    ImportPreviewReplyV1,
    NewsReadReplyV1,
    RpcErrorV1,
    SecurityNewsReplyV1,
)

from ..application.depots import ArchivedDepot, DepotNotFound
from ..application.digest import DigestBuilder, NoDepots
from ..domain.depots import (
    AccountLinked,
    BankLink,
    CashLine,
    DepotError,
    HoldingLine,
    VersionConflict,
)
from ..domain.hints import HINT_CATALOG, NOT_EVALUATED, subject_isins
from ..domain.holdings_file import RejectedRow
from ..domain.statement import Statement, StatementRow

if TYPE_CHECKING:
    from va_contracts.bank import HoldingsStatementV1
    from va_contracts.rpc.v1 import (
        BankImportsRequestV1,
        BankLinkRequestV1,
        CashAccountsRequestV1,
        ComparisonRequestV1,
        DepotCreateRequestV1,
        DepotExportRequestV1,
        DepotListRequestV1,
        DepotNewsRequestV1,
        DepotRefRequestV1,
        DepotUpdateRequestV1,
        HintAckRequestV1,
        HintCatalogRequestV1,
        HintParamsSaveRequestV1,
        HoldingsFileRequestV1,
        HoldingsGetRequestV1,
        HoldingsImportRequestV1,
        HoldingsSaveRequestV1,
        NewsReadRequestV1,
        RpcReplyV1,
        RpcSpec,
        SecurityNewsRequestV1,
        StatementImportRequestV1,
        StatementPreviewRequestV1,
        TargetSaveRequestV1,
    )

    from ..application.depots import (
        Comparison,
        DepotService,
        DepotSummary,
        HistoryEntry,
        ImportPreview,
    )
    from ..domain.depots import BankImport, Snapshot
    from ..domain.hints import SettingsHistory, StoredRun, StoredSettings
    from ..domain.news import DepotNews, DepotNewsItem
    from ..domain.valuation import DepotValue, PositionValue, Score


def _position(position: PositionValue) -> PositionValueV1:
    line, security, quote = position.line, position.security, position.quote
    return PositionValueV1(
        isin=line.isin,
        name=position.name,  # F27: wie im Ranking, sonst die Stammdaten
        asset_class=security.asset_class if security else None,  # type: ignore[arg-type]
        pending=position.pending,
        quantity=line.quantity,
        unit=line.unit,
        price=quote.close if quote else None,
        price_currency=quote.currency if quote else None,
        price_date=quote.trade_date if quote else None,
        price_source=quote.source if quote else None,
        percent_of_par=quote.percent_of_par if quote else False,
        fx_rate=position.fx_rate,
        value_eur=position.value_eur,
        cost_basis_eur=line.cost_basis_eur,
        difference_eur=position.difference_eur,
        missing=position.missing,
        score=_score(position.score),
        note=line.note,  # F13: auch in der Positionsansicht
    )


def _score(score: Score | None) -> PositionScoreV1 | None:
    """D4.2: die Scores der Position, ohne Bewertungslauf ``None``."""
    if score is None:
        return None
    return PositionScoreV1(
        scoring_run_id=score.scoring_run_id,
        as_of=score.as_of,
        symbol=score.symbol,
        reference=score.reference,  # type: ignore[arg-type]
        rank=score.rank,
        value_score=score.value_score,
        quality_score=score.quality_score,
        composite_score=score.composite_score,
        composite_percentile=score.composite_percentile,
        value_trap_flag=score.value_trap_flag,
        value_trap_reason=score.value_trap_reason,  # type: ignore[arg-type]
        industry_rule=score.industry_rule,
        reason=score.reason,  # type: ignore[arg-type]
    )


def _hints(
    run: StoredRun | None,
    acknowledged: set[str] | None = None,
    *,
    candidates: bool = False,
    names: Mapping[str, str] | None = None,
) -> DepotHintsV1:
    """D5.2: ein Lauf mit seinen Hinweisen, die Texte aus dem Katalog; seit D5.3 mit den noch
    zur Kenntnis genommenen, seit F27 mit den Namen der Wertpapiere."""
    acknowledged = acknowledged or set()
    if run is None:
        return DepotHintsV1(candidates=candidates)
    hints = []
    for tracked in run.hints:
        hint, entry = tracked.hint, HINT_CATALOG[tracked.hint.rule]
        hints.append(
            HintV1(
                key=hint.key,
                rule=hint.rule,  # type: ignore[arg-type]
                subject=hint.subject,
                severity=hint.severity,
                status=tracked.status,
                measured=hint.measured,
                threshold=hint.threshold,
                as_of=hint.as_of,
                group=entry.group,
                title=entry.title,
                reason=entry.reason,
                approach=entry.approach,
                acknowledged=hint.key in acknowledged,
            )
        )
    return DepotHintsV1(
        analysis_run_id=run.id,
        computed_at=run.computed_at,
        version=run.version,
        hints=hints,
        candidates=candidates,
        names=dict(names or {}),
    )


def _comparison(comparison: Comparison) -> DepotComparisonV1:
    """D5.5: Pruefkandidaten mit den Werten des Rankings; Name, sonst fehlt er."""
    return DepotComparisonV1(
        isin=comparison.isin,
        enabled=comparison.enabled,
        sector=comparison.sector,
        scoring_run_id=comparison.scoring_run_id,
        as_of=comparison.as_of,
        candidates=[
            ComparisonCandidateV1(
                isin=score.isin,
                symbol=score.symbol,
                name=score.name,
                rank=score.rank,
                composite_score=score.composite_score or 0.0,
                composite_percentile=score.composite_percentile,
                value_score=score.value_score,
                quality_score=score.quality_score,
            )
            for score in comparison.candidates
        ],
    )


def _catalog() -> list[HintRuleV1]:
    """D5.4: der Katalog in seiner Reihenfolge, mit dem Vermerk, was noch nicht gerechnet wird."""
    return [
        HintRuleV1(
            rule=rule.id,  # type: ignore[arg-type]  # ein Test haelt Katalog und HintRuleId gleich
            group=rule.group,
            title=rule.title,
            reason=rule.reason,
            approach=rule.approach,
            available=rule.id not in NOT_EVALUATED,
        )
        for rule in HINT_CATALOG.values()
    ]


def _settings(settings: StoredSettings) -> DepotSettingsV1:
    """D5.3: gespeicherte Schwellen und Ziele; ein spaeter neues Feld bekommt den Standardwert."""
    return DepotSettingsV1(
        hint_params=HintParamsV1.model_validate(settings.hint_params),
        hint_params_version=settings.hint_params_version,
        target=TargetAllocationV1.model_validate({"shares": dict(settings.target)}),
        target_version=settings.target_version,
    )


def _export(
    summary: DepotSummary, snapshots: list[Snapshot], history: SettingsHistory
) -> DepotExportV1:
    """Ein Depot im Datenexport: Depotstaende, seit D5.3 Schwellen, Ziele und Kenntnisnahmen, seit
    D6.4 die Marken "gelesen bis"."""
    return DepotExportV1(
        depot=_depot(summary),
        versions=[_holdings(s) for s in snapshots],
        hint_params=[
            HintParamsVersionV1(
                version=v.version,
                params=HintParamsV1.model_validate(v.values),
                created_at=v.created_at,
            )
            for v in history.hint_params
        ],
        targets=[
            TargetVersionV1(
                version=v.version,
                target=TargetAllocationV1.model_validate({"shares": dict(v.values)}),
                created_at=v.created_at,
            )
            for v in history.targets
        ],
        acks=[
            HintAckV1(key=a.key, measured=a.measured, severity=a.severity, at=a.at)
            for a in history.acks
        ],
        news_read=[NewsReadMarkerV1(read_until=m.read_until, at=m.at) for m in history.news_read],
        bank_links=[
            BankLinkEntryV1(
                connection_id=link.connection_id,
                account_id=link.account_id,
                cash_account_id=link.cash_account_id,
                at=link.at,
            )
            for link in history.bank_links
        ],
        bank_imports=[_bank_import(item) for item in history.bank_imports],
    )


def _bank_import(item: BankImport) -> BankImportV1:
    """D9.6: ein Ergebnis eines Abrufs; Gruende und Meldung nur an den Besitzer."""
    return BankImportV1(
        sync_id=item.sync_id,
        fetched_at=item.fetched_at,
        created_at=item.created_at,
        outcome=item.outcome,
        version=item.version,
        rejected=[RejectedRowV1(line=r.line, reason=r.reason) for r in item.rejected],
        rejected_total=item.rejected_total,
        warnings=list(item.warnings),
        message=item.message,
    )


def _news(news: DepotNews) -> DepotNewsV1:
    """D6.4: die News eines Depots; Arten und Herkunft sind dieselben wie im Contract."""
    return DepotNewsV1(depot_id=news.depot_id, read_until=news.read_until, items=_items(news.items))


def _items(items: list[DepotNewsItem]) -> list[DepotNewsItemV1]:
    return [
        DepotNewsItemV1(
            news_id=item.news_id,
            title=item.title,
            url=item.url,
            source=item.source,
            published_at=item.published_at,
            kind=item.kind,  # type: ignore[arg-type]
            language=item.language,
            snippet=item.snippet,
            received_at=item.received_at,
            new=item.new,
            links=[
                DepotNewsLinkV1(
                    isin=link.isin,
                    matched_by=link.matched_by,  # type: ignore[arg-type]
                    relevance=link.relevance,  # type: ignore[arg-type]
                    confidence=link.confidence,
                )
                for link in item.links
            ],
        )
        for item in items
    ]


def _valuation(value: DepotValue, *, positions: bool) -> DepotValuationV1:
    return DepotValuationV1(
        value_eur=value.value_eur,
        positions_eur=value.positions_eur,
        cash_eur=value.cash_eur,
        complete=value.complete,
        unvalued=value.unvalued,
        pending=value.pending,
        cost_basis_eur=value.cost_basis_eur,
        difference_eur=value.difference_eur,
        price_date=value.price_date,
        positions=[_position(p) for p in value.positions] if positions else [],
    )


def _depot(summary: DepotSummary, *, positions: bool = False) -> DepotV1:
    depot = summary.depot
    valuation = summary.valuation
    return DepotV1(
        id=depot.id,
        kind=depot.kind,
        name=depot.name,
        description=depot.description,
        status=depot.status,
        created_at=depot.created_at,
        version=summary.version,
        positions=summary.positions,
        valuation=None if valuation is None else _valuation(valuation, positions=positions),
        bank_link=_bank_link(summary.bank_link),
    )


def _bank_link(link: BankLink | None) -> DepotBankLinkV1 | None:
    if link is None or link.connection_id is None or link.account_id is None:
        return None
    return DepotBankLinkV1(
        connection_id=link.connection_id,
        account_id=link.account_id,
        cash_account_id=link.cash_account_id,
        linked_at=link.at,
    )


PREVIEW_NOTE = 120


def _short(text: str | None, limit: int | None) -> str | None:
    """Ein Text hoechstens ``limit`` Zeichen lang, gekuerzt mit "…" (Abgleich: passt durch NATS)."""
    if text is None or limit is None or len(text) <= limit:
        return text
    return text[: limit - 1] + "\u2026"


def _line(line: HoldingLine, *, note_limit: int | None = None) -> HoldingLineV1:
    note = _short(line.note, note_limit)
    return HoldingLineV1(
        isin=line.isin,
        quantity=line.quantity,
        unit=line.unit,
        cost_basis_eur=line.cost_basis_eur,
        note=note,
    )


def _preview(preview: ImportPreview) -> ImportPreviewV1:
    return ImportPreviewV1(
        base_version=preview.base_version,
        entries=[
            ImportEntryV1(
                isin=e.isin,
                status=e.status,
                before=None if e.before is None else _line(e.before, note_limit=PREVIEW_NOTE),
                after=None if e.after is None else _line(e.after, note_limit=PREVIEW_NOTE),
                pending=e.after is not None and e.isin in preview.pending,
                name=_short(preview.names.get(e.isin), PREVIEW_NOTE),
            )
            for e in preview.entries
        ],
        rejected=[RejectedRowV1(line=r.line, reason=r.reason) for r in preview.rejected],
        as_of=preview.as_of,
        warnings=list(preview.warnings),
    )


def _statement(request: StatementPreviewRequestV1) -> Statement:
    """D8.4: der normierte Bestand einer Datei; die Kasse kennt portfolio nur als Anzahl der
    Konten."""
    return to_statement(request.statement, cash_accounts=request.cash_accounts)


def to_statement(statement: HoldingsStatementV1, *, cash_accounts: int = 0) -> Statement:
    """Der normierte Bestand (D8.4 aus einer Datei, D9.3b aus einem Abruf) als Eingabe des
    Anwendungsfalls; ohne Zeile der Quelle zaehlt die Position in der Liste."""
    return Statement(
        rows=tuple(
            StatementRow(
                line=h.line or n,
                isin=h.isin,
                quantity=h.quantity,
                unit=h.unit,
                price=h.price,
                cost_basis=h.cost_basis,
                cost_currency=h.cost_basis_currency,
            )
            for n, h in enumerate(statement.holdings, start=1)
        ),
        rejected=tuple(RejectedRow(r.line, r.reason) for r in statement.rejected),
        warnings=tuple(statement.warnings),
        as_of=statement.as_of,
        bond_nominal_per_piece=statement.bond_nominal_per_piece,
        cash=cash_accounts + len(statement.cash),
    )


def _holdings(snapshot: Snapshot) -> HoldingsV1:
    return HoldingsV1(
        depot_id=snapshot.depot_id,
        version=snapshot.version,
        source=snapshot.source,
        created_at=snapshot.created_at,
        created_by=snapshot.created_by,
        lines=[_line(line) for line in snapshot.lines],
        cash=[CashLineV1(currency="EUR", amount=c.amount) for c in snapshot.cash],
        as_of=snapshot.as_of,
    )


def _entry(entry: HistoryEntry) -> HistoryEntryV1:
    return HistoryEntryV1(
        version=entry.version,
        source=entry.source,
        created_at=entry.created_at,
        created_by=entry.created_by,
        positions=entry.positions,
        added=entry.diff.added,
        changed=entry.diff.changed,
        removed=entry.diff.removed,
    )


def _guarded[R: RpcReplyV1](reply: type[R], work: Callable[[], R]) -> R:
    """Die erwartbaren Fehler des Anwendungsfalls als Antwort."""
    try:
        return work()
    except DepotNotFound as e:
        return reply(error=RpcErrorV1(code="not_found", message=str(e)))
    except ArchivedDepot as e:
        return reply(error=RpcErrorV1(code="archived", message=str(e)))
    except VersionConflict as e:
        return reply(error=RpcErrorV1(code="conflict", message=str(e), newest=e.newest))
    except AccountLinked as e:  # D9.3b: ohne Version
        return reply(error=RpcErrorV1(code="conflict", message=str(e)))
    except DepotError as e:
        return reply(error=RpcErrorV1(code="invalid", message=str(e)))


def handlers(
    service: DepotService, *, digests: DigestBuilder | None = None
) -> dict[RpcSpec[Any, Any], Callable[[Any], RpcReplyV1]]:
    """``digests`` (D7.6): die Bausteine fuer die Vorschau eines Berichts; ohne kein RPC dafuer."""

    def list_depots(request: DepotListRequestV1) -> DepotListReplyV1:
        summaries = service.list(request.user_id, include_archived=request.include_archived)
        return DepotListReplyV1(depots=[_depot(s) for s in summaries])

    def create(request: DepotCreateRequestV1) -> DepotReplyV1:
        return _guarded(
            DepotReplyV1,
            lambda: DepotReplyV1(
                depot=_depot(
                    service.create(request.user_id, request.kind, request.name, request.description)
                )
            ),
        )

    def analysis(request: DepotRefRequestV1) -> DepotAnalysisReplyV1:
        def work() -> DepotAnalysisReplyV1:
            result = service.analysis(request.user_id, request.depot_id)
            return DepotAnalysisReplyV1(
                analysis=None if result is None else DepotAnalysisV1.model_validate(asdict(result))
            )

        return _guarded(DepotAnalysisReplyV1, work)

    def news(request: DepotNewsRequestV1) -> DepotNewsReplyV1:
        def work() -> DepotNewsReplyV1:
            result = service.news(
                request.user_id,
                request.depot_id,
                isin=None if request.isin is None else str(request.isin),
                kinds=list(request.kinds),
                since=request.since,
                limit=request.limit,
            )
            return DepotNewsReplyV1(news=None if result is None else _news(result))

        return _guarded(DepotNewsReplyV1, work)

    def security_news(request: SecurityNewsRequestV1) -> SecurityNewsReplyV1:
        def work() -> SecurityNewsReplyV1:
            result = service.security_news(
                request.user_id,
                str(request.isin),
                kinds=list(request.kinds),
                since=request.since,
                limit=request.limit,
            )
            if result is None:
                return SecurityNewsReplyV1()
            return SecurityNewsReplyV1(
                news=SecurityNewsV1(
                    isin=result.isin, read_until=result.read_until, items=_items(result.items)
                )
            )

        return _guarded(SecurityNewsReplyV1, work)

    def read(request: NewsReadRequestV1) -> NewsReadReplyV1:
        return _guarded(
            NewsReadReplyV1,
            lambda: NewsReadReplyV1(
                read_until=service.mark_read(request.user_id, request.depot_id, request.read_until)
            ),
        )

    def catalog(request: HintCatalogRequestV1) -> HintCatalogReplyV1:
        del request
        return HintCatalogReplyV1(rules=_catalog())

    def with_acks(depot_id: int, run: StoredRun | None) -> DepotHintsReplyV1:
        acknowledged = service.acknowledged(depot_id, run) if run is not None else set()
        enabled = service.candidates_enabled(depot_id)
        # F27: Namen auch fuer erledigte Positionen, die nicht mehr im Depot stehen
        isins = (
            isin
            for tracked in (run.hints if run else ())
            for isin in subject_isins(tracked.hint.subject)
        )
        return DepotHintsReplyV1(
            hints=_hints(run, acknowledged, candidates=enabled, names=service.names(isins))
        )

    def comparison(request: ComparisonRequestV1) -> DepotComparisonReplyV1:
        def work() -> DepotComparisonReplyV1:
            result = service.comparison(request.user_id, request.depot_id, request.isin)
            return DepotComparisonReplyV1(
                comparison=None if result is None else _comparison(result)
            )

        return _guarded(DepotComparisonReplyV1, work)

    def hints(request: DepotRefRequestV1) -> DepotHintsReplyV1:
        return _guarded(
            DepotHintsReplyV1,
            lambda: with_acks(request.depot_id, service.hints(request.user_id, request.depot_id)),
        )

    def acknowledge(request: HintAckRequestV1) -> DepotHintsReplyV1:
        return _guarded(
            DepotHintsReplyV1,
            lambda: with_acks(
                request.depot_id,
                service.acknowledge(request.user_id, request.depot_id, request.key),
            ),
        )

    def settings(request: DepotRefRequestV1) -> DepotSettingsReplyV1:
        return _guarded(
            DepotSettingsReplyV1,
            lambda: DepotSettingsReplyV1(
                settings=_settings(service.settings(request.user_id, request.depot_id))
            ),
        )

    def save_params(request: HintParamsSaveRequestV1) -> DepotSettingsReplyV1:
        return _guarded(
            DepotSettingsReplyV1,
            lambda: DepotSettingsReplyV1(
                settings=_settings(
                    service.save_hint_params(
                        request.user_id, request.depot_id, request.base_version, request.params
                    )
                )
            ),
        )

    def save_target(request: TargetSaveRequestV1) -> DepotSettingsReplyV1:
        return _guarded(
            DepotSettingsReplyV1,
            lambda: DepotSettingsReplyV1(
                settings=_settings(
                    service.save_target(
                        request.user_id, request.depot_id, request.base_version, request.target
                    )
                )
            ),
        )

    def get(request: DepotRefRequestV1) -> DepotReplyV1:
        return _guarded(
            DepotReplyV1,
            lambda: DepotReplyV1(
                depot=_depot(service.get(request.user_id, request.depot_id), positions=True)
            ),
        )

    def update(request: DepotUpdateRequestV1) -> DepotReplyV1:
        return _guarded(
            DepotReplyV1,
            lambda: DepotReplyV1(
                depot=_depot(
                    service.update(
                        request.user_id, request.depot_id, request.name, request.description
                    )
                )
            ),
        )

    def bank_link(request: BankLinkRequestV1) -> DepotReplyV1:
        return _guarded(
            DepotReplyV1,
            lambda: DepotReplyV1(
                depot=_depot(
                    service.link_bank(
                        request.user_id,
                        request.depot_id,
                        connection_id=request.connection_id,
                        account_id=request.account_id,
                        cash_account_id=request.cash_account_id,
                    )
                )
            ),
        )

    def cash_accounts(request: CashAccountsRequestV1) -> CashAccountsReplyV1:
        return _guarded(
            CashAccountsReplyV1,
            lambda: CashAccountsReplyV1(
                account_ids=service.cash_accounts(request.user_id, request.connection_id)
            ),
        )

    def archive(request: DepotRefRequestV1) -> DepotReplyV1:
        return _guarded(
            DepotReplyV1,
            lambda: DepotReplyV1(depot=_depot(service.archive(request.user_id, request.depot_id))),
        )

    def restore(request: DepotRefRequestV1) -> DepotReplyV1:
        return _guarded(
            DepotReplyV1,
            lambda: DepotReplyV1(depot=_depot(service.restore(request.user_id, request.depot_id))),
        )

    def holdings(request: HoldingsGetRequestV1) -> HoldingsReplyV1:
        return _guarded(
            HoldingsReplyV1,
            lambda: HoldingsReplyV1(
                holdings=_holdings(
                    service.holdings(request.user_id, request.depot_id, request.version)
                )
            ),
        )

    def save(request: HoldingsSaveRequestV1) -> HoldingsReplyV1:
        lines = [
            HoldingLine(line.isin, line.quantity, line.unit, line.cost_basis_eur, line.note)
            for line in request.lines
        ]
        cash = [CashLine(c.amount, c.currency) for c in request.cash]
        return _guarded(
            HoldingsReplyV1,
            lambda: HoldingsReplyV1(
                holdings=_holdings(
                    service.save(
                        request.user_id,
                        request.depot_id,
                        request.base_version,
                        lines,
                        cash,
                        source=request.source,
                    )
                )
            ),
        )

    def export(request: DepotExportRequestV1) -> DepotExportReplyV1:
        return DepotExportReplyV1(
            depots=[
                _export(summary, snapshots, history)
                for summary, snapshots, history in service.export(request.user_id)
            ]
        )

    def import_preview(request: HoldingsFileRequestV1) -> ImportPreviewReplyV1:
        return _guarded(
            ImportPreviewReplyV1,
            lambda: ImportPreviewReplyV1(
                preview=_preview(
                    service.preview_import(request.user_id, request.depot_id, request.content)
                )
            ),
        )

    def import_file(request: HoldingsImportRequestV1) -> HoldingsReplyV1:
        return _guarded(
            HoldingsReplyV1,
            lambda: HoldingsReplyV1(
                holdings=_holdings(
                    service.import_file(
                        request.user_id, request.depot_id, request.base_version, request.content
                    )
                )
            ),
        )

    def statement_preview(request: StatementPreviewRequestV1) -> ImportPreviewReplyV1:
        return _guarded(
            ImportPreviewReplyV1,
            lambda: ImportPreviewReplyV1(
                preview=_preview(
                    service.preview_statement(
                        request.user_id, request.depot_id, _statement(request)
                    )
                )
            ),
        )

    def statement_import(request: StatementImportRequestV1) -> HoldingsReplyV1:
        return _guarded(
            HoldingsReplyV1,
            lambda: HoldingsReplyV1(
                holdings=_holdings(
                    service.import_statement(
                        request.user_id,
                        request.depot_id,
                        request.base_version,
                        _statement(request),
                        file_sha256=request.file_sha256,
                    )
                )
            ),
        )

    def holdings_file(request: HoldingsGetRequestV1) -> HoldingsFileReplyV1:
        def work() -> HoldingsFileReplyV1:
            filename, content = service.export_file(
                request.user_id, request.depot_id, request.version
            )
            return HoldingsFileReplyV1(filename=filename, content=content)

        return _guarded(HoldingsFileReplyV1, work)

    def history(request: DepotRefRequestV1) -> HistoryReplyV1:
        return _guarded(
            HistoryReplyV1,
            lambda: HistoryReplyV1(
                entries=[_entry(e) for e in service.history(request.user_id, request.depot_id)]
            ),
        )

    def bank_imports(request: BankImportsRequestV1) -> BankImportsReplyV1:
        return _guarded(
            BankImportsReplyV1,
            lambda: BankImportsReplyV1(
                imports=[
                    _bank_import(item)
                    for item in service.bank_imports(
                        request.user_id,
                        request.depot_id,
                        sync_id=request.sync_id,
                        limit=request.limit,
                    )
                ]
            ),
        )

    def prepare(request: DigestPrepareRequestV1) -> DigestPrepareReplyV1:
        assert digests is not None
        try:
            depots, market = digests.parts(request)
        except NoDepots as e:
            return DigestPrepareReplyV1(error=RpcErrorV1(code="not_found", message=str(e)))
        return DigestPrepareReplyV1(depots=depots, market=market)

    found: dict[RpcSpec[Any, Any], Callable[[Any], RpcReplyV1]] = (
        {} if digests is None else {DIGESTS_PREPARE: prepare}
    )
    return found | {
        DEPOTS_LIST: list_depots,
        DEPOTS_CREATE: create,
        DEPOTS_GET: get,
        DEPOTS_UPDATE: update,
        DEPOTS_ARCHIVE: archive,
        DEPOTS_RESTORE: restore,
        DEPOTS_BANK_LINK: bank_link,
        DEPOTS_CASH_ACCOUNTS: cash_accounts,
        DEPOTS_BANK_IMPORTS: bank_imports,
        HOLDINGS_GET: holdings,
        HOLDINGS_SAVE: save,
        HOLDINGS_HISTORY: history,
        DEPOTS_EXPORT: export,
        HOLDINGS_IMPORT_PREVIEW: import_preview,
        HOLDINGS_IMPORT: import_file,
        HOLDINGS_FILE: holdings_file,
        HOLDINGS_STATEMENT_PREVIEW: statement_preview,
        HOLDINGS_STATEMENT_IMPORT: statement_import,
        DEPOTS_ANALYSIS: analysis,
        DEPOTS_HINTS: hints,
        DEPOTS_SETTINGS: settings,
        HINT_PARAMS_SAVE: save_params,
        TARGET_SAVE: save_target,
        HINT_ACK: acknowledge,
        HINTS_CATALOG: catalog,
        DEPOTS_COMPARISON: comparison,
        DEPOTS_NEWS: news,
        NEWS_READ: read,
        SECURITY_NEWS: security_news,
    }
