from datetime import datetime

import pytest
from sqlalchemy.exc import OperationalError

from app.models.area_type import AreaType
from app.models.audit_log import AuditLog
from app.models.monitoring_area import MonitoringArea
from app.models.monitoring_zone import MonitoringZone
from app.models.user import AppUser
from app.repositories.area_type_repository import AreaTypeRepository
from app.repositories.monitoring_area_repository import MonitoringAreaRepository
from app.repositories.monitoring_zone_repository import MonitoringZoneRepository
from app.services.audit_service import build_audit_context
from app.services.monitoring_zone_service import (
    InvalidAreaTypeReferenceError,
    InvalidMonitoringAreaReferenceError,
    MonitoringZoneNotFoundError,
    MonitoringZonePersistenceError,
    MonitoringZoneService,
)
from app.services.zone_classification_service import (
    PreparedGeometryCache,
    UnsupportedZoneTypeError,
    ZoneGeometryError,
)

# ---- Service tests only. FakeSession is a lightweight, purpose-built
# in-memory stand-in for sqlalchemy.orm.Session -- no real engine, no
# real database connection, no SQLite, no MySQL, no Docker.

_SQUARE_POLYGON_GEOJSON = {
    "type": "Polygon",
    "coordinates": [[[100.0, 19.0], [100.2, 19.0], [100.2, 19.2], [100.0, 19.2], [100.0, 19.0]]],
}
_OTHER_POLYGON_GEOJSON = {
    "type": "Polygon",
    "coordinates": [[[101.0, 20.0], [101.2, 20.0], [101.2, 20.2], [101.0, 20.2], [101.0, 20.0]]],
}
_LINE_GEOJSON = {"type": "LineString", "coordinates": [[100.0, 19.0], [100.1, 19.0]]}


def _audit_context():
    return build_audit_context(
        request_id=None,
        http_method="POST",
        route="/api/monitoring-zones",
        source_ip="127.0.0.1",
        user_agent="pytest-agent",
    )


def _criterion_matches(zone, criterion) -> bool:
    from sqlalchemy.sql.elements import False_, True_

    column_key = criterion.left.key
    value = getattr(zone, column_key)
    operator_name = criterion.operator.__name__
    if operator_name == "is_":
        if isinstance(criterion.right, True_):
            return value is True
        if isinstance(criterion.right, False_):
            return value is False
        return value is None
    if operator_name == "eq":
        return value == criterion.right.value
    raise NotImplementedError(f"FakeSession does not support operator {operator_name!r}")


class FakeSession:
    def __init__(self) -> None:
        self.commit_count = 0
        self.rollback_count = 0
        self._pending: list = []
        self._monitoring_areas: dict[int, MonitoringArea] = {}
        self._area_types: dict[int, AreaType] = {}
        self._zones: dict[int, MonitoringZone] = {}
        self._audit_logs: dict[int, AuditLog] = {}
        self._committed_zones: dict[int, MonitoringZone] = {}
        self._committed_audit_logs: dict[int, AuditLog] = {}
        self._next_zone_id = 1
        self._next_audit_log_id = 1
        self.force_error_on_zone_flush: Exception | None = None
        self.force_error_on_audit_flush: Exception | None = None

    def add(self, obj) -> None:
        self._pending.append(obj)

    def flush(self) -> None:
        for obj in list(self._pending):
            if isinstance(obj, MonitoringZone) and self.force_error_on_zone_flush is not None:
                error = self.force_error_on_zone_flush
                self.force_error_on_zone_flush = None
                self._pending.remove(obj)
                raise error
            if isinstance(obj, AuditLog) and self.force_error_on_audit_flush is not None:
                error = self.force_error_on_audit_flush
                self.force_error_on_audit_flush = None
                self._pending.remove(obj)
                raise error
            if isinstance(obj, MonitoringZone):
                if obj.zone_id is None:
                    obj.zone_id = self._next_zone_id
                    self._next_zone_id += 1
                self._zones[obj.zone_id] = obj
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
        elif entity is MonitoringArea:
            source = self._monitoring_areas
        elif entity is AreaType:
            source = self._area_types
        else:
            raise NotImplementedError(f"FakeSession.scalar does not support {entity}")
        for row in source.values():
            if getattr(row, column_key) == value:
                return row
        return None

    def scalars(self, stmt):
        entity = stmt.column_descriptions[0]["entity"]
        assert entity is MonitoringZone
        candidates = list(self._zones.values())
        for criterion in stmt._where_criteria:
            candidates = [zone for zone in candidates if _criterion_matches(zone, criterion)]
        ordered = sorted(candidates, key=lambda z: z.zone_id)
        offset = stmt._offset_clause.value if stmt._offset_clause is not None else 0
        limit = stmt._limit_clause.value if stmt._limit_clause is not None else None
        window = ordered[offset:] if limit is None else ordered[offset : offset + limit]
        return iter(window)

    def commit(self) -> None:
        self.commit_count += 1
        self._committed_zones = dict(self._zones)
        self._committed_audit_logs = dict(self._audit_logs)

    def rollback(self) -> None:
        self.rollback_count += 1
        self._pending.clear()
        self._zones = dict(self._committed_zones)
        self._audit_logs = dict(self._committed_audit_logs)


