from datetime import datetime

from app.models.burn_permission import BurnPermission
from app.repositories.burn_permission_repository import BurnPermissionRepository

# ---- Repository tests only. FakeSession below is a lightweight,
# purpose-built in-memory stand-in for sqlalchemy.orm.Session: no real
# engine, no real database connection, no SQLite, no MySQL, no Docker --
# matching the established convention in
# tests/test_monitoring_zone_repository.py. Extended here with `le`/`ge`
# operator support for list_valid_for_zone_at()'s inclusive datetime
# range filter -- the only new operator shape this repository needs
# beyond the existing `eq`/`is_` pattern.


def _criterion_matches(permission, criterion) -> bool:
    column_key = criterion.left.key
    value = getattr(permission, column_key)
    operator_name = criterion.operator.__name__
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
        self._permissions: dict[int, BurnPermission] = {}
        self._next_permission_id = 1

    def add(self, obj) -> None:
        self._pending.append(obj)

    def flush(self) -> None:
        for obj in list(self._pending):
            if isinstance(obj, BurnPermission):
                if obj.permission_id is None:
                    obj.permission_id = self._next_permission_id
                    self._next_permission_id += 1
                self._permissions[obj.permission_id] = obj
                self._pending.remove(obj)

    def scalar(self, stmt):
        entity = stmt.column_descriptions[0]["entity"]
        assert entity is BurnPermission
        where = stmt.whereclause
        column_key = where.left.key
        value = where.right.value
        for permission in self._permissions.values():
            if getattr(permission, column_key) == value:
                return permission
        return None

    def scalars(self, stmt):
        candidates = list(self._permissions.values())
        for criterion in stmt._where_criteria:
            candidates = [p for p in candidates if _criterion_matches(p, criterion)]
        ordered = sorted(candidates, key=lambda p: p.permission_id)
        return iter(ordered)

    def commit(self) -> None:
        self.commit_count += 1

    def rollback(self) -> None:
        self.rollback_count += 1
        self._pending.clear()


def _create_kwargs(**overrides) -> dict:
    defaults = dict(
        zone_id=1,
        approval_reference="FICTIONAL-REF-0001",
        permission_type="agricultural",
        start_datetime=datetime(2026, 1, 10, 0, 0, 0),
        end_datetime=datetime(2026, 1, 20, 0, 0, 0),
        responsible_name="Fictional Responsible Person",
    )
    defaults.update(overrides)
    return defaults


def test_create_uses_add_and_flush_but_never_commits_or_rolls_back():
    session_store = FakeSession()
    repository = BurnPermissionRepository(session_store)

    result = repository.create(**_create_kwargs())

    assert result.permission_id == 1
    assert session_store.commit_count == 0
    assert session_store.rollback_count == 0


def test_create_defaults_permission_status_pending():
    session_store = FakeSession()
    repository = BurnPermissionRepository(session_store)

    result = repository.create(**_create_kwargs())

    assert result.permission_status == "pending"


def test_get_by_id_returns_none_when_absent():
    session_store = FakeSession()
    repository = BurnPermissionRepository(session_store)

    assert repository.get_by_id(999) is None


def test_get_by_id_returns_existing_row():
    session_store = FakeSession()
    repository = BurnPermissionRepository(session_store)
    stored = repository.create(**_create_kwargs())

    assert repository.get_by_id(stored.permission_id) is stored


def test_list_valid_for_zone_at_returns_approved_permit_within_range():
    session_store = FakeSession()
    repository = BurnPermissionRepository(session_store)
    valid = repository.create(**_create_kwargs(permission_status="approved"))

    result = repository.list_valid_for_zone_at(1, datetime(2026, 1, 15))

    assert [p.permission_id for p in result] == [valid.permission_id]


def test_list_valid_for_zone_at_uses_inclusive_start_boundary():
    session_store = FakeSession()
    repository = BurnPermissionRepository(session_store)
    permit = repository.create(
        **_create_kwargs(
            permission_status="approved",
            start_datetime=datetime(2026, 1, 10, 0, 0, 0),
        )
    )

    result = repository.list_valid_for_zone_at(1, datetime(2026, 1, 10, 0, 0, 0))

    assert [p.permission_id for p in result] == [permit.permission_id]


