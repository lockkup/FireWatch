from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.api.deps import extract_audit_context, require_csrf, require_role
from app.core.database import get_db
from app.models.user import AppUser
from app.schemas.monitoring_area import (
    MonitoringAreaCreate,
    MonitoringAreaResponse,
    MonitoringAreaUpdate,
)
from app.services.monitoring_area_service import (
    MonitoringAreaDuplicateError,
    MonitoringAreaNotFoundError,
    MonitoringAreaPersistenceError,
    MonitoringAreaService,
)

router = APIRouter(prefix="/monitoring-areas", tags=["monitoring-areas"])

# Phase 2.5: every monitoring_area management endpoint (including reads)
# requires admin or operator; field_officer/viewer are denied. admin
# always passes via require_role()'s existing override behavior.
_ALLOWED_ROLES = ("admin", "operator")


def _not_found_error() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Monitoring area not found.")


def _duplicate_error() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="A monitoring area with this code already exists.",
    )


def _persistence_error() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Monitoring area service is temporarily unavailable.",
    )


@router.get("", response_model=list[MonitoringAreaResponse])
def list_monitoring_areas(
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=100),
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_ALLOWED_ROLES)),
) -> list[MonitoringAreaResponse]:
    service = MonitoringAreaService(db)
    monitoring_areas = service.list(skip=skip, limit=limit)
    return [MonitoringAreaResponse.model_validate(area) for area in monitoring_areas]


@router.get("/{monitoring_area_id}", response_model=MonitoringAreaResponse)
def get_monitoring_area(
    monitoring_area_id: int,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_ALLOWED_ROLES)),
) -> MonitoringAreaResponse:
    service = MonitoringAreaService(db)
    try:
        monitoring_area = service.get_by_id(monitoring_area_id)
    except MonitoringAreaNotFoundError as exc:
        raise _not_found_error() from exc
    return MonitoringAreaResponse.model_validate(monitoring_area)


@router.post("", response_model=MonitoringAreaResponse, status_code=status.HTTP_201_CREATED)
def create_monitoring_area(
    payload: MonitoringAreaCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_ALLOWED_ROLES)),
    _csrf_user: AppUser = Depends(require_csrf),
) -> MonitoringAreaResponse:
    service = MonitoringAreaService(db)
    try:
        monitoring_area = service.create(
            fields=payload.model_dump(),
            actor=user,
            audit_context=extract_audit_context(request),
        )
    except MonitoringAreaDuplicateError as exc:
        raise _duplicate_error() from exc
    except MonitoringAreaPersistenceError as exc:
        raise _persistence_error() from exc
    return MonitoringAreaResponse.model_validate(monitoring_area)


@router.put("/{monitoring_area_id}", response_model=MonitoringAreaResponse)
def update_monitoring_area(
    monitoring_area_id: int,
    payload: MonitoringAreaUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_ALLOWED_ROLES)),
    _csrf_user: AppUser = Depends(require_csrf),
) -> MonitoringAreaResponse:
    service = MonitoringAreaService(db)
    try:
        monitoring_area = service.update(
            monitoring_area_id,
            changes=payload.model_dump(exclude_unset=True),
            actor=user,
            audit_context=extract_audit_context(request),
        )
    except MonitoringAreaNotFoundError as exc:
        raise _not_found_error() from exc
    except MonitoringAreaDuplicateError as exc:
        raise _duplicate_error() from exc
    except MonitoringAreaPersistenceError as exc:
        raise _persistence_error() from exc
    return MonitoringAreaResponse.model_validate(monitoring_area)


@router.delete("/{monitoring_area_id}", status_code=status.HTTP_204_NO_CONTENT)
def deactivate_monitoring_area(
    monitoring_area_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_ALLOWED_ROLES)),
    _csrf_user: AppUser = Depends(require_csrf),
) -> Response:
    service = MonitoringAreaService(db)
    try:
        service.deactivate(
            monitoring_area_id,
            actor=user,
            audit_context=extract_audit_context(request),
        )
    except MonitoringAreaNotFoundError as exc:
        raise _not_found_error() from exc
    except MonitoringAreaPersistenceError as exc:
        raise _persistence_error() from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
