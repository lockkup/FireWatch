from contextlib import contextmanager
from datetime import datetime
from typing import Any, Iterator

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.burn_permission import BurnPermission
from app.models.user import AppUser
from app.repositories.burn_permission_repository import BurnPermissionRepository
from app.repositories.monitoring_zone_repository import MonitoringZoneRepository
from app.services.audit_service import (
    AUDIT_ACTION_BURN_PERMISSION_APPROVED,
    AUDIT_ACTION_BURN_PERMISSION_CANCELLED,
    AUDIT_ACTION_BURN_PERMISSION_CREATED,
    AUDIT_ACTION_BURN_PERMISSION_REVOKED,
    AUDIT_ACTION_BURN_PERMISSION_UPDATED,
    AUDIT_RESULT_SUCCESS,
    RESOURCE_TYPE_BURN_PERMISSION,
    AuditContext,
    AuditService,
)

# Approved lifecycle (Phase 2.9C2 section C). No new status is ever
# added -- these four are exactly BURN_PERMISSION_STATUSES
# (app/core/constants.py). 'future'/'current'/'expired' are never
# stored; they are derived only from start_datetime/end_datetime at
# query time (see BurnPermissionRepository.list_valid_for_zone_at(),
# untouched by this phase).
_STATUS_PENDING = "pending"
_STATUS_APPROVED = "approved"
_STATUS_REVOKED = "revoked"
_STATUS_CANCELLED = "cancelled"

# The subset of burn_permission columns that participate in the
# cross-field invariant (start_datetime < end_datetime) or an
# independent "cannot become null/empty" check -- zone_id has its own
# dedicated active-monitoring-zone reference check, and contact_phone
# has no invariant at all (None is always valid; explicit clearing to
# None is an approved operation, not an error).
_EFFECTIVE_STATE_FIELDS = (
    "approval_reference",
    "permission_type",
    "start_datetime",
    "end_datetime",
    "responsible_name",
)


class BurnPermissionNotFoundError(Exception):
    """Raised when no burn_permission row exists for the given id."""


class InvalidMonitoringZoneReferenceError(Exception):
    """Raised when a permission's zone_id does not reference an
    existing, active monitoring_zone."""


class InvalidBurnPermissionFieldsError(ValueError):
    """Raised when the effective final field state -- current stored
    values merged with an update's explicitly-supplied fields, or a
    create/list request's own fields -- violates a cross-field
    invariant: a required field turned null/empty, a timezone-aware
    datetime, or start_datetime not strictly before end_datetime. Never
    carries a raw invalid value in its message."""


class InvalidPermissionTransitionError(Exception):
    """Raised when a requested lifecycle transition -- or a general
    field update while the permission is not pending -- is not allowed
    from the permission's current status (Phase 2.9C2's approved
    transition matrix: pending->approved, pending->cancelled,
    approved->revoked only; everything else, including any transition
    out of a terminal revoked/cancelled state or a repeated
    approve/revoke/cancel, is rejected here). Never carries request
    data beyond the two status labels involved."""

    def __init__(self, current_status: str, requested_status: str) -> None:
        self.current_status = current_status
        self.requested_status = requested_status
        super().__init__(f"cannot transition from '{current_status}' to '{requested_status}'")


class BurnPermissionPersistenceError(Exception):
    """Raised for an unexpected database failure. Never carries the
    original driver exception's raw text -- only a generic, safe
    description. The original exception remains available via __cause__
    for internal diagnostics only, never for display to a caller."""


def _is_naive(value: datetime) -> bool:
    return value.tzinfo is None or value.tzinfo.utcoffset(value) is None


