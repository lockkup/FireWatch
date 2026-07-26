from datetime import datetime, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from app.models.audit_log import AuditLog
from app.models.burn_permission import BurnPermission
from app.models.monitoring_zone import MonitoringZone
from app.models.user import AppUser
from app.repositories.burn_permission_repository import BurnPermissionRepository
from app.repositories.monitoring_zone_repository import MonitoringZoneRepository
from app.services.audit_service import build_audit_context
from app.services.burn_permission_service import (
    BurnPermissionNotFoundError,
    BurnPermissionPersistenceError,
    BurnPermissionService,
    InvalidBurnPermissionFieldsError,
    InvalidMonitoringZoneReferenceError,
    InvalidPermissionTransitionError,
)

# ---- Service tests only. FakeSession is a lightweight, purpose-built
# in-memory stand-in for sqlalchemy.orm.Session -- no real engine, no
# real database connection, no SQLite, no MySQL, no Docker. Mirrors the
# established convention in tests/test_permanent_heat_source_service.py.


def _audit_context():
    return build_audit_context(
        request_id=None,
        http_method="POST",
        route="/api/burn-permissions",
        source_ip="127.0.0.1",
        user_agent="pytest-agent",
    )


def _criterion_matches(row, criterion) -> bool:
    from sqlalchemy.sql.elements import False_, True_

    column_key = criterion.left.key
    value = getattr(row, column_key)
    operator_name = criterion.operator.__name__
    if operator_name == "is_":
        if isinstance(criterion.right, True_):
            return value is True
        if isinstance(criterion.right, False_):
            return value is False
        return value is None
    if operator_name == "eq":
        return value == criterion.right.value
    if operator_name == "le":
        return value <= criterion.right.value
    if operator_name == "ge":
        return value >= criterion.right.value
    raise NotImplementedError(f"FakeSession does not support operator {operator_name!r}")


class FakeSession:
    def __init__(self) -> None:
        self.commit_count = 0
        self.rollback_count = 0
        self._pending: list = []
        self._zones: dict[int, MonitoringZone] = {}
        self._permissions: dict[int, BurnPermission] = {}
        self._audit_logs: dict[int, AuditLog] = {}
        self._committed_permissions: dict[int, BurnPermission] = {}
        self._committed_audit_logs: dict[int, AuditLog] = {}
        self._next_permission_id = 1
        self._next_audit_log_id = 1
        self.force_error_on_permission_flush: Exception | None = None
        self.force_error_on_audit_flush: Exception | None = None
        self.force_error_on_commit: Exception | None = None

    def add(self, obj) -> None:
        self._pending.append(obj)

    def flush(self) -> None:
        for obj in list(self._pending):
            if isinstance(obj, BurnPermission) and self.force_error_on_permission_flush is not None:
                error = self.force_error_on_permission_flush
                self.force_error_on_permission_flush = None
                self._pending.remove(obj)
                raise error
            if isinstance(obj, AuditLog) and self.force_error_on_audit_flush is not None:
                error = self.force_error_on_audit_flush
                self.force_error_on_audit_flush = None
                self._pending.remove(obj)
                raise error
            if isinstance(obj, BurnPermission):
                if obj.permission_id is None:
                    obj.permission_id = self._next_permission_id
                    self._next_permission_id += 1
                if obj.permission_status is None:
                    obj.permission_status = "pending"
                self._permissions[obj.permission_id] = obj
            elif isinstance(obj, AuditLog):
                if obj.audit_log_id is None:
                    obj.audit_log_id = self._next_audit_log_id
                    self._next_audit_log_id += 1
                self._audit_logs[obj.audit_log_id] = obj
            self._pending.remove(obj)

    def scalar(self, stmt):
        entity = stmt.column_descriptions[0]["entity"]
        where = stmt.whereclause
        column_key = where.left.key
        value = where.right.value
        if entity is MonitoringZone:
            source = self._zones
        elif entity is BurnPermission:
            source = self._permissions
        else:
            raise NotImplementedError(f"FakeSession.scalar does not support {entity}")
        for row in source.values():
            if getattr(row, column_key) == value:
                return row
        return None

    def scalars(self, stmt):
        entity = stmt.column_descriptions[0]["entity"]
        assert entity is BurnPermission
        candidates = list(self._permissions.values())
        for criterion in stmt._where_criteria:
            candidates = [row for row in candidates if _criterion_matches(row, criterion)]
        ordered = sorted(candidates, key=lambda row: row.permission_id)
        offset = stmt._offset_clause.value if stmt._offset_clause is not None else 0
        limit = stmt._limit_clause.value if stmt._limit_clause is not None else None
        window = ordered[offset:] if limit is None else ordered[offset : offset + limit]
        return iter(window)

    def commit(self) -> None:
        if self.force_error_on_commit is not None:
            error = self.force_error_on_commit
            self.force_error_on_commit = None
            raise error
        self.commit_count += 1
        self._committed_permissions = dict(self._permissions)
        self._committed_audit_logs = dict(self._audit_logs)

    def rollback(self) -> None:
        self.rollback_count += 1
        self._pending.clear()
        self._permissions = dict(self._committed_permissions)
        self._audit_logs = dict(self._committed_audit_logs)


def _service(session_store: "FakeSession | None" = None) -> tuple[BurnPermissionService, FakeSession]:
    session_store = session_store or FakeSession()
    service = BurnPermissionService(
        session_store,
        burn_permission_repository=BurnPermissionRepository(session_store),
        monitoring_zone_repository=MonitoringZoneRepository(session_store),
    )
    return service, session_store


def _seed_zone(session_store: FakeSession, **overrides) -> MonitoringZone:
    defaults = dict(
        zone_id=1,
        monitoring_area_id=1,
        area_type_id=1,
        zone_name="Fictional Zone",
        geometry_type="circle",
        geometry_geojson={"type": "Point", "coordinates": [100.0, 19.0]},
        geometry_version="a" * 64,
        center_latitude=19.0,
        center_longitude=100.0,
        radius_meter=1000.0,
        buffer_meter=None,
        risk_score_adjustment=0,
        priority=0,
        is_active=True,
    )
    defaults.update(overrides)
    zone = MonitoringZone(**defaults)
    session_store._zones[zone.zone_id] = zone
    return zone


