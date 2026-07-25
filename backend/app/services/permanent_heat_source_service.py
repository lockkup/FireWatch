from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.constants import PERMANENT_HEAT_SOURCE_TYPES
from app.models.permanent_heat_source import PermanentHeatSource
from app.models.user import AppUser
from app.repositories.monitoring_zone_repository import MonitoringZoneRepository
from app.repositories.permanent_heat_source_repository import PermanentHeatSourceRepository
from app.services.audit_service import (
    AUDIT_ACTION_PERMANENT_HEAT_SOURCE_CREATED,
    AUDIT_ACTION_PERMANENT_HEAT_SOURCE_DEACTIVATED,
    AUDIT_ACTION_PERMANENT_HEAT_SOURCE_UPDATED,
    AUDIT_RESULT_SUCCESS,
    RESOURCE_TYPE_PERMANENT_HEAT_SOURCE,
    AuditContext,
    AuditService,
)

# The subset of permanent_heat_source columns that participate in the
# cross-field invariants (paired normal-time, paired FRP, FRP range) or
# their own independent range check -- zone_id/source_name/is_active are
# deliberately excluded: zone_id has its own dedicated
# active-monitoring-zone reference check, source_name has no invariant
# beyond the schema's own length/non-empty check, and is_active has no
# invariant at all.
_EFFECTIVE_STATE_FIELDS = (
    "source_type",
    "latitude",
    "longitude",
    "radius_meter",
    "normal_start_time",
    "normal_end_time",
    "normal_frp_min",
    "normal_frp_max",
)


class PermanentHeatSourceNotFoundError(Exception):
    """Raised when no permanent_heat_source row exists for the given id."""


class InvalidMonitoringZoneReferenceError(Exception):
    """Raised when a source's zone_id does not reference an existing,
    active monitoring_zone."""


class InvalidPermanentHeatSourceFieldsError(ValueError):
    """Raised when the effective final field state -- current stored
    values merged with an update's explicitly-supplied fields, or a
    create request's own fields -- violates a cross-field invariant:
    paired normal-time fields, paired FRP fields, FRP range, or an
    out-of-range coordinate/radius/source_type. Never carries a raw
    invalid value in its message."""


class PermanentHeatSourcePersistenceError(Exception):
    """Raised for an unexpected database failure. Never carries the
    original driver exception's raw text -- only a generic, safe
    description. The original exception remains available via __cause__
    for internal diagnostics only, never for display to a caller."""


def _validate_effective_state(effective: dict[str, Any]) -> None:
    """Validates one fully-merged candidate row (see
    PermanentHeatSourceService.create()/update()) before any ORM
    mutation happens. Defense in depth for the independent fields
    (source_type/latitude/longitude/radius_meter would already have
    been rejected by the schema layer if newly supplied, and are
    guaranteed already-valid if left untouched from a stored row created
    through this same path) -- the cross-field pair/range checks are the
    ones a single request payload alone can never fully verify, since an
    update may supply only one side of an already-configured pair."""
    if effective["source_type"] not in PERMANENT_HEAT_SOURCE_TYPES:
        raise InvalidPermanentHeatSourceFieldsError("source_type is not one of the approved values")

    latitude = effective["latitude"]
    if latitude is None or not (-90.0 <= latitude <= 90.0):
        raise InvalidPermanentHeatSourceFieldsError("latitude is outside its valid range")

    longitude = effective["longitude"]
    if longitude is None or not (-180.0 <= longitude <= 180.0):
        raise InvalidPermanentHeatSourceFieldsError("longitude is outside its valid range")

    radius_meter = effective["radius_meter"]
    if radius_meter is None or radius_meter <= 0:
        raise InvalidPermanentHeatSourceFieldsError("radius_meter must be greater than zero")

    start = effective["normal_start_time"]
    end = effective["normal_end_time"]
    if (start is None) != (end is None):
        raise InvalidPermanentHeatSourceFieldsError(
            "normal_start_time and normal_end_time must both be set or both be null"
        )

    frp_min = effective["normal_frp_min"]
    frp_max = effective["normal_frp_max"]
    if (frp_min is None) != (frp_max is None):
        raise InvalidPermanentHeatSourceFieldsError(
            "normal_frp_min and normal_frp_max must both be set or both be null"
        )
    if frp_min is not None and frp_max is not None and frp_max < frp_min:
        raise InvalidPermanentHeatSourceFieldsError(
            "normal_frp_max must be greater than or equal to normal_frp_min"
        )