def _service(session_store: "FakeSession | None" = None, **kwargs) -> tuple[MonitoringZoneService, FakeSession]:
    session_store = session_store or FakeSession()
    service = MonitoringZoneService(
        session_store,
        monitoring_zone_repository=MonitoringZoneRepository(session_store),
        monitoring_area_repository=MonitoringAreaRepository(session_store),
        area_type_repository=AreaTypeRepository(session_store),
        **kwargs,
    )
    return service, session_store


def _seed_monitoring_area(session_store: FakeSession, **overrides) -> MonitoringArea:
    defaults = dict(
        monitoring_area_id=1,
        area_code="AREA-001",
        area_name="Khun Nan",
        province_name="Nan",
        district_name="Chaloem Phra Kiat",
        buffer_meter=500,
        is_active=True,
    )
    defaults.update(overrides)
    area = MonitoringArea(**defaults)
    session_store._monitoring_areas[area.monitoring_area_id] = area
    return area


def _seed_area_type(session_store: FakeSession, **overrides) -> AreaType:
    defaults = dict(
        area_type_id=1,
        type_code="FOREST",
        type_name="Forest",
        default_risk_score=0,
        is_active=True,
    )
    defaults.update(overrides)
    area_type = AreaType(**defaults)
    session_store._area_types[area_type.area_type_id] = area_type
    return area_type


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


_POLYGON_FIELDS = dict(
    monitoring_area_id=1,
    area_type_id=1,
    zone_name="Khun Nan Forest",
    geometry_type="polygon",
    geojson=_SQUARE_POLYGON_GEOJSON,
    center_latitude=None,
    center_longitude=None,
    radius_meter=None,
    buffer_meter=None,
    risk_score_adjustment=0,
    priority=0,
    alert_action=None,
    is_active=True,
)
_CIRCLE_FIELDS = dict(
    monitoring_area_id=1,
    area_type_id=1,
    zone_name="Heat source buffer",
    geometry_type="circle",
    geojson=None,
    center_latitude=19.1,
    center_longitude=100.1,
    radius_meter=500,
    buffer_meter=None,
    risk_score_adjustment=0,
    priority=0,
    alert_action=None,
    is_active=True,
)
_LINE_FIELDS = dict(
    monitoring_area_id=1,
    area_type_id=1,
    zone_name="Ridge trail",
    geometry_type="line",
    geojson=_LINE_GEOJSON,
    center_latitude=None,
    center_longitude=None,
    radius_meter=None,
    buffer_meter=200,
    risk_score_adjustment=0,
    priority=0,
    alert_action=None,
    is_active=True,
)


def _seed_prereqs(session_store: FakeSession) -> None:
    _seed_monitoring_area(session_store)
    _seed_area_type(session_store)


# ---- create -----------------------------------------------------------------


