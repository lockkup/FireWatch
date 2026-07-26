from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.burn_permission import BurnPermission

_APPROVED_STATUS = "approved"


class BurnPermissionRepository:
    """Persistence-only access to burn_permission (Phase 2.9A;
    list()/apply_changes() added in Phase 2.9C2 for the management API).

    Deliberately contains no business logic or classification math --
    that belongs to heat_source_classification_service.py (Phase 2.9B),
    not here. This class only ever flushes, never commits or rolls back
    the outer transaction. No hard-delete method -- a permit is
    deactivated only by changing permission_status (e.g. to
    'revoked'/'cancelled') via apply_changes(), never by deleting the
    row (see BurnPermissionService, Phase 2.9C2).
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

    def get_by_id_for_update(self, permission_id: int) -> BurnPermission | None:
        """Row-locked read (SELECT ... FOR UPDATE) for a lifecycle-
        mutating operation (BurnPermissionService.update()/approve()/
        revoke()/cancel()) -- a concurrent transaction attempting this
        same locked read blocks until this transaction commits or rolls
        back, then observes the now-committed status, instead of two
        concurrent transactions both reading a stale 'pending' and both
        successfully overwriting each other (a lost update, with two
        contradictory audit rows). Exact same PK predicate as
        get_by_id() above, which remains unlocked and is still used for
        every read-only GET. Never commits or rolls back -- lock release
        is entirely the caller's normal commit()/rollback(), exactly
        like every other repository call in this class."""
        return self._db.scalar(
            select(BurnPermission).where(BurnPermission.permission_id == permission_id).with_for_update()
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

    def list(
        self,
        *,
        skip: int = 0,
        limit: int = 100,
        zone_id: int | None = None,
        permission_status: str | None = None,
        valid_at: datetime | None = None,
    ) -> list[BurnPermission]:
        """General-purpose listing for the management API (Phase 2.9C2)
        -- all filters are optional and additive; omitting all of them
        reproduces the original unfiltered, paginated listing exactly.

        valid_at (if supplied) only adds the inclusive
        [start_datetime, end_datetime] window predicate -- it never
        implies or forces permission_status='approved'. A caller that
        wants "legally valid right now" must supply both
        permission_status='approved' and valid_at explicitly; this
        method never silently narrows to approved-only the way
        list_valid_for_zone_at() does. The caller is responsible for
        rejecting a timezone-aware valid_at before calling this method
        -- naive-UTC is assumed here, matching every other datetime
        column in this table.

        Deliberately separate from list_valid_for_zone_at() above, which
        Phase 2.9B's classifier depends on for its exact contract
        (approved-only, always time-filtered, no pagination) -- this
        method never replaces or is called by that one."""
        stmt = select(BurnPermission).order_by(BurnPermission.permission_id)
        if zone_id is not None:
            stmt = stmt.where(BurnPermission.zone_id == zone_id)
        if permission_status is not None:
            stmt = stmt.where(BurnPermission.permission_status == permission_status)
        if valid_at is not None:
            stmt = stmt.where(BurnPermission.start_datetime <= valid_at).where(
                BurnPermission.end_datetime >= valid_at
            )
        stmt = stmt.offset(skip).limit(limit)
        return list(self._db.scalars(stmt))

    def apply_changes(self, permission: BurnPermission, changes: dict[str, Any]) -> None:
        """Apply an already-decided set of field changes to an existing
        row. Never decides *what* changed -- the caller
        (BurnPermissionService) has already computed `changes`."""
        for field_name, value in changes.items():
            setattr(permission, field_name, value)
        self._db.flush()
