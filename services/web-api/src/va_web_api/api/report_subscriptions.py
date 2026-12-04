"""``/report-subscriptions``: Abos der Depotberichte (D7.2, docs/architecture/depot/berichte.md).

- Nur mit echter Sitzung, wie die Depots (``depot_owner``): ein Abo gehoert einer Person.
- Ein fremdes oder unbekanntes Abo ist 404. Ohne Datenbank fuer ``identity`` 503.
- Aendern ist optimistisch: ``If-Match`` nennt die Version, auf der die Aenderung beruht (aus dem
  ``ETag``); ist sie nicht mehr die neueste 409, ohne ``If-Match`` 428.
- Depots: nur eigene (portfolio nennt sie), leer heisst alle eigenen zusammen. Ohne portfolio 503,
  sobald Depots genannt sind.
- Aktiv nur mit Mail-Adresse am Konto (409), ein beendetes Abo aendert sich nicht mehr (409).
- Seit D7.6 ``…/preview`` (der Bericht bis jetzt, ohne Versand; ohne eigene aktive Depots 409)
  und ``…/send-now`` (ein Slot der Art ``manual``: ohne aktives Abo mit Adresse 409, ein zweiter
  in derselben Minute 429; die Anfrage geht gleich nach der Antwort aus der Outbox). Ohne
  Scheduler, portfolio oder notification 503.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Request, Response

from ..identity.service import User
from ..models import ReportPreview, ReportSendNow, ReportSubscription, SaveReportSubscription
from ..ports import PortfolioUnavailable
from ..reports.slots import NotActive, ReportScheduler, TooSoon
from ..reports.subscriptions import (
    InvalidSubscription,
    NoRecipient,
    ReportSubscriptions,
    Subscription,
    SubscriptionConflict,
    SubscriptionEnded,
    SubscriptionNotFound,
    SubscriptionSettings,
)
from ..rpc import NoDepots
from .account import publish_identity_outbox
from .auth import DepotOwner
from .deps import NOT_FOUND, etag, if_match_version, not_found

router = APIRouter(tags=["report-subscriptions"])

UNAVAILABLE: dict[int | str, dict[str, Any]] = {
    503: {"description": "Abos nicht verfuegbar (identity oder portfolio fehlt)"}
}
CHANGE: dict[int | str, dict[str, Any]] = {
    409: {"description": "Abo beendet, Version nicht mehr die neueste oder ohne Mail-Adresse"},
    422: {"description": "Eingabe passt nicht (fremdes Depot, Starttag zu weit voraus)"},
}
PRECONDITION: dict[int | str, dict[str, Any]] = {428: {"description": "If-Match fehlt"}}


def _service(request: Request) -> ReportSubscriptions:
    service = getattr(request.app.state, "report_subscriptions", None)
    if service is None:
        raise HTTPException(status_code=503, detail="Berichte sind nicht eingerichtet")
    return service


Service = Annotated[ReportSubscriptions, Depends(_service)]


def _own_depots(request: Request, user: User, depot_ids: list[int]) -> set[int] | None:
    """Die eigenen aktiven Depots, nur wenn welche genannt sind (portfolio prueft den Besitz)."""
    if not depot_ids:
        return None
    directory = getattr(request.app.state, "depots", None)
    if directory is None:
        raise PortfolioUnavailable("portfolio")
    return {d.id for d in directory.list(user.id, include_archived=False)}


def _settings(body: SaveReportSubscription) -> SubscriptionSettings:
    return SubscriptionSettings(
        depot_ids=tuple(body.depot_ids),
        schedule=body.schedule,
        modules=tuple(body.modules),
        alerts=body.alerts,
    )


def _out(service: ReportSubscriptions, user: User, sub: Subscription) -> ReportSubscription:
    current = sub.current
    return ReportSubscription(
        id=sub.id,
        version=current.version,
        status=current.status,
        depot_ids=list(current.settings.depot_ids),
        schedule=current.settings.schedule,
        modules=list(current.settings.modules),
        alerts=current.settings.alerts,
        recipient=user.email,
        created_at=sub.created_at,
        changed_at=current.created_at,
        next_due=service.next_due(sub),
    )


def _with_etag(
    service: ReportSubscriptions, user: User, sub: Subscription, response: Response
) -> ReportSubscription:
    response.headers["ETag"] = etag(sub.current.version)
    return _out(service, user, sub)


def _guarded[T](work: Callable[[], T]) -> T:
    try:
        return work()
    except SubscriptionNotFound as e:
        raise not_found("Abo") from e
    except SubscriptionEnded as e:
        raise HTTPException(status_code=409, detail="Das Abo ist beendet") from e
    except SubscriptionConflict as e:
        detail = f"Das Abo ist nicht mehr auf diesem Stand (aktuell: {e.newest})"
        raise HTTPException(status_code=409, detail=detail) from e
    except NoRecipient as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except InvalidSubscription as e:
        raise HTTPException(status_code=422, detail=str(e)) from e


def _scheduler(request: Request) -> ReportScheduler:
    scheduler = getattr(request.app.state, "report_scheduler", None)
    if scheduler is None:
        raise HTTPException(status_code=503, detail="Berichte werden nicht verschickt")
    return scheduler


Scheduler = Annotated[ReportScheduler, Depends(_scheduler)]


@router.get("/report-subscriptions", responses=UNAVAILABLE)
def list_report_subscriptions(user: DepotOwner, service: Service) -> list[ReportSubscription]:
    """Die eigenen Abos, auch pausierte und beendete, aelteste zuerst."""
    return [_out(service, user, sub) for sub in service.list(user)]


@router.post("/report-subscriptions", status_code=201, responses={**UNAVAILABLE, **CHANGE})
def create_report_subscription(
    request: Request,
    user: DepotOwner,
    service: Service,
    body: SaveReportSubscription,
    response: Response,
) -> ReportSubscription:
    """Ein neues aktives Abo (BER-01); Empfaenger ist die Mail-Adresse des Kontos (BER-06)."""
    own = _own_depots(request, user, body.depot_ids)
    sub = _guarded(lambda: service.create(user, _settings(body), own_depots=own))
    return _with_etag(service, user, sub, response)


@router.get("/report-subscriptions/{subscription_id}", responses={**NOT_FOUND, **UNAVAILABLE})
def get_report_subscription(
    user: DepotOwner, service: Service, subscription_id: int, response: Response
) -> ReportSubscription:
    sub = _guarded(lambda: service.get(user, subscription_id))
    return _with_etag(service, user, sub, response)


@router.put(
    "/report-subscriptions/{subscription_id}",
    responses={**NOT_FOUND, **UNAVAILABLE, **CHANGE, **PRECONDITION},
)
def update_report_subscription(
    request: Request,
    user: DepotOwner,
    service: Service,
    subscription_id: int,
    body: SaveReportSubscription,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
) -> ReportSubscription:
    """Neue Einstellungen als neue Version auf die Version aus ``If-Match``; der Status bleibt."""
    base = if_match_version(if_match, missing="die Version des Abos, auf der die Aenderung beruht")
    own = _own_depots(request, user, body.depot_ids)
    sub = _guarded(
        lambda: service.update(user, subscription_id, base, _settings(body), own_depots=own)
    )
    return _with_etag(service, user, sub, response)


@router.post(
    "/report-subscriptions/{subscription_id}/pause",
    responses={**NOT_FOUND, **UNAVAILABLE, **CHANGE},
)
def pause_report_subscription(
    user: DepotOwner, service: Service, subscription_id: int, response: Response
) -> ReportSubscription:
    """Pausieren (BER-09); bis zum Fortsetzen kommt kein Bericht."""
    sub = _guarded(lambda: service.pause(user, subscription_id))
    return _with_etag(service, user, sub, response)


@router.post(
    "/report-subscriptions/{subscription_id}/resume",
    responses={**NOT_FOUND, **UNAVAILABLE, **CHANGE},
)
def resume_report_subscription(
    user: DepotOwner, service: Service, subscription_id: int, response: Response
) -> ReportSubscription:
    """Fortsetzen; braucht die Mail-Adresse am Konto."""
    sub = _guarded(lambda: service.resume(user, subscription_id))
    return _with_etag(service, user, sub, response)


@router.post(
    "/report-subscriptions/{subscription_id}/end",
    responses={**NOT_FOUND, **UNAVAILABLE},
)
def end_report_subscription(
    user: DepotOwner, service: Service, subscription_id: int, response: Response
) -> ReportSubscription:
    """Beenden: inaktiv, nicht geloescht; danach aendert sich das Abo nicht mehr."""
    sub = _guarded(lambda: service.end(user, subscription_id))
    return _with_etag(service, user, sub, response)


@router.post(
    "/report-subscriptions/{subscription_id}/preview",
    responses={
        **NOT_FOUND,
        **UNAVAILABLE,
        409: {"description": "Keine eigenen aktiven Depots"},
    },
)
def preview_report(
    request: Request,
    user: DepotOwner,
    service: Service,
    scheduler: Scheduler,
    subscription_id: int,
) -> ReportPreview:
    """D7.6 (BER-07): der Bericht des Abos bis jetzt, wie die Mail, ohne Versand."""
    sub = _guarded(lambda: service.get(user, subscription_id))
    digests = getattr(request.app.state, "digests", None)
    if digests is None:
        raise HTTPException(status_code=503, detail="Berichte sind nicht eingerichtet")
    settings = sub.current.settings
    period = scheduler.period(sub.id, settings.schedule)
    try:
        mail = digests.preview(
            user.id,
            depot_ids=list(settings.depot_ids),
            modules=list(settings.modules),
            period=period,
            timezone=settings.schedule.timezone,
        )
    except NoDepots as e:
        raise HTTPException(status_code=409, detail="Keine eigenen aktiven Depots") from e
    return ReportPreview(
        subject=mail.subject, html=mail.html, period_from=period[0], period_to=period[1]
    )


@router.post(
    "/report-subscriptions/{subscription_id}/send-now",
    status_code=202,
    responses={
        **NOT_FOUND,
        **UNAVAILABLE,
        409: {"description": "Abo nicht aktiv oder Konto ohne Mail-Adresse"},
        429: {"description": "In dieser Minute schon angefordert"},
    },
)
def send_report_now(
    request: Request,
    background: BackgroundTasks,
    user: DepotOwner,
    service: Service,
    scheduler: Scheduler,
    subscription_id: int,
) -> ReportSendNow:
    """D7.6 (BER-07): den Bericht jetzt anfordern; die Mail folgt wie zu einem Termin. Die
    Anfrage geht nach der Antwort gleich aus der Outbox (D7.6b), nicht erst mit dem Takt."""
    sub = _guarded(lambda: service.get(user, subscription_id))
    try:
        slot = scheduler.request_now(sub.id)
    except NotActive as e:
        detail = "Das Abo ist nicht aktiv oder das Konto hat keine Mail-Adresse"
        raise HTTPException(status_code=409, detail=detail) from e
    except TooSoon as e:
        detail = "Höchstens einmal je Minute"
        raise HTTPException(status_code=429, detail=detail) from e
    background.add_task(publish_identity_outbox, request.app)
    return ReportSendNow(
        slot_id=slot.id,
        due_at=slot.due_at,
        period_from=slot.period_from,
        period_to=slot.period_to,
    )
