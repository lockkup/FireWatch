from decimal import Decimal

from app.models.permanent_heat_source import PermanentHeatSource
from app.repositories.permanent_heat_source_repository import PermanentHeatSourceRepository

# ---- Repository tests only. FakeSession below is a lightweight,
# purpose-built in-memory stand-in for sqlalchemy.orm.Session: no real
# engine, no real database connection, no SQLite, no MySQL, no Docker --
# matching the established convention in
# tests/test_monitoring_zone_repository.py.


def _criterion_matches(source, criterion) -> bool:
    """Evaluates one `.where(...)` clause element from a compiled Select
    against a single in-memory PermanentHeatSource -- only the operator
    shapes PermanentHeatSourceRepository actually emits (`==` and
    `.is_(True)`) are supported, which is all this fake ever needs."""
    from sqlalchemy.sql.elements import False_, True_

    column_key = criterion.left.key
    value = getattr(source, column_key)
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
        self._sources: dict[int, PermanentHeatSource] = {}
        self._next_source_id = 1

    def add(self, obj) -> None:
        self._pending.append(obj)

    def flush(self) -> None:
        for obj in list(self._pending):
            if isinstance(obj, PermanentHeatSource):
                if obj.source_id is None:
                    obj.source_id = self._next_source_id
                    self._next_source_id += 1
                self._sources[obj.source_id] = obj
                self._pending.remove(obj)

    def scalar(self, stmt):
        entity = stmt.column_descriptions[0]["entity"]
        assert entity is PermanentHeatSource
        where = stmt.whereclause
        column_key = where.left.key
        value = where.right.value
        for source in self._sources.values():
            if getattr(source, column_key) == value:
                return source
        return None

    def scalars(self, stmt):
        candidates = list(self._sources.values())
        for criterion in stmt._where_criteria:
            candidates = [s for s in candidates if _criterion_matches(s, criterion)]
        ordered = sorted(candidates, key=lambda s: s.source_id)
        return iter(ordered)

    def commit(self) -> None:
        self.commit_count += 1

    def rollback(self) -> None:
        self.rollback_count += 1
        self._pending.clear()


def _create_kwargs(**overrides) -> dict:
    defaults = dict(
        zone_id=1,
        source_name="Fictional Factory",
        source_type="factory",
        latitude=Decimal("19.100000"),
        longitude=Decimal("100.100000"),
        radius_meter=Decimal("300.00"),
    )
    defaults.update(overrides)
    return defaults


def test_create_uses_add_and_flush_but_never_commits_or_rolls_back():
    session_store = FakeSession()
    repository = PermanentHeatSourceRepository(session_store)

    result = repository.create(**_create_kwargs())

    assert result.source_id == 1
    assert session_store.commit_count == 0
    assert session_store.rollback_count == 0


def test_create_defaults_is_active_true():
    session_store = FakeSession()
    repository = PermanentHeatSourceRepository(session_store)

    result = repository.create(**_create_kwargs())

    assert result.is_active is True


def test_get_by_id_returns_none_when_absent():
    session_store = FakeSession()
    repository = PermanentHeatSourceRepository(session_store)

    assert repository.get_by_id(999) is None


def test_get_by_id_returns_existing_row():
    session_store = FakeSession()
    repository = PermanentHeatSourceRepository(session_store)
    stored = repository.create(**_create_kwargs())

    assert repository.get_by_id(stored.source_id) is stored


def test_list_active_by_zone_excludes_other_zones():
    session_store = FakeSession()
    repository = PermanentHeatSourceRepository(session_store)
    repository.create(**_create_kwargs(zone_id=2))
    matching = repository.create(**_create_kwargs(zone_id=1))

    result = repository.list_active_by_zone(1)

    assert [s.source_id for s in result] == [matching.source_id]


def test_list_active_by_zone_excludes_inactive_sources():
    session_store = FakeSession()
    repository = PermanentHeatSourceRepository(session_store)
    repository.create(**_create_kwargs(is_active=False))
    active = repository.create(**_create_kwargs(is_active=True))

    result = repository.list_active_by_zone(1)

    assert [s.source_id for s in result] == [active.source_id]


def test_list_active_by_zone_returns_overlapping_sources_together():
    # Approved decision: overlapping heat sources are allowed -- the
    # repository never picks a single "winning" row.
    session_store = FakeSession()
    repository = PermanentHeatSourceRepository(session_store)
    first = repository.create(**_create_kwargs())
    second = repository.create(**_create_kwargs())

    result = repository.list_active_by_zone(1)

    assert {s.source_id for s in result} == {first.source_id, second.source_id}


def test_list_active_by_zone_orders_deterministically_by_source_id():
    session_store = FakeSession()
    repository = PermanentHeatSourceRepository(session_store)
    third = repository.create(**_create_kwargs(source_name="C"))
    first = repository.create(**_create_kwargs(source_name="A"))
    second = repository.create(**_create_kwargs(source_name="B"))

    result = repository.list_active_by_zone(1)

    assert [s.source_id for s in result] == sorted(
        [first.source_id, second.source_id, third.source_id]
    )


def test_list_active_by_zone_returns_empty_list_when_none_match():
    session_store = FakeSession()
    repository = PermanentHeatSourceRepository(session_store)

    assert repository.list_active_by_zone(1) == []


def test_repository_never_uses_legacy_query_api():
    import inspect

    source_text = inspect.getsource(PermanentHeatSourceRepository)
    assert "db.query(" not in source_text
    assert ".query(" not in source_text


def test_repository_has_no_hard_delete_method():
    assert not hasattr(PermanentHeatSourceRepository, "delete")
    assert not hasattr(PermanentHeatSourceRepository, "hard_delete")
