from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.permanent_heat_source import PermanentHeatSource


class PermanentHeatSourceRepository:
    """Persistence-only access to permanent_heat_source (Phase 2.9A).

    Deliberately contains no business logic or classification math --
    that belongs to a future Phase 2.9B classifier service, not here.
    This class only ever flushes, never commits or rolls back the outer
    transaction. No hard-delete method -- deactivation (a normal
    is_active mutation) belongs to a future service layer, not this
    phase, and there is no update method here at all yet (Phase 2.9A is
    create/read only).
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
