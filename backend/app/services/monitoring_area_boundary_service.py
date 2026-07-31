"""Authenticated web boundary editing for monitoring_area (Phase
6.1E-R3 -- Interactive Monitoring Boundary Drawing and Persistence).

Distinct from BoundaryImportService (Phase 2.6's CLI-only import,
unchanged by this file): this service is reached only through PUT
/api/monitoring-areas/{id}/boundary, always stores the fixed
boundary_source below (never accepted from the browser -- see
app/schemas/monitoring_area.py's MonitoringAreaBoundaryUpdate), and
adds optimistic concurrency via expected_boundary_version plus a row
lock -- the CLI import has neither, since it is a trusted, single-
operator, offline tool with no concurrent web callers to guard
against.
"""

from dataclasses import dataclass
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.monitoring_area import MonitoringArea
from app.models.user import AppUser
from app.repositories.monitoring_area_repository import MonitoringAreaRepository
from app.services.audit_service import (
    AUDIT_ACTION_MONITORING_AREA_BOUNDARY_EDITED,
    AUDIT_RESULT_SUCCESS,
    RESOURCE_TYPE_MONITORING_AREA,
    AuditContext,
    AuditService,
)
from app.services.geometry_service import (
    PreparedGeometryCache,
    get_prepared_geometry_cache,
    validate_and_canonicalize_boundary,
)
from app.services.monitoring_area_service import (
    MonitoringAreaNotFoundError,
    MonitoringAreaPersistenceError,
)

__all__ = [
    "BOUNDARY_SOURCE_INTERACTIVE_EDITOR",
    "BoundaryUpdateResult",
    "MonitoringAreaBoundaryService",
    "MonitoringAreaNotFoundError",
    "MonitoringAreaPersistenceError",
    "StaleBoundaryVersionError",
]

# The only boundary_source this service ever writes -- never accepted
# from the request body (MonitoringAreaBoundaryUpdate has no
# boundary_source field at all).
BOUNDARY_SOURCE_INTERACTIVE_EDITOR = "interactive_editor"


class StaleBoundaryVersionError(Exception):
    """Raised when expected_boundary_version does not match the
    monitoring area's currently persisted boundary_version -- either a
    concurrent editor already saved a newer boundary, or the caller's
    view is otherwise out of date. Never carries submitted or stored
    GeoJSON, only the monitoring_area_id."""

    def __init__(self, monitoring_area_id: int) -> None:
        self.monitoring_area_id = monitoring_area_id
        super().__init__(f"stale expected_boundary_version for monitoring_area {monitoring_area_id}")


@dataclass(frozen=True)
class BoundaryUpdateResult:
    monitoring_area: MonitoringArea
    boundary_version: str


class MonitoringAreaBoundaryService:
    """Owns the boundary-edit transaction boundary, exactly like
    BoundaryImportService: MonitoringAreaRepository and AuditService
    here only ever flush, never commit or roll back. The boundary
    mutation and its audit row are added to the same not-yet-committed
    transaction -- a single self._db.commit() persists both together,
    and a single rollback on failure discards both.
    """

    def __init__(
        self,
        db: Session,
        *,
        monitoring_area_repository: MonitoringAreaRepository | None = None,
        audit_service: AuditService | None = None,
        prepared_geometry_cache: PreparedGeometryCache | None = None,
    ) -> None:
        self._db = db
        self._monitoring_areas = monitoring_area_repository or MonitoringAreaRepository(db)
        self._audit = audit_service or AuditService(db)
        # Deliberately `is None`, not `or` -- PreparedGeometryCache defines
        # __len__, so an injected but still-empty cache (falsy under `or`)
        # would otherwise be silently replaced by the process-wide
        # singleton instead of being used as the caller intended (same
        # correction as boundary_import_service.py/monitoring_zone_service.py).
        self._cache = (
            prepared_geometry_cache if prepared_geometry_cache is not None else get_prepared_geometry_cache()
        )

    def update_boundary(
        self,
        monitoring_area_id: int,
        *,
        geojson: dict[str, Any],
        expected_boundary_version: str | None,
        actor: AppUser,
        audit_context: AuditContext,
    ) -> BoundaryUpdateResult:
        # Raises BoundaryCrsError/BoundaryGeoJsonError/BoundaryGeometryError
        # before anything is locked or mutated -- nothing to roll back if
        # validation fails (the endpoint maps these to a safe 422).
        validated = validate_and_canonicalize_boundary(geojson)

        # Row-locked: a concurrent update for the same monitoring_area_id
        # blocks here until this transaction commits or rolls back, so
        # the expected_boundary_version check below is never racing
        # against another in-flight write.
        monitoring_area = self._monitoring_areas.get_by_id_for_update(monitoring_area_id)
        if monitoring_area is None:
            raise MonitoringAreaNotFoundError(monitoring_area_id)

        if expected_boundary_version != monitoring_area.boundary_version:
            raise StaleBoundaryVersionError(monitoring_area_id)

        try:
            self._monitoring_areas.apply_changes(
                monitoring_area,
                {
                    "boundary_geojson": validated.canonical_geojson,
                    "boundary_source": BOUNDARY_SOURCE_INTERACTIVE_EDITOR,
                    "boundary_version": validated.boundary_version,
                },
            )
            self._audit.record(
                action=AUDIT_ACTION_MONITORING_AREA_BOUNDARY_EDITED,
                resource_type=RESOURCE_TYPE_MONITORING_AREA,
                resource_id=str(monitoring_area.monitoring_area_id),
                result=AUDIT_RESULT_SUCCESS,
                context=audit_context,
                actor_user_id=actor.user_id,
                metadata={
                    "boundary_source": BOUNDARY_SOURCE_INTERACTIVE_EDITOR,
                    "boundary_version": validated.boundary_version,
                },
            )
            self._db.commit()
        except SQLAlchemyError as exc:
            self._db.rollback()
            raise MonitoringAreaPersistenceError(
                "monitoring area boundary update failed unexpectedly during persistence"
            ) from exc

        # Only invalidate once the transaction has actually committed --
        # a stale entry must never be replaced by one for data that was
        # in fact rolled back.
        self._cache.invalidate(monitoring_area.monitoring_area_id)

        return BoundaryUpdateResult(
            monitoring_area=monitoring_area, boundary_version=validated.boundary_version
        )