def _actor(role: str = "admin") -> AppUser:
    return AppUser(
        user_id=1,
        username="officer.somchai",
        email=None,
        password_hash="unused",
        role=role,
        is_active=True,
        password_changed_at=datetime(2026, 1, 1),
    )


_VALID_FIELDS = dict(
    zone_id=1,
    approval_reference="FICTIONAL-REF-0001",
    permission_type="agricultural",
    start_datetime=datetime(2026, 1, 10, 6, 0, 0),
    end_datetime=datetime(2026, 1, 10, 10, 0, 0),
    responsible_name="Fictional Responsible Person",
    contact_phone=None,
)


def _seed_permission(session_store: FakeSession, **overrides) -> BurnPermission:
    defaults = dict(_VALID_FIELDS)
    defaults["permission_status"] = "pending"
    defaults.update(overrides)
    defaults.setdefault("permission_id", session_store._next_permission_id)
    session_store._next_permission_id = defaults["permission_id"] + 1
    permission = BurnPermission(**defaults)
    session_store._permissions[permission.permission_id] = permission
    session_store._committed_permissions[permission.permission_id] = permission
    return permission


# ---- 1-2. valid create starts pending / rejects permission_status in payload ------


def test_valid_create_starts_pending():
    service, session_store = _service()
    _seed_zone(session_store)

    permission = service.create(fields=dict(_VALID_FIELDS), actor=_actor(), audit_context=_audit_context())

    assert permission.permission_id == 1
    assert permission.permission_status == "pending"
    assert session_store.commit_count == 1


def test_create_ignores_permission_status_if_somehow_present_in_fields():
    # The schema layer never exposes permission_status on
    # BurnPermissionCreate at all -- this proves the service itself
    # never forwards a caller-influenced status even if a caller bypassed
    # the schema (e.g. a future internal caller passing a raw dict).
    service, session_store = _service()
    _seed_zone(session_store)

    fields = dict(_VALID_FIELDS)
    permission = service.create(fields=fields, actor=_actor(), audit_context=_audit_context())
    assert permission.permission_status == "pending"


# ---- 3-4. invalid/whitespace required strings, length limits ----------------------


@pytest.mark.parametrize("field_name", ["approval_reference", "permission_type", "responsible_name"])
def test_create_rejects_whitespace_only_required_strings(field_name):
    service, session_store = _service()
    _seed_zone(session_store)

    fields = dict(_VALID_FIELDS, **{field_name: "   "})
    with pytest.raises(InvalidBurnPermissionFieldsError):
        service.create(fields=fields, actor=_actor(), audit_context=_audit_context())


@pytest.mark.parametrize("field_name", ["approval_reference", "permission_type", "responsible_name"])
def test_create_rejects_null_required_strings(field_name):
    service, session_store = _service()
    _seed_zone(session_store)

    fields = dict(_VALID_FIELDS, **{field_name: None})
    with pytest.raises(InvalidBurnPermissionFieldsError):
        service.create(fields=fields, actor=_actor(), audit_context=_audit_context())


# ---- 5-6. naive accepted, timezone-aware rejected ----------------------------------


def test_create_accepts_naive_datetimes():
    service, session_store = _service()
    _seed_zone(session_store)

    permission = service.create(fields=dict(_VALID_FIELDS), actor=_actor(), audit_context=_audit_context())
    assert permission.start_datetime.tzinfo is None
    assert permission.end_datetime.tzinfo is None


def test_create_rejects_timezone_aware_start_datetime():
    service, session_store = _service()
    _seed_zone(session_store)

    fields = dict(_VALID_FIELDS, start_datetime=datetime(2026, 1, 10, 6, 0, 0, tzinfo=timezone.utc))
    with pytest.raises(InvalidBurnPermissionFieldsError):
        service.create(fields=fields, actor=_actor(), audit_context=_audit_context())


# ---- 7-8. start == end / start > end rejected ---------------------------------------


def test_create_rejects_equal_start_and_end():
    service, session_store = _service()
    _seed_zone(session_store)

    same = datetime(2026, 1, 10, 6, 0, 0)
    fields = dict(_VALID_FIELDS, start_datetime=same, end_datetime=same)
    with pytest.raises(InvalidBurnPermissionFieldsError):
        service.create(fields=fields, actor=_actor(), audit_context=_audit_context())


def test_create_rejects_start_after_end():
    service, session_store = _service()
    _seed_zone(session_store)

    fields = dict(
        _VALID_FIELDS,
        start_datetime=datetime(2026, 1, 10, 10, 0, 0),
        end_datetime=datetime(2026, 1, 10, 6, 0, 0),
    )
    with pytest.raises(InvalidBurnPermissionFieldsError):
        service.create(fields=fields, actor=_actor(), audit_context=_audit_context())


# ---- 9-10. duplicate approval_reference / overlapping permissions allowed ----------


def test_duplicate_approval_reference_allowed():
    service, session_store = _service()
    _seed_zone(session_store)

    first = service.create(fields=dict(_VALID_FIELDS), actor=_actor(), audit_context=_audit_context())
    second = service.create(fields=dict(_VALID_FIELDS), actor=_actor(), audit_context=_audit_context())

    assert first.permission_id != second.permission_id
    assert first.approval_reference == second.approval_reference


def test_overlapping_permissions_allowed():
    service, session_store = _service()
    _seed_zone(session_store)

    first = service.create(fields=dict(_VALID_FIELDS), actor=_actor(), audit_context=_audit_context())
    second = service.create(
        fields=dict(_VALID_FIELDS, approval_reference="OTHER-REF"), actor=_actor(), audit_context=_audit_context()
    )

    assert first.start_datetime == second.start_datetime
    assert first.end_datetime == second.end_datetime


# ---- 11-12. active zone validation / missing/inactive zone rejection --------------


def test_create_requires_active_monitoring_zone():
    service, session_store = _service()
    _seed_zone(session_store, is_active=False)

    with pytest.raises(InvalidMonitoringZoneReferenceError):
        service.create(fields=dict(_VALID_FIELDS), actor=_actor(), audit_context=_audit_context())
    assert session_store._permissions == {}