def test_create_polygon_zone():
    service, session_store = _service()
    _seed_prereqs(session_store)

    zone = service.create(fields=dict(_POLYGON_FIELDS), actor=_actor(), audit_context=_audit_context())

    assert zone.geometry_type == "polygon"
    assert zone.geometry_geojson["type"] == "Polygon"
    assert len(zone.geometry_version) == 64
    assert zone.radius_meter is None
    assert zone.buffer_meter is None


def test_create_circle_zone():
    service, session_store = _service()
    _seed_prereqs(session_store)

    zone = service.create(fields=dict(_CIRCLE_FIELDS), actor=_actor(), audit_context=_audit_context())

    assert zone.geometry_type == "circle"
    assert zone.center_latitude == 19.1
    assert zone.center_longitude == 100.1
    assert zone.radius_meter == 500
    assert zone.buffer_meter is None
    assert len(zone.geometry_version) == 64


def test_create_line_zone():
    service, session_store = _service()
    _seed_prereqs(session_store)

    zone = service.create(fields=dict(_LINE_FIELDS), actor=_actor(), audit_context=_audit_context())

    assert zone.geometry_type == "line"
    assert zone.buffer_meter == 200
    assert zone.radius_meter is None
    assert len(zone.geometry_version) == 64


def test_create_strips_raw_geojson_field_from_stored_row():
    # geojson (raw client input) must never leak in as-is; only the
    # canonicalized geometry_geojson is stored.
    service, session_store = _service()
    _seed_prereqs(session_store)

    zone = service.create(fields=dict(_POLYGON_FIELDS), actor=_actor(), audit_context=_audit_context())

    assert not hasattr(zone, "geojson")
    assert "coordinates" in zone.geometry_geojson


def test_create_rejects_unknown_monitoring_area_id():
    service, session_store = _service()
    _seed_area_type(session_store)

    with pytest.raises(InvalidMonitoringAreaReferenceError):
        service.create(fields=dict(_POLYGON_FIELDS), actor=_actor(), audit_context=_audit_context())


def test_create_rejects_inactive_monitoring_area():
    service, session_store = _service()
    _seed_monitoring_area(session_store, is_active=False)
    _seed_area_type(session_store)

    with pytest.raises(InvalidMonitoringAreaReferenceError):
        service.create(fields=dict(_POLYGON_FIELDS), actor=_actor(), audit_context=_audit_context())


def test_create_rejects_unknown_area_type_id():
    service, session_store = _service()
    _seed_monitoring_area(session_store)

    with pytest.raises(InvalidAreaTypeReferenceError):
        service.create(fields=dict(_POLYGON_FIELDS), actor=_actor(), audit_context=_audit_context())


def test_create_rejects_inactive_area_type():
    service, session_store = _service()
    _seed_monitoring_area(session_store)
    _seed_area_type(session_store, is_active=False)

    with pytest.raises(InvalidAreaTypeReferenceError):
        service.create(fields=dict(_POLYGON_FIELDS), actor=_actor(), audit_context=_audit_context())


def test_create_rejects_unsupported_point_geometry_type():
    service, session_store = _service()
    _seed_prereqs(session_store)
    fields = dict(_POLYGON_FIELDS, geometry_type="point")

    with pytest.raises(UnsupportedZoneTypeError):
        service.create(fields=fields, actor=_actor(), audit_context=_audit_context())


def test_create_rejects_invalid_geometry():
    service, session_store = _service()
    _seed_prereqs(session_store)
    bowtie = {
        "type": "Polygon",
        "coordinates": [[[0.0, 0.0], [10.0, 10.0], [10.0, 0.0], [0.0, 10.0], [0.0, 0.0]]],
    }
    fields = dict(_POLYGON_FIELDS, geojson=bowtie)

    with pytest.raises(ZoneGeometryError):
        service.create(fields=fields, actor=_actor(), audit_context=_audit_context())


def test_create_writes_exactly_one_success_audit_row():
    service, session_store = _service()
    _seed_prereqs(session_store)

    zone = service.create(fields=dict(_POLYGON_FIELDS), actor=_actor(), audit_context=_audit_context())

    assert len(session_store._audit_logs) == 1
    (audit_log,) = session_store._audit_logs.values()
    assert audit_log.action == "monitoring_zone.created"
    assert audit_log.resource_type == "monitoring_zone"
    assert audit_log.resource_id == str(zone.zone_id)
    assert audit_log.actor_user_id == 1


