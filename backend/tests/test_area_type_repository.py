from pathlib import Path

from app.models.area_type import AreaType
from app.repositories.area_type_repository import AreaTypeRepository

# ---- Repository tests only. FakeSession below is a lightweight,
# purpose-built in-memory stand-in for sqlalchemy.orm.Session: no real
# engine, no real database connection, no SQLite, no MySQL, no Docker.


class FakeSession:
    def __init__(self) -> None:
        self.commit_count = 0
        self.rollback_count = 0
        self._pending: list = []
        self._area_types: dict[int, AreaType] = {}
        self._next_area_type_id = 1

    def add(self, obj) -> None:
        self._pending.append(obj)

    def flush(self) -> None:
        for obj in list(self._pending):
            if isinstance(obj, AreaType):
                if obj.area_type_id is None:
                    obj.area_type_id = self._next_area_type_id
                    self._next_area_type_id += 1
                self._area_types[obj.area_type_id] = obj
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

    def rollback(self) -> None:
        self.rollback_count += 1
        self._pending.clear()


def _build_area_type(**overrides) -> AreaType:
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
    return AreaType(**defaults)


def test_add_assigns_area_type_id():
    session_store = FakeSession()
    repository = AreaTypeRepository(session_store)

    result = repository.add(_build_area_type())

    assert result.area_type_id == 1


def test_get_by_id_returns_none_when_absent():
    session_store = FakeSession()
    repository = AreaTypeRepository(session_store)

    assert repository.get_by_id(999) is None


def test_get_by_id_returns_existing_row():
    session_store = FakeSession()
    repository = AreaTypeRepository(session_store)
    stored = repository.add(_build_area_type())

    assert repository.get_by_id(stored.area_type_id) is stored


def test_find_by_type_code_returns_none_when_absent():
    session_store = FakeSession()
    repository = AreaTypeRepository(session_store)

    assert repository.find_by_type_code("nonexistent") is None


def test_find_by_type_code_returns_matching_row():
    session_store = FakeSession()
    repository = AreaTypeRepository(session_store)
    stored = repository.add(_build_area_type(type_code="forest"))

    assert repository.find_by_type_code("forest") is stored


def test_list_returns_rows_ordered_by_primary_key():
    session_store = FakeSession()
    repository = AreaTypeRepository(session_store)
    third = repository.add(_build_area_type(type_code="c"))
    first = repository.add(_build_area_type(type_code="a"))
    second = repository.add(_build_area_type(type_code="b"))

    result = repository.list()

    assert [a.area_type_id for a in result] == sorted(
        [first.area_type_id, second.area_type_id, third.area_type_id]
    )


def test_list_respects_skip_and_limit():
    session_store = FakeSession()
    repository = AreaTypeRepository(session_store)
    for i in range(5):
        repository.add(_build_area_type(type_code=f"type-{i}"))

    page = repository.list(skip=2, limit=2)

    assert len(page) == 2
    assert [a.area_type_id for a in page] == [3, 4]


def test_apply_changes_mutates_fields_and_flushes():
    session_store = FakeSession()
    repository = AreaTypeRepository(session_store)
    stored = repository.add(_build_area_type())

    repository.apply_changes(stored, {"type_name": "Renamed", "default_risk_score": 42})

    assert stored.type_name == "Renamed"
    assert stored.default_risk_score == 42


def test_apply_changes_can_deactivate():
    session_store = FakeSession()
    repository = AreaTypeRepository(session_store)
    stored = repository.add(_build_area_type(is_active=True))

    repository.apply_changes(stored, {"is_active": False})

    assert stored.is_active is False


def test_repository_never_calls_commit_or_rollback():
    session_store = FakeSession()
    repository = AreaTypeRepository(session_store)

    stored = repository.add(_build_area_type())
    repository.apply_changes(stored, {"is_active": False})
    repository.get_by_id(stored.area_type_id)
    repository.find_by_type_code(stored.type_code)
    repository.list()

    assert session_store.commit_count == 0
    assert session_store.rollback_count == 0


def test_repository_uses_select_not_legacy_query():
    source = Path(__file__).resolve().parent.parent.joinpath(
        "app", "repositories", "area_type_repository.py"
    ).read_text(encoding="utf-8")

    assert "db.query(" not in source
    assert ".query(" not in source
    assert "select(" in source
    assert "commit()" not in source
    assert "rollback()" not in source
    assert "delete(" not in source.lower()
