"""Request/Reply von notification (P4.9, beim Besitzer seit P5.1a): Report und CSV lesen.

Liest das Schema ``reporting``, seit D7.5 auch ``digest`` (Archiv der Depotberichte, je Nutzer:
ein fremder Bericht ist wie ein unbekannter). Nicht gefunden ist eine leere Antwort; das web-api
macht daraus 404.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from va_contracts.rpc.v1 import (
    DIGESTS_GET,
    DIGESTS_LIST,
    DIGESTS_RENDER,
    REPORT_CSV,
    REPORT_GET,
    DigestDocumentV1,
    DigestRenderReplyV1,
    DigestRenderRequestV1,
    DigestReplyV1,
    DigestRequestV1,
    DigestsReplyV1,
    DigestsRequestV1,
    DigestSummaryV1,
    ReportCsvReplyV1,
    ReportReplyV1,
    ReportRequestV1,
    ReportV1,
)
from va_platform.db import session_scope

from ..adapters.postgres import ReportingRepository
from ..adapters.postgres.digest_store import PostgresDigestStore
from ..domain.digest import render_parts

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy import Engine

    from va_contracts.rpc.v1 import RpcReplyV1, RpcSpec

    from ..application.ports import DigestRecord


def _utcnow() -> datetime:
    return datetime.now(UTC)


def handlers(
    engine: Engine, *, version: str = "", clock: Callable[[], datetime] = _utcnow
) -> dict[RpcSpec[Any, Any], Callable[[Any], RpcReplyV1]]:
    """``version`` und ``clock`` (D7.6): Footer und Zeitpunkt der Vorschau eines Berichts."""

    def report(request: ReportRequestV1) -> ReportReplyV1:
        with session_scope(engine) as s:
            found = ReportingRepository(s).get_report(request.report_id)
            if found is None:
                return ReportReplyV1()
            return ReportReplyV1(
                report=ReportV1(
                    id=found.id,
                    run_id=found.run_id,
                    scoring_run_id=found.scoring_run_id,
                    subject=found.subject,
                    generated_at=found.generated_at,
                    csv_filename=found.csv_filename,
                    html=found.html,
                )
            )

    def report_csv(request: ReportRequestV1) -> ReportCsvReplyV1:
        with session_scope(engine) as s:
            found = ReportingRepository(s).get_report(request.report_id)
            if found is None:
                return ReportCsvReplyV1()
            return ReportCsvReplyV1(filename=found.csv_filename, content=bytes(found.csv_bytes))

    digests = PostgresDigestStore(engine)

    def summary(record: DigestRecord) -> dict[str, Any]:
        return {
            "id": record.id,
            "subscription_id": record.subscription_id,
            "slot_id": record.slot_id,
            "period_from": record.period_from,
            "period_to": record.period_to,
            "subject": record.subject,
            "created_at": record.created_at,
            "delivered": record.delivered,
        }

    def digest_list(request: DigestsRequestV1) -> DigestsReplyV1:
        found = digests.digests(request.user_id, limit=request.limit)
        return DigestsReplyV1(digests=[DigestSummaryV1(**summary(r)) for r in found])

    def digest_get(request: DigestRequestV1) -> DigestReplyV1:
        found = digests.digest(request.digest_id)
        if found is None or found.user_id != request.user_id or found.html is None:
            return DigestReplyV1()
        return DigestReplyV1(
            digest=DigestDocumentV1(
                **summary(found), html=found.html, csv_filename=found.csv_filename
            )
        )

    def digest_render(request: DigestRenderRequestV1) -> DigestRenderReplyV1:
        mail = render_parts(
            period_from=request.period_from,
            period_to=request.period_to,
            timezone=request.timezone,
            depots=request.depots,
            market=request.market,
            now=clock(),
            version=version,
            modules=request.modules,
        )
        return DigestRenderReplyV1(subject=mail.subject, html=mail.html)

    return {
        DIGESTS_RENDER: digest_render,
        REPORT_GET: report,
        REPORT_CSV: report_csv,
        DIGESTS_LIST: digest_list,
        DIGESTS_GET: digest_get,
    }