def test_create_audit_metadata_is_safe_and_excludes_full_geometry():
    service, session_store = _service()
    _seed_prereqs(session_store)

    service.create(fields=dict(_POLYGON_FIELDS), actor=_actor(), audit_context=_audit_context())

    (audit_log,) = session_store._audit_logs.values()
    assert set(audit_log.metadata_json.keys()) == {
        "monitoring_area_id",
        "area_type_id",
        "geometry_type",
        "geometry_version",
        "priority",
    }
    assert "coordinates" not in str(audit_log.metadata_json)


def test_create_and_audit_commit_together():
    service, session_store = _service()
    _seed_prereqs(session_store)

    service.create(fields=dict(_POLYGON_FIELDS), actor=_actor(), audit_context=_audit_context())

    assert session_store.commit_count == 1


def test_create_failure_rolls_back_zone_and_audit_together():
    service, session_store = _service()
    _seed_prereqs(session_store)
    session_store.force_error_on_zone_flush = OperationalError(
        "INSERT INTO monitoring_zone ...", {}, Exception("simulated connection lost")
    )

    with pytest.raises(MonitoringZonePersistenceError):
        service.create(fields=dict(_POLYGON_FIELDS), actor=_actor(), audit_context=_audit_context())

    assert session_store.commit_count == 0
    assert session_store.rollback_count == 1
    assert session_store._zones == {}
    assert session_store._audit_logs == {}


def test_create_audit_failure_rolls_back_the_zone_mutation():
    service, session_store = _service()
    _seed_prereqs(session_store)
    session_store.force_error_on_audit_flush = OperationalError(
        "INSERT INTO audit_log ...", {}, Exception("simulated connection lost")
    )

    with pytest.raises(MonitoringZonePersistenceError):
        service.create(fields=dict(_POLYGON_FIELDS), actor=_actor(), audit_context=_audit_context())

    assert session_store.commit_count == 0
    assert session_store.rollback_count == 1
    assert session_store._zones == {}
    assert session_store._audit_logs == {}


def test_create_persistence_error_does_not_leak_driver_text():
    service, session_store = _service()
    _seed_prereqs(session_store)
    session_store.force_error_on_zone_flush = OperationalError(
        "INSERT INTO monitoring_zone (secret_column) VALUES ('sensitive-value')",
        {},
        Exception("simulated connection lost: password=hunter2"),
    )

    with pytest.raises(MonitoringZonePersistenceError) as exc_info:
        service.create(fields=dict(_POLYGON_FIELDS), actor=_actor(), audit_context=_audit_context())

    message = str(exc_info.value)
    assert "sensitive-value" not in message
    assert "hunter2" not in message
    assert "INSERT INTO" not in message


# ---- get/list -----------------------------------------------------------


def test_get_by_id_raises_when_missing():
    service, _ = _service()

    with pytest.raises(MonitoringZoneNotFoundError):
        service.get_by_id(999)


def test_list_passes_filters_through_to_repository():
    service, session_store = _service()
    _seed_prereqs(session_store)
    matching = service.create(fields=dict(_POLYGON_FIELDS), actor=_actor(), audit_context=_audit_context())
    service.create(
        fields=dict(_CIRCLE_FIELDS, monitoring_area_id=1, area_type_id=1),
        actor=_actor(),
        audit_context=_audit_context(),
    )

    result = service.list(monitoring_area_id=1, is_active=True)
    assert matching.zone_id in [z.zone_id for z in result]


# ---- update -----------------------------------------------------------------


def test_update_with_geometry_change_recomputes_version():
    service, session_store = _service()
    _seed_prereqs(session_store)
    zone = service.create(fields=dict(_CIRCLE_FIELDS), actor=_actor(), audit_context=_audit_context())
    original_version = zone.geometry_version

    updated = service.update(
        zone.zone_id,
        changes={"radius_meter": 999},
        actor=_actor(),
        audit_context=_audit_context(),
    )

    assert updated.radius_meter == 999
    assert updated.geometry_version != original_version


