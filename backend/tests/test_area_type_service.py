from datetime import datetime

import pytest
from sqlalchemy.exc import OperationalError

from app.models.area_type import AreaType
from app.models.audit_log import AuditLog
from app.models.user import AppUser
from app.repositories.area_type_repository import AreaTypeRepository
from app.services.audit_service import (
    AUDIT_ACTION_AREA_TYPE_CREATED,
    AUDIT_ACTION_AREA_TYPE_DEACTIVATED,
    AUDIT_ACTION_AREA_TYPE_UPDATED,
    RESOURCE_TYPE_AREA_TYPE,
    build_audit_context,
)
from app.services.area_type_service import (
    AreaTypeDuplicateError,
    AreaTypeNotFoundError,
    AreaTypePersistenceError,
    AreaTypeService,
)

# ---- Service tests only. FakeSession is a lightweight, purpose-built
# in-memory stand-in for sqlalchemy.orm.Session -- no real engine, no
# real database connection, no SQLite, no MySQL, no Docker.


def _audit_context():
    return build_audit_context(
        request_id=None,
        http_method="POST",
        route="/api/area-types",
        source_ip="127.0.0.1",
        user_agent="pytest-agent",
    )


class FakeSession:
    def __init__(self) -> None:
        self.commit_count = 0
        self.rollback_count = 0
        self._pending: list = []
        self._area_types: dict[int, AreaType] = {}
        self._audit_logs: dict[int, AuditLog] = {}
        self._committed_area_types: dict[int, AreaType] = {}
        self._committed_audit_logs: dict[int, AuditLog] = {}
        self._next_area_type_id = 1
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
            if isinstance(obj, AreaType):
                if obj.area_type_id is None:
                    obj.area_type_id = self._next_area_type_id
                    self._next_area_type_id += 1
                self._area_types[obj.area_type_id] = obj
            elif isinstance(obj, AuditLog):
                if obj.audit_log_id is None:
                    obj.audit_log_id = self._next_audit_log_id
                    self._next_audit_log_id += 1
                self._audit_logs[obj.audit_log_id] = obj
            self._pending.remove(obj)

    def scalar(self, stmt):
        entity = stmt.column_descriptions[0]["entity"]
        assert entity is AreaType
        where = stmt.whereclause
        column_key = where.left.key
        value = where.right.value
        for area_type in self._area_types.values():
            if getattr(area_type, column_key) == value:
                return area_type
        return None

    def scalars(self, stmt):
        ordered = sorted(self._area_types.values(), key=lambda a: a.area_type_id)
        offset = stmt._offset_clause.value if stmt._offset_clause is not None else 0
        limit = stmt._limit_clause.value if stmt._limit_clause is not None else None
        window = ordered[offset:] if limit is None else ordered[offset : offset + limit]
        return iter(window)

    def commit(self) -> None:
        self.commit_count += 1
        self._committed_area_types = dict(self._area_types)
        self._committed_audit_logs = dict(self._audit_logs)

    def rollback(self) -> None:
        self.rollback_count += 1
        self._pending.clear()
        self._area_types = dict(self._committed_area_types)
        self._audit_logs = dict(self._committed_audit_logs)


def _service(session_store: FakeSession | None = None) -> tuple[AreaTypeService, FakeSession]:
    session_store = session_store or FakeSession()
    repository = AreaTypeRepository(session_store)
    service = AreaTypeService(session_store, area_type_repository=repository)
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


def _seed_area_type(session_store: FakeSession, **overrides) -> AreaType:
    defaults = dict(
        type_code="forest",
        type_name="Forest area",
        description=None,
        map_color=None,
        default_risk_score=0,
        default_alert_action=None,
        is_active=True,
    )
    defaults.update(overrides)
    area_type = AreaType(**defaults)
    session_store.add(area_type)
    session_store.flush()
    return area_type


# ---- create -------------------------------------------------------------------


def test_create_persists_and_returns_the_new_area_type():
    service, session_store = _service()

    result = service.create(
        fields={"type_code": "forest", "type_name": "Forest area", "is_active": True},
        actor=_actor(),
        audit_context=_audit_context(),
    )

    assert result.area_type_id is not None
    assert session_store._area_types[result.area_type_id].type_code == "forest"


