import pytest
from sqlalchemy.exc import OperationalError

from app.models.audit_log import AuditLog
from app.models.monitoring_area import MonitoringArea
from app.repositories.monitoring_area_repository import MonitoringAreaRepository
from app.services.audit_service import (
    AUDIT_ACTION_MONITORING_AREA_BOUNDARY_IMPORTED,
    RESOURCE_TYPE_MONITORING_AREA,
    build_audit_context,
)
from app.services.boundary_import_service import (
    BoundaryImportService,
    MonitoringAreaNotFoundError,
    MonitoringAreaPersistenceError,
)
from app.services.geometry_service import PreparedGeometryCache

# ---- Service tests only. FakeSession is a lightweight, purpose-built
# in-memory stand-in for sqlalchemy.orm.Session -- no real engine, no
# real database connection, no SQLite, no MySQL, no Docker.

# Synthetic, fictional boundary fixture only -- not a real
# administrative boundary.
_SQUARE_POLYGON = {
    "type": "Polygon",
    "coordinates": [
        [[100.0, 19.0], [100.2, 19.0], [100.2, 19.2], [100.0, 19.2], [100.0, 19.0]]
    ],
}


def _audit_context():
    return build_audit_context(
        request_id=None,
        http_method="CLI",
        route="scripts/import_district_boundary.py",
        source_ip=None,
        user_agent=None,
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
    service = BoundaryImportService(
        session_store, monitoring_area_repository=repository, **kwargs
    )
    return service, session_store


def test_import_boundary_raises_when_monitoring_area_not_found():
    service, _ = _service()

    with pytest.raises(MonitoringAreaNotFoundError):
        service.import_boundary(
            999, geojson=_SQUARE_POLYGON, source="test-source", audit_context=_audit_context()
        )


def test_import_boundary_stores_canonical_geojson():
    session_store = FakeSession()
    area = _seed_area(session_store)
    service, _ = _service(session_store)

    service.import_boundary(
        area.monitoring_area_id,
        geojson=_SQUARE_POLYGON,
        source="chaloem_phra_kiat_nan_v1",
        audit_context=_audit_context(),
    )

    assert area.boundary_geojson is not None
    assert area.boundary_geojson["type"] == "Polygon"


def test_import_boundary_stores_source_and_version():
    session_store = FakeSession()
    area = _seed_area(session_store)
    service, _ = _service(session_store)

    result = service.import_boundary(
        area.monitoring_area_id,
        geojson=_SQUARE_POLYGON,
        source="chaloem_phra_kiat_nan_v1",
        audit_context=_audit_context(),
    )

    assert area.boundary_source == "chaloem_phra_kiat_nan_v1"
    assert area.boundary_version == result.boundary_version
    assert len(result.boundary_version) == 64


def test_import_boundary_strips_feature_properties():
    session_store = FakeSession()
    area = _seed_area(session_store)
    service, _ = _service(session_store)

    feature = {
        "type": "Feature",
        "properties": {"name": "some district", "population": 12345},
        "geometry": _SQUARE_POLYGON,
    }
    service.import_boundary(
        area.monitoring_area_id, geojson=feature, source="test-source", audit_context=_audit_context()
    )

    assert "properties" not in area.boundary_geojson
    assert set(area.boundary_geojson.keys()) == {"type", "coordinates"}


def test_import_boundary_creates_exactly_one_audit_row():
    session_store = FakeSession()
    area = _seed_area(session_store)
    service, session_store = _service(session_store)

    service.import_boundary(
        area.monitoring_area_id, geojson=_SQUARE_POLYGON, source="test-source", audit_context=_audit_context()
    )

    assert len(session_store._audit_logs) == 1
    audit_log = next(iter(session_store._audit_logs.values()))
    assert audit_log.action == AUDIT_ACTION_MONITORING_AREA_BOUNDARY_IMPORTED
    assert audit_log.resource_type == RESOURCE_TYPE_MONITORING_AREA
    assert audit_log.resource_id == str(area.monitoring_area_id)
    assert audit_log.actor_user_id is None


def test_import_boundary_audit_metadata_never_contains_raw_geojson():
    session_store = FakeSession()
    area = _seed_area(session_store)
    service, session_store = _service(session_store)

    service.import_boundary(
        area.monitoring_area_id, geojson=_SQUARE_POLYGON, source="test-source", audit_context=_audit_context()
    )

    audit_log = next(iter(session_store._audit_logs.values()))
    assert set(audit_log.metadata_json.keys()) == {"boundary_source", "boundary_version"}
    assert "coordinates" not in str(audit_log.metadata_json)
    assert "geojson" not in {k.lower() for k in audit_log.metadata_json}


def test_import_boundary_mutation_and_audit_commit_together():
    session_store = FakeSession()
    area = _seed_area(session_store)
    service, session_store = _service(session_store)

    service.import_boundary(
        area.monitoring_area_id, geojson=_SQUARE_POLYGON, source="test-source", audit_context=_audit_context()
    )

    assert session_store.commit_count == 1
    assert area.monitoring_area_id in session_store._committed_monitoring_areas
    assert len(session_store._committed_audit_logs) == 1


def test_import_boundary_rolls_back_both_on_flush_failure():
    session_store = FakeSession()
    area = _seed_area(session_store)
    service, session_store = _service(session_store)

    session_store.force_error_on_next_flush = OperationalError("stmt", {}, Exception("boom"))

    with pytest.raises(MonitoringAreaPersistenceError):
        service.import_boundary(
            area.monitoring_area_id,
            geojson=_SQUARE_POLYGON,
            source="test-source",
            audit_context=_audit_context(),
        )

    assert session_store.rollback_count == 1
    assert session_store.commit_count == 0
    assert session_store._audit_logs == {}


def test_import_boundary_repository_never_commits_or_rolls_back():
    source = (
        __import__("pathlib").Path(__file__).resolve().parent.parent
        / "app" / "repositories" / "monitoring_area_repository.py"
    ).read_text(encoding="utf-8")
    assert "commit()" not in source
    assert "rollback()" not in source


def test_import_boundary_invalidates_prepared_geometry_cache():
    session_store = FakeSession()
    area = _seed_area(session_store)
    cache = PreparedGeometryCache()
    invalidated_ids: list[int] = []
    cache.invalidate = lambda monitoring_area_id: invalidated_ids.append(monitoring_area_id)
    service, _ = _service(session_store, prepared_geometry_cache=cache)

    service.import_boundary(
        area.monitoring_area_id, geojson=_SQUARE_POLYGON, source="test-source", audit_context=_audit_context()
    )

    assert invalidated_ids == [area.monitoring_area_id]


def test_import_boundary_does_not_invalidate_cache_on_failure():
    session_store = FakeSession()
    area = _seed_area(session_store)
    cache = PreparedGeometryCache()
    invalidated_ids: list[int] = []
    cache.invalidate = lambda monitoring_area_id: invalidated_ids.append(monitoring_area_id)
    service, session_store = _service(session_store, prepared_geometry_cache=cache)
    session_store.force_error_on_next_flush = OperationalError("stmt", {}, Exception("boom"))

    with pytest.raises(MonitoringAreaPersistenceError):
        service.import_boundary(
            area.monitoring_area_id,
            geojson=_SQUARE_POLYGON,
            source="test-source",
            audit_context=_audit_context(),
        )

    assert invalidated_ids == []
