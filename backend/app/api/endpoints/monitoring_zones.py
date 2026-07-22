from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.api.deps import extract_audit_context, require_csrf, require_role
from app.core.database import get_db
from app.models.user import AppUser
from app.schemas.monitoring_zone import (
    MonitoringZoneCreate,
    MonitoringZoneResponse,
    MonitoringZoneUpdate,
)
from app.services.monitoring_zone_service import (
    InvalidAreaTypeReferenceError,
    InvalidMonitoringAreaReferenceError,
    MonitoringZoneNotFoundError,
    MonitoringZonePersistenceError,
    MonitoringZoneService,
)
from app.services.zone_classification_service import UnsupportedZoneTypeError, ZoneGeometryError

router = APIRouter(prefix="/monitoring-zones", tags=["monitoring-zones"])

# Phase 2.7B: every monitoring_zone management endpoint (including
# reads) requires admin or operator, matching Phase 2.5's
# monitoring-area/area-type read-role policy exactly. admin always
# passes via require_role()'s existing override behavior. State-changing
# requests additionally require CSRF validation (require_csrf) -- a new
# reusable dependency (see app/api/deps.py) not previously applied to
# any Phase 2.5 endpoint.
_ALLOWED_ROLES = ("admin", "operator")


def _not_found_error() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Monitoring zone not found.")


def _invalid_reference_error(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=detail)


def _invalid_geometry_error(exc: Exception) -> HTTPException:
    # ZoneGeometryError/UnsupportedZoneTypeError messages are already
    # safe, short, developer-authored strings (see
    # zone_classification_service.py) -- never raw GeoJSON, never a
    # GEOS-internal message.
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))


def _persistence_error() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Monitoring zone service is temporarily unavailable.",
    )


@router.get("", response_model=list[MonitoringZoneResponse])
def list_monitoring_zones(
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=100),
    monitoring_area_id: int | None = Query(default=None),
    area_type_id: int | None = Query(default=None),
    is_active: bool | None = Query(default=None),
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_ALLOWED_ROLES)),
) -> list[MonitoringZoneResponse]:
    service = MonitoringZoneService(db)
    zones = service.list(
        skip=skip,
        limit=limit,
        monitoring_area_id=monitoring_area_id,
        area_type_id=area_type_id,
        is_active=is_active,
    )
    return [MonitoringZoneResponse.model_validate(zone) for zone in zones]


@router.get("/{zone_id}", response_model=MonitoringZoneResponse)
def get_monitoring_zone(
    zone_id: int,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_ALLOWED_ROLES)),
) -> MonitoringZoneResponse:
    service = MonitoringZoneService(db)
    try:
        zone = service.get_by_id(zone_id)
    except MonitoringZoneNotFoundError as exc:
        raise _not_found_error() from exc
    return MonitoringZoneResponse.model_validate(zone)


@router.post("", response_model=MonitoringZoneResponse, status_code=status.HTTP_201_CREATED)
def create_monitoring_zone(
    payload: MonitoringZoneCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_ALLOWED_ROLES)),
    _csrf_user: AppUser = Depends(require_csrf),
) -> MonitoringZoneResponse:
    service = MonitoringZoneService(db)
    try:
        zone = service.create(
            fields=payload.model_dump(),
            actor=user,
            audit_context=extract_audit_context(request),
        )
    except InvalidMonitoringAreaReferenceError as exc:
        raise _invalid_reference_error("monitoring_area_id does not reference an active monitoring area.") from exc
    except InvalidAreaTypeReferenceError as exc:
        raise _invalid_reference_error("area_type_id does not reference an active area type.") from exc
    except (ZoneGeometryError, UnsupportedZoneTypeError) as exc:
        raise _invalid_geometry_error(exc) from exc
    except MonitoringZonePersistenceError as exc:
        raise _persistence_error() from exc
    return MonitoringZoneResponse.model_validate(zone)


@router.put("/{zone_id}", response_model=MonitoringZoneResponse)
def update_monitoring_zone(
    zone_id: int,
    payload: MonitoringZoneUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_ALLOWED_ROLES)),
    _csrf_user: AppUser = Depends(require_csrf),
) -> MonitoringZoneResponse:
    service = MonitoringZoneService(db)
    try:
        zone = service.update(
            zone_id,
            changes=payload.model_dump(exclude_unset=True),
            actor=user,
            audit_context=extract_audit_context(request),
        )
    except MonitoringZoneNotFoundError as exc:
        raise _not_found_error() from exc
    except InvalidAreaTypeReferenceError as exc:
        raise _invalid_reference_error("area_type_id does not reference an active area type.") from exc
    except (ZoneGeometryError, UnsupportedZoneTypeError) as exc:
        raise _invalid_geometry_error(exc) from exc
    except MonitoringZonePersistenceError as exc:
        raise _persistence_error() from exc
    return MonitoringZoneResponse.model_validate(zone)


@router.delete("/{zone_id}", status_code=status.HTTP_204_NO_CONTENT)
def deactivate_monitoring_zone(
    zone_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_ALLOWED_ROLES)),
    _csrf_user: AppUser = Depends(require_csrf),
) -> Response:
    service = MonitoringZoneService(db)
    try:
        service.deactivate(
            zone_id,
            actor=user,
            audit_context=extract_audit_context(request),
        )
    except MonitoringZoneNotFoundError as exc:
        raise _not_found_error() from exc
    except MonitoringZonePersistenceError as exc:
        raise _persistence_error() from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
