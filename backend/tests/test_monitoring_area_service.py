from datetime import datetime

import pytest
from sqlalchemy.exc import OperationalError

from app.models.audit_log import AuditLog
from app.models.monitoring_area import MonitoringArea
from app.models.user import AppUser
from app.repositories.monitoring_area_repository import MonitoringAreaRepository
from app.services.audit_service import (
    AUDIT_ACTION_MONITORING_AREA_CREATED,
    AUDIT_ACTION_MONITORING_AREA_DEACTIVATED,
    AUDIT_ACTION_MONITORING_AREA_UPDATED,
    RESOURCE_TYPE_MONITORING_AREA,
    build_audit_context,
)
from app.services.monitoring_area_service import (
    MonitoringAreaDuplicateError,
    MonitoringAreaNotFoundError,
    MonitoringAreaPersistenceError,
    MonitoringAreaService,
)

# ---- Service tests only. FakeSession is a lightweight, purpose-built
# in-memory stand-in for sqlalchemy.orm.Session -- no real engine, no
# real database connection, no SQLite, no MySQL, no Docker.


def _audit_context():
    return build_audit_context(
        request_id=None,
        http_method="POST",
        route="/api/monitoring-areas",
        source_ip="127.0.0.1",
        user_agent="pytest-agent",
    )


class FakeSession:
    def __init__(self) -> None:
        self.commit_count = 0
        self.rollback_count = 0
        self._pending: list = []
        self._monitoring_areas: dict[int, MonitoringArea] = {}
        self._audit_logs: dict[int, AuditLog] = {}
        self._committed_monitoring_areas: dict[int, MonitoringArea] = {}
        self._committed_audit_logs: dict[int, AuditLog] = {}
        self._next_monitoring_area_id = 1
        self._next_audit_log_id = 1
        self.force_error_on_next_flush: Exception | None = None

    def add(self, obj) -> None:
        self._pending.append(obj)

    def flush(self) -> None:
        for obj in list(self._pending):
            if self.force_error_on_next_flush is not None:
                error = self.force_error_on_next_flush
                self.force_error_on_next_flush = None
                self._pending.remove(obj)
                raise error
            if isinstance(obj, MonitoringArea):
                if obj.monitoring_area_id is None:
                    obj.monitoring_area_id = self._next_monitoring_area_id
                    self._next_monitoring_area_id += 1
                self._monitoring_areas[obj.monitoring_area_id] = obj
            elif isinstance(obj, AuditLog):
                if obj.audit_log_id is None:
                    obj.audit_log_id = self._next_audit_log_id
                    self._next_audit_log_id += 1
                self._audit_logs[obj.audit_log_id] = obj
            self._pending.remove(obj)

    def scalar(self, stmt):
        entity = stmt.column_descriptions[0]["entity"]
        assert entity is MonitoringArea
        where = stmt.whereclause
        column_key = where.left.key
        value = where.right.value
        for area in self._monitoring_areas.values():
            if getattr(area, column_key) == value:
                return area
        return None

    def scalars(self, stmt):
        ordered = sorted(self._monitoring_areas.values(), key=lambda a: a.monitoring_area_id)
        offset = stmt._offset_clause.value if stmt._offset_clause is not None else 0
        limit = stmt._limit_clause.value if stmt._limit_clause is not None else None
        window = ordered[offset:] if limit is None else ordered[offset : offset + limit]
        return iter(window)

    def commit(self) -> None:
        self.commit_count += 1
        self._committed_monitoring_areas = dict(self._monitoring_areas)
        self._committed_audit_logs = dict(self._audit_logs)

    def rollback(self) -> None:
        self.rollback_count += 1
        self._pending.clear()
        self._monitoring_areas = dict(self._committed_monitoring_areas)
        self._audit_logs = dict(self._committed_audit_logs)


def _service(session_store: FakeSession | None = None) -> tuple[MonitoringAreaService, FakeSession]:
    session_store = session_store or FakeSession()
    repository = MonitoringAreaRepository(session_store)
    service = MonitoringAreaService(session_store, monitoring_area_repository=repository)
    return service, session_store


def _actor() -> AppUser:
    return AppUser(
        user_id=1,
        username="officer.somchai",
        email=None,
        password_hash="unused",
        role="admin",
        is_active=True,
        password_changed_at=datetime(2026, 1, 1),
    )


def _seed_monitoring_area(session_store: FakeSession, **overrides) -> MonitoringArea:
    defaults = dict(
        area_code="AREA-001",
        area_name="Khun Nan",
        province_name="Nan",
        district_name="Chaloem Phra Kiat",
        boundary_geojson=None,
        boundary_source=None,
        boundary_version=None,
        buffer_meter=500,
        is_active=True,
    )
    defaults.update(overrides)
    area = MonitoringArea(**defaults)
    session_store.add(area)
    session_store.flush()
    return area


