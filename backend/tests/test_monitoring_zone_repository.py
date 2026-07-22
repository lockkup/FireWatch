from app.models.monitoring_zone import MonitoringZone
from app.repositories.monitoring_zone_repository import MonitoringZoneRepository

# ---- Repository tests only. FakeSession below is a lightweight,
# purpose-built in-memory stand-in for sqlalchemy.orm.Session: no real
# engine, no real database connection, no SQLite, no MySQL, no Docker.


def _criterion_matches(zone, criterion) -> bool:
    """Evaluates one `.where(...)` clause element from a compiled Select
    against a single in-memory MonitoringZone -- only the operator
    shapes MonitoringZoneRepository actually emits (`==` and
    `.is_(True)`/`.is_(False)`) are supported, which is all this fake
    ever needs."""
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
        self._zones: dict[int, MonitoringZone] = {}
        self._next_zone_id = 1

    def add(self, obj) -> None:
        self._pending.append(obj)

    def flush(self) -> None:
        for obj in list(self._pending):
            if isinstance(obj, MonitoringZone):
                if obj.zone_id is None:
                    obj.zone_id = self._next_zone_id
                    self._next_zone_id += 1
                self._zones[obj.zone_id] = obj
                self._pending.remove(obj)

    def scalar(self, stmt):
        entity = stmt.column_descriptions[0]["entity"]
        assert entity is MonitoringZone
        where = stmt.whereclause
        column_key = where.left.key
        value = where.right.value
        for zone in self._zones.values():
            if getattr(zone, column_key) == value:
                return zone
        return None

    def scalars(self, stmt):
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

    def rollback(self) -> None:
        self.rollback_count += 1
        self._pending.clear()


