import pytest
from sqlalchemy.exc import OperationalError

from app.models.audit_log import AuditLog
from app.models.monitoring_area import MonitoringArea
from app.repositories.monitoring_area_repository import MonitoringAreaRepository
from app.services.audit_service import (
    AUDIT_ACTION_MONITORING_AREA_BOUNDARY_EDITED,
    RESOURCE_TYPE_MONITORING_AREA,
    build_audit_context,
)
from app.services.geometry_service import PreparedGeometryCache
from app.services.monitoring_area_boundary_service import (
    BOUNDARY_SOURCE_INTERACTIVE_EDITOR,
    MonitoringAreaBoundaryService,
    MonitoringAreaNotFoundError,
    MonitoringAreaPersistenceError,
    StaleBoundaryVersionError,
)

# ---- Service tests only. FakeSession is a lightweight, purpose-built
# in-memory stand-in for sqlalchemy.orm.Session -- no real engine, no
# real database connection, no SQLite, no MySQL, no Docker.

# Synthetic, fictional boundary fixtures only -- not a real
# administrative boundary.
_SQUARE_POLYGON = {
    "type": "Polygon",
    "coordinates": [
        [[100.0, 19.0], [100.2, 19.0], [100.2, 19.2], [100.0, 19.2], [100.0, 19.0]]
    ],
}
_SELF_INTERSECTING_POLYGON = {
    "type": "Polygon",
    "coordinates": [
        [[100.0, 19.0], [100.2, 19.2], [100.2, 19.0], [100.0, 19.2], [100.0, 19.0]]
    ],
}
_A_POINT = {"type": "Point", "coordinates": [100.1, 19.1]}


def _audit_context():
    return build_audit_context(
        request_id=None, http_method="PUT", route="/api/monitoring-areas/1/boundary",
        source_ip="127.0.0.1", user_agent="pytest",
    )


class _Actor:
    def __init__(self, user_id: int = 7) -> None:
        self.user_id = user_id


class FakeSession:
    def __init__(self) -> None:
        self.commit_count = 0
        self.rollback_count = 0
        self._pending: list = []
        self._monitoring_areas: dict[int, MonitoringArea] = {}
        self._audit_logs: dict[int, AuditLog] = {}
        self._committed_monitoring_areas: dict[int, MonitoringArea] = {}
        self._committed_audit_logs: dict[int, AuditLog] = {}
        self._next_audit_log_id = 1
        self.force_error_on_next_flush: Exception | None = None
        self.for_update_calls: list[int] = []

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
        if stmt._for_update_arg is not None:
            where = stmt.whereclause
            self.for_update_calls.append(where.right.value)
        where = stmt.whereclause
        column_key = where.left.key
        value = where.right.value
        for area in self._monitoring_areas.values():
            if getattr(area, column_key) == value:
                return area
        return None

    def commit(self) -> None:
        self.commit_count += 1
        self._committed_monitoring_areas = dict(self._monitoring_areas)
        self._committed_audit_logs = dict(self._audit_logs)

    def rollback(self) -> None:
        self.rollback_count += 1
        self._pending.clear()
        self._monitoring_areas = dict(self._committed_monitoring_areas)
        self._audit_logs = dict(self._committed_audit_logs)


def _seed_area(session_store: FakeSession, **overrides) -> MonitoringArea:
    defaults = dict(
        monitoring_area_id=1,
        area_code="AREA-001",
        area_name="Synthetic Area",
        province_name="Synthetic Province",
        district_name="Synthetic District",
        boundary_geojson=None,
        boundary_source=None,
        boundary_version=None,
        buffer_meter=0,
        is_active=True,
    )
    defaults.update(overrides)
    area = MonitoringArea(**defaults)
    session_store._monitoring_areas[area.monitoring_area_id] = area
    session_store._committed_monitoring_areas[area.monitoring_area_id] = area
    return area


def _service(session_store: FakeSession | None = None, **kwargs):
    session_store = session_store or FakeSession()
    repository = MonitoringAreaRepository(session_store)
    service = MonitoringAreaBoundaryService(
        session_store, monitoring_area_repository=repository, **kwargs
    )
    return service, session_store


# ---- not found / row locking -------------------------------------------------


def test_update_boundary_raises_when_monitoring_area_not_found():
    service, _ = _service()

    with pytest.raises(MonitoringAreaNotFoundError):
        service.update_boundary(
            999, geojson=_SQUARE_POLYGON, expected_boundary_version=None,
            actor=_Actor(), audit_context=_audit_context(),
        )


def test_update_boundary_uses_row_lock():
    session_store = FakeSession()
    area = _seed_area(session_store)
    service, session_store = _service(session_store)

    service.update_boundary(
        area.monitoring_area_id, geojson=_SQUARE_POLYGON, expected_boundary_version=None,
        actor=_Actor(), audit_context=_audit_context(),
    )

    assert session_store.for_update_calls == [area.monitoring_area_id]


# ---- optimistic concurrency ---------------------------------------------------