_CREATE_FIELDS = dict(
    area_code="AREA-001",
    area_name="Khun Nan",
    province_name="Nan",
    district_name="Chaloem Phra Kiat",
    buffer_meter=500,
    is_active=True,
)


# ---- create -------------------------------------------------------------------


def test_create_persists_and_returns_the_new_monitoring_area():
    service, session_store = _service()

    result = service.create(fields=dict(_CREATE_FIELDS), actor=_actor(), audit_context=_audit_context())

    assert result.monitoring_area_id is not None
    assert session_store._monitoring_areas[result.monitoring_area_id].area_code == "AREA-001"


def test_create_rejects_duplicate_area_code():
    service, session_store = _service()
    _seed_monitoring_area(session_store, area_code="AREA-001")

    with pytest.raises(MonitoringAreaDuplicateError):
        service.create(fields=dict(_CREATE_FIELDS), actor=_actor(), audit_context=_audit_context())


def test_create_writes_exactly_one_success_audit_row():
    service, session_store = _service()

    result = service.create(fields=dict(_CREATE_FIELDS), actor=_actor(), audit_context=_audit_context())

    assert len(session_store._audit_logs) == 1
    (audit_log,) = session_store._audit_logs.values()
    assert audit_log.action == AUDIT_ACTION_MONITORING_AREA_CREATED
    assert audit_log.resource_type == RESOURCE_TYPE_MONITORING_AREA
    assert audit_log.resource_id == str(result.monitoring_area_id)
    assert audit_log.actor_user_id == 1


def test_create_and_audit_commit_together():
    service, session_store = _service()

    service.create(fields=dict(_CREATE_FIELDS), actor=_actor(), audit_context=_audit_context())

    assert session_store.commit_count == 1


def test_create_failure_rolls_back_area_and_audit_together():
    service, session_store = _service()
    session_store.force_error_on_next_flush = OperationalError(
        "INSERT INTO monitoring_area ...", {}, Exception("simulated connection lost")
    )

    with pytest.raises(MonitoringAreaPersistenceError):
        service.create(fields=dict(_CREATE_FIELDS), actor=_actor(), audit_context=_audit_context())

    assert session_store._monitoring_areas == {}
    assert session_store._audit_logs == {}


def test_create_ignores_boundary_fields_even_if_directly_passed_to_the_service():
    # The schema layer already cannot produce these keys (see
    # test_monitoring_area.py), but the service applies its own
    # independent filter too -- this proves it, by calling the service
    # directly with a dict that a schema could never actually produce.
    service, session_store = _service()

    result = service.create(
        fields={**_CREATE_FIELDS, "boundary_geojson": {"type": "Polygon"}, "boundary_source": "x"},
        actor=_actor(),
        audit_context=_audit_context(),
    )

    assert result.boundary_geojson is None
    assert result.boundary_source is None


# ---- get / list -----------------------------------------------------------


def test_get_by_id_raises_when_missing():
    service, session_store = _service()

    with pytest.raises(MonitoringAreaNotFoundError):
        service.get_by_id(999)


def test_list_returns_ordered_rows():
    service, session_store = _service()
    _seed_monitoring_area(session_store, area_code="B")
    _seed_monitoring_area(session_store, area_code="A")

    result = service.list()

    assert [a.monitoring_area_id for a in result] == [1, 2]


def test_get_and_list_create_no_audit_rows():
    service, session_store = _service()
    seeded = _seed_monitoring_area(session_store)

    service.get_by_id(seeded.monitoring_area_id)
    service.list()

    assert len(session_store._audit_logs) == 0


# ---- update -----------------------------------------------------------------


def test_update_applies_changes_and_preserves_omitted_fields():
    service, session_store = _service()
    seeded = _seed_monitoring_area(session_store, area_name="Khun Nan", buffer_meter=500)

    result = service.update(
        seeded.monitoring_area_id,
        changes={"buffer_meter": 750},
        actor=_actor(),
        audit_context=_audit_context(),
    )

    assert result.buffer_meter == 750
    assert result.area_name == "Khun Nan"  # untouched


def test_update_raises_when_missing():
    service, session_store = _service()

    with pytest.raises(MonitoringAreaNotFoundError):
        service.update(999, changes={"buffer_meter": 1}, actor=_actor(), audit_context=_audit_context())


