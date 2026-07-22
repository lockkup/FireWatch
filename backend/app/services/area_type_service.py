from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.area_type import AreaType
from app.models.user import AppUser
from app.repositories.area_type_repository import AreaTypeRepository
from app.services.audit_service import (
    AUDIT_ACTION_AREA_TYPE_CREATED,
    AUDIT_ACTION_AREA_TYPE_DEACTIVATED,
    AUDIT_ACTION_AREA_TYPE_UPDATED,
    AUDIT_RESULT_SUCCESS,
    RESOURCE_TYPE_AREA_TYPE,
    AuditContext,
    AuditService,
)


class AreaTypeNotFoundError(Exception):
    """Raised when no area_type row exists for the given id."""


class AreaTypeDuplicateError(Exception):
    """Raised when a create/update would violate the type_code unique
    constraint -- the only unique constraint area_type actually has."""


class AreaTypePersistenceError(Exception):
    """Raised for an unexpected database failure. Never carries the
    original driver exception's raw text -- only a generic, safe
    description. The original exception remains available via __cause__
    for internal diagnostics only, never for display to a caller."""


class AreaTypeService:
    """List/create/update/deactivate for area_type (Phase 2.5).

    Owns every transaction boundary: AreaTypeRepository and AuditService
    here only ever flush, never commit or roll back. Every audit row
    this service writes is added to the same transaction as the business
    mutation it accompanies -- a single self._db.commit() persists both
    together, and a single rollback on failure discards both.
    """

    def __init__(
        self,
        db: Session,
        *,
        area_type_repository: AreaTypeRepository | None = None,
        audit_service: AuditService | None = None,
    ) -> None:
        self._db = db
        self._area_types = area_type_repository or AreaTypeRepository(db)
        self._audit = audit_service or AuditService(db)

    def list(self, *, skip: int = 0, limit: int = 100) -> list[AreaType]:
        return self._area_types.list(skip=skip, limit=limit)

    def get_by_id(self, area_type_id: int) -> AreaType:
        area_type = self._area_types.get_by_id(area_type_id)
        if area_type is None:
            raise AreaTypeNotFoundError(area_type_id)
        return area_type

    def create(
        self, *, fields: dict[str, Any], actor: AppUser, audit_context: AuditContext
    ) -> AreaType:
        if self._area_types.find_by_type_code(fields["type_code"]) is not None:
            raise AreaTypeDuplicateError(fields["type_code"])

        try:
            area_type = AreaType(**fields)
            self._area_types.add(area_type)
            self._audit.record(
                action=AUDIT_ACTION_AREA_TYPE_CREATED,
                resource_type=RESOURCE_TYPE_AREA_TYPE,
                resource_id=str(area_type.area_type_id),
                result=AUDIT_RESULT_SUCCESS,
                context=audit_context,
                actor_user_id=actor.user_id,
            )
            self._db.commit()
        except SQLAlchemyError as exc:
            self._db.rollback()
            raise AreaTypePersistenceError(
                "area type creation failed unexpectedly during persistence"
            ) from exc

        return area_type

    def update(
        self,
        area_type_id: int,
        *,
        changes: dict[str, Any],
        actor: AppUser,
        audit_context: AuditContext,
    ) -> AreaType:
        area_type = self.get_by_id(area_type_id)

        new_type_code = changes.get("type_code")
        if new_type_code is not None and new_type_code != area_type.type_code:
            existing = self._area_types.find_by_type_code(new_type_code)
            if existing is not None and existing.area_type_id != area_type_id:
                raise AreaTypeDuplicateError(new_type_code)

        try:
            self._area_types.apply_changes(area_type, changes)
            self._audit.record(
                action=AUDIT_ACTION_AREA_TYPE_UPDATED,
                resource_type=RESOURCE_TYPE_AREA_TYPE,
                resource_id=str(area_type.area_type_id),
                result=AUDIT_RESULT_SUCCESS,
                context=audit_context,
                actor_user_id=actor.user_id,
            )
            self._db.commit()
        except SQLAlchemyError as exc:
            self._db.rollback()
            raise AreaTypePersistenceError(
                "area type update failed unexpectedly during persistence"
            ) from exc

        return area_type

    def deactivate(
        self, area_type_id: int, *, actor: AppUser, audit_context: AuditContext
    ) -> AreaType:
        """Deactivates through the existing is_active field -- never a
        hard delete. Idempotent: deactivating an already-inactive row
        succeeds identically (is_active is simply set to False again)
        and still records exactly one audit row per call, since each
        DELETE request is itself a distinct auditable event regardless
        of the row's prior state."""
        area_type = self.get_by_id(area_type_id)

        try:
            self._area_types.apply_changes(area_type, {"is_active": False})
            self._audit.record(
                action=AUDIT_ACTION_AREA_TYPE_DEACTIVATED,
                resource_type=RESOURCE_TYPE_AREA_TYPE,
                resource_id=str(area_type.area_type_id),
                result=AUDIT_RESULT_SUCCESS,
                context=audit_context,
                actor_user_id=actor.user_id,
            )
            self._db.commit()
        except SQLAlchemyError as exc:
            self._db.rollback()
            raise AreaTypePersistenceError(
                "area type deactivation failed unexpectedly during persistence"
            ) from exc

        return area_type