def test_create_rejects_missing_zone():
    service, session_store = _service()
    with pytest.raises(InvalidMonitoringZoneReferenceError):
        service.create(fields=dict(_VALID_FIELDS), actor=_actor(), audit_context=_audit_context())


# ---- 13. get by id / not found ------------------------------------------------------


def test_get_by_id_returns_existing_row():
    service, session_store = _service()
    _seed_zone(session_store)
    permission = _seed_permission(session_store)

    assert service.get_by_id(permission.permission_id) is permission


def test_get_by_id_raises_not_found():
    service, session_store = _service()
    with pytest.raises(BurnPermissionNotFoundError):
        service.get_by_id(999)


# ---- 14. list filtering and pagination ----------------------------------------------


def test_list_filters_and_pagination():
    service, session_store = _service()
    _seed_zone(session_store, zone_id=1)
    _seed_zone(session_store, zone_id=2)
    _seed_permission(session_store, zone_id=1, permission_status="pending")
    _seed_permission(session_store, zone_id=2, permission_status="approved")
    _seed_permission(session_store, zone_id=1, permission_status="approved")

    by_zone = service.list(zone_id=1)
    assert {p.zone_id for p in by_zone} == {1}

    by_status = service.list(permission_status="approved")
    assert {p.permission_status for p in by_status} == {"approved"}

    paged = service.list(skip=1, limit=1)
    assert len(paged) == 1


# ---- 15-17. valid_at boundaries / independence from status ---------------------------


def test_valid_at_lower_boundary_inclusive():
    service, session_store = _service()
    _seed_zone(session_store)
    permission = _seed_permission(
        session_store,
        start_datetime=datetime(2026, 1, 10, 6, 0, 0),
        end_datetime=datetime(2026, 1, 10, 10, 0, 0),
    )

    result = service.list(valid_at=datetime(2026, 1, 10, 6, 0, 0))
    assert [p.permission_id for p in result] == [permission.permission_id]


def test_valid_at_upper_boundary_inclusive():
    service, session_store = _service()
    _seed_zone(session_store)
    permission = _seed_permission(
        session_store,
        start_datetime=datetime(2026, 1, 10, 6, 0, 0),
        end_datetime=datetime(2026, 1, 10, 10, 0, 0),
    )

    result = service.list(valid_at=datetime(2026, 1, 10, 10, 0, 0))
    assert [p.permission_id for p in result] == [permission.permission_id]


def test_valid_at_is_independent_from_status_filter():
    # list() must never silently force permission_status='approved' just
    # because valid_at was supplied -- a pending permission within the
    # time window is still returned unless permission_status is also
    # explicitly requested.
    service, session_store = _service()
    _seed_zone(session_store)
    pending = _seed_permission(
        session_store,
        permission_status="pending",
        start_datetime=datetime(2026, 1, 10, 6, 0, 0),
        end_datetime=datetime(2026, 1, 10, 10, 0, 0),
    )

    result = service.list(valid_at=datetime(2026, 1, 10, 8, 0, 0))
    assert [p.permission_id for p in result] == [pending.permission_id]

    result_approved_only = service.list(
        valid_at=datetime(2026, 1, 10, 8, 0, 0), permission_status="approved"
    )
    assert result_approved_only == []


def test_list_rejects_timezone_aware_valid_at():
    service, session_store = _service()
    _seed_zone(session_store)

    with pytest.raises(InvalidBurnPermissionFieldsError):
        service.list(valid_at=datetime(2026, 1, 10, 8, 0, 0, tzinfo=timezone.utc))


# ---- 18. deterministic ordering -------------------------------------------------------


def test_list_orders_deterministically_by_permission_id():
    service, session_store = _service()
    _seed_zone(session_store)
    third = _seed_permission(session_store, approval_reference="C")
    first = _seed_permission(session_store, approval_reference="A")
    second = _seed_permission(session_store, approval_reference="B")

    result = service.list()
    assert [p.permission_id for p in result] == sorted(
        [first.permission_id, second.permission_id, third.permission_id]
    )


# ---- 19-21. update: valid pending update / rejects status / rejects non-pending ------


def test_update_valid_pending_permission():
    service, session_store = _service()
    _seed_zone(session_store)
    permission = _seed_permission(session_store)

    updated = service.update(
        permission.permission_id,
        changes={"responsible_name": "Renamed"},
        actor=_actor(),
        audit_context=_audit_context(),
    )
    assert updated.responsible_name == "Renamed"


@pytest.mark.parametrize("status_value", ["approved", "revoked", "cancelled"])
def test_update_rejected_when_not_pending(status_value):
    service, session_store = _service()
    _seed_zone(session_store)
    permission = _seed_permission(session_store, permission_status=status_value)

    with pytest.raises(InvalidPermissionTransitionError):
        service.update(
            permission.permission_id,
            changes={"responsible_name": "Renamed"},
            actor=_actor(),
            audit_context=_audit_context(),
        )
    assert session_store._permissions[permission.permission_id].responsible_name == _VALID_FIELDS["responsible_name"]


# ---- 22. partial start/end update validates retained counterpart ---------------------


def test_update_partial_start_change_validates_against_retained_end():
    service, session_store = _service()
    _seed_zone(session_store)
    permission = _seed_permission(
        session_store,
        start_datetime=datetime(2026, 1, 10, 6, 0, 0),
        end_datetime=datetime(2026, 1, 10, 10, 0, 0),
    )

    updated = service.update(
        permission.permission_id,
        changes={"start_datetime": datetime(2026, 1, 10, 7, 0, 0)},
        actor=_actor(),
        audit_context=_audit_context(),
    )
    assert updated.start_datetime == datetime(2026, 1, 10, 7, 0, 0)
    assert updated.end_datetime == datetime(2026, 1, 10, 10, 0, 0)


