from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.api.deps import extract_audit_context, require_csrf, require_role
from app.core.database import get_db
from app.models.user import AppUser
from app.schemas.permanent_heat_source import (
    PermanentHeatSourceCreate,
    PermanentHeatSourceResponse,
    PermanentHeatSourceUpdate,
)
from app.services.permanent_heat_source_service import (
    InvalidMonitoringZoneReferenceError,
    InvalidPermanentHeatSourceFieldsError,
    PermanentHeatSourceNotFoundError,
    PermanentHeatSourcePersistenceError,
    PermanentHeatSourceService,
)

router = APIRouter(prefix="/permanent-heat-sources", tags=["permanent-heat-sources"])

# Phase 2.9C1: every permanent_heat_source management endpoint
# (including reads) requires admin or operator, matching Phase 2.5/2.7B's
# read-role policy exactly. admin always passes via require_role()'s
# existing override behavior. State-changing requests additionally
# require CSRF validation (require_csrf), matching monitoring_zones.py.
_ALLOWED_ROLES = ("admin", "operator")


def _not_found_error() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Permanent heat source not found.")


def _invalid_reference_error(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=detail)


def _invalid_fields_error(exc: Exception) -> HTTPException:
    # InvalidPermanentHeatSourceFieldsError messages are already safe,
    # short, developer-authored strings (see
    # permanent_heat_source_service.py) -- never a raw stored/request
    # value.
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))


def _persistence_error() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Permanent heat source service is temporarily unavailable.",
    )


@router.get("", response_model=list[PermanentHeatSourceResponse])
def list_permanent_heat_sources(
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=100),
    zone_id: int | None = Query(default=None),
    source_type: str | None = Query(default=None),
    is_active: bool | None = Query(default=None),
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_ALLOWED_ROLES)),
) -> list[PermanentHeatSourceResponse]:
    service = PermanentHeatSourceService(db)
    sources = service.list(
        skip=skip, limit=limit, zone_id=zone_id, source_type=source_type, is_active=is_active
    )
    return [PermanentHeatSourceResponse.model_validate(source) for source in sources]


@router.get("/{source_id}", response_model=PermanentHeatSourceResponse)
def get_permanent_heat_source(
    source_id: int,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_ALLOWED_ROLES)),
) -> PermanentHeatSourceResponse:
    service = PermanentHeatSourceService(db)
    try:
        source = service.get_by_id(source_id)
    except PermanentHeatSourceNotFoundError as exc:
        raise _not_found_error() from exc
    return PermanentHeatSourceResponse.model_validate(source)


@router.post("", response_model=PermanentHeatSourceResponse, status_code=status.HTTP_201_CREATED)
def create_permanent_heat_source(
    payload: PermanentHeatSourceCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_ALLOWED_ROLES)),
    _csrf_user: AppUser = Depends(require_csrf),
) -> PermanentHeatSourceResponse:
    service = PermanentHeatSourceService(db)
    try:
        source = service.create(
            fields=payload.model_dump(),
            actor=user,
            audit_context=extract_audit_context(request),
        )
    except InvalidMonitoringZoneReferenceError as exc:
        raise _invalid_reference_error("zone_id does not reference an active monitoring zone.") from exc
    except InvalidPermanentHeatSourceFieldsError as exc:
        raise _invalid_fields_error(exc) from exc
    except PermanentHeatSourcePersistenceError as exc:
        raise _persistence_error() from exc
    return PermanentHeatSourceResponse.model_validate(source)


@router.put("/{source_id}", response_model=PermanentHeatSourceResponse)
def update_permanent_heat_source(
    source_id: int,
    payload: PermanentHeatSourceUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_ALLOWED_ROLES)),
    _csrf_user: AppUser = Depends(require_csrf),
) -> PermanentHeatSourceResponse:
    service = PermanentHeatSourceService(db)
    try:
        source = service.update(
            source_id,
            changes=payload.model_dump(exclude_unset=True),
            actor=user,
            audit_context=extract_audit_context(request),
        )
    except PermanentHeatSourceNotFoundError as exc:
        raise _not_found_error() from exc
    except InvalidMonitoringZoneReferenceError as exc:
        raise _invalid_reference_error("zone_id does not reference an active monitoring zone.") from exc
    except InvalidPermanentHeatSourceFieldsError as exc:
        raise _invalid_fields_error(exc) from exc
    except PermanentHeatSourcePersistenceError as exc:
        raise _persistence_error() from exc
    return PermanentHeatSourceResponse.model_validate(source)


@router.delete("/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
def deactivate_permanent_heat_source(
    source_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_ALLOWED_ROLES)),
    _csrf_user: AppUser = Depends(require_csrf),
) -> Response:
    service = PermanentHeatSourceService(db)
    try:
        service.deactivate(
            source_id,
            actor=user,
            audit_context=extract_audit_context(request),
        )
    except PermanentHeatSourceNotFoundError as exc:
        raise _not_found_error() from exc
    except PermanentHeatSourcePersistenceError as exc:
        raise _persistence_error() from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
