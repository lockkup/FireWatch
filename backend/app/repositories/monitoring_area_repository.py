from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.monitoring_area import MonitoringArea


class MonitoringAreaRepository:
    """Persistence-only access to monitoring_area.

    Deliberately contains no business logic: duplicate-code decisions,
    field-diff computation, and transaction orchestration
    (commit/rollback) all belong to MonitoringAreaService, not here --
    this class only ever flushes, never commits or rolls back the outer
    transaction. No hard delete -- deactivation is a normal attribute
    mutation applied through apply_changes(), same as any other field.
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    # NOTE: list_active_with_boundary() is deliberately defined before
    # list() below -- a `-> list[MonitoringArea]` return annotation
    # written *after* a method named `list` is defined would resolve
    # `list` against this class's own `list` method (shadowed in the
    # class body's namespace at definition time), not the builtin,
    # raising `TypeError: 'function' object is not subscriptable`.
    def list_active_with_boundary(self) -> list[MonitoringArea]:
        """Active monitoring areas with a configured boundary, in
        deterministic primary-key order -- the candidate set for
        polygon-containment resolution (Phase 2.6). Never used for
        containment math itself; that belongs to geometry_service."""
        return list(
            self._db.scalars(
                select(MonitoringArea)
                .where(MonitoringArea.is_active.is_(True))
                .where(MonitoringArea.boundary_geojson.isnot(None))
                .order_by(MonitoringArea.monitoring_area_id)
            )
        )

    def list(self, *, skip: int = 0, limit: int = 100) -> list[MonitoringArea]:
        return list(
            self._db.scalars(
                select(MonitoringArea)
                .order_by(MonitoringArea.monitoring_area_id)
                .offset(skip)
                .limit(limit)
            )
        )

    def get_by_id(self, monitoring_area_id: int) -> MonitoringArea | None:
        return self._db.scalar(
            select(MonitoringArea).where(MonitoringArea.monitoring_area_id == monitoring_area_id)
        )

    def get_by_id_for_update(self, monitoring_area_id: int) -> MonitoringArea | None:
        """Row-locked read (SELECT ... FOR UPDATE) for the web boundary
        editor's mutation (MonitoringAreaBoundaryService.update_boundary(),
        Phase 6.1E-R3) -- a concurrent transaction attempting this same
        locked read blocks until this transaction commits or rolls back,
        then observes the now-committed boundary_version, instead of two
        concurrent editors both reading a stale version and both
        successfully overwriting each other (a lost update). Exact same
        PK predicate as get_by_id() above, which remains unlocked and is
        still used for every read-only GET. Never commits or rolls back
        -- lock release is entirely up to the caller's own normal end-
        of-transaction handling, exactly like every other repository
        call in this class (mirrors
        BurnPermissionRepository.get_by_id_for_update())."""
        return self._db.scalar(
            select(MonitoringArea)
            .where(MonitoringArea.monitoring_area_id == monitoring_area_id)
            .with_for_update()
        )

    def find_by_area_code(self, area_code: str) -> MonitoringArea | None:
        return self._db.scalar(select(MonitoringArea).where(MonitoringArea.area_code == area_code))

    def add(self, monitoring_area: MonitoringArea) -> MonitoringArea:
        self._db.add(monitoring_area)
        self._db.flush()
        return monitoring_area

    def apply_changes(self, monitoring_area: MonitoringArea, changes: dict[str, Any]) -> None:
        """Apply an already-decided set of field changes to an existing
        row. Never decides *what* changed -- the caller (the service) has
        already computed `changes`."""
        for field_name, value in changes.items():
            setattr(monitoring_area, field_name, value)
        self._db.flush()
