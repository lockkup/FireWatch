from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy.exc import IntegrityError

from app.models.fire_alert_user_state import FireAlertUserState
from app.repositories.fire_alert_user_state_repository import FireAlertUserStateRepository

# ---- Repository tests only. FakeSession below is a lightweight,
# purpose-built in-memory stand-in for sqlalchemy.orm.Session -- no real
# engine, no real database connection, no SQLite, no MySQL, no Docker,
# matching tests/test_fire_alert_repository.py's own established
# convention.


class _NoOpNestedTransaction:
    def __enter__(self) -> "_NoOpNestedTransaction":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


class FakeSession:
    def __init__(self) -> None:
        self.commit_count = 0
        self.rollback_count = 0
        self._pending: list = []
        self._states: dict[int, FireAlertUserState] = {}
        self.force_error_on_next_flush: Exception | None = None

    def add(self, obj) -> None:
        self._pending.append(obj)

    def flush(self) -> None:
        for obj in list(self._pending):
            if not isinstance(obj, FireAlertUserState):
                continue
            if self.force_error_on_next_flush is not None:
                error = self.force_error_on_next_flush
                self.force_error_on_next_flush = None
                self._pending.remove(obj)
                raise error
            if obj.user_id in self._states:
                self._pending.remove(obj)
                raise IntegrityError(
                    "INSERT INTO fire_alert_user_state ...",
                    {},
                    Exception("Duplicate entry for key 'PRIMARY'"),
                )
            self._states[obj.user_id] = obj
            self._pending.remove(obj)

    def scalar(self, stmt):
        where = stmt.whereclause
        value = where.right.value
        return self._states.get(value)

    def begin_nested(self) -> _NoOpNestedTransaction:
        return _NoOpNestedTransaction()

    def commit(self) -> None:
        self.commit_count += 1

    def rollback(self) -> None:
        self.rollback_count += 1
        self._pending.clear()


# ---- reads --------------------------------------------------------------


def test_get_by_user_id_returns_none_when_absent():
    repo = FireAlertUserStateRepository(FakeSession())
    assert repo.get_by_user_id(1) is None


def test_get_by_user_id_returns_existing_row():
    session = FakeSession()
    repo = FireAlertUserStateRepository(session)
    created = repo.create_initial(1)
    assert repo.get_by_user_id(1) is created


def test_get_by_user_id_for_update_returns_existing_row():
    session = FakeSession()
    repo = FireAlertUserStateRepository(session)
    created = repo.create_initial(1)
    assert repo.get_by_user_id_for_update(1) is created


def test_get_by_user_id_for_update_emits_select_for_update():
    session = FakeSession()
    repo = FireAlertUserStateRepository(session)
    repo.create_initial(1)
    captured = {}
    original_scalar = session.scalar

    def _capturing_scalar(stmt):
        captured["stmt"] = stmt
        return original_scalar(stmt)

    session.scalar = _capturing_scalar
    repo.get_by_user_id_for_update(1)
    assert captured["stmt"]._for_update_arg is not None


def test_get_by_user_id_does_not_emit_select_for_update():
    session = FakeSession()
    repo = FireAlertUserStateRepository(session)
    repo.create_initial(1)
    captured = {}
    original_scalar = session.scalar

    def _capturing_scalar(stmt):
        captured["stmt"] = stmt
        return original_scalar(stmt)

    session.scalar = _capturing_scalar
    repo.get_by_user_id(1)
    assert captured["stmt"]._for_update_arg is None


# ---- create_initial: safe concurrent first-state creation --------------


def test_create_initial_inserts_empty_state_row():
    session = FakeSession()
    repo = FireAlertUserStateRepository(session)
    state = repo.create_initial(7)
    assert state.user_id == 7
    assert state.last_seen_alert_id is None
    assert state.last_seen_at is None
    assert session.commit_count == 0
    assert session.rollback_count == 0


def test_create_initial_race_returns_existing_winner_row():
    session = FakeSession()
    repo = FireAlertUserStateRepository(session)
    winner = repo.create_initial(7)  # simulates a concurrent request that already committed
    racer_result = repo.create_initial(7)
    assert racer_result is winner


