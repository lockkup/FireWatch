from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from app.api.deps import extract_audit_context, require_csrf, require_role
from app.core.constants import FIRE_ALERT_SEVERITIES, FIRE_ALERT_STATUSES
from app.core.database import get_db
from app.models.user import AppUser
from app.schemas.fire_alert import (
    FireAlertDetailResponse,
    FireAlertResponse,
    FireAlertSummaryResponse,
    FireAlertUpdatesResponse,
    MarkFireAlertsSeenRequest,
)
from app.services.fire_alert_management_service import (
    FireAlertManagementService,
    FireAlertNotFoundError,
    FireAlertPersistenceError,
    InvalidFireAlertTransitionError,
)
from app.services.fire_alert_notification_service import (
    FireAlertNotificationPersistenceError,
    FireAlertNotificationService,
)

router = APIRouter(prefix="/fire-alerts", tags=["fire-alerts"])

# Phase 3D: list/detail are readable by every authenticated role
# (admin/operator/field_officer/viewer). acknowledge additionally allows
# field_officer but not viewer; resolve is restricted to admin/operator
# only -- field_officer and viewer are both denied. require_role()'s
# existing unconditional admin override (app/api/deps.py) still applies
# to every one of these. Both mutating endpoints additionally require
# CSRF validation (require_csrf), matching burn_permissions.py/
# monitoring_zones.py/permanent_heat_sources.py.
_READ_ROLES = ("admin", "operator", "field_officer", "viewer")
_ACKNOWLEDGE_ROLES = ("admin", "operator", "field_officer")
_RESOLVE_ROLES = ("admin", "operator")


def _not_found_error() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fire alert not found.")


def _invalid_transition_error(exc: InvalidFireAlertTransitionError) -> HTTPException:
    # current_status/requested_status are always one of the three
    # approved lifecycle status labels -- never raw request data.
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=f"cannot transition from '{exc.current_status}' to '{exc.requested_status}'.",
    )


def _persistence_error() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Fire alert service is temporarily unavailable.",
    )


def _to_detail_response(service: FireAlertManagementService, alert) -> FireAlertDetailResponse:
    context = service.get_alert_context(alert)
    return FireAlertDetailResponse(
        **FireAlertResponse.model_validate(alert).model_dump(), context=context
    )


@router.get("", response_model=list[FireAlertResponse])
def list_fire_alerts(
    alert_status: str | None = Query(default=None),
    severity: str | None = Query(default=None),
    monitoring_area_id: int | None = Query(default=None, gt=0),
    zone_id: int | None = Query(default=None, gt=0),
    hotspot_id: int | None = Query(default=None, gt=0),
    created_from: datetime | None = Query(default=None),
    created_to: datetime | None = Query(default=None),
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=100),
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_READ_ROLES)),
) -> list[FireAlertResponse]:
    if alert_status is not None and alert_status not in FIRE_ALERT_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"alert_status must be one of {list(FIRE_ALERT_STATUSES)}.",
        )
    if severity is not None and severity not in FIRE_ALERT_SEVERITIES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"severity must be one of {list(FIRE_ALERT_SEVERITIES)}.",
        )

    service = FireAlertManagementService(db)
    alerts = service.list_alerts(
        alert_status=alert_status,
        severity=severity,
        monitoring_area_id=monitoring_area_id,
        zone_id=zone_id,
        hotspot_id=hotspot_id,
        created_from=created_from,
        created_to=created_to,
        skip=skip,
        limit=limit,
    )
    return [FireAlertResponse.model_validate(alert) for alert in alerts]


@router.get("/summary", response_model=FireAlertSummaryResponse)
def get_fire_alert_summary(
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_READ_ROLES)),
) -> FireAlertSummaryResponse:
    service = FireAlertNotificationService(db)
    summary = service.get_summary(user.user_id)
    return FireAlertSummaryResponse.model_validate(summary)


@router.get("/updates", response_model=FireAlertUpdatesResponse)
def list_fire_alert_updates(
    after_alert_id: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=100),
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_READ_ROLES)),
) -> FireAlertUpdatesResponse:
    service = FireAlertNotificationService(db)
    page = service.list_updates(user.user_id, after_alert_id=after_alert_id, limit=limit)
    return FireAlertUpdatesResponse(
        items=[FireAlertResponse.model_validate(alert) for alert in page.items],
        next_after_alert_id=page.next_after_alert_id,
        has_more=page.has_more,
    )


@router.post("/seen", response_model=FireAlertSummaryResponse)
def mark_fire_alerts_seen(
    payload: MarkFireAlertsSeenRequest,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_READ_ROLES)),
    _csrf_user: AppUser = Depends(require_csrf),
) -> FireAlertSummaryResponse:
    service = FireAlertNotificationService(db)
    try:
        summary = service.mark_seen_through(user.user_id, through_alert_id=payload.through_alert_id)
    except FireAlertNotFoundError as exc:
        raise _not_found_error() from exc
    except FireAlertNotificationPersistenceError as exc:
        raise _persistence_error() from exc
    return FireAlertSummaryResponse.model_validate(summary)


@router.get("/{alert_id}", response_model=FireAlertDetailResponse)
def get_fire_alert(
    alert_id: int,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_READ_ROLES)),
) -> FireAlertDetailResponse:
    service = FireAlertManagementService(db)
    try:
        alert = service.get_alert(alert_id)
    except FireAlertNotFoundError as exc:
        raise _not_found_error() from exc
    return _to_detail_response(service, alert)


@router.post("/{alert_id}/acknowledge", response_model=FireAlertResponse)
def acknowledge_fire_alert(
    alert_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_ACKNOWLEDGE_ROLES)),
    _csrf_user: AppUser = Depends(require_csrf),
) -> FireAlertResponse:
    service = FireAlertManagementService(db)
    try:
        alert = service.acknowledge(
            alert_id, actor=user, audit_context=extract_audit_context(request)
        )
    except FireAlertNotFoundError as exc:
        raise _not_found_error() from exc
    except InvalidFireAlertTransitionError as exc:
        raise _invalid_transition_error(exc) from exc
    except FireAlertPersistenceError as exc:
        raise _persistence_error() from exc
    return FireAlertResponse.model_validate(alert)


@router.post("/{alert_id}/resolve", response_model=FireAlertResponse)
def resolve_fire_alert(
    alert_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_RESOLVE_ROLES)),
    _csrf_user: AppUser = Depends(require_csrf),
) -> FireAlertResponse:
    service = FireAlertManagementService(db)
    try:
        alert = service.resolve(
            alert_id, actor=user, audit_context=extract_audit_context(request)
        )
    except FireAlertNotFoundError as exc:
        raise _not_found_error() from exc
    except InvalidFireAlertTransitionError as exc:
        raise _invalid_transition_error(exc) from exc
    except FireAlertPersistenceError as exc:
        raise _persistence_error() from exc
    return FireAlertResponse.model_validate(alert)
