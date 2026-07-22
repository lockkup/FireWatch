from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.area_type import AreaType


class AreaTypeRepository:
    """Persistence-only access to area_type.

    Deliberately contains no business logic: duplicate-code decisions,
    field-diff computation, and transaction orchestration
    (commit/rollback) all belong to AreaTypeService, not here -- this
    class only ever flushes, never commits or rolls back the outer
    transaction. No hard delete -- deactivation is a normal attribute
    mutation applied through apply_changes(), same as any other field.
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    def list(self, *, skip: int = 0, limit: int = 100) -> list[AreaType]:
        return list(
            self._db.scalars(
                select(AreaType).order_by(AreaType.area_type_id).offset(skip).limit(limit)
            )
        )

    def get_by_id(self, area_type_id: int) -> AreaType | None:
        return self._db.scalar(select(AreaType).where(AreaType.area_type_id == area_type_id))

    def find_by_type_code(self, type_code: str) -> AreaType | None:
        return self._db.scalar(select(AreaType).where(AreaType.type_code == type_code))

    def add(self, area_type: AreaType) -> AreaType:
        self._db.add(area_type)
        self._db.flush()
        return area_type

    def apply_changes(self, area_type: AreaType, changes: dict[str, Any]) -> None:
        """Apply an already-decided set of field changes to an existing
        row. Never decides *what* changed -- the caller (the service) has
        already computed `changes`."""
        for field_name, value in changes.items():
            setattr(area_type, field_name, value)
        self._db.flush()