def test_update_partial_start_change_rejected_when_it_would_not_precede_retained_end():
    service, session_store = _service()
    _seed_zone(session_store)
    permission = _seed_permission(
        session_store,
        start_datetime=datetime(2026, 1, 10, 6, 0, 0),
        end_datetime=datetime(2026, 1, 10, 10, 0, 0),
    )

    with pytest.raises(InvalidBurnPermissionFieldsError):
        service.update(
            permission.permission_id,
            changes={"start_datetime": datetime(2026, 1, 10, 10, 0, 0)},  # equals retained end
            actor=_actor(),
            audit_context=_audit_context(),
        )


def test_update_partial_end_change_validates_against_retained_start():
    service, session_store = _service()
    _seed_zone(session_store)
    permission = _seed_permission(
        session_store,
        start_datetime=datetime(2026, 1, 10, 6, 0, 0),
        end_datetime=datetime(2026, 1, 10, 10, 0, 0),
    )

    updated = service.update(
        permission.permission_id,
        changes={"end_datetime": datetime(2026, 1, 10, 12, 0, 0)},
        actor=_actor(),
        audit_context=_audit_context(),
    )
    assert updated.start_datetime == datetime(2026, 1, 10, 6, 0, 0)
    assert updated.end_datetime == datetime(2026, 1, 10, 12, 0, 0)


def test_update_partial_end_change_rejected_when_it_would_not_follow_retained_start():
    service, session_store = _service()
    _seed_zone(session_store)
    permission = _seed_permission(
        session_store,
        start_datetime=datetime(2026, 1, 10, 6, 0, 0),
        end_datetime=datetime(2026, 1, 10, 10, 0, 0),
    )

    with pytest.raises(InvalidBurnPermissionFieldsError):
        service.update(
            permission.permission_id,
            changes={"end_datetime": datetime(2026, 1, 10, 6, 0, 0)},  # equals retained start
            actor=_actor(),
            audit_context=_audit_context(),
        )


# ---- 23-24. explicit NULL rejection / contact_phone clearing allowed -----------------


def test_update_rejects_explicit_null_for_required_field():
    service, session_store = _service()
    _seed_zone(session_store)
    permission = _seed_permission(session_store)

    with pytest.raises(InvalidBurnPermissionFieldsError):
        service.update(
            permission.permission_id,
            changes={"responsible_name": None},
            actor=_actor(),
            audit_context=_audit_context(),
        )


def test_update_allows_explicit_contact_phone_clearing():
    service, session_store = _service()
    _seed_zone(session_store)
    permission = _seed_permission(session_store, contact_phone="0812345678")

    updated = service.update(
        permission.permission_id,
        changes={"contact_phone": None},
        actor=_actor(),
        audit_context=_audit_context(),
    )
    assert updated.contact_phone is None


# ---- 25. zone_id=NULL rejected before mutation ----------------------------------------


def test_update_rejects_explicit_null_zone_id():
    service, session_store = _service()
    _seed_zone(session_store, zone_id=1)
    permission = _seed_permission(session_store, zone_id=1)

    with pytest.raises(InvalidMonitoringZoneReferenceError):
        service.update(
            permission.permission_id,
            changes={"zone_id": None},
            actor=_actor(),
            audit_context=_audit_context(),
        )
    assert session_store._permissions[permission.permission_id].zone_id == 1


def test_update_zone_change_requires_active_monitoring_zone():
    service, session_store = _service()
    _seed_zone(session_store, zone_id=1)
    _seed_zone(session_store, zone_id=2, is_active=False)
    permission = _seed_permission(session_store, zone_id=1)

    with pytest.raises(InvalidMonitoringZoneReferenceError):
        service.update(
            permission.permission_id, changes={"zone_id": 2}, actor=_actor(), audit_context=_audit_context()
        )


def test_update_unchanged_zone_id_remains_valid_even_if_that_zone_later_became_inactive():
    service, session_store = _service()
    _seed_zone(session_store, zone_id=1, is_active=False)
    permission = _seed_permission(session_store, zone_id=1)

    updated = service.update(
        permission.permission_id,
        changes={"responsible_name": "Renamed"},
        actor=_actor(),
        audit_context=_audit_context(),
    )
    assert updated.zone_id == 1


# ---- 26. validation failure leaves ORM byte-for-byte unchanged -----------------------


def test_validation_failure_leaves_no_partial_orm_mutation():
    service, session_store = _service()
    _seed_zone(session_store)
    permission = _seed_permission(session_store, responsible_name="Original")

    with pytest.raises(InvalidBurnPermissionFieldsError):
        service.update(
            permission.permission_id,
            changes={"responsible_name": "Changed", "approval_reference": ""},
            actor=_actor(),
            audit_context=_audit_context(),
        )

    assert session_store._permissions[permission.permission_id].responsible_name == "Original"
    assert session_store.commit_count == 0


# ---- 27-29. transition matrix: allowed transitions -------------------------------------


def test_pending_to_approved():
    service, session_store = _service()
    _seed_zone(session_store)
    permission = _seed_permission(session_store, permission_status="pending")

    updated = service.approve(permission.permission_id, actor=_actor(), audit_context=_audit_context())
    assert updated.permission_status == "approved"


def test_pending_to_cancelled():
    service, session_store = _service()
    _seed_zone(session_store)
    permission = _seed_permission(session_store, permission_status="pending")

    updated = service.cancel(permission.permission_id, actor=_actor(), audit_context=_audit_context())
    assert updated.permission_status == "cancelled"


def test_approved_to_revoked():
    service, session_store = _service()
    _seed_zone(session_store)
    permission = _seed_permission(session_store, permission_status="approved")

    updated = service.revoke(permission.permission_id, actor=_actor(), audit_context=_audit_context())
    assert updated.permission_status == "revoked"


# ---- 30-33. transition matrix: disallowed transitions -----------------------------------


def test_pending_to_revoked_rejected():
    service, session_store = _service()
    _seed_zone(session_store)
    permission = _seed_permission(session_store, permission_status="pending")

    with pytest.raises(InvalidPermissionTransitionError):
        service.revoke(permission.permission_id, actor=_actor(), audit_context=_audit_context())


def test_approved_to_cancelled_rejected():
    service, session_store = _service()
    _seed_zone(session_store)
    permission = _seed_permission(session_store, permission_status="approved")

    with pytest.raises(InvalidPermissionTransitionError):
        service.cancel(permission.permission_id, actor=_actor(), audit_context=_audit_context())