def _validate_effective_state(effective: dict[str, Any]) -> None:
    """Validates one fully-merged candidate row (see
    BurnPermissionService.create()/update()) before any ORM mutation
    happens. Defense in depth for fields already rejected by the schema
    layer if newly supplied, and guaranteed already-valid if left
    untouched from a stored row created through this same path -- the
    cross-field range check is the one a single request payload alone
    can never fully verify, since an update may supply only one side of
    an already-valid range."""
    for field_name in ("approval_reference", "permission_type", "responsible_name"):
        value = effective[field_name]
        if value is None or (isinstance(value, str) and value.strip() == ""):
            raise InvalidBurnPermissionFieldsError(f"{field_name} must not be null or empty")

    start = effective["start_datetime"]
    end = effective["end_datetime"]
    if start is None or not isinstance(start, datetime) or not _is_naive(start):
        raise InvalidBurnPermissionFieldsError("start_datetime must be a naive UTC datetime")
    if end is None or not isinstance(end, datetime) or not _is_naive(end):
        raise InvalidBurnPermissionFieldsError("end_datetime must be a naive UTC datetime")
    if start >= end:
        raise InvalidBurnPermissionFieldsError("start_datetime must be strictly before end_datetime")


class BurnPermissionService:
    """List/create/update/approve/revoke/cancel for burn_permission
    (Phase 2.9C2).

    Owns every transaction boundary: BurnPermissionRepository and
    AuditService here only ever flush, never commit or roll back. Every
    audit row this service writes is added to the same transaction as
    the business mutation it accompanies -- a single self._db.commit()
    persists both together, and a single rollback on failure discards
    both. This mirrors PermanentHeatSourceService's (and
    MonitoringZoneService's) transaction ownership exactly.

    No cache invalidation is performed anywhere in this service, and
    classifier code (heat_source_classification_service.py, Phase 2.9B)
    is never called from here -- management mutations only ever change
    stored rows; the classifier always re-reads fresh via its own
    repository calls on its own schedule.

    Overlapping permissions and duplicate approval_reference values
    remain allowed (approved Phase 2.9A decision, unchanged here) --
    this service never adds a uniqueness check beyond what the
    schema/model already enforce.
    """

    def __init__(
        self,
        db: Session,
        *,
        burn_permission_repository: BurnPermissionRepository | None = None,
        monitoring_zone_repository: MonitoringZoneRepository | None = None,
        audit_service: AuditService | None = None,
    ) -> None:
        self._db = db
        self._permissions = burn_permission_repository or BurnPermissionRepository(db)
        self._zones = monitoring_zone_repository or MonitoringZoneRepository(db)
        self._audit = audit_service or AuditService(db)

    def list(
        self,
        *,
        skip: int = 0,
        limit: int = 100,
        zone_id: int | None = None,
        permission_status: str | None = None,
        valid_at: datetime | None = None,
    ) -> list[BurnPermission]:
        if valid_at is not None and not _is_naive(valid_at):
            raise InvalidBurnPermissionFieldsError("valid_at must be a naive UTC datetime")
        return self._permissions.list(
            skip=skip, limit=limit, zone_id=zone_id, permission_status=permission_status, valid_at=valid_at
        )

    def get_by_id(self, permission_id: int) -> BurnPermission:
        permission = self._permissions.get_by_id(permission_id)
        if permission is None:
            raise BurnPermissionNotFoundError(permission_id)
        return permission

    def _get_for_update(self, permission_id: int) -> BurnPermission:
        """Row-locked read for every lifecycle-mutating operation
        (update/approve/revoke/cancel) -- see
        BurnPermissionRepository.get_by_id_for_update()'s docstring for
        the concurrency defect this closes. The plain, unlocked
        get_by_id() above remains the read path for the GET endpoint,
        which never mutates anything and so never needs a lock."""
        permission = self._permissions.get_by_id_for_update(permission_id)
        if permission is None:
            raise BurnPermissionNotFoundError(permission_id)
        return permission

    @contextmanager
    def _locked_transaction(self) -> Iterator[None]:
        """Ensures the transaction _get_for_update() begins -- and, if a
        row is found, the row lock it acquires -- always ends in exactly
        one commit or rollback, even when a post-lock business-rule
        check (wrong lifecycle status, invalid changed zone, invalid
        final state, or not-found) fails before _finalize_mutation() is
        ever reached. Without this, the lock/transaction was left open
        for the rest of the request, released only implicitly whenever
        the surrounding session is eventually closed -- instead of
        immediately, the moment the business rule fails.

        Domain exceptions (BurnPermissionNotFoundError,
        InvalidPermissionTransitionError,
        InvalidMonitoringZoneReferenceError,
        InvalidBurnPermissionFieldsError) are rolled back and re-raised
        completely unchanged -- never converted into a persistence
        error. A SQLAlchemyError (e.g. from the locked read itself, or
        from the active-zone lookup) is rolled back and re-raised as the
        existing sanitized BurnPermissionPersistenceError, matching
        _finalize_mutation()'s own convention exactly.

        This never calls commit() itself, and _finalize_mutation()
        already converts any SQLAlchemyError it sees into
        BurnPermissionPersistenceError before it would reach here -- so
        a successful mutation's own commit, and _finalize_mutation()'s
        own rollback-and-resanitize on failure, both pass through this
        context manager untouched; nothing here can double-commit or
        double-rollback either of those paths.
        """
        try:
            yield
        except (
            BurnPermissionNotFoundError,
            InvalidPermissionTransitionError,
            InvalidMonitoringZoneReferenceError,
            InvalidBurnPermissionFieldsError,
        ):
            self._db.rollback()
            raise
        except SQLAlchemyError as exc:
            self._db.rollback()
            raise BurnPermissionPersistenceError(
                "burn permission mutation failed unexpectedly during persistence"
            ) from exc

    def _require_active_monitoring_zone(self, zone_id: int) -> None:
        zone = self._zones.get_by_id(zone_id)
        if zone is None or not zone.is_active:
            raise InvalidMonitoringZoneReferenceError(zone_id)

    def _audit_metadata(self, permission: BurnPermission) -> dict[str, Any]:
        """Small, safe metadata only -- never approval_reference,
        responsible_name, contact_phone, start_datetime, end_datetime,
        the request body, or raw exception text."""
        return {
            "zone_id": permission.zone_id,
            "permission_type": permission.permission_type,
            "permission_status": permission.permission_status,
        }

    def _finalize_mutation(
        self,
        *,
        permission: BurnPermission,
        changes: dict[str, Any],
        action: str,
        actor: AppUser,
        audit_context: AuditContext,
    ) -> BurnPermission:
        try:
            self._permissions.apply_changes(permission, changes)
            self._audit.record(
                action=action,
                resource_type=RESOURCE_TYPE_BURN_PERMISSION,
                resource_id=str(permission.permission_id),
                result=AUDIT_RESULT_SUCCESS,
                context=audit_context,
                actor_user_id=actor.user_id,
                metadata=self._audit_metadata(permission),
            )
            self._db.commit()
        except SQLAlchemyError as exc:
            self._db.rollback()
            raise BurnPermissionPersistenceError(
                "burn permission mutation failed unexpectedly during persistence"
            ) from exc

        return permission

    def create(
        self, *, fields: dict[str, Any], actor: AppUser, audit_context: AuditContext
    ) -> BurnPermission:
        # Both checks below raise directly on any invalid input --
        # nothing is mutated yet, so there is nothing to roll back.
        self._require_active_monitoring_zone(fields["zone_id"])
        _validate_effective_state({name: fields.get(name) for name in _EFFECTIVE_STATE_FIELDS})

        try:
            # permission_status is never taken from `fields` -- the
            # schema layer (BurnPermissionCreate) has no such field at
            # all, so BurnPermissionRepository.create()'s own
            # permission_status="pending" default always applies here.
            permission = self._permissions.create(**fields)
            self._audit.record(
                action=AUDIT_ACTION_BURN_PERMISSION_CREATED,
                resource_type=RESOURCE_TYPE_BURN_PERMISSION,
                resource_id=str(permission.permission_id),
                result=AUDIT_RESULT_SUCCESS,
                context=audit_context,
                actor_user_id=actor.user_id,
                metadata=self._audit_metadata(permission),
            )
            self._db.commit()
        except SQLAlchemyError as exc:
            self._db.rollback()
            raise BurnPermissionPersistenceError(
                "burn permission creation failed unexpectedly during persistence"
            ) from exc

        return permission

    def update(
        self,
        permission_id: int,
        *,
        changes: dict[str, Any],
        actor: AppUser,
        audit_context: AuditContext,
    ) -> BurnPermission:
        with self._locked_transaction():
            permission = self._get_for_update(permission_id)

            # General PUT updates are allowed only while pending -- once
            # approved, only the revoke action is allowed; a terminal
            # revoked/cancelled permission can never be edited either.
            if permission.permission_status != _STATUS_PENDING:
                raise InvalidPermissionTransitionError(permission.permission_status, "field update")

            if "zone_id" in changes:
                new_zone_id = changes["zone_id"]
                # An explicit null is itself an invalid reference
                # (zone_id is a required NOT NULL foreign key) -- reject
                # it the same way as any other invalid zone_id, before
                # it ever reaches apply_changes().
                if new_zone_id is None:
                    raise InvalidMonitoringZoneReferenceError(new_zone_id)
                if new_zone_id != permission.zone_id:
                    self._require_active_monitoring_zone(new_zone_id)

            # The effective final state -- current stored values merged
            # with the update's explicitly-supplied fields -- is
            # validated before any attribute on `permission` is touched.
            # `changes` (not this merged dict) is what actually gets
            # applied below, so a field left out of the request keeps
            # its already-valid stored value exactly, and only the
            # fields the caller actually supplied are ever mutated.
            effective = {
                name: changes[name] if name in changes else getattr(permission, name)
                for name in _EFFECTIVE_STATE_FIELDS
            }
            _validate_effective_state(effective)

            return self._finalize_mutation(
                permission=permission,
                changes=changes,
                action=AUDIT_ACTION_BURN_PERMISSION_UPDATED,
                actor=actor,
                audit_context=audit_context,
            )

    def approve(self, permission_id: int, *, actor: AppUser, audit_context: AuditContext) -> BurnPermission:
        with self._locked_transaction():
            permission = self._get_for_update(permission_id)
            if permission.permission_status != _STATUS_PENDING:
                raise InvalidPermissionTransitionError(permission.permission_status, _STATUS_APPROVED)

            return self._finalize_mutation(
                permission=permission,
                changes={"permission_status": _STATUS_APPROVED},
                action=AUDIT_ACTION_BURN_PERMISSION_APPROVED,
                actor=actor,
                audit_context=audit_context,
            )

    def cancel(self, permission_id: int, *, actor: AppUser, audit_context: AuditContext) -> BurnPermission:
        with self._locked_transaction():
            permission = self._get_for_update(permission_id)
            if permission.permission_status != _STATUS_PENDING:
                raise InvalidPermissionTransitionError(permission.permission_status, _STATUS_CANCELLED)

            return self._finalize_mutation(
                permission=permission,
                changes={"permission_status": _STATUS_CANCELLED},
                action=AUDIT_ACTION_BURN_PERMISSION_CANCELLED,
                actor=actor,
                audit_context=audit_context,
            )

    def revoke(self, permission_id: int, *, actor: AppUser, audit_context: AuditContext) -> BurnPermission:
        with self._locked_transaction():
            permission = self._get_for_update(permission_id)
            if permission.permission_status != _STATUS_APPROVED:
                raise InvalidPermissionTransitionError(permission.permission_status, _STATUS_REVOKED)

            return self._finalize_mutation(
                permission=permission,
                changes={"permission_status": _STATUS_REVOKED},
                action=AUDIT_ACTION_BURN_PERMISSION_REVOKED,
                actor=actor,
                audit_context=audit_context,
            )
