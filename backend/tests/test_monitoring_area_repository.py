from pathlib import Path

from app.models.monitoring_area import MonitoringArea
from app.repositories.monitoring_area_repository import MonitoringAreaRepository

# ---- Repository tests only. FakeSession below is a lightweight,
# purpose-built in-memory stand-in for sqlalchemy.orm.Session: no real
# engine, no real database connection, no SQLite, no MySQL, no Docker.


class FakeSession:
    def __init__(self) -> None:
        self.commit_count = 0
        self.rollback_count = 0
        self._pending: list = []
        self._monitoring_areas: dict[int, MonitoringArea] = {}
        self._next_monitoring_area_id = 1

    def add(self, obj) -> None:
        self._pending.append(obj)

    def flush(self) -> None:
        for obj in list(self._pending):
            if isinstance(obj, MonitoringArea):
                if obj.monitoring_area_id is None:
                    obj.monitoring_area_id = self._next_monitoring_area_id
                    self._next_monitoring_area_id += 1
                self._monitoring_areas[obj.monitoring_area_id] = obj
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

    def rollback(self) -> None:
        self.rollback_count += 1
        self._pending.clear()


def _build_monitoring_area(**overrides) -> MonitoringArea:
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
    return MonitoringArea(**defaults)


def test_add_assigns_monitoring_area_id():
    session_store = FakeSession()
    repository = MonitoringAreaRepository(session_store)

    result = repository.add(_build_monitoring_area())

    assert result.monitoring_area_id == 1


def test_get_by_id_returns_none_when_absent():
    session_store = FakeSession()
    repository = MonitoringAreaRepository(session_store)

    assert repository.get_by_id(999) is None


def test_get_by_id_returns_existing_row():
    session_store = FakeSession()
    repository = MonitoringAreaRepository(session_store)
    stored = repository.add(_build_monitoring_area())

    assert repository.get_by_id(stored.monitoring_area_id) is stored


def test_find_by_area_code_returns_none_when_absent():
    session_store = FakeSession()
    repository = MonitoringAreaRepository(session_store)

    assert repository.find_by_area_code("nonexistent") is None


def test_find_by_area_code_returns_matching_row():
    session_store = FakeSession()
    repository = MonitoringAreaRepository(session_store)
    stored = repository.add(_build_monitoring_area(area_code="AREA-001"))

    assert repository.find_by_area_code("AREA-001") is stored


def test_list_returns_rows_ordered_by_primary_key():
    session_store = FakeSession()
    repository = MonitoringAreaRepository(session_store)
    third = repository.add(_build_monitoring_area(area_code="C"))
    first = repository.add(_build_monitoring_area(area_code="A"))
    second = repository.add(_build_monitoring_area(area_code="B"))

    result = repository.list()

    assert [a.monitoring_area_id for a in result] == sorted(
        [first.monitoring_area_id, second.monitoring_area_id, third.monitoring_area_id]
    )


def test_list_respects_skip_and_limit():
    session_store = FakeSession()
    repository = MonitoringAreaRepository(session_store)
    for i in range(5):
        repository.add(_build_monitoring_area(area_code=f"AREA-{i}"))

    page = repository.list(skip=2, limit=2)

    assert len(page) == 2
    assert [a.monitoring_area_id for a in page] == [3, 4]


def test_apply_changes_mutates_fields_and_flushes():
    session_store = FakeSession()
    repository = MonitoringAreaRepository(session_store)
    stored = repository.add(_build_monitoring_area())

    repository.apply_changes(stored, {"area_name": "Renamed", "buffer_meter": 999})

    assert stored.area_name == "Renamed"
    assert stored.buffer_meter == 999


def test_apply_changes_can_deactivate():
    session_store = FakeSession()
    repository = MonitoringAreaRepository(session_store)
    stored = repository.add(_build_monitoring_area(is_active=True))

    repository.apply_changes(stored, {"is_active": False})

    assert stored.is_active is False


def test_repository_never_calls_commit_or_rollback():
    session_store = FakeSession()
    repository = MonitoringAreaRepository(session_store)

    stored = repository.add(_build_monitoring_area())
    repository.apply_changes(stored, {"is_active": False})
    repository.get_by_id(stored.monitoring_area_id)
    repository.find_by_area_code(stored.area_code)
    repository.list()

    assert session_store.commit_count == 0
    assert session_store.rollback_count == 0


def test_repository_uses_select_not_legacy_query():
    source = Path(__file__).resolve().parent.parent.joinpath(
        "app", "repositories", "monitoring_area_repository.py"
    ).read_text(encoding="utf-8")

    assert "db.query(" not in source
    assert ".query(" not in source
    assert "select(" in source
    assert "commit()" not in source
    assert "rollback()" not in source
    assert "delete(" not in source.lower()
