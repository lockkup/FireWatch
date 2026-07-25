from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.permanent_heat_source import PermanentHeatSource


class PermanentHeatSourceRepository:
    """Persistence-only access to permanent_heat_source (Phase 2.9A;
    list()/apply_changes() added in Phase 2.9C1 for the management API).

    Deliberately contains no business logic or classification math --
    that belongs to heat_source_classification_service.py (Phase 2.9B),
    not here. This class only ever flushes, never commits or rolls back
    the outer transaction. No hard-delete method -- deactivation is a
    normal is_active mutation applied through apply_changes(), same as
    any other field (see PermanentHeatSourceService, Phase 2.9C1).
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    def create(
        self,
        *,
        zone_id: int,
        source_name: str,
        source_type: str,
        latitude,
        longitude,
        radius_meter,
        normal_start_time=None,
        normal_end_time=None,
        normal_frp_min=None,
        normal_frp_max=None,
        is_active: bool = True,
    ) -> PermanentHeatSource:
        source = PermanentHeatSource(
            zone_id=zone_id,
            source_name=source_name,
            source_type=source_type,
            latitude=latitude,
            longitude=longitude,
            radius_meter=radius_meter,
            normal_start_time=normal_start_time,
            normal_end_time=normal_end_time,
            normal_frp_min=normal_frp_min,
            normal_frp_max=normal_frp_max,
            is_active=is_active,
        )
        self._db.add(source)
        self._db.flush()
        return source

    def get_by_id(self, source_id: int) -> PermanentHeatSource | None:
        return self._db.scalar(
            select(PermanentHeatSource).where(PermanentHeatSource.source_id == source_id)
        )

    # NOTE: list_active_by_zone() is deliberately defined before any
    # future `list()` method would be -- a `-> list[PermanentHeatSource]`
    # return annotation written *after* a method literally named `list`
    # would resolve `list` against this class's own method (shadowed in
    # the class body's namespace at definition time), not the builtin
    # (see the identical correction in monitoring_area_repository.py and
    # monitoring_zone_repository.py).
    def list_active_by_zone(self, zone_id: int) -> list[PermanentHeatSource]:
        """Every active permanent_heat_source row for one zone, in
        deterministic primary-key order. Overlapping sources are
        explicitly allowed (approved Phase 2.9A decision) -- this
        returns all of them rather than choosing one; a future Phase
        2.9B classifier decides how to combine multiple matches."""
        return list(
            self._db.scalars(
                select(PermanentHeatSource)
                .where(PermanentHeatSource.zone_id == zone_id)
                .where(PermanentHeatSource.is_active.is_(True))
                .order_by(PermanentHeatSource.source_id)
            )
        )

    def list(
        self,
        *,
        skip: int = 0,
        limit: int = 100,
        zone_id: int | None = None,
        source_type: str | None = None,
        is_active: bool | None = None,
    ) -> list[PermanentHeatSource]:
        """General-purpose listing for the management API (Phase 2.9C1) --
        all three filters are optional and additive; omitting all three
        reproduces the original unfiltered, paginated listing exactly.
        Deliberately separate from list_active_by_zone() above, which
        Phase 2.9B's classifier depends on for its exact contract
        (zone_id + is_active=True only, no pagination) -- this method
        never replaces or is called by that one."""
        stmt = select(PermanentHeatSource).order_by(PermanentHeatSource.source_id)
        if zone_id is not None:
            stmt = stmt.where(PermanentHeatSource.zone_id == zone_id)
        if source_type is not None:
            stmt = stmt.where(PermanentHeatSource.source_type == source_type)
        if is_active is not None:
            stmt = stmt.where(PermanentHeatSource.is_active.is_(is_active))
        stmt = stmt.offset(skip).limit(limit)
        return list(self._db.scalars(stmt))

    def apply_changes(self, source: PermanentHeatSource, changes: dict[str, Any]) -> None:
        """Apply an already-decided set of field changes to an existing
        row. Never decides *what* changed -- the caller
        (PermanentHeatSourceService) has already computed `changes`."""
        for field_name, value in changes.items():
            setattr(source, field_name, value)
        self._db.flush()
