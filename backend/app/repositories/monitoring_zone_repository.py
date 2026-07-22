from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.monitoring_zone import MonitoringZone


class MonitoringZoneRepository:
    """Persistence-only access to monitoring_zone (Phase 2.7A).

    Deliberately contains no business logic -- transaction orchestration
    (commit/rollback) belongs to a later phase's MonitoringZoneService,
    not here. This class only ever flushes, never commits or rolls back
    the outer transaction. No hard delete -- deactivation is a normal
    attribute mutation applied through apply_changes(), same as any
    other field.
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    # NOTE: list_active_for_monitoring_area() is deliberately defined
    # before list() below -- a `-> list[MonitoringZone]` return
    # annotation written *after* a method named `list` is defined would
    # resolve `list` against this class's own `list` method (shadowed in
    # the class body's namespace at definition time), not the builtin,
    # raising `TypeError: 'function' object is not subscriptable` (see
    # the identical correction in monitoring_area_repository.py).
    def list_active_for_monitoring_area(self, monitoring_area_id: int) -> list[MonitoringZone]:
        """Active zones belonging to one monitoring_area, in
        deterministic primary-key order -- the candidate set for
        zone_classification_service.classify_point(). Never used for
        containment math itself; that belongs to
        zone_classification_service."""
        return list(
            self._db.scalars(
                select(MonitoringZone)
                .where(MonitoringZone.monitoring_area_id == monitoring_area_id)
                .where(MonitoringZone.is_active.is_(True))
                .order_by(MonitoringZone.zone_id)
            )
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
        """General-purpose listing for the management API (Phase 2.7B) --
        all three filters are optional and additive; omitting all three
        reproduces the original unfiltered, paginated listing exactly."""
        stmt = select(MonitoringZone).order_by(MonitoringZone.zone_id)
        if monitoring_area_id is not None:
            stmt = stmt.where(MonitoringZone.monitoring_area_id == monitoring_area_id)
        if area_type_id is not None:
            stmt = stmt.where(MonitoringZone.area_type_id == area_type_id)
        if is_active is not None:
            stmt = stmt.where(MonitoringZone.is_active.is_(is_active))
        stmt = stmt.offset(skip).limit(limit)
        return list(self._db.scalars(stmt))

    def get_by_id(self, zone_id: int) -> MonitoringZone | None:
        return self._db.scalar(select(MonitoringZone).where(MonitoringZone.zone_id == zone_id))

    def add(self, zone: MonitoringZone) -> MonitoringZone:
        self._db.add(zone)
        self._db.flush()
        return zone

    def apply_changes(self, zone: MonitoringZone, changes: dict[str, Any]) -> None:
        """Apply an already-decided set of field changes to an existing
        row. Never decides *what* changed -- the caller (a future
        MonitoringZoneService) has already computed `changes`."""
        for field_name, value in changes.items():
            setattr(zone, field_name, value)
        self._db.flush()