def _build_zone(**overrides) -> MonitoringZone:
    defaults = dict(
        monitoring_area_id=1,
        area_type_id=1,
        zone_name="Zone",
        geometry_type="polygon",
        geometry_geojson={"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]},
        geometry_version="a" * 64,
        center_latitude=0.5,
        center_longitude=0.5,
        radius_meter=None,
        buffer_meter=None,
        risk_score_adjustment=0,
        priority=0,
        alert_action=None,
        is_active=True,
    )
    defaults.update(overrides)
    return MonitoringZone(**defaults)


def test_add_assigns_zone_id():
    session_store = FakeSession()
    repository = MonitoringZoneRepository(session_store)

    result = repository.add(_build_zone())

    assert result.zone_id == 1


def test_get_by_id_returns_none_when_absent():
    session_store = FakeSession()
    repository = MonitoringZoneRepository(session_store)

    assert repository.get_by_id(999) is None


def test_get_by_id_returns_existing_row():
    session_store = FakeSession()
    repository = MonitoringZoneRepository(session_store)
    stored = repository.add(_build_zone())

    assert repository.get_by_id(stored.zone_id) is stored


def test_list_returns_rows_ordered_by_primary_key():
    session_store = FakeSession()
    repository = MonitoringZoneRepository(session_store)
    third = repository.add(_build_zone(zone_name="C"))
    first = repository.add(_build_zone(zone_name="A"))
    second = repository.add(_build_zone(zone_name="B"))

    result = repository.list()

    assert [z.zone_id for z in result] == sorted(
        [first.zone_id, second.zone_id, third.zone_id]
    )


def test_list_respects_skip_and_limit():
    session_store = FakeSession()
    repository = MonitoringZoneRepository(session_store)
    for i in range(5):
        repository.add(_build_zone(zone_name=f"Zone-{i}"))

    page = repository.list(skip=2, limit=2)

    assert len(page) == 2
    assert [z.zone_id for z in page] == [3, 4]


def test_list_filters_by_monitoring_area_id():
    session_store = FakeSession()
    repository = MonitoringZoneRepository(session_store)
    repository.add(_build_zone(monitoring_area_id=2))
    matching = repository.add(_build_zone(monitoring_area_id=1))

    result = repository.list(monitoring_area_id=1)

    assert [z.zone_id for z in result] == [matching.zone_id]


def test_list_filters_by_area_type_id():
    session_store = FakeSession()
    repository = MonitoringZoneRepository(session_store)
    repository.add(_build_zone(area_type_id=2))
    matching = repository.add(_build_zone(area_type_id=1))

    result = repository.list(area_type_id=1)

    assert [z.zone_id for z in result] == [matching.zone_id]


def test_list_filters_active_only():
    session_store = FakeSession()
    repository = MonitoringZoneRepository(session_store)
    repository.add(_build_zone(is_active=False))
    active = repository.add(_build_zone(is_active=True))

    result = repository.list(is_active=True)

    assert [z.zone_id for z in result] == [active.zone_id]


def test_list_filters_inactive_only():
    session_store = FakeSession()
    repository = MonitoringZoneRepository(session_store)
    inactive = repository.add(_build_zone(is_active=False))
    repository.add(_build_zone(is_active=True))

    result = repository.list(is_active=False)

    assert [z.zone_id for z in result] == [inactive.zone_id]


def test_list_combines_multiple_filters():
    session_store = FakeSession()
    repository = MonitoringZoneRepository(session_store)
    repository.add(_build_zone(monitoring_area_id=1, area_type_id=1, is_active=False))
    matching = repository.add(_build_zone(monitoring_area_id=1, area_type_id=1, is_active=True))
    repository.add(_build_zone(monitoring_area_id=1, area_type_id=2, is_active=True))
    repository.add(_build_zone(monitoring_area_id=2, area_type_id=1, is_active=True))

    result = repository.list(monitoring_area_id=1, area_type_id=1, is_active=True)

    assert [z.zone_id for z in result] == [matching.zone_id]


def test_list_without_filters_returns_everything():
    session_store = FakeSession()
    repository = MonitoringZoneRepository(session_store)
    repository.add(_build_zone(is_active=True))
    repository.add(_build_zone(is_active=False))

    result = repository.list()

    assert len(result) == 2


def test_list_active_for_monitoring_area_excludes_other_areas():
    session_store = FakeSession()
    repository = MonitoringZoneRepository(session_store)
    repository.add(_build_zone(monitoring_area_id=2))
    matching = repository.add(_build_zone(monitoring_area_id=1))

    result = repository.list_active_for_monitoring_area(1)

    assert [z.zone_id for z in result] == [matching.zone_id]


def test_list_active_for_monitoring_area_excludes_inactive_zones():
    session_store = FakeSession()
    repository = MonitoringZoneRepository(session_store)
    repository.add(_build_zone(monitoring_area_id=1, is_active=False))
    active = repository.add(_build_zone(monitoring_area_id=1, is_active=True))

    result = repository.list_active_for_monitoring_area(1)

    assert [z.zone_id for z in result] == [active.zone_id]


def test_list_active_for_monitoring_area_deterministic_order():
    session_store = FakeSession()
    repository = MonitoringZoneRepository(session_store)
    third = repository.add(_build_zone(monitoring_area_id=1, zone_name="C"))
    first = repository.add(_build_zone(monitoring_area_id=1, zone_name="A"))
    second = repository.add(_build_zone(monitoring_area_id=1, zone_name="B"))

    result = repository.list_active_for_monitoring_area(1)

    assert [z.zone_id for z in result] == sorted(
        [first.zone_id, second.zone_id, third.zone_id]
    )


def test_list_active_for_monitoring_area_returns_empty_when_none_qualify():
    session_store = FakeSession()
    repository = MonitoringZoneRepository(session_store)
    repository.add(_build_zone(monitoring_area_id=1, is_active=False))

    assert repository.list_active_for_monitoring_area(1) == []


def test_apply_changes_mutates_fields_and_flushes():
    session_store = FakeSession()
    repository = MonitoringZoneRepository(session_store)
    stored = repository.add(_build_zone())

    repository.apply_changes(stored, {"zone_name": "Renamed", "priority": 5})

    assert stored.zone_name == "Renamed"
    assert stored.priority == 5


def test_apply_changes_can_deactivate():
    session_store = FakeSession()
    repository = MonitoringZoneRepository(session_store)
    stored = repository.add(_build_zone(is_active=True))

    repository.apply_changes(stored, {"is_active": False})

    assert stored.is_active is False


def test_repository_never_calls_commit_or_rollback():
    session_store = FakeSession()
    repository = MonitoringZoneRepository(session_store)

    stored = repository.add(_build_zone())
    repository.apply_changes(stored, {"is_active": False})
    repository.get_by_id(stored.zone_id)
    repository.list()
    repository.list_active_for_monitoring_area(stored.monitoring_area_id)

    assert session_store.commit_count == 0
    assert session_store.rollback_count == 0


def test_repository_uses_select_not_legacy_query():
    from pathlib import Path

    source = Path(__file__).resolve().parent.parent.joinpath(
        "app", "repositories", "monitoring_zone_repository.py"
    ).read_text(encoding="utf-8")

    assert "db.query(" not in source
    assert ".query(" not in source
    assert "select(" in source
    assert "commit()" not in source
    assert "rollback()" not in source
    assert "delete(" not in source.lower()
