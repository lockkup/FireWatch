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