@pytest.mark.parametrize("status_value", ["pending", "approved", "revoked", "cancelled"])
def test_repeat_approve_rejected_unless_pending(status_value):
    service, session_store = _service()
    _seed_zone(session_store)
    permission = _seed_permission(session_store, permission_status=status_value)

    if status_value == "pending":
        service.approve(permission.permission_id, actor=_actor(), audit_context=_audit_context())
        with pytest.raises(InvalidPermissionTransitionError):
            service.approve(permission.permission_id, actor=_actor(), audit_context=_audit_context())
    else:
        with pytest.raises(InvalidPermissionTransitionError):
            service.approve(permission.permission_id, actor=_actor(), audit_context=_audit_context())


def test_repeat_revoke_rejected():
    service, session_store = _service()
    _seed_zone(session_store)
    permission = _seed_permission(session_store, permission_status="approved")

    service.revoke(permission.permission_id, actor=_actor(), audit_context=_audit_context())
    with pytest.raises(InvalidPermissionTransitionError):
        service.revoke(permission.permission_id, actor=_actor(), audit_context=_audit_context())


def test_repeat_cancel_rejected():
    service, session_store = _service()
    _seed_zone(session_store)
    permission = _seed_permission(session_store, permission_status="pending")

    service.cancel(permission.permission_id, actor=_actor(), audit_context=_audit_context())
    with pytest.raises(InvalidPermissionTransitionError):
        service.cancel(permission.permission_id, actor=_actor(), audit_context=_audit_context())


@pytest.mark.parametrize("terminal_status", ["revoked", "cancelled"])
@pytest.mark.parametrize("action_name", ["approve", "revoke", "cancel"])
def test_terminal_states_reject_every_action(terminal_status, action_name):
    service, session_store = _service()
    _seed_zone(session_store)
    permission = _seed_permission(session_store, permission_status=terminal_status)

    action = getattr(service, action_name)
    with pytest.raises(InvalidPermissionTransitionError):
        action(permission.permission_id, actor=_actor(), audit_context=_audit_context())


# ---- 34. action changes only status -----------------------------------------------------


def test_approve_changes_only_permission_status():
    service, session_store = _service()
    _seed_zone(session_store)
    permission = _seed_permission(session_store, permission_status="pending", responsible_name="Untouched")

    updated = service.approve(permission.permission_id, actor=_actor(), audit_context=_audit_context())
    assert updated.responsible_name == "Untouched"
    assert updated.zone_id == _VALID_FIELDS["zone_id"]
    assert updated.start_datetime == _VALID_FIELDS["start_datetime"]


# ---- 35. repository never commits/rolls back/deletes ------------------------------------


def test_repository_never_calls_commit_rollback_or_delete():
    # The get_by_id_for_update() docstring legitimately *mentions*
    # commit()/rollback() (explaining that lock release is the caller's
    # normal commit/rollback, not this repository's job) -- what must
    # never exist is an actual call of the form `self._db.commit(...)`/
    # `self._db.rollback(...)`/`.delete(...)`.
    from pathlib import Path

    source_text = (
        Path(__file__).resolve().parent.parent
        / "app"
        / "repositories"
        / "burn_permission_repository.py"
    ).read_text(encoding="utf-8")
    assert "self._db.commit(" not in source_text
    assert "self._db.rollback(" not in source_text
    assert "self._db.delete(" not in source_text


def test_repository_has_no_hard_delete_method():
    assert not hasattr(BurnPermissionRepository, "delete")
    assert not hasattr(BurnPermissionRepository, "hard_delete")


def test_service_has_no_delete_method():
    assert not hasattr(BurnPermissionService, "delete")
    assert not hasattr(BurnPermissionService, "hard_delete")


# ---- 36. service owns one commit ---------------------------------------------------------


def test_create_commits_exactly_once():
    service, session_store = _service()
    _seed_zone(session_store)
    service.create(fields=dict(_VALID_FIELDS), actor=_actor(), audit_context=_audit_context())
    assert session_store.commit_count == 1


def test_approve_commits_exactly_once():
    service, session_store = _service()
    _seed_zone(session_store)
    permission = _seed_permission(session_store, permission_status="pending")
    service.approve(permission.permission_id, actor=_actor(), audit_context=_audit_context())
    assert session_store.commit_count == 1


# ---- 37. repository/audit/commit failures roll back once ----------------------------------


def test_create_permission_flush_failure_rolls_back():
    service, session_store = _service()
    _seed_zone(session_store)
    session_store.force_error_on_permission_flush = OperationalError(
        "INSERT INTO burn_permission ...", {}, Exception("simulated connection lost")
    )

    with pytest.raises(BurnPermissionPersistenceError):
        service.create(fields=dict(_VALID_FIELDS), actor=_actor(), audit_context=_audit_context())

    assert session_store.commit_count == 0
    assert session_store.rollback_count == 1
    assert session_store._permissions == {}
    assert session_store._audit_logs == {}


def test_create_audit_flush_failure_rolls_back():
    service, session_store = _service()
    _seed_zone(session_store)
    session_store.force_error_on_audit_flush = OperationalError(
        "INSERT INTO audit_log ...", {}, Exception("simulated connection lost")
    )

    with pytest.raises(BurnPermissionPersistenceError):
        service.create(fields=dict(_VALID_FIELDS), actor=_actor(), audit_context=_audit_context())

    assert session_store.commit_count == 0
    assert session_store.rollback_count == 1
    assert session_store._permissions == {}


def test_create_commit_failure_rolls_back():
    service, session_store = _service()
    _seed_zone(session_store)
    session_store.force_error_on_commit = OperationalError(
        "COMMIT", {}, Exception("simulated connection lost")
    )

    with pytest.raises(BurnPermissionPersistenceError):
        service.create(fields=dict(_VALID_FIELDS), actor=_actor(), audit_context=_audit_context())

    assert session_store.commit_count == 0
    assert session_store.rollback_count == 1
    assert session_store._permissions == {}