def test_update_geometry_change_preserves_unspecified_geometry_fields():
    service, session_store = _service()
    _seed_prereqs(session_store)
    zone = service.create(fields=dict(_CIRCLE_FIELDS), actor=_actor(), audit_context=_audit_context())

    updated = service.update(
        zone.zone_id,
        changes={"radius_meter": 999},
        actor=_actor(),
        audit_context=_audit_context(),
    )

    assert updated.center_latitude == 19.1
    assert updated.center_longitude == 100.1
    assert updated.geometry_type == "circle"
    assert updated.buffer_meter is None


def test_non_geometry_update_preserves_geometry_version():
    service, session_store = _service()
    _seed_prereqs(session_store)
    zone = service.create(fields=dict(_POLYGON_FIELDS), actor=_actor(), audit_context=_audit_context())
    original_version = zone.geometry_version
    original_geojson = zone.geometry_geojson

    updated = service.update(
        zone.zone_id,
        changes={"priority": 5, "risk_score_adjustment": -20},
        actor=_actor(),
        audit_context=_audit_context(),
    )

    assert updated.priority == 5
    assert updated.risk_score_adjustment == -20
    assert updated.geometry_version == original_version
    assert updated.geometry_geojson == original_geojson


def test_update_polygon_geometry_replacement_changes_version():
    service, session_store = _service()
    _seed_prereqs(session_store)
    zone = service.create(fields=dict(_POLYGON_FIELDS), actor=_actor(), audit_context=_audit_context())
    original_version = zone.geometry_version

    updated = service.update(
        zone.zone_id,
        changes={"geojson": _OTHER_POLYGON_GEOJSON},
        actor=_actor(),
        audit_context=_audit_context(),
    )

    assert updated.geometry_version != original_version
    assert updated.geometry_geojson["coordinates"] != _SQUARE_POLYGON_GEOJSON["coordinates"]


def test_update_rejects_invalid_geometry_replacement():
    service, session_store = _service()
    _seed_prereqs(session_store)
    zone = service.create(fields=dict(_POLYGON_FIELDS), actor=_actor(), audit_context=_audit_context())
    bowtie = {
        "type": "Polygon",
        "coordinates": [[[0.0, 0.0], [10.0, 10.0], [10.0, 0.0], [0.0, 10.0], [0.0, 0.0]]],
    }

    with pytest.raises(ZoneGeometryError):
        service.update(zone.zone_id, changes={"geojson": bowtie}, actor=_actor(), audit_context=_audit_context())


def test_update_raises_when_missing():
    service, _ = _service()

    with pytest.raises(MonitoringZoneNotFoundError):
        service.update(999, changes={"priority": 1}, actor=_actor(), audit_context=_audit_context())


def test_update_rejects_unknown_area_type_id():
    service, session_store = _service()
    _seed_prereqs(session_store)
    zone = service.create(fields=dict(_POLYGON_FIELDS), actor=_actor(), audit_context=_audit_context())

    with pytest.raises(InvalidAreaTypeReferenceError):
        service.update(zone.zone_id, changes={"area_type_id": 999}, actor=_actor(), audit_context=_audit_context())


def test_update_rejects_inactive_area_type():
    service, session_store = _service()
    _seed_prereqs(session_store)
    _seed_area_type(session_store, area_type_id=2, type_code="INACTIVE", is_active=False)
    zone = service.create(fields=dict(_POLYGON_FIELDS), actor=_actor(), audit_context=_audit_context())

    with pytest.raises(InvalidAreaTypeReferenceError):
        service.update(zone.zone_id, changes={"area_type_id": 2}, actor=_actor(), audit_context=_audit_context())


def test_update_allows_resubmitting_the_same_area_type_id():
    service, session_store = _service()
    _seed_prereqs(session_store)
    zone = service.create(fields=dict(_POLYGON_FIELDS), actor=_actor(), audit_context=_audit_context())

    updated = service.update(
        zone.zone_id, changes={"area_type_id": 1}, actor=_actor(), audit_context=_audit_context()
    )
    assert updated.area_type_id == 1