def test_create_initial_reraises_unrelated_integrity_error():
    session = FakeSession()
    session.force_error_on_next_flush = IntegrityError(
        "INSERT INTO fire_alert_user_state ...",
        {},
        Exception("Cannot add or update a child row: a foreign key constraint fails"),
    )
    repo = FireAlertUserStateRepository(session)
    with pytest.raises(IntegrityError):
        repo.create_initial(9)


# ---- advance_last_seen_through: monotonic cursor ------------------------


def test_advance_from_null_cursor_sets_cursor_and_timestamp():
    session = FakeSession()
    repo = FireAlertUserStateRepository(session)
    state = repo.create_initial(1)
    seen_at = datetime(2026, 7, 28, 9, 0, 0)

    repo.advance_last_seen_through(state, through_alert_id=5, seen_at=seen_at)

    assert state.last_seen_alert_id == 5
    assert state.last_seen_at == seen_at


def test_advance_moves_cursor_forward():
    session = FakeSession()
    repo = FireAlertUserStateRepository(session)
    state = repo.create_initial(1)
    repo.advance_last_seen_through(state, through_alert_id=5, seen_at=datetime(2026, 7, 28, 9, 0, 0))

    repo.advance_last_seen_through(state, through_alert_id=10, seen_at=datetime(2026, 7, 28, 10, 0, 0))

    assert state.last_seen_alert_id == 10
    assert state.last_seen_at == datetime(2026, 7, 28, 10, 0, 0)


def test_advance_is_a_no_op_when_through_alert_id_is_lower():
    session = FakeSession()
    repo = FireAlertUserStateRepository(session)
    state = repo.create_initial(1)
    repo.advance_last_seen_through(state, through_alert_id=10, seen_at=datetime(2026, 7, 28, 10, 0, 0))

    repo.advance_last_seen_through(state, through_alert_id=3, seen_at=datetime(2026, 7, 28, 11, 0, 0))

    # The higher cursor and its original timestamp are both preserved.
    assert state.last_seen_alert_id == 10
    assert state.last_seen_at == datetime(2026, 7, 28, 10, 0, 0)


def test_advance_is_a_no_op_when_through_alert_id_equals_current():
    session = FakeSession()
    repo = FireAlertUserStateRepository(session)
    state = repo.create_initial(1)
    repo.advance_last_seen_through(state, through_alert_id=10, seen_at=datetime(2026, 7, 28, 10, 0, 0))

    repo.advance_last_seen_through(state, through_alert_id=10, seen_at=datetime(2026, 7, 28, 12, 0, 0))

    assert state.last_seen_alert_id == 10
    assert state.last_seen_at == datetime(2026, 7, 28, 10, 0, 0)


def test_advance_never_calls_commit_or_rollback():
    session = FakeSession()
    repo = FireAlertUserStateRepository(session)
    state = repo.create_initial(1)
    repo.advance_last_seen_through(state, through_alert_id=5, seen_at=datetime(2026, 7, 28, 9, 0, 0))
    assert session.commit_count == 0
    assert session.rollback_count == 0


# ---- no delete/reset/decrement method of any kind -----------------------


def test_repository_has_no_delete_reset_or_decrement_method():
    forbidden_names = ("delete", "reset", "decrement", "remove", "hard_delete", "purge", "update")
    for name in forbidden_names:
        assert not hasattr(FireAlertUserStateRepository, name)


def test_repository_exposes_exactly_the_approved_public_methods():
    public_methods = {
        name for name in dir(FireAlertUserStateRepository) if not name.startswith("_")
    }
    assert public_methods == {
        "get_by_user_id",
        "get_by_user_id_for_update",
        "create_initial",
        "advance_last_seen_through",
    }


def test_repository_uses_select_not_legacy_query():
    source = (
        Path(__file__).resolve().parent.parent
        / "app"
        / "repositories"
        / "fire_alert_user_state_repository.py"
    ).read_text(encoding="utf-8")
    assert "db.query(" not in source
    assert ".query(" not in source
    assert "from sqlalchemy import select" in source


def test_repository_never_calls_commit_or_rollback_in_source():
    source = (
        Path(__file__).resolve().parent.parent
        / "app"
        / "repositories"
        / "fire_alert_user_state_repository.py"
    ).read_text(encoding="utf-8")
    assert "self._db.commit(" not in source
    assert "self._db.rollback(" not in source