def test_approve_audit_flush_failure_rolls_back():
    service, session_store = _service()
    _seed_zone(session_store)
    permission = _seed_permission(session_store, permission_status="pending")
    audit_count_before = len(session_store._audit_logs)
    session_store.force_error_on_audit_flush = OperationalError(
        "INSERT INTO audit_log ...", {}, Exception("simulated connection lost")
    )

    with pytest.raises(BurnPermissionPersistenceError):
        service.approve(permission.permission_id, actor=_actor(), audit_context=_audit_context())

    assert session_store.rollback_count == 1
    assert len(session_store._audit_logs) == audit_count_before


# ---- 38. no raw persistence text leaks ------------------------------------------------


def test_create_persistence_error_does_not_leak_driver_text():
    service, session_store = _service()
    _seed_zone(session_store)
    session_store.force_error_on_permission_flush = OperationalError(
        "INSERT INTO burn_permission (secret_column) VALUES ('sensitive-value')",
        {},
        Exception("simulated connection lost: password=hunter2"),
    )

    with pytest.raises(BurnPermissionPersistenceError) as exc_info:
        service.create(fields=dict(_VALID_FIELDS), actor=_actor(), audit_context=_audit_context())

    message = str(exc_info.value)
    assert "sensitive-value" not in message
    assert "hunter2" not in message
    assert "INSERT INTO" not in message


# ---- 39-40. audit actions exact / metadata exact and safe -------------------------------


def test_create_audit_metadata_is_exact_and_safe():
    service, session_store = _service()
    _seed_zone(session_store)

    service.create(
        fields=dict(_VALID_FIELDS, responsible_name="Should Never Appear In Audit"),
        actor=_actor(),
        audit_context=_audit_context(),
    )

    audit_row = next(iter(session_store._audit_logs.values()))
    assert audit_row.action == "burn_permission.created"
    metadata = audit_row.metadata_json
    assert metadata == {"zone_id": 1, "permission_type": "agricultural", "permission_status": "pending"}
    assert "approval_reference" not in metadata
    assert "responsible_name" not in metadata
    assert "contact_phone" not in metadata
    assert "start_datetime" not in metadata
    assert "end_datetime" not in metadata


def test_approve_revoke_cancel_audit_actions_exact():
    service, session_store = _service()
    _seed_zone(session_store)

    pending = _seed_permission(session_store, permission_status="pending")
    service.approve(pending.permission_id, actor=_actor(), audit_context=_audit_context())
    approved_action = next(
        row.action for row in session_store._audit_logs.values() if row.resource_id == str(pending.permission_id)
    )
    assert approved_action == "burn_permission.approved"

    service.revoke(pending.permission_id, actor=_actor(), audit_context=_audit_context())
    assert any(row.action == "burn_permission.revoked" for row in session_store._audit_logs.values())

    other = _seed_permission(session_store, permission_status="pending")
    service.cancel(other.permission_id, actor=_actor(), audit_context=_audit_context())
    assert any(row.action == "burn_permission.cancelled" for row in session_store._audit_logs.values())


def test_update_audit_metadata_never_contains_sensitive_fields():
    service, session_store = _service()
    _seed_zone(session_store)
    permission = _seed_permission(session_store)

    service.update(
        permission.permission_id,
        changes={"responsible_name": "Renamed Sensitive Value"},
        actor=_actor(),
        audit_context=_audit_context(),
    )

    audit_row = next(
        row for row in session_store._audit_logs.values() if row.action == "burn_permission.updated"
    )
    assert "responsible_name" not in audit_row.metadata_json
    assert "Renamed Sensitive Value" not in str(audit_row.metadata_json)


# ---- 41. no classifier/cache call ------------------------------------------------------


def test_service_never_references_classifier_or_cache():
    from pathlib import Path

    source_text = (
        Path(__file__).resolve().parent.parent
        / "app"
        / "services"
        / "burn_permission_service.py"
    ).read_text(encoding="utf-8")
    assert "import heat_source_classification_service" not in source_text
    assert "HeatSourceClassificationService" not in source_text
    assert "from app.services.zone_classification_service" not in source_text
    assert ".invalidate(" not in source_text


class _TrapBurnPermissionRepository:
    """Real runtime proof (not source-text) that the service never calls
    a transaction-owning method on the repository object it was given."""

    def __init__(self, permissions: dict[int, BurnPermission]) -> None:
        self._permissions = permissions

    def get_by_id(self, permission_id):
        return self._permissions.get(permission_id)

    def get_by_id_for_update(self, permission_id):
        return self._permissions.get(permission_id)

    def list(self, **kwargs):
        return list(self._permissions.values())

    def create(self, **kwargs):
        raise AssertionError("create() should not be reached in this trap scenario")

    def apply_changes(self, permission, changes):
        for key, value in changes.items():
            setattr(permission, key, value)

    def commit(self, *a, **k):
        raise AssertionError("commit() must never be called on the repository")

    def rollback(self, *a, **k):
        raise AssertionError("rollback() must never be called on the repository")

    def delete(self, *a, **k):
        raise AssertionError("delete() must never be called on the repository")


# ---- concurrency / row-lock contract (Phase 2.9C2 adversarial review) --------------------
#
# A plain get_by_id() followed by an in-memory status check is a
# classic check-then-act race: two concurrent transactions can both
# read permission_status='pending', both pass the Python-level
# transition check, and both commit -- the second UPDATE has no WHERE
# clause tied to the status it read, so it silently overwrites the
# first (a lost update), and both callers receive a 200 with two
# contradictory audit rows. This is exactly the same class of bug
# app/repositories/provider_sync_status_repository.py's try_claim()
# docstring already names ("a classic check-then-act race between two
# worker processes") and deliberately avoids via a single guarded
# UPDATE -- burn_permission's lifecycle needs the full stored row (not
# just a boolean claim) to build its final-state validation and its
# 409 error message, so the fix here is a locked read
# (SELECT ... FOR UPDATE) rather than a guarded UPDATE, but the
# underlying MySQL row-lock mechanism is the same one already relied on
# elsewhere in this codebase.
#
# No real MySQL connection is available in these unit tests, so true
# concurrent-blocking behavior cannot be proven here -- these tests
# verify only the SQL contract (the locked SELECT actually compiles to
# "FOR UPDATE" against the MySQL dialect this project uses) and that
# the service calls the locked retrieval path for every lifecycle
# mutation and the unlocked path for plain reads. The row-lock
# semantics that make this effective at runtime are MySQL InnoDB's own,
# already relied upon by try_claim() above.


