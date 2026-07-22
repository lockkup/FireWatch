from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.api.deps import extract_audit_context, require_csrf, require_role
from app.core.database import get_db
from app.models.user import AppUser
from app.schemas.area_type import AreaTypeCreate, AreaTypeResponse, AreaTypeUpdate
from app.services.area_type_service import (
    AreaTypeDuplicateError,
    AreaTypeNotFoundError,
    AreaTypePersistenceError,
    AreaTypeService,
)

router = APIRouter(prefix="/area-types", tags=["area-types"])

# Phase 2.5: every area_type management endpoint (including reads)
# requires admin or operator; field_officer/viewer are denied. admin
# always passes via require_role()'s existing override behavior.
_ALLOWED_ROLES = ("admin", "operator")


def _not_found_error() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Area type not found.")


def _duplicate_error() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT, detail="An area type with this code already exists."
    )


def _persistence_error() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Area type service is temporarily unavailable.",
    )


@router.get("", response_model=list[AreaTypeResponse])
def list_area_types(
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=100),
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_ALLOWED_ROLES)),
) -> list[AreaTypeResponse]:
    service = AreaTypeService(db)
    area_types = service.list(skip=skip, limit=limit)
    return [AreaTypeResponse.model_validate(area_type) for area_type in area_types]


@router.get("/{area_type_id}", response_model=AreaTypeResponse)
def get_area_type(
    area_type_id: int,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_ALLOWED_ROLES)),
) -> AreaTypeResponse:
    service = AreaTypeService(db)
    try:
        area_type = service.get_by_id(area_type_id)
    except AreaTypeNotFoundError as exc:
        raise _not_found_error() from exc
    return AreaTypeResponse.model_validate(area_type)


@router.post("", response_model=AreaTypeResponse, status_code=status.HTTP_201_CREATED)
def create_area_type(
    payload: AreaTypeCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_ALLOWED_ROLES)),
    _csrf_user: AppUser = Depends(require_csrf),
) -> AreaTypeResponse:
    service = AreaTypeService(db)
    try:
        area_type = service.create(
            fields=payload.model_dump(),
            actor=user,
            audit_context=extract_audit_context(request),
        )
    except AreaTypeDuplicateError as exc:
        raise _duplicate_error() from exc
    except AreaTypePersistenceError as exc:
        raise _persistence_error() from exc
    return AreaTypeResponse.model_validate(area_type)


@router.put("/{area_type_id}", response_model=AreaTypeResponse)
def update_area_type(
    area_type_id: int,
    payload: AreaTypeUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_ALLOWED_ROLES)),
    _csrf_user: AppUser = Depends(require_csrf),
) -> AreaTypeResponse:
    service = AreaTypeService(db)
    try:
        area_type = service.update(
            area_type_id,
            changes=payload.model_dump(exclude_unset=True),
            actor=user,
            audit_context=extract_audit_context(request),
        )
    except AreaTypeNotFoundError as exc:
        raise _not_found_error() from exc
    except AreaTypeDuplicateError as exc:
        raise _duplicate_error() from exc
    except AreaTypePersistenceError as exc:
        raise _persistence_error() from exc
    return AreaTypeResponse.model_validate(area_type)


@router.delete("/{area_type_id}", status_code=status.HTTP_204_NO_CONTENT)
def deactivate_area_type(
    area_type_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_ALLOWED_ROLES)),
    _csrf_user: AppUser = Depends(require_csrf),
) -> Response:
    service = AreaTypeService(db)
    try:
        service.deactivate(
            area_type_id,
            actor=user,
            audit_context=extract_audit_context(request),
        )
    except AreaTypeNotFoundError as exc:
        raise _not_found_error() from exc
    except AreaTypePersistenceError as exc:
        raise _persistence_error() from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