def test_update_boundary_succeeds_when_no_existing_boundary_and_expected_is_none():
    session_store = FakeSession()
    area = _seed_area(session_store, boundary_version=None)
    service, _ = _service(session_store)

    result = service.update_boundary(
        area.monitoring_area_id, geojson=_SQUARE_POLYGON, expected_boundary_version=None,
        actor=_Actor(), audit_context=_audit_context(),
    )

    assert result.boundary_version == area.boundary_version


def test_update_boundary_rejects_when_no_existing_boundary_but_expected_is_supplied():
    session_store = FakeSession()
    area = _seed_area(session_store, boundary_version=None)
    service, _ = _service(session_store)

    with pytest.raises(StaleBoundaryVersionError):
        service.update_boundary(
            area.monitoring_area_id, geojson=_SQUARE_POLYGON, expected_boundary_version="some-hash",
            actor=_Actor(), audit_context=_audit_context(),
        )


def test_update_boundary_succeeds_when_expected_matches_current_version():
    session_store = FakeSession()
    area = _seed_area(
        session_store,
        boundary_geojson=_SQUARE_POLYGON,
        boundary_source="chaloem_phra_kiat_nan_v1",
        boundary_version="a" * 64,
    )
    service, _ = _service(session_store)

    result = service.update_boundary(
        area.monitoring_area_id, geojson=_SQUARE_POLYGON, expected_boundary_version="a" * 64,
        actor=_Actor(), audit_context=_audit_context(),
    )

    assert result.boundary_version is not None


def test_update_boundary_rejects_stale_expected_version_with_409_domain_error():
    session_store = FakeSession()
    area = _seed_area(
        session_store,
        boundary_geojson=_SQUARE_POLYGON,
        boundary_source="chaloem_phra_kiat_nan_v1",
        boundary_version="a" * 64,
    )
    service, _ = _service(session_store)

    with pytest.raises(StaleBoundaryVersionError):
        service.update_boundary(
            area.monitoring_area_id, geojson=_SQUARE_POLYGON, expected_boundary_version="b" * 64,
            actor=_Actor(), audit_context=_audit_context(),
        )


def test_stale_version_error_never_carries_geojson():
    error = StaleBoundaryVersionError(1)
    assert "coordinates" not in str(error)
    assert "Polygon" not in str(error)


# ---- validation -----------------------------------------------------------


def test_update_boundary_rejects_self_intersecting_geometry():
    session_store = FakeSession()
    area = _seed_area(session_store)
    service, _ = _service(session_store)

    with pytest.raises(ValueError):
        service.update_boundary(
            area.monitoring_area_id, geojson=_SELF_INTERSECTING_POLYGON, expected_boundary_version=None,
            actor=_Actor(), audit_context=_audit_context(),
        )


def test_update_boundary_rejects_wrong_geometry_type():
    session_store = FakeSession()
    area = _seed_area(session_store)
    service, _ = _service(session_store)

    with pytest.raises(ValueError):
        service.update_boundary(
            area.monitoring_area_id, geojson=_A_POINT, expected_boundary_version=None,
            actor=_Actor(), audit_context=_audit_context(),
        )


def test_update_boundary_validates_before_locking_the_row():
    """An invalid geometry must never touch the row lock/flush path at
    all -- nothing to roll back for a validation failure."""
    session_store = FakeSession()
    area = _seed_area(session_store)
    service, session_store = _service(session_store)

    with pytest.raises(ValueError):
        service.update_boundary(
            area.monitoring_area_id, geojson=_A_POINT, expected_boundary_version=None,
            actor=_Actor(), audit_context=_audit_context(),
        )

    assert session_store.for_update_calls == []
    assert session_store.commit_count == 0


# ---- server-controlled source and computed version ---------------------------


def test_update_boundary_always_stores_interactive_editor_source():
    session_store = FakeSession()
    area = _seed_area(session_store)
    service, _ = _service(session_store)

    service.update_boundary(
        area.monitoring_area_id, geojson=_SQUARE_POLYGON, expected_boundary_version=None,
        actor=_Actor(), audit_context=_audit_context(),
    )

    assert area.boundary_source == BOUNDARY_SOURCE_INTERACTIVE_EDITOR == "interactive_editor"


def test_update_boundary_computes_canonical_boundary_version():
    session_store = FakeSession()
    area = _seed_area(session_store)
    service, _ = _service(session_store)

    result = service.update_boundary(
        area.monitoring_area_id, geojson=_SQUARE_POLYGON, expected_boundary_version=None,
        actor=_Actor(), audit_context=_audit_context(),
    )

    assert area.boundary_version == result.boundary_version
    assert len(result.boundary_version) == 64


# ---- audit ------------------------------------------------------------------


def test_update_boundary_records_authenticated_actor():
    session_store = FakeSession()
    area = _seed_area(session_store)
    service, session_store = _service(session_store)

    service.update_boundary(
        area.monitoring_area_id, geojson=_SQUARE_POLYGON, expected_boundary_version=None,
        actor=_Actor(user_id=42), audit_context=_audit_context(),
    )

    audit_log = next(iter(session_store._audit_logs.values()))
    assert audit_log.actor_user_id == 42