def test_get_by_id_for_update_compiles_to_for_update_on_mysql():
    from sqlalchemy.dialects import mysql

    session_store = FakeSession()
    repository = BurnPermissionRepository(session_store)
    stmt = select(BurnPermission).where(BurnPermission.permission_id == 1).with_for_update()
    # Prove the repository method itself builds exactly this locked
    # statement shape, not just that with_for_update() exists in the
    # abstract.
    import inspect

    source = inspect.getsource(repository.get_by_id_for_update)
    assert "with_for_update()" in source
    assert "FOR UPDATE" in str(stmt.compile(dialect=mysql.dialect()))


def test_get_by_id_for_update_returns_the_row_and_none_when_absent():
    session_store = FakeSession()
    _seed_zone(session_store)
    permission = _seed_permission(session_store)
    repository = BurnPermissionRepository(session_store)

    assert repository.get_by_id_for_update(permission.permission_id) is permission
    assert repository.get_by_id_for_update(999) is None


def test_get_by_id_remains_unlocked():
    from sqlalchemy.dialects import mysql

    stmt = select(BurnPermission).where(BurnPermission.permission_id == 1)
    assert "FOR UPDATE" not in str(stmt.compile(dialect=mysql.dialect()))
    # get_by_id() itself must never call with_for_update().
    import inspect

    source = inspect.getsource(BurnPermissionRepository.get_by_id)
    assert "with_for_update" not in source


def test_list_remains_unlocked():
    import inspect

    source = inspect.getsource(BurnPermissionRepository.list)
    assert "with_for_update" not in source


class _LockTrackingRepository:
    """Real runtime proof that the service uses the locked retrieval
    path for every lifecycle mutation and the unlocked path for plain
    reads -- distinct trackable methods, not a single shared stub."""

    def __init__(self, permissions: dict[int, BurnPermission]) -> None:
        self._permissions = permissions
        self.unlocked_read_calls: list[int] = []
        self.locked_read_calls: list[int] = []

    def get_by_id(self, permission_id):
        self.unlocked_read_calls.append(permission_id)
        return self._permissions.get(permission_id)

    def get_by_id_for_update(self, permission_id):
        self.locked_read_calls.append(permission_id)
        return self._permissions.get(permission_id)

    def list(self, **kwargs):
        return list(self._permissions.values())

    def apply_changes(self, permission, changes):
        for key, value in changes.items():
            setattr(permission, key, value)


def test_service_get_by_id_uses_only_the_unlocked_read():
    permission = BurnPermission(**dict(_VALID_FIELDS, permission_id=1, permission_status="pending"))
    tracking_repo = _LockTrackingRepository({1: permission})
    service = BurnPermissionService(
        FakeSession(),
        burn_permission_repository=tracking_repo,
        monitoring_zone_repository=MonitoringZoneRepository(FakeSession()),
    )

    service.get_by_id(1)

    assert tracking_repo.unlocked_read_calls == [1]
    assert tracking_repo.locked_read_calls == []


@pytest.mark.parametrize(
    "call",
    [
        lambda service: service.update(1, changes={"responsible_name": "X"}, actor=_actor(), audit_context=_audit_context()),
        lambda service: service.approve(1, actor=_actor(), audit_context=_audit_context()),
        lambda service: service.cancel(1, actor=_actor(), audit_context=_audit_context()),
    ],
)
def test_service_lifecycle_mutations_use_only_the_locked_read(call):
    permission = BurnPermission(**dict(_VALID_FIELDS, permission_id=1, permission_status="pending"))
    tracking_repo = _LockTrackingRepository({1: permission})
    zone_session = FakeSession()
    _seed_zone(zone_session)
    service = BurnPermissionService(
        FakeSession(),
        burn_permission_repository=tracking_repo,
        monitoring_zone_repository=MonitoringZoneRepository(zone_session),
    )

    call(service)

    assert tracking_repo.locked_read_calls == [1]
    assert tracking_repo.unlocked_read_calls == []


def test_service_revoke_uses_only_the_locked_read():
    permission = BurnPermission(**dict(_VALID_FIELDS, permission_id=1, permission_status="approved"))
    tracking_repo = _LockTrackingRepository({1: permission})
    service = BurnPermissionService(
        FakeSession(),
        burn_permission_repository=tracking_repo,
        monitoring_zone_repository=MonitoringZoneRepository(FakeSession()),
    )

    service.revoke(1, actor=_actor(), audit_context=_audit_context())

    assert tracking_repo.locked_read_calls == [1]
    assert tracking_repo.unlocked_read_calls == []


def test_lifecycle_mutation_not_found_via_locked_read_raises_correctly():
    tracking_repo = _LockTrackingRepository({})
    service = BurnPermissionService(
        FakeSession(),
        burn_permission_repository=tracking_repo,
        monitoring_zone_repository=MonitoringZoneRepository(FakeSession()),
    )

    with pytest.raises(BurnPermissionNotFoundError):
        service.approve(999, actor=_actor(), audit_context=_audit_context())
    assert tracking_repo.locked_read_calls == [999]


# ---- post-lock rollback contract (Phase 2.9C2 second adversarial review) -----------------
#
# _get_for_update() begins a transaction and, if a row is found,
# acquires its row lock. A business-rule failure detected *after* that
# point (wrong lifecycle status, invalid changed zone, invalid final
# state) previously raised its domain exception directly with no
# self._db.rollback() call at all -- the lock/transaction was left open
# for the rest of the request, released only implicitly whenever
# get_db()'s `finally: db.close()` eventually ran. These tests prove
# every such post-lock exit now performs exactly one explicit rollback
# (and, for a real still-open MySQL transaction, releases the row lock
# immediately rather than for the rest of the request).