def test_update_writes_exactly_one_success_audit_row():
    service, session_store = _service()
    _seed_prereqs(session_store)
    zone = service.create(fields=dict(_POLYGON_FIELDS), actor=_actor(), audit_context=_audit_context())
    audit_count_before = len(session_store._audit_logs)

    service.update(zone.zone_id, changes={"priority": 3}, actor=_actor(), audit_context=_audit_context())

    assert len(session_store._audit_logs) == audit_count_before + 1
    updated_audit = next(
        log for log in session_store._audit_logs.values() if log.action == "monitoring_zone.updated"
    )
    assert updated_audit.result == "success"


def test_update_failure_rolls_back_change_and_audit_together():
    # apply_changes() mutates the already-persisted zone via setattr()
    # (never re-added to `_pending`), so the audit-log insert is the
    # only flush this fake can ever fail on for an update -- matching
    # the identical FakeSession limitation in test_monitoring_area_service.py.
    service, session_store = _service()
    _seed_prereqs(session_store)
    zone = service.create(fields=dict(_POLYGON_FIELDS), actor=_actor(), audit_context=_audit_context())
    audit_count_before = len(session_store._audit_logs)
    session_store.force_error_on_audit_flush = OperationalError(
        "INSERT INTO audit_log ...", {}, Exception("simulated connection lost")
    )

    with pytest.raises(MonitoringZonePersistenceError):
        service.update(zone.zone_id, changes={"priority": 9}, actor=_actor(), audit_context=_audit_context())

    # Matches the identical assertion scope in
    # test_monitoring_area_service.py's equivalent test: this fake
    # mutates the ORM object in place via setattr() before the audit
    # flush fails, so it cannot simulate a real Session's attribute-level
    # rollback -- only the durable, observable outcome (no new audit row
    # persisted beyond the earlier create's) is asserted, not the live
    # Python object's attribute.
    assert session_store.rollback_count == 1
    assert len(session_store._audit_logs) == audit_count_before


# ---- deactivate (DELETE) -----------------------------------------------------


def test_deactivate_is_soft_only():
    service, session_store = _service()
    _seed_prereqs(session_store)
    zone = service.create(fields=dict(_POLYGON_FIELDS), actor=_actor(), audit_context=_audit_context())

    result = service.deactivate(zone.zone_id, actor=_actor(), audit_context=_audit_context())

    assert result.is_active is False
    assert zone.zone_id in session_store._zones  # row still present, never hard-deleted


def test_deactivate_raises_when_missing():
    service, _ = _service()

    with pytest.raises(MonitoringZoneNotFoundError):
        service.deactivate(999, actor=_actor(), audit_context=_audit_context())


def test_repeated_deactivation_is_deterministic():
    service, session_store = _service()
    _seed_prereqs(session_store)
    zone = service.create(fields=dict(_POLYGON_FIELDS), actor=_actor(), audit_context=_audit_context())

    first = service.deactivate(zone.zone_id, actor=_actor(), audit_context=_audit_context())
    second = service.deactivate(zone.zone_id, actor=_actor(), audit_context=_audit_context())

    assert first.is_active is False
    assert second.is_active is False


def test_deactivate_writes_exactly_one_success_audit_row_per_call():
    service, session_store = _service()
    _seed_prereqs(session_store)
    zone = service.create(fields=dict(_POLYGON_FIELDS), actor=_actor(), audit_context=_audit_context())
    audit_count_before = len(session_store._audit_logs)

    service.deactivate(zone.zone_id, actor=_actor(), audit_context=_audit_context())

    assert len(session_store._audit_logs) == audit_count_before + 1
    (deactivate_audit,) = [
        log for log in session_store._audit_logs.values() if log.action == "monitoring_zone.deactivated"
    ]
    assert deactivate_audit.result == "success"