class PermanentHeatSourceService:
    """List/create/update/deactivate for permanent_heat_source (Phase
    2.9C1).

    Owns every transaction boundary: PermanentHeatSourceRepository and
    AuditService here only ever flush, never commit or roll back. Every
    audit row this service writes is added to the same transaction as
    the business mutation it accompanies -- a single self._db.commit()
    persists both together, and a single rollback on failure discards
    both (including when the failure originates from the audit write
    itself, since it shares the same try/except as the mutation). This
    mirrors MonitoringZoneService's transaction ownership exactly.

    No cache invalidation is performed anywhere in this service --
    heat_source_classification_service.py (Phase 2.9B) retains no
    cross-call cache of permanent_heat_source data or geometry (unlike
    monitoring_zone's PreparedGeometryCache; a permanent_heat_source has
    no geometry_version to key a cache by), so a management mutation
    here needs nothing invalidated.

    Overlapping sources and duplicate source_name values remain allowed
    (approved Phase 2.9A decision, unchanged here) -- this service never
    adds a uniqueness check beyond what the schema/model already
    enforce.
    """

    def __init__(
        self,
        db: Session,
        *,
        permanent_heat_source_repository: PermanentHeatSourceRepository | None = None,
        monitoring_zone_repository: MonitoringZoneRepository | None = None,
        audit_service: AuditService | None = None,
    ) -> None:
        self._db = db
        self._sources = permanent_heat_source_repository or PermanentHeatSourceRepository(db)
        self._zones = monitoring_zone_repository or MonitoringZoneRepository(db)
        self._audit = audit_service or AuditService(db)

    def list(
        self,
        *,
        skip: int = 0,
        limit: int = 100,
        zone_id: int | None = None,
        source_type: str | None = None,
        is_active: bool | None = None,
    ) -> list[PermanentHeatSource]:
        return self._sources.list(
            skip=skip, limit=limit, zone_id=zone_id, source_type=source_type, is_active=is_active
        )

    def get_by_id(self, source_id: int) -> PermanentHeatSource:
        source = self._sources.get_by_id(source_id)
        if source is None:
            raise PermanentHeatSourceNotFoundError(source_id)
        return source

    def _require_active_monitoring_zone(self, zone_id: int) -> None:
        zone = self._zones.get_by_id(zone_id)
        if zone is None or not zone.is_active:
            raise InvalidMonitoringZoneReferenceError(zone_id)

    def _audit_metadata(self, source: PermanentHeatSource) -> dict[str, Any]:
        """Small, safe metadata only -- never source_name, latitude,
        longitude, radius_meter, normal times, FRP values, the request
        body, or raw exception text."""
        return {
            "zone_id": source.zone_id,
            "source_type": source.source_type,
            "is_active": source.is_active,
        }

    def create(
        self, *, fields: dict[str, Any], actor: AppUser, audit_context: AuditContext
    ) -> PermanentHeatSource:
        # Both checks below raise directly on any invalid input --
        # nothing is mutated yet, so there is nothing to roll back.
        self._require_active_monitoring_zone(fields["zone_id"])
        _validate_effective_state({name: fields.get(name) for name in _EFFECTIVE_STATE_FIELDS})

        try:
            source = self._sources.create(**fields)
            self._audit.record(
                action=AUDIT_ACTION_PERMANENT_HEAT_SOURCE_CREATED,
                resource_type=RESOURCE_TYPE_PERMANENT_HEAT_SOURCE,
                resource_id=str(source.source_id),
                result=AUDIT_RESULT_SUCCESS,
                context=audit_context,
                actor_user_id=actor.user_id,
                metadata=self._audit_metadata(source),
            )
            self._db.commit()
        except SQLAlchemyError as exc:
            self._db.rollback()
            raise PermanentHeatSourcePersistenceError(
                "permanent heat source creation failed unexpectedly during persistence"
            ) from exc

        return source

    def update(
        self,
        source_id: int,
        *,
        changes: dict[str, Any],
        actor: AppUser,
        audit_context: AuditContext,
    ) -> PermanentHeatSource:
        source = self.get_by_id(source_id)

        if "zone_id" in changes:
            new_zone_id = changes["zone_id"]
            # An explicit null is itself an invalid reference (zone_id
            # is a required NOT NULL foreign key) -- reject it the same
            # way as any other invalid zone_id, rather than letting it
            # reach apply_changes() and fail later against the
            # database's own NOT NULL constraint.
            if new_zone_id is None:
                raise InvalidMonitoringZoneReferenceError(new_zone_id)
            if new_zone_id != source.zone_id:
                self._require_active_monitoring_zone(new_zone_id)

        # The effective final state -- current stored values merged with
        # the update's explicitly-supplied fields -- is validated before
        # any attribute on `source` is touched. `changes` (not this
        # merged dict) is what actually gets applied below, so a field
        # left out of the request keeps its already-valid stored value
        # exactly, and only the fields the caller actually supplied are
        # ever mutated.
        effective = {
            name: changes[name] if name in changes else getattr(source, name)
            for name in _EFFECTIVE_STATE_FIELDS
        }
        _validate_effective_state(effective)

        try:
            self._sources.apply_changes(source, changes)
            self._audit.record(
                action=AUDIT_ACTION_PERMANENT_HEAT_SOURCE_UPDATED,
                resource_type=RESOURCE_TYPE_PERMANENT_HEAT_SOURCE,
                resource_id=str(source.source_id),
                result=AUDIT_RESULT_SUCCESS,
                context=audit_context,
                actor_user_id=actor.user_id,
                metadata=self._audit_metadata(source),
            )
            self._db.commit()
        except SQLAlchemyError as exc:
            self._db.rollback()
            raise PermanentHeatSourcePersistenceError(
                "permanent heat source update failed unexpectedly during persistence"
            ) from exc

        return source

    def deactivate(
        self, source_id: int, *, actor: AppUser, audit_context: AuditContext
    ) -> PermanentHeatSource:
        """Deactivates through the existing is_active field -- never a
        hard delete. Idempotent: deactivating an already-inactive row
        succeeds identically and still records exactly one audit row per
        call, matching MonitoringZoneService.deactivate()'s behavior
        exactly."""
        source = self.get_by_id(source_id)

        try:
            self._sources.apply_changes(source, {"is_active": False})
            self._audit.record(
                action=AUDIT_ACTION_PERMANENT_HEAT_SOURCE_DEACTIVATED,
                resource_type=RESOURCE_TYPE_PERMANENT_HEAT_SOURCE,
                resource_id=str(source.source_id),
                result=AUDIT_RESULT_SUCCESS,
                context=audit_context,
                actor_user_id=actor.user_id,
                metadata=self._audit_metadata(source),
            )
            self._db.commit()
        except SQLAlchemyError as exc:
            self._db.rollback()
            raise PermanentHeatSourcePersistenceError(
                "permanent heat source deactivation failed unexpectedly during persistence"
            ) from exc

        return source