def test_list_valid_for_zone_at_uses_inclusive_end_boundary():
    session_store = FakeSession()
    repository = BurnPermissionRepository(session_store)
    permit = repository.create(
        **_create_kwargs(
            permission_status="approved",
            end_datetime=datetime(2026, 1, 20, 0, 0, 0),
        )
    )

    result = repository.list_valid_for_zone_at(1, datetime(2026, 1, 20, 0, 0, 0))

    assert [p.permission_id for p in result] == [permit.permission_id]


def test_list_valid_for_zone_at_excludes_future_permit():
    session_store = FakeSession()
    repository = BurnPermissionRepository(session_store)
    repository.create(
        **_create_kwargs(
            permission_status="approved",
            start_datetime=datetime(2026, 2, 1),
            end_datetime=datetime(2026, 2, 10),
        )
    )

    result = repository.list_valid_for_zone_at(1, datetime(2026, 1, 15))

    assert result == []


def test_list_valid_for_zone_at_excludes_expired_permit():
    session_store = FakeSession()
    repository = BurnPermissionRepository(session_store)
    repository.create(
        **_create_kwargs(
            permission_status="approved",
            start_datetime=datetime(2025, 12, 1),
            end_datetime=datetime(2025, 12, 10),
        )
    )

    result = repository.list_valid_for_zone_at(1, datetime(2026, 1, 15))

    assert result == []


def test_list_valid_for_zone_at_excludes_pending_permit():
    session_store = FakeSession()
    repository = BurnPermissionRepository(session_store)
    repository.create(**_create_kwargs(permission_status="pending"))

    result = repository.list_valid_for_zone_at(1, datetime(2026, 1, 15))

    assert result == []


def test_list_valid_for_zone_at_excludes_revoked_permit():
    session_store = FakeSession()
    repository = BurnPermissionRepository(session_store)
    repository.create(**_create_kwargs(permission_status="revoked"))

    result = repository.list_valid_for_zone_at(1, datetime(2026, 1, 15))

    assert result == []


def test_list_valid_for_zone_at_excludes_cancelled_permit():
    session_store = FakeSession()
    repository = BurnPermissionRepository(session_store)
    repository.create(**_create_kwargs(permission_status="cancelled"))

    result = repository.list_valid_for_zone_at(1, datetime(2026, 1, 15))

    assert result == []


def test_list_valid_for_zone_at_excludes_other_zones():
    session_store = FakeSession()
    repository = BurnPermissionRepository(session_store)
    repository.create(**_create_kwargs(zone_id=2, permission_status="approved"))
    matching = repository.create(**_create_kwargs(zone_id=1, permission_status="approved"))

    result = repository.list_valid_for_zone_at(1, datetime(2026, 1, 15))

    assert [p.permission_id for p in result] == [matching.permission_id]


def test_list_valid_for_zone_at_returns_overlapping_valid_permits_together():
    # Approved decision: overlapping permits are allowed -- the
    # repository never picks a single "winning" row.
    session_store = FakeSession()
    repository = BurnPermissionRepository(session_store)
    first = repository.create(**_create_kwargs(permission_status="approved"))
    second = repository.create(
        **_create_kwargs(
            permission_status="approved",
            start_datetime=datetime(2026, 1, 5),
            end_datetime=datetime(2026, 1, 25),
        )
    )

    result = repository.list_valid_for_zone_at(1, datetime(2026, 1, 15))

    assert {p.permission_id for p in result} == {first.permission_id, second.permission_id}


def test_list_valid_for_zone_at_orders_deterministically_by_permission_id():
    session_store = FakeSession()
    repository = BurnPermissionRepository(session_store)
    third = repository.create(
        **_create_kwargs(approval_reference="C", permission_status="approved")
    )
    first = repository.create(
        **_create_kwargs(approval_reference="A", permission_status="approved")
    )
    second = repository.create(
        **_create_kwargs(approval_reference="B", permission_status="approved")
    )

    result = repository.list_valid_for_zone_at(1, datetime(2026, 1, 15))

    assert [p.permission_id for p in result] == sorted(
        [first.permission_id, second.permission_id, third.permission_id]
    )


def test_repository_never_uses_legacy_query_api():
    import inspect

    source_text = inspect.getsource(BurnPermissionRepository)
    assert "db.query(" not in source_text
    assert ".query(" not in source_text


def test_repository_has_no_hard_delete_method():
    assert not hasattr(BurnPermissionRepository, "delete")
    assert not hasattr(BurnPermissionRepository, "hard_delete")
