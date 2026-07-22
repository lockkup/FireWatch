from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.monitoring_area import MonitoringArea
from app.models.user import AppUser
from app.repositories.monitoring_area_repository import MonitoringAreaRepository
from app.services.audit_service import (
    AUDIT_ACTION_MONITORING_AREA_CREATED,
    AUDIT_ACTION_MONITORING_AREA_DEACTIVATED,
    AUDIT_ACTION_MONITORING_AREA_UPDATED,
    AUDIT_RESULT_SUCCESS,
    RESOURCE_TYPE_MONITORING_AREA,
    AuditContext,
    AuditService,
)

# Polygon-boundary fields belong to Phase 2.6 (boundary import), not this
# phase's management API. MonitoringAreaCreate/MonitoringAreaUpdate
# already cannot carry these keys (removed from the schema entirely --
# see app/schemas/monitoring_area.py), so in the normal request flow
# `fields`/`changes` below can never contain them. This filter is a
# second, independent layer of protection against any future caller that
# might construct `fields`/`changes` some other way.
_PROTECTED_BOUNDARY_FIELDS = frozenset({"boundary_geojson", "boundary_source", "boundary_version"})


def _strip_boundary_fields(values: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in values.items() if key not in _PROTECTED_BOUNDARY_FIELDS}


class MonitoringAreaNotFoundError(Exception):
    """Raised when no monitoring_area row exists for the given id."""


class MonitoringAreaDuplicateError(Exception):
    """Raised when a create/update would violate the area_code unique
    constraint -- the only unique constraint monitoring_area actually
    has."""


class MonitoringAreaPersistenceError(Exception):
    """Raised for an unexpected database failure. Never carries the
    original driver exception's raw text -- only a generic, safe
    description. The original exception remains available via __cause__
    for internal diagnostics only, never for display to a caller."""


class MonitoringAreaService:
    """List/create/update/deactivate for monitoring_area (Phase 2.5).

    Owns every transaction boundary: MonitoringAreaRepository and
    AuditService here only ever flush, never commit or roll back. Every
    audit row this service writes is added to the same transaction as
    the business mutation it accompanies -- a single self._db.commit()
    persists both together, and a single rollback on failure discards
    both.
    """

    def __init__(
        self,
        db: Session,
        *,
        monitoring_area_repository: MonitoringAreaRepository | None = None,
        audit_service: AuditService | None = None,
    ) -> None:
        self._db = db
        self._monitoring_areas = monitoring_area_repository or MonitoringAreaRepository(db)
        self._audit = audit_service or AuditService(db)

    def list(self, *, skip: int = 0, limit: int = 100) -> list[MonitoringArea]:
        return self._monitoring_areas.list(skip=skip, limit=limit)

    def get_by_id(self, monitoring_area_id: int) -> MonitoringArea:
        monitoring_area = self._monitoring_areas.get_by_id(monitoring_area_id)
        if monitoring_area is None:
            raise MonitoringAreaNotFoundError(monitoring_area_id)
        return monitoring_area

    def create(
        self, *, fields: dict[str, Any], actor: AppUser, audit_context: AuditContext
    ) -> MonitoringArea:
        safe_fields = _strip_boundary_fields(fields)
        if self._monitoring_areas.find_by_area_code(safe_fields["area_code"]) is not None:
            raise MonitoringAreaDuplicateError(safe_fields["area_code"])

        try:
            monitoring_area = MonitoringArea(**safe_fields)
            self._monitoring_areas.add(monitoring_area)
            self._audit.record(
                action=AUDIT_ACTION_MONITORING_AREA_CREATED,
                resource_type=RESOURCE_TYPE_MONITORING_AREA,
                resource_id=str(monitoring_area.monitoring_area_id),
                result=AUDIT_RESULT_SUCCESS,
                context=audit_context,
                actor_user_id=actor.user_id,
            )
            self._db.commit()
        except SQLAlchemyError as exc:
            self._db.rollback()
            raise MonitoringAreaPersistenceError(
                "monitoring area creation failed unexpectedly during persistence"
            ) from exc

        return monitoring_area

    def update(
        self,
        monitoring_area_id: int,
        *,
        changes: dict[str, Any],
        actor: AppUser,
        audit_context: AuditContext,
    ) -> MonitoringArea:
        monitoring_area = self.get_by_id(monitoring_area_id)
        safe_changes = _strip_boundary_fields(changes)

        new_area_code = safe_changes.get("area_code")
        if new_area_code is not None and new_area_code != monitoring_area.area_code:
            existing = self._monitoring_areas.find_by_area_code(new_area_code)
            if existing is not None and existing.monitoring_area_id != monitoring_area_id:
                raise MonitoringAreaDuplicateError(new_area_code)

        try:
            self._monitoring_areas.apply_changes(monitoring_area, safe_changes)
            self._audit.record(
                action=AUDIT_ACTION_MONITORING_AREA_UPDATED,
                resource_type=RESOURCE_TYPE_MONITORING_AREA,
                resource_id=str(monitoring_area.monitoring_area_id),
                result=AUDIT_RESULT_SUCCESS,
                context=audit_context,
                actor_user_id=actor.user_id,
            )
            self._db.commit()
        except SQLAlchemyError as exc:
            self._db.rollback()
            raise MonitoringAreaPersistenceError(
                "monitoring area update failed unexpectedly during persistence"
            ) from exc

        return monitoring_area

    def deactivate(
        self, monitoring_area_id: int, *, actor: AppUser, audit_context: AuditContext
    ) -> MonitoringArea:
        """Deactivates through the existing is_active field -- never a
        hard delete. Idempotent: deactivating an already-inactive row
        succeeds identically and still records exactly one audit row per
        call, since each DELETE request is itself a distinct auditable
        event regardless of the row's prior state."""
        monitoring_area = self.get_by_id(monitoring_area_id)

        try:
            self._monitoring_areas.apply_changes(monitoring_area, {"is_active": False})
            self._audit.record(
                action=AUDIT_ACTION_MONITORING_AREA_DEACTIVATED,
                resource_type=RESOURCE_TYPE_MONITORING_AREA,
                resource_id=str(monitoring_area.monitoring_area_id),
                result=AUDIT_RESULT_SUCCESS,
                context=audit_context,
                actor_user_id=actor.user_id,
            )
            self._db.commit()
        except SQLAlchemyError as exc:
            self._db.rollback()
            raise MonitoringAreaPersistenceError(
                "monitoring area deactivation failed unexpectedly during persistence"
            ) from exc

        return monitoring_area