def test_create_rejects_duplicate_type_code():
    service, session_store = _service()
    _seed_area_type(session_store, type_code="forest")

    with pytest.raises(AreaTypeDuplicateError):
        service.create(
            fields={"type_code": "forest", "type_name": "Another forest"},
            actor=_actor(),
            audit_context=_audit_context(),
        )


def test_create_writes_exactly_one_success_audit_row():
    service, session_store = _service()

    result = service.create(
        fields={"type_code": "forest", "type_name": "Forest area"},
        actor=_actor(),
        audit_context=_audit_context(),
    )

    assert len(session_store._audit_logs) == 1
    (audit_log,) = session_store._audit_logs.values()
    assert audit_log.action == AUDIT_ACTION_AREA_TYPE_CREATED
    assert audit_log.resource_type == RESOURCE_TYPE_AREA_TYPE
    assert audit_log.resource_id == str(result.area_type_id)
    assert audit_log.actor_user_id == 1
    assert audit_log.result == "success"


def test_create_and_audit_commit_together():
    service, session_store = _service()

    service.create(
        fields={"type_code": "forest", "type_name": "Forest area"},
        actor=_actor(),
        audit_context=_audit_context(),
    )

    assert session_store.commit_count == 1


def test_create_failure_rolls_back_area_type_and_audit_together():
    service, session_store = _service()
    session_store.force_error_on_next_flush = OperationalError(
        "INSERT INTO area_type ...", {}, Exception("simulated connection lost")
    )

    with pytest.raises(AreaTypePersistenceError):
        service.create(
            fields={"type_code": "forest", "type_name": "Forest area"},
            actor=_actor(),
            audit_context=_audit_context(),
        )

    assert session_store._area_types == {}
    assert session_store._audit_logs == {}


def test_create_persistence_error_never_contains_raw_driver_text():
    service, session_store = _service()
    session_store.force_error_on_next_flush = OperationalError(
        "INSERT INTO area_type ...", {}, Exception("mysql://user:S3cret@127.0.0.1/firewatch_db")
    )

    with pytest.raises(AreaTypePersistenceError) as excinfo:
        service.create(
            fields={"type_code": "forest", "type_name": "Forest area"},
            actor=_actor(),
            audit_context=_audit_context(),
        )

    assert "S3cret" not in str(excinfo.value)
    assert "mysql://" not in str(excinfo.value)


# ---- get / list -----------------------------------------------------------


def test_get_by_id_raises_when_missing():
    service, session_store = _service()

    with pytest.raises(AreaTypeNotFoundError):
        service.get_by_id(999)


def test_get_by_id_returns_existing_row():
    service, session_store = _service()
    seeded = _seed_area_type(session_store)

    assert service.get_by_id(seeded.area_type_id) is seeded


def test_list_returns_ordered_rows():
    service, session_store = _service()
    _seed_area_type(session_store, type_code="b")
    _seed_area_type(session_store, type_code="a")

    result = service.list()

    assert [a.area_type_id for a in result] == [1, 2]


def test_get_and_list_create_no_audit_rows():
    service, session_store = _service()
    seeded = _seed_area_type(session_store)

    service.get_by_id(seeded.area_type_id)
    service.list()

    assert len(session_store._audit_logs) == 0


# ---- update -----------------------------------------------------------------


def test_update_applies_changes_and_preserves_omitted_fields():
    service, session_store = _service()
    seeded = _seed_area_type(session_store, type_code="forest", type_name="Forest area", map_color="#00FF00")

    result = service.update(
        seeded.area_type_id,
        changes={"type_name": "Renamed forest"},
        actor=_actor(),
        audit_context=_audit_context(),
    )

    assert result.type_name == "Renamed forest"
    assert result.type_code == "forest"  # untouched
    assert result.map_color == "#00FF00"  # untouched


def test_update_raises_when_missing():
    service, session_store = _service()

    with pytest.raises(AreaTypeNotFoundError):
        service.update(999, changes={"type_name": "x"}, actor=_actor(), audit_context=_audit_context())