def test_update_rejects_duplicate_area_code():
    service, session_store = _service()
    _seed_monitoring_area(session_store, area_code="AREA-001")
    other = _seed_monitoring_area(session_store, area_code="AREA-002")

    with pytest.raises(MonitoringAreaDuplicateError):
        service.update(
            other.monitoring_area_id,
            changes={"area_code": "AREA-001"},
            actor=_actor(),
            audit_context=_audit_context(),
        )


def test_update_allows_resubmitting_the_same_area_code():
    service, session_store = _service()
    seeded = _seed_monitoring_area(session_store, area_code="AREA-001")

    result = service.update(
        seeded.monitoring_area_id,
        changes={"area_code": "AREA-001", "buffer_meter": 999},
        actor=_actor(),
        audit_context=_audit_context(),
    )

    assert result.area_code == "AREA-001"
    assert result.buffer_meter == 999


def test_update_writes_exactly_one_success_audit_row():
    service, session_store = _service()
    seeded = _seed_monitoring_area(session_store)

    service.update(
        seeded.monitoring_area_id,
        changes={"buffer_meter": 999},
        actor=_actor(),
        audit_context=_audit_context(),
    )

    assert len(session_store._audit_logs) == 1
    (audit_log,) = session_store._audit_logs.values()
    assert audit_log.action == AUDIT_ACTION_MONITORING_AREA_UPDATED


def test_update_ignores_boundary_fields_even_if_directly_passed_to_the_service():
    service, session_store = _service()
    seeded = _seed_monitoring_area(session_store, boundary_geojson=None)

    result = service.update(
        seeded.monitoring_area_id,
        changes={"buffer_meter": 999, "boundary_geojson": {"type": "Polygon"}},
        actor=_actor(),
        audit_context=_audit_context(),
    )

    assert result.buffer_meter == 999
    assert result.boundary_geojson is None


def test_update_failure_rolls_back_change_and_audit_together():
    service, session_store = _service()
    seeded = _seed_monitoring_area(session_store, buffer_meter=500)
    session_store.force_error_on_next_flush = OperationalError(
        "UPDATE monitoring_area ...", {}, Exception("simulated connection lost")
    )

    with pytest.raises(MonitoringAreaPersistenceError):
        service.update(
            seeded.monitoring_area_id,
            changes={"buffer_meter": 999},
            actor=_actor(),
            audit_context=_audit_context(),
        )

    assert session_store._audit_logs == {}


# ---- deactivate (DELETE) -----------------------------------------------------


def test_deactivate_sets_is_active_false():
    service, session_store = _service()
    seeded = _seed_monitoring_area(session_store, is_active=True)

    result = service.deactivate(
        seeded.monitoring_area_id, actor=_actor(), audit_context=_audit_context()
    )

    assert result.is_active is False


def test_deactivate_does_not_hard_delete():
    service, session_store = _service()
    seeded = _seed_monitoring_area(session_store, is_active=True)

    service.deactivate(seeded.monitoring_area_id, actor=_actor(), audit_context=_audit_context())

    assert seeded.monitoring_area_id in session_store._monitoring_areas


def test_deactivate_raises_when_missing():
    service, session_store = _service()

    with pytest.raises(MonitoringAreaNotFoundError):
        service.deactivate(999, actor=_actor(), audit_context=_audit_context())


def test_repeated_deactivation_is_deterministic():
    service, session_store = _service()
    seeded = _seed_monitoring_area(session_store, is_active=True)

    first = service.deactivate(seeded.monitoring_area_id, actor=_actor(), audit_context=_audit_context())
    second = service.deactivate(seeded.monitoring_area_id, actor=_actor(), audit_context=_audit_context())

    assert first.is_active is False
    assert second.is_active is False
    assert len(session_store._audit_logs) == 2


def test_deactivate_writes_exactly_one_success_audit_row_per_call():
    service, session_store = _service()
    seeded = _seed_monitoring_area(session_store)

    service.deactivate(seeded.monitoring_area_id, actor=_actor(), audit_context=_audit_context())

    assert len(session_store._audit_logs) == 1
    (audit_log,) = session_store._audit_logs.values()
    assert audit_log.action == AUDIT_ACTION_MONITORING_AREA_DEACTIVATED


def test_deactivate_failure_rolls_back_state_and_audit_together():
    service, session_store = _service()
    seeded = _seed_monitoring_area(session_store, is_active=True)
    session_store.force_error_on_next_flush = OperationalError(
        "UPDATE monitoring_area ...", {}, Exception("simulated connection lost")
    )

    with pytest.raises(MonitoringAreaPersistenceError):
        service.deactivate(seeded.monitoring_area_id, actor=_actor(), audit_context=_audit_context())

    assert session_store._audit_logs == {}