def test_update_boundary_writes_exactly_one_audit_row():
    session_store = FakeSession()
    area = _seed_area(session_store)
    service, session_store = _service(session_store)

    service.update_boundary(
        area.monitoring_area_id, geojson=_SQUARE_POLYGON, expected_boundary_version=None,
        actor=_Actor(), audit_context=_audit_context(),
    )

    assert len(session_store._audit_logs) == 1
    audit_log = next(iter(session_store._audit_logs.values()))
    assert audit_log.action == AUDIT_ACTION_MONITORING_AREA_BOUNDARY_EDITED
    assert audit_log.resource_type == RESOURCE_TYPE_MONITORING_AREA


def test_update_boundary_audit_metadata_contains_no_geometry():
    session_store = FakeSession()
    area = _seed_area(session_store)
    service, session_store = _service(session_store)

    service.update_boundary(
        area.monitoring_area_id, geojson=_SQUARE_POLYGON, expected_boundary_version=None,
        actor=_Actor(), audit_context=_audit_context(),
    )

    audit_log = next(iter(session_store._audit_logs.values()))
    assert set(audit_log.metadata_json.keys()) == {"boundary_source", "boundary_version"}
    assert "coordinates" not in str(audit_log.metadata_json)


def test_update_boundary_mutation_and_audit_commit_together():
    session_store = FakeSession()
    area = _seed_area(session_store)
    service, session_store = _service(session_store)

    service.update_boundary(
        area.monitoring_area_id, geojson=_SQUARE_POLYGON, expected_boundary_version=None,
        actor=_Actor(), audit_context=_audit_context(),
    )

    assert session_store.commit_count == 1
    assert area.monitoring_area_id in session_store._committed_monitoring_areas
    assert len(session_store._committed_audit_logs) == 1


def test_update_boundary_rolls_back_both_on_flush_failure():
    session_store = FakeSession()
    area = _seed_area(session_store)
    service, session_store = _service(session_store)
    session_store.force_error_on_next_flush = OperationalError("stmt", {}, Exception("boom"))

    with pytest.raises(MonitoringAreaPersistenceError):
        service.update_boundary(
            area.monitoring_area_id, geojson=_SQUARE_POLYGON, expected_boundary_version=None,
            actor=_Actor(), audit_context=_audit_context(),
        )

    assert session_store.rollback_count == 1
    assert session_store.commit_count == 0
    assert session_store._audit_logs == {}


# ---- cache invalidation --------------------------------------------------------


def test_update_boundary_invalidates_prepared_geometry_cache_only_after_commit():
    session_store = FakeSession()
    area = _seed_area(session_store)
    cache = PreparedGeometryCache()
    invalidated_ids: list[int] = []
    cache.invalidate = lambda monitoring_area_id: invalidated_ids.append(monitoring_area_id)
    service, _ = _service(session_store, prepared_geometry_cache=cache)

    service.update_boundary(
        area.monitoring_area_id, geojson=_SQUARE_POLYGON, expected_boundary_version=None,
        actor=_Actor(), audit_context=_audit_context(),
    )

    assert invalidated_ids == [area.monitoring_area_id]


def test_update_boundary_does_not_invalidate_cache_on_failure():
    session_store = FakeSession()
    area = _seed_area(session_store)
    cache = PreparedGeometryCache()
    invalidated_ids: list[int] = []
    cache.invalidate = lambda monitoring_area_id: invalidated_ids.append(monitoring_area_id)
    service, session_store = _service(session_store, prepared_geometry_cache=cache)
    session_store.force_error_on_next_flush = OperationalError("stmt", {}, Exception("boom"))

    with pytest.raises(MonitoringAreaPersistenceError):
        service.update_boundary(
            area.monitoring_area_id, geojson=_SQUARE_POLYGON, expected_boundary_version=None,
            actor=_Actor(), audit_context=_audit_context(),
        )

    assert invalidated_ids == []


def test_update_boundary_does_not_invalidate_cache_before_row_lock_on_validation_failure():
    session_store = FakeSession()
    area = _seed_area(session_store)
    cache = PreparedGeometryCache()
    invalidated_ids: list[int] = []
    cache.invalidate = lambda monitoring_area_id: invalidated_ids.append(monitoring_area_id)
    service, _ = _service(session_store, prepared_geometry_cache=cache)

    with pytest.raises(ValueError):
        service.update_boundary(
            area.monitoring_area_id, geojson=_A_POINT, expected_boundary_version=None,
            actor=_Actor(), audit_context=_audit_context(),
        )

    assert invalidated_ids == []


# ---- repository never commits or rolls back -----------------------------------


def test_repository_never_commits_or_rolls_back():
    source = (
        __import__("pathlib").Path(__file__).resolve().parent.parent
        / "app" / "repositories" / "monitoring_area_repository.py"
    ).read_text(encoding="utf-8")
    assert "commit()" not in source
    assert "rollback()" not in source
