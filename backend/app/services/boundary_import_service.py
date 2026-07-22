"""Boundary import: validates and canonicalizes supplied GeoJSON, then
persists it onto an existing monitoring_area row alongside an immutable
audit row, in a single transaction (Phase 2.6 -- District Boundary
Import and Polygon Containment).

CLI-only entry point (see scripts/import_district_boundary.py). Phase
2.5's JSON management API still cannot write boundary fields at all
(app/schemas/monitoring_area.py) -- this service adds no HTTP endpoint
and does not change that.
"""

from dataclasses import dataclass
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.repositories.monitoring_area_repository import MonitoringAreaRepository
from app.services.audit_service import (
    AUDIT_ACTION_MONITORING_AREA_BOUNDARY_IMPORTED,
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
    "BoundaryImportResult",
    "BoundaryImportService",
    "MonitoringAreaNotFoundError",
    "MonitoringAreaPersistenceError",
]


@dataclass(frozen=True)
class BoundaryImportResult:
    monitoring_area_id: int
    boundary_source: str
    boundary_version: str


class BoundaryImportService:
    """Owns the boundary-import transaction boundary: MonitoringAreaRepository
    and AuditService here only ever flush, never commit or roll back.
    The boundary mutation and its audit row are added to the same
    not-yet-committed transaction -- a single self._db.commit() persists
    both together, and a single rollback on failure discards both.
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
        # singleton instead of being used as the caller intended.
        self._cache = (
            prepared_geometry_cache if prepared_geometry_cache is not None else get_prepared_geometry_cache()
        )

    def import_boundary(
        self,
        monitoring_area_id: int,
        *,
        geojson: dict[str, Any],
        source: str,
        audit_context: AuditContext,
    ) -> BoundaryImportResult:
        monitoring_area = self._monitoring_areas.get_by_id(monitoring_area_id)
        if monitoring_area is None:
            raise MonitoringAreaNotFoundError(monitoring_area_id)

        # Raises BoundaryCrsError/BoundaryGeoJsonError/BoundaryGeometryError
        # before anything is mutated -- nothing to roll back if this fails.
        validated = validate_and_canonicalize_boundary(geojson)

        try:
            self._monitoring_areas.apply_changes(
                monitoring_area,
                {
                    "boundary_geojson": validated.canonical_geojson,
                    "boundary_source": source,
                    "boundary_version": validated.boundary_version,
                },
            )
            self._audit.record(
                action=AUDIT_ACTION_MONITORING_AREA_BOUNDARY_IMPORTED,
                resource_type=RESOURCE_TYPE_MONITORING_AREA,
                resource_id=str(monitoring_area.monitoring_area_id),
                result=AUDIT_RESULT_SUCCESS,
                context=audit_context,
                actor_user_id=None,  # trusted CLI import -- no HTTP-authenticated actor
                metadata={
                    "boundary_source": source,
                    "boundary_version": validated.boundary_version,
                },
            )
            self._db.commit()
        except SQLAlchemyError as exc:
            self._db.rollback()
            raise MonitoringAreaPersistenceError(
                "boundary import failed unexpectedly during persistence"
            ) from exc

        # Only invalidate once the transaction has actually committed --
        # a stale entry must never be replaced by one for data that was
        # in fact rolled back.
        self._cache.invalidate(monitoring_area.monitoring_area_id)

        return BoundaryImportResult(
            monitoring_area_id=monitoring_area.monitoring_area_id,
            boundary_source=source,
            boundary_version=validated.boundary_version,
        )
