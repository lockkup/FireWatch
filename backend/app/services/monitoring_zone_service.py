from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.monitoring_zone import MonitoringZone
from app.models.user import AppUser
from app.repositories.area_type_repository import AreaTypeRepository
from app.repositories.monitoring_area_repository import MonitoringAreaRepository
from app.repositories.monitoring_zone_repository import MonitoringZoneRepository
from app.services.audit_service import (
    AUDIT_ACTION_MONITORING_ZONE_CREATED,
    AUDIT_ACTION_MONITORING_ZONE_DEACTIVATED,
    AUDIT_ACTION_MONITORING_ZONE_UPDATED,
    AUDIT_RESULT_SUCCESS,
    RESOURCE_TYPE_MONITORING_ZONE,
    AuditContext,
    AuditService,
)
from app.services.zone_classification_service import (
    PreparedGeometryCache,
    ValidatedZoneGeometry,
    get_zone_prepared_geometry_cache,
    validate_and_canonicalize_zone_geometry,
)

# `geojson` is the raw client-input field name (MonitoringZoneCreate/
# MonitoringZoneUpdate) -- it is never a MonitoringZone column (the
# stored, canonical field is `geometry_geojson`), so it must never be
# forwarded to MonitoringZone(**fields)/apply_changes() directly.
_NON_MODEL_FIELDS = frozenset({"geojson"})

# Any of these fields changing means the geometry must be revalidated
# and geometry_version recomputed (Phase 2.7B approved decision) --
# every other field (zone_name, area_type_id, risk_score_adjustment,
# priority, alert_action, is_active) leaves geometry untouched.
_GEOMETRY_TRIGGER_FIELDS = frozenset(
    {"geometry_type", "geojson", "center_latitude", "center_longitude", "radius_meter", "buffer_meter"}
)


def _strip_non_model_fields(values: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in values.items() if key not in _NON_MODEL_FIELDS}


class MonitoringZoneNotFoundError(Exception):
    """Raised when no monitoring_zone row exists for the given id."""


class InvalidMonitoringAreaReferenceError(Exception):
    """Raised when a zone's monitoring_area_id does not reference an
    existing, active monitoring_area."""


class InvalidAreaTypeReferenceError(Exception):
    """Raised when a zone's area_type_id does not reference an existing,
    active area_type."""


class MonitoringZonePersistenceError(Exception):
    """Raised for an unexpected database failure. Never carries the
    original driver exception's raw text -- only a generic, safe
    description. The original exception remains available via __cause__
    for internal diagnostics only, never for display to a caller."""


