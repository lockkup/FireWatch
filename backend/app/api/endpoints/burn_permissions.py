from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from app.api.deps import extract_audit_context, require_csrf, require_role
from app.core.constants import BURN_PERMISSION_STATUSES
from app.core.database import get_db
from app.models.user import AppUser
from app.schemas.burn_permission import (
    BurnPermissionCreate,
    BurnPermissionResponse,
    BurnPermissionUpdate,
)
from app.services.burn_permission_service import (
    BurnPermissionNotFoundError,
    BurnPermissionPersistenceError,
    BurnPermissionService,
    InvalidBurnPermissionFieldsError,
    InvalidMonitoringZoneReferenceError,
    InvalidPermissionTransitionError,
)

router = APIRouter(prefix="/burn-permissions", tags=["burn-permissions"])

# Phase 2.9C2: list/get/create/update/cancel require admin or operator,
# matching Phase 2.5/2.7B/2.9C1's read-role policy exactly. approve and
# revoke require admin only -- require_role("admin") still lets admin
# through via its existing unconditional override, and correctly denies
# operator, since "operator" is neither "admin" nor a member of a
# single-element {"admin"} allowed-role set (see app/api/deps.py,
# unmodified). State-changing requests additionally require CSRF
# validation (require_csrf), matching monitoring_zones.py/
# permanent_heat_sources.py.
_ALLOWED_ROLES = ("admin", "operator")
_ADMIN_ONLY_ROLES = ("admin",)


def _not_found_error() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Burn permission not found.")


def _invalid_reference_error(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=detail)


def _invalid_fields_error(exc: Exception) -> HTTPException:
    # InvalidBurnPermissionFieldsError messages are already safe, short,
    # developer-authored strings (see burn_permission_service.py) --
    # never a raw stored/request value.
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))


def _invalid_transition_error(exc: InvalidPermissionTransitionError) -> HTTPException:
    # current_status/requested_status are always one of the four
    # approved status labels (or the static "field update" marker) --
    # never raw request data.
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=f"cannot transition from '{exc.current_status}' to '{exc.requested_status}'.",
    )


def _persistence_error() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Burn permission service is temporarily unavailable.",
    )


@router.get("", response_model=list[BurnPermissionResponse])
def list_burn_permissions(
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=100),
    zone_id: int | None = Query(default=None, gt=0),
    permission_status: Literal[BURN_PERMISSION_STATUSES] | None = Query(default=None),
    valid_at: datetime | None = Query(default=None),
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_ALLOWED_ROLES)),
) -> list[BurnPermissionResponse]:
    service = BurnPermissionService(db)
    try:
        permissions = service.list(
            skip=skip, limit=limit, zone_id=zone_id, permission_status=permission_status, valid_at=valid_at
        )
    except InvalidBurnPermissionFieldsError as exc:
        raise _invalid_fields_error(exc) from exc
    return [BurnPermissionResponse.model_validate(permission) for permission in permissions]


@router.get("/{permission_id}", response_model=BurnPermissionResponse)
def get_burn_permission(
    permission_id: int,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_ALLOWED_ROLES)),
) -> BurnPermissionResponse:
    service = BurnPermissionService(db)
    try:
        permission = service.get_by_id(permission_id)
    except BurnPermissionNotFoundError as exc:
        raise _not_found_error() from exc
    return BurnPermissionResponse.model_validate(permission)


@router.post("", response_model=BurnPermissionResponse, status_code=status.HTTP_201_CREATED)
def create_burn_permission(
    payload: BurnPermissionCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_ALLOWED_ROLES)),
    _csrf_user: AppUser = Depends(require_csrf),
) -> BurnPermissionResponse:
    service = BurnPermissionService(db)
    try:
        permission = service.create(
            fields=payload.model_dump(),
            actor=user,
            audit_context=extract_audit_context(request),
        )
    except InvalidMonitoringZoneReferenceError as exc:
        raise _invalid_reference_error("zone_id does not reference an active monitoring zone.") from exc
    except InvalidBurnPermissionFieldsError as exc:
        raise _invalid_fields_error(exc) from exc
    except BurnPermissionPersistenceError as exc:
        raise _persistence_error() from exc
    return BurnPermissionResponse.model_validate(permission)


@router.put("/{permission_id}", response_model=BurnPermissionResponse)
def update_burn_permission(
    permission_id: int,
    payload: BurnPermissionUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_ALLOWED_ROLES)),
    _csrf_user: AppUser = Depends(require_csrf),
) -> BurnPermissionResponse:
    service = BurnPermissionService(db)
    try:
        permission = service.update(
            permission_id,
            changes=payload.model_dump(exclude_unset=True),
            actor=user,
            audit_context=extract_audit_context(request),
        )
    except BurnPermissionNotFoundError as exc:
        raise _not_found_error() from exc
    except InvalidPermissionTransitionError as exc:
        raise _invalid_transition_error(exc) from exc
    except InvalidMonitoringZoneReferenceError as exc:
        raise _invalid_reference_error("zone_id does not reference an active monitoring zone.") from exc
    except InvalidBurnPermissionFieldsError as exc:
        raise _invalid_fields_error(exc) from exc
    except BurnPermissionPersistenceError as exc:
        raise _persistence_error() from exc
    return BurnPermissionResponse.model_validate(permission)


@router.post("/{permission_id}/approve", response_model=BurnPermissionResponse)
def approve_burn_permission(
    permission_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_ADMIN_ONLY_ROLES)),
    _csrf_user: AppUser = Depends(require_csrf),
) -> BurnPermissionResponse:
    service = BurnPermissionService(db)
    try:
        permission = service.approve(
            permission_id, actor=user, audit_context=extract_audit_context(request)
        )
    except BurnPermissionNotFoundError as exc:
        raise _not_found_error() from exc
    except InvalidPermissionTransitionError as exc:
        raise _invalid_transition_error(exc) from exc
    except BurnPermissionPersistenceError as exc:
        raise _persistence_error() from exc
    return BurnPermissionResponse.model_validate(permission)


@router.post("/{permission_id}/revoke", response_model=BurnPermissionResponse)
def revoke_burn_permission(
    permission_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_ADMIN_ONLY_ROLES)),
    _csrf_user: AppUser = Depends(require_csrf),
) -> BurnPermissionResponse:
    service = BurnPermissionService(db)
    try:
        permission = service.revoke(
            permission_id, actor=user, audit_context=extract_audit_context(request)
        )
    except BurnPermissionNotFoundError as exc:
        raise _not_found_error() from exc
    except InvalidPermissionTransitionError as exc:
        raise _invalid_transition_error(exc) from exc
    except BurnPermissionPersistenceError as exc:
        raise _persistence_error() from exc
    return BurnPermissionResponse.model_validate(permission)


@router.post("/{permission_id}/cancel", response_model=BurnPermissionResponse)
def cancel_burn_permission(
    permission_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_ALLOWED_ROLES)),
    _csrf_user: AppUser = Depends(require_csrf),
) -> BurnPermissionResponse:
    service = BurnPermissionService(db)
    try:
        permission = service.cancel(
            permission_id, actor=user, audit_context=extract_audit_context(request)
        )
    except BurnPermissionNotFoundError as exc:
        raise _not_found_error() from exc
    except InvalidPermissionTransitionError as exc:
        raise _invalid_transition_error(exc) from exc
    except BurnPermissionPersistenceError as exc:
        raise _persistence_error() from exc
    return BurnPermissionResponse.model_validate(permission)