def test_deactivate_failure_rolls_back_state_and_audit_together():
    service, session_store = _service()
    _seed_prereqs(session_store)
    zone = service.create(fields=dict(_POLYGON_FIELDS), actor=_actor(), audit_context=_audit_context())
    audit_count_before = len(session_store._audit_logs)
    session_store.force_error_on_audit_flush = OperationalError(
        "INSERT INTO audit_log ...", {}, Exception("simulated connection lost")
    )

    with pytest.raises(MonitoringZonePersistenceError):
        service.deactivate(zone.zone_id, actor=_actor(), audit_context=_audit_context())

    assert session_store.rollback_count == 1
    assert len(session_store._audit_logs) == audit_count_before


# ---- cache invalidation -------------------------------------------------------


def test_cache_invalidated_after_successful_update():
    cache = PreparedGeometryCache()
    invalidated_ids: list[int] = []
    cache.invalidate = lambda zone_id: invalidated_ids.append(zone_id)
    service, session_store = _service(prepared_geometry_cache=cache)
    _seed_prereqs(session_store)
    zone = service.create(fields=dict(_POLYGON_FIELDS), actor=_actor(), audit_context=_audit_context())

    service.update(zone.zone_id, changes={"priority": 2}, actor=_actor(), audit_context=_audit_context())

    assert invalidated_ids == [zone.zone_id]


def test_cache_invalidated_after_successful_deactivate():
    cache = PreparedGeometryCache()
    invalidated_ids: list[int] = []
    cache.invalidate = lambda zone_id: invalidated_ids.append(zone_id)
    service, session_store = _service(prepared_geometry_cache=cache)
    _seed_prereqs(session_store)
    zone = service.create(fields=dict(_POLYGON_FIELDS), actor=_actor(), audit_context=_audit_context())

    service.deactivate(zone.zone_id, actor=_actor(), audit_context=_audit_context())

    assert invalidated_ids == [zone.zone_id]


def test_cache_not_invalidated_after_failed_update_commit():
    cache = PreparedGeometryCache()
    invalidated_ids: list[int] = []
    cache.invalidate = lambda zone_id: invalidated_ids.append(zone_id)
    service, session_store = _service(prepared_geometry_cache=cache)
    _seed_prereqs(session_store)
    zone = service.create(fields=dict(_POLYGON_FIELDS), actor=_actor(), audit_context=_audit_context())
    session_store.force_error_on_audit_flush = OperationalError(
        "INSERT INTO audit_log ...", {}, Exception("simulated connection lost")
    )

    with pytest.raises(MonitoringZonePersistenceError):
        service.update(zone.zone_id, changes={"priority": 2}, actor=_actor(), audit_context=_audit_context())

    assert invalidated_ids == []


def test_cache_not_invalidated_after_failed_deactivate_commit():
    cache = PreparedGeometryCache()
    invalidated_ids: list[int] = []
    cache.invalidate = lambda zone_id: invalidated_ids.append(zone_id)
    service, session_store = _service(prepared_geometry_cache=cache)
    _seed_prereqs(session_store)
    zone = service.create(fields=dict(_POLYGON_FIELDS), actor=_actor(), audit_context=_audit_context())
    session_store.force_error_on_audit_flush = OperationalError(
        "INSERT INTO audit_log ...", {}, Exception("simulated connection lost")
    )

    with pytest.raises(MonitoringZonePersistenceError):
        service.deactivate(zone.zone_id, actor=_actor(), audit_context=_audit_context())

    assert invalidated_ids == []


def test_create_never_invalidates_cache():
    # No entry could possibly exist yet for a brand-new zone_id -- create()
    # deliberately does not call cache.invalidate() at all.
    cache = PreparedGeometryCache()
    invalidated_ids: list[int] = []
    cache.invalidate = lambda zone_id: invalidated_ids.append(zone_id)
    service, session_store = _service(prepared_geometry_cache=cache)
    _seed_prereqs(session_store)

    service.create(fields=dict(_POLYGON_FIELDS), actor=_actor(), audit_context=_audit_context())

    assert invalidated_ids == []


# ---- repository never commits/rolls back -----------------------------------


def test_repository_never_calls_commit_or_rollback():
    from pathlib import Path

    source = (
        Path(__file__).resolve().parent.parent
        / "app"
        / "repositories"
        / "monitoring_zone_repository.py"
    ).read_text(encoding="utf-8")
    assert "commit()" not in source
    assert "rollback()" not in source