def test_update_rejects_duplicate_type_code():
    service, session_store = _service()
    _seed_area_type(session_store, type_code="forest")
    other = _seed_area_type(session_store, type_code="wetland")

    with pytest.raises(AreaTypeDuplicateError):
        service.update(
            other.area_type_id,
            changes={"type_code": "forest"},
            actor=_actor(),
            audit_context=_audit_context(),
        )


def test_update_allows_resubmitting_the_same_type_code():
    service, session_store = _service()
    seeded = _seed_area_type(session_store, type_code="forest")

    result = service.update(
        seeded.area_type_id,
        changes={"type_code": "forest", "type_name": "Renamed"},
        actor=_actor(),
        audit_context=_audit_context(),
    )

    assert result.type_code == "forest"
    assert result.type_name == "Renamed"


def test_update_writes_exactly_one_success_audit_row():
    service, session_store = _service()
    seeded = _seed_area_type(session_store)

    service.update(
        seeded.area_type_id,
        changes={"type_name": "Renamed"},
        actor=_actor(),
        audit_context=_audit_context(),
    )

    assert len(session_store._audit_logs) == 1
    (audit_log,) = session_store._audit_logs.values()
    assert audit_log.action == AUDIT_ACTION_AREA_TYPE_UPDATED


def test_update_failure_rolls_back_change_and_audit_together():
    service, session_store = _service()
    seeded = _seed_area_type(session_store, type_name="Original")
    session_store.force_error_on_next_flush = OperationalError(
        "UPDATE area_type ...", {}, Exception("simulated connection lost")
    )

    with pytest.raises(AreaTypePersistenceError):
        service.update(
            seeded.area_type_id,
            changes={"type_name": "Should not persist"},
            actor=_actor(),
            audit_context=_audit_context(),
        )

    assert session_store._audit_logs == {}


# ---- deactivate (DELETE) -----------------------------------------------------


def test_deactivate_sets_is_active_false():
    service, session_store = _service()
    seeded = _seed_area_type(session_store, is_active=True)

    result = service.deactivate(seeded.area_type_id, actor=_actor(), audit_context=_audit_context())

    assert result.is_active is False


def test_deactivate_does_not_hard_delete():
    service, session_store = _service()
    seeded = _seed_area_type(session_store, is_active=True)

    service.deactivate(seeded.area_type_id, actor=_actor(), audit_context=_audit_context())

    assert seeded.area_type_id in session_store._area_types


def test_deactivate_raises_when_missing():
    service, session_store = _service()

    with pytest.raises(AreaTypeNotFoundError):
        service.deactivate(999, actor=_actor(), audit_context=_audit_context())


def test_repeated_deactivation_is_deterministic():
    service, session_store = _service()
    seeded = _seed_area_type(session_store, is_active=True)

    first = service.deactivate(seeded.area_type_id, actor=_actor(), audit_context=_audit_context())
    second = service.deactivate(seeded.area_type_id, actor=_actor(), audit_context=_audit_context())

    assert first.is_active is False
    assert second.is_active is False
    assert len(session_store._audit_logs) == 2  # one audit row per call


def test_deactivate_writes_exactly_one_success_audit_row_per_call():
    service, session_store = _service()
    seeded = _seed_area_type(session_store)

    service.deactivate(seeded.area_type_id, actor=_actor(), audit_context=_audit_context())

    assert len(session_store._audit_logs) == 1
    (audit_log,) = session_store._audit_logs.values()
    assert audit_log.action == AUDIT_ACTION_AREA_TYPE_DEACTIVATED


def test_deactivate_failure_rolls_back_state_and_audit_together():
    service, session_store = _service()
    seeded = _seed_area_type(session_store, is_active=True)
    session_store.force_error_on_next_flush = OperationalError(
        "UPDATE area_type ...", {}, Exception("simulated connection lost")
    )

    with pytest.raises(AreaTypePersistenceError):
        service.deactivate(seeded.area_type_id, actor=_actor(), audit_context=_audit_context())

    assert session_store._audit_logs == {}