class MonitoringZoneService:
    """List/create/update/deactivate for monitoring_zone (Phase 2.7B).

    Owns every transaction boundary: MonitoringZoneRepository and
    AuditService here only ever flush, never commit or roll back. Every
    audit row this service writes is added to the same transaction as
    the business mutation it accompanies -- a single self._db.commit()
    persists both together, and a single rollback on failure discards
    both (including when the failure originates from the audit write
    itself, since it shares the same try/except as the mutation).

    Geometry validation/canonicalization is delegated entirely to
    zone_classification_service (Phase 2.7A) -- this service only
    decides *when* to invoke it (on create, always; on update, only
    when a geometry-defining field is present in `changes`) and merges
    a partial update's geometry-defining fields with the zone's current
    persisted values before calling it.
    """

    def __init__(
        self,
        db: Session,
        *,
        monitoring_zone_repository: MonitoringZoneRepository | None = None,
        monitoring_area_repository: MonitoringAreaRepository | None = None,
        area_type_repository: AreaTypeRepository | None = None,
        audit_service: AuditService | None = None,
        prepared_geometry_cache: PreparedGeometryCache | None = None,
    ) -> None:
        self._db = db
        self._monitoring_zones = monitoring_zone_repository or MonitoringZoneRepository(db)
        self._monitoring_areas = monitoring_area_repository or MonitoringAreaRepository(db)
        self._area_types = area_type_repository or AreaTypeRepository(db)
        self._audit = audit_service or AuditService(db)
        # Deliberately `is None`, not `or` -- PreparedGeometryCache defines
        # __len__, so an injected but still-empty cache (falsy under `or`)
        # would otherwise be silently replaced by the process-wide
        # singleton instead of being used as the caller intended (see the
        # identical Phase 2.6 correction in boundary_import_service.py).
        self._cache = (
            prepared_geometry_cache
            if prepared_geometry_cache is not None
            else get_zone_prepared_geometry_cache()
        )

    def list(
        self,
        *,
        skip: int = 0,
        limit: int = 100,
        monitoring_area_id: int | None = None,
        area_type_id: int | None = None,
        is_active: bool | None = None,
    ) -> list[MonitoringZone]:
        return self._monitoring_zones.list(
            skip=skip,
            limit=limit,
            monitoring_area_id=monitoring_area_id,
            area_type_id=area_type_id,
            is_active=is_active,
        )

    def get_by_id(self, zone_id: int) -> MonitoringZone:
        zone = self._monitoring_zones.get_by_id(zone_id)
        if zone is None:
            raise MonitoringZoneNotFoundError(zone_id)
        return zone

    def _require_active_monitoring_area(self, monitoring_area_id: int) -> None:
        monitoring_area = self._monitoring_areas.get_by_id(monitoring_area_id)
        if monitoring_area is None or not monitoring_area.is_active:
            raise InvalidMonitoringAreaReferenceError(monitoring_area_id)

    def _require_active_area_type(self, area_type_id: int) -> None:
        area_type = self._area_types.get_by_id(area_type_id)
        if area_type is None or not area_type.is_active:
            raise InvalidAreaTypeReferenceError(area_type_id)

    def _validate_geometry_for_create(self, fields: dict[str, Any]) -> ValidatedZoneGeometry:
        return validate_and_canonicalize_zone_geometry(
            geometry_type=fields["geometry_type"],
            geojson=fields.get("geojson"),
            center_latitude=fields.get("center_latitude"),
            center_longitude=fields.get("center_longitude"),
            radius_meter=fields.get("radius_meter"),
            buffer_meter=fields.get("buffer_meter"),
        )

    def _validate_geometry_for_update(
        self, zone: MonitoringZone, changes: dict[str, Any]
    ) -> tuple[ValidatedZoneGeometry, float | None, float | None]:
        """Merges any resupplied geometry-defining field with the zone's
        current persisted values (falling back to `existing` only when
        the zone is already that same geometry_type -- switching type
        requires the caller to supply a complete, self-consistent new
        definition), then revalidates. Returns the recomputed geometry
        plus the effective radius_meter/buffer_meter to store (exactly
        one of which is non-None, per the shape-specific rule)."""
        effective_geometry_type = changes.get("geometry_type", zone.geometry_type)

        if effective_geometry_type == "polygon":
            effective_geojson = changes.get(
                "geojson", zone.geometry_geojson if zone.geometry_type == "polygon" else None
            )
            validated = validate_and_canonicalize_zone_geometry(
                geometry_type="polygon", geojson=effective_geojson
            )
            return validated, None, None

        if effective_geometry_type == "circle":
            effective_center_latitude = changes.get(
                "center_latitude", zone.center_latitude if zone.geometry_type == "circle" else None
            )
            effective_center_longitude = changes.get(
                "center_longitude",
                zone.center_longitude if zone.geometry_type == "circle" else None,
            )
            effective_radius_meter = changes.get(
                "radius_meter", zone.radius_meter if zone.geometry_type == "circle" else None
            )
            validated = validate_and_canonicalize_zone_geometry(
                geometry_type="circle",
                center_latitude=effective_center_latitude,
                center_longitude=effective_center_longitude,
                radius_meter=effective_radius_meter,
            )
            return validated, effective_radius_meter, None

        effective_geojson = changes.get(
            "geojson", zone.geometry_geojson if zone.geometry_type == "line" else None
        )
        effective_buffer_meter = changes.get(
            "buffer_meter", zone.buffer_meter if zone.geometry_type == "line" else None
        )
        validated = validate_and_canonicalize_zone_geometry(
            geometry_type="line", geojson=effective_geojson, buffer_meter=effective_buffer_meter
        )
        return validated, None, effective_buffer_meter

    def _audit_metadata(self, zone: MonitoringZone) -> dict[str, Any]:
        """Small, safe metadata only -- never the full geometry_geojson,
        never a session/CSRF token, never raw exception text."""
        return {
            "monitoring_area_id": zone.monitoring_area_id,
            "area_type_id": zone.area_type_id,
            "geometry_type": zone.geometry_type,
            "geometry_version": zone.geometry_version,
            "priority": zone.priority,
        }

    def create(
        self, *, fields: dict[str, Any], actor: AppUser, audit_context: AuditContext
    ) -> MonitoringZone:
        self._require_active_monitoring_area(fields["monitoring_area_id"])
        self._require_active_area_type(fields["area_type_id"])

        # Raises ZoneGeometryError/UnsupportedZoneTypeError directly on
        # any invalid input -- nothing is mutated yet, so there is
        # nothing to roll back.
        validated_geometry = self._validate_geometry_for_create(fields)

        zone_fields = _strip_non_model_fields(fields)
        zone_fields["geometry_type"] = validated_geometry.geometry_type
        zone_fields["geometry_geojson"] = validated_geometry.canonical_geojson
        zone_fields["geometry_version"] = validated_geometry.geometry_version
        zone_fields["center_latitude"] = validated_geometry.center_latitude
        zone_fields["center_longitude"] = validated_geometry.center_longitude

        try:
            zone = MonitoringZone(**zone_fields)
            self._monitoring_zones.add(zone)
            self._audit.record(
                action=AUDIT_ACTION_MONITORING_ZONE_CREATED,
                resource_type=RESOURCE_TYPE_MONITORING_ZONE,
                resource_id=str(zone.zone_id),
                result=AUDIT_RESULT_SUCCESS,
                context=audit_context,
                actor_user_id=actor.user_id,
                metadata=self._audit_metadata(zone),
            )
            self._db.commit()
        except SQLAlchemyError as exc:
            self._db.rollback()
            raise MonitoringZonePersistenceError(
                "monitoring zone creation failed unexpectedly during persistence"
            ) from exc

        return zone

    def update(
        self,
        zone_id: int,
        *,
        changes: dict[str, Any],
        actor: AppUser,
        audit_context: AuditContext,
    ) -> MonitoringZone:
        zone = self.get_by_id(zone_id)

        new_area_type_id = changes.get("area_type_id")
        if new_area_type_id is not None and new_area_type_id != zone.area_type_id:
            self._require_active_area_type(new_area_type_id)

        safe_changes = _strip_non_model_fields(changes)

        if _GEOMETRY_TRIGGER_FIELDS & changes.keys():
            # Raises directly on any invalid input -- nothing mutated yet.
            validated_geometry, radius_meter, buffer_meter = self._validate_geometry_for_update(
                zone, changes
            )
            safe_changes["geometry_type"] = validated_geometry.geometry_type
            safe_changes["geometry_geojson"] = validated_geometry.canonical_geojson
            safe_changes["geometry_version"] = validated_geometry.geometry_version
            safe_changes["center_latitude"] = validated_geometry.center_latitude
            safe_changes["center_longitude"] = validated_geometry.center_longitude
            safe_changes["radius_meter"] = radius_meter
            safe_changes["buffer_meter"] = buffer_meter

        zone_id_for_cache = zone.zone_id
        try:
            self._monitoring_zones.apply_changes(zone, safe_changes)
            self._audit.record(
                action=AUDIT_ACTION_MONITORING_ZONE_UPDATED,
                resource_type=RESOURCE_TYPE_MONITORING_ZONE,
                resource_id=str(zone.zone_id),
                result=AUDIT_RESULT_SUCCESS,
                context=audit_context,
                actor_user_id=actor.user_id,
                metadata=self._audit_metadata(zone),
            )
            self._db.commit()
        except SQLAlchemyError as exc:
            self._db.rollback()
            raise MonitoringZonePersistenceError(
                "monitoring zone update failed unexpectedly during persistence"
            ) from exc

        # Only invalidate once the transaction has actually committed --
        # a stale entry must never be replaced by one for data that was
        # in fact rolled back. Invalidated unconditionally (even for a
        # non-geometry-only update) since that is always safe -- at
        # worst it forces one extra rebuild on the next classification
        # lookup for an unchanged geometry_version.
        self._cache.invalidate(zone_id_for_cache)

        return zone

    def deactivate(
        self, zone_id: int, *, actor: AppUser, audit_context: AuditContext
    ) -> MonitoringZone:
        """Deactivates through the existing is_active field -- never a
        hard delete. Idempotent: deactivating an already-inactive row
        succeeds identically and still records exactly one audit row per
        call, matching MonitoringAreaService.deactivate()'s behavior
        exactly."""
        zone = self.get_by_id(zone_id)
        zone_id_for_cache = zone.zone_id

        try:
            self._monitoring_zones.apply_changes(zone, {"is_active": False})
            self._audit.record(
                action=AUDIT_ACTION_MONITORING_ZONE_DEACTIVATED,
                resource_type=RESOURCE_TYPE_MONITORING_ZONE,
                resource_id=str(zone.zone_id),
                result=AUDIT_RESULT_SUCCESS,
                context=audit_context,
                actor_user_id=actor.user_id,
                metadata=self._audit_metadata(zone),
            )
            self._db.commit()
        except SQLAlchemyError as exc:
            self._db.rollback()
            raise MonitoringZonePersistenceError(
                "monitoring zone deactivation failed unexpectedly during persistence"
            ) from exc

        self._cache.invalidate(zone_id_for_cache)

        return zone
