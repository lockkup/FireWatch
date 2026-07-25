from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.burn_permission import BurnPermission

_APPROVED_STATUS = "approved"


class BurnPermissionRepository:
    """Persistence-only access to burn_permission (Phase 2.9A).

    Deliberately contains no business logic or classification math --
    that belongs to a future Phase 2.9B classifier service, not here.
    This class only ever flushes, never commits or rolls back the outer
    transaction. No hard-delete method -- a permit is deactivated only
    by changing permission_status (e.g. to 'revoked'/'cancelled'), which
    belongs to a future service layer, not this phase.
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    def create(
        self,
        *,
        zone_id: int,
        approval_reference: str,
        permission_type: str,
        start_datetime: datetime,
        end_datetime: datetime,
        responsible_name: str,
        contact_phone: str | None = None,
        permission_status: str = "pending",
    ) -> BurnPermission:
        permission = BurnPermission(
            zone_id=zone_id,
            approval_reference=approval_reference,
            permission_type=permission_type,
            start_datetime=start_datetime,
            end_datetime=end_datetime,
            responsible_name=responsible_name,
            contact_phone=contact_phone,
            permission_status=permission_status,
        )
        self._db.add(permission)
        self._db.flush()
        return permission

    def get_by_id(self, permission_id: int) -> BurnPermission | None:
        return self._db.scalar(
            select(BurnPermission).where(BurnPermission.permission_id == permission_id)
        )

    # NOTE: list_valid_for_zone_at() is deliberately defined before any
    # future `list()` method would be -- see the identical
    # `list`-shadowing correction referenced in
    # permanent_heat_source_repository.py.
    def list_valid_for_zone_at(
        self, zone_id: int, detected_at_utc: datetime
    ) -> list[BurnPermission]:
        """Every currently-valid burn_permission row for one zone at
        `detected_at_utc` (naive UTC, matching
        satellite_hotspot.detected_at_utc), in deterministic primary-key
        order. "Currently valid" means permission_status == 'approved'
        AND detected_at_utc falls within the INCLUSIVE
        [start_datetime, end_datetime] interval -- a permit expiring or
        starting at exactly `detected_at_utc` still counts as valid.
        'future' and 'expired' permits (by this same inclusive interval)
        and any 'pending'/'revoked'/'cancelled' permit are excluded by
        this query, never by an in-memory filter. Overlapping valid
        permits are explicitly allowed (approved Phase 2.9A decision) --
        this returns all of them rather than choosing one; a future
        Phase 2.9B classifier decides how to combine multiple matches."""
        return list(
            self._db.scalars(
                select(BurnPermission)
                .where(BurnPermission.zone_id == zone_id)
                .where(BurnPermission.permission_status == _APPROVED_STATUS)
                .where(BurnPermission.start_datetime <= detected_at_utc)
                .where(BurnPermission.end_datetime >= detected_at_utc)
                .order_by(BurnPermission.permission_id)
            )
        )