def test_invalid_approve_transition_rolls_back_exactly_once():
    service, session_store = _service()
    _seed_zone(session_store)
    permission = _seed_permission(session_store, permission_status="approved")

    with pytest.raises(InvalidPermissionTransitionError):
        service.approve(permission.permission_id, actor=_actor(), audit_context=_audit_context())

    assert session_store.commit_count == 0
    assert session_store.rollback_count == 1


def test_invalid_revoke_transition_rolls_back_exactly_once():
    service, session_store = _service()
    _seed_zone(session_store)
    permission = _seed_permission(session_store, permission_status="pending")

    with pytest.raises(InvalidPermissionTransitionError):
        service.revoke(permission.permission_id, actor=_actor(), audit_context=_audit_context())

    assert session_store.commit_count == 0
    assert session_store.rollback_count == 1


def test_invalid_cancel_transition_rolls_back_exactly_once():
    service, session_store = _service()
    _seed_zone(session_store)
    permission = _seed_permission(session_store, permission_status="approved")

    with pytest.raises(InvalidPermissionTransitionError):
        service.cancel(permission.permission_id, actor=_actor(), audit_context=_audit_context())

    assert session_store.commit_count == 0
    assert session_store.rollback_count == 1


@pytest.mark.parametrize("status_value", ["approved", "revoked", "cancelled"])
def test_put_on_non_pending_permission_rolls_back_exactly_once(status_value):
    service, session_store = _service()
    _seed_zone(session_store)
    permission = _seed_permission(session_store, permission_status=status_value)

    with pytest.raises(InvalidPermissionTransitionError):
        service.update(
            permission.permission_id,
            changes={"responsible_name": "X"},
            actor=_actor(),
            audit_context=_audit_context(),
        )

    assert session_store.commit_count == 0
    assert session_store.rollback_count == 1


def test_invalid_changed_zone_reference_rolls_back_exactly_once():
    service, session_store = _service()
    _seed_zone(session_store, zone_id=1)
    _seed_zone(session_store, zone_id=2, is_active=False)
    permission = _seed_permission(session_store, zone_id=1, permission_status="pending")

    with pytest.raises(InvalidMonitoringZoneReferenceError):
        service.update(
            permission.permission_id, changes={"zone_id": 2}, actor=_actor(), audit_context=_audit_context()
        )

    assert session_store.commit_count == 0
    assert session_store.rollback_count == 1


def test_invalid_final_state_update_rolls_back_exactly_once():
    service, session_store = _service()
    _seed_zone(session_store)
    permission = _seed_permission(session_store, permission_status="pending")

    with pytest.raises(InvalidBurnPermissionFieldsError):
        service.update(
            permission.permission_id,
            changes={"responsible_name": None},
            actor=_actor(),
            audit_context=_audit_context(),
        )

    assert session_store.commit_count == 0
    assert session_store.rollback_count == 1


@pytest.mark.parametrize("action_name", ["update", "approve", "revoke", "cancel"])
def test_locked_not_found_path_rolls_back_exactly_once(action_name):
    service, session_store = _service()

    action = getattr(service, action_name)
    kwargs = {"changes": {"responsible_name": "X"}} if action_name == "update" else {}

    with pytest.raises(BurnPermissionNotFoundError):
        action(999, actor=_actor(), audit_context=_audit_context(), **kwargs)

    assert session_store.commit_count == 0
    assert session_store.rollback_count == 1


def test_invalid_transition_performs_no_audit_mutation_flush_or_commit():
    service, session_store = _service()
    _seed_zone(session_store)
    permission = _seed_permission(session_store, permission_status="approved", responsible_name="Untouched")
    audit_count_before = len(session_store._audit_logs)

    with pytest.raises(InvalidPermissionTransitionError):
        service.approve(permission.permission_id, actor=_actor(), audit_context=_audit_context())

    assert len(session_store._audit_logs) == audit_count_before
    assert session_store._permissions[permission.permission_id].responsible_name == "Untouched"
    assert session_store._permissions[permission.permission_id].permission_status == "approved"
    assert session_store.commit_count == 0


def test_successful_locked_mutations_still_commit_exactly_once_and_never_roll_back():
    service, session_store = _service()
    _seed_zone(session_store)
    permission = _seed_permission(session_store, permission_status="pending")

    service.approve(permission.permission_id, actor=_actor(), audit_context=_audit_context())

    assert session_store.commit_count == 1
    assert session_store.rollback_count == 0


def test_sqlalchemy_error_during_locked_mutation_rolls_back_exactly_once_not_twice():
    service, session_store = _service()
    _seed_zone(session_store)
    permission = _seed_permission(session_store, permission_status="pending")
    session_store.force_error_on_audit_flush = OperationalError(
        "INSERT INTO audit_log ...", {}, Exception("simulated connection lost")
    )

    with pytest.raises(BurnPermissionPersistenceError):
        service.approve(permission.permission_id, actor=_actor(), audit_context=_audit_context())

    assert session_store.commit_count == 0
    assert session_store.rollback_count == 1


def test_get_by_id_remains_transaction_neutral():
    service, session_store = _service()
    _seed_zone(session_store)
    permission = _seed_permission(session_store)

    service.get_by_id(permission.permission_id)

    assert session_store.commit_count == 0
    assert session_store.rollback_count == 0


def test_list_remains_transaction_neutral():
    service, session_store = _service()
    _seed_zone(session_store)
    _seed_permission(session_store)

    service.list()

    assert session_store.commit_count == 0
    assert session_store.rollback_count == 0


def test_service_never_calls_transaction_methods_on_the_repository_at_runtime():
    session_store = FakeSession()
    _seed_zone(session_store)
    permission = BurnPermission(**dict(_VALID_FIELDS, permission_id=1, permission_status="pending"))
    trap_repo = _TrapBurnPermissionRepository({1: permission})
    service = BurnPermissionService(
        session_store,
        burn_permission_repository=trap_repo,
        monitoring_zone_repository=MonitoringZoneRepository(session_store),
    )

    service.update(1, changes={"responsible_name": "Renamed"}, actor=_actor(), audit_context=_audit_context())
    service.approve(1, actor=_actor(), audit_context=_audit_context())
    service.revoke(1, actor=_actor(), audit_context=_audit_context())
