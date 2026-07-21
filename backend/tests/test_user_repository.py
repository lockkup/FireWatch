from datetime import datetime
from pathlib import Path

from app.models.user import AppUser
from app.repositories.user_repository import UserRepository

# ---- Repository tests only. FakeSession below is a lightweight,
# purpose-built in-memory stand-in for sqlalchemy.orm.Session: no real
# engine, no real database connection, no SQLite, no MySQL, no Docker.
# Uses real (unexecuted) SQLAlchemy Select objects introspected via their
# own compiled where-clause -- never a mocked ORM.


class FakeSession:
    def __init__(self) -> None:
        self.commit_count = 0
        self.rollback_count = 0
        self._pending: list = []
        self._users: dict[int, AppUser] = {}
        self._next_user_id = 1

    def add(self, obj) -> None:
        self._pending.append(obj)

    def flush(self) -> None:
        for obj in list(self._pending):
            if isinstance(obj, AppUser):
                if obj.user_id is None:
                    obj.user_id = self._next_user_id
                    self._next_user_id += 1
                self._users[obj.user_id] = obj
                self._pending.remove(obj)

    def scalar(self, stmt):
        entity = stmt.column_descriptions[0]["entity"]
        where = stmt.whereclause
        column_key = where.left.key
        value = where.right.value
        assert entity is AppUser
        for user in self._users.values():
            if getattr(user, column_key) == value:
                return user
        return None

    def commit(self) -> None:
        self.commit_count += 1

    def rollback(self) -> None:
        self.rollback_count += 1
        self._pending.clear()


def _build_user(username: str, **overrides) -> AppUser:
    defaults = dict(
        username=username,
        email=None,
        password_hash="$argon2id$v=19$m=65536,t=3,p=4$fakefakefakefake$fakefakefakefakefake",
        role="admin",
        is_active=True,
        failed_login_count=0,
        locked_until=None,
        password_changed_at=datetime(2026, 1, 1),
    )
    defaults.update(overrides)
    return AppUser(**defaults)


def test_find_by_username_returns_none_when_absent():
    session = FakeSession()
    repository = UserRepository(session)

    assert repository.find_by_username("nobody") is None


def test_find_by_username_returns_existing_user():
    session = FakeSession()
    repository = UserRepository(session)
    user = _build_user("officer.somchai")
    session.add(user)
    session.flush()

    found = repository.find_by_username("officer.somchai")

    assert found is user


def test_find_by_id_returns_none_when_absent():
    session = FakeSession()
    repository = UserRepository(session)

    assert repository.find_by_id(999) is None


def test_find_by_id_returns_existing_user():
    session = FakeSession()
    repository = UserRepository(session)
    user = repository.add_user(_build_user("officer.somchai"))

    assert repository.find_by_id(user.user_id) is user


def test_add_user_assigns_user_id():
    session = FakeSession()
    repository = UserRepository(session)

    user = repository.add_user(_build_user("officer.somchai"))

    assert user.user_id == 1


def test_record_failed_login_attempt_updates_count_and_lock():
    session = FakeSession()
    repository = UserRepository(session)
    user = repository.add_user(_build_user("officer.somchai"))
    locked_until = datetime(2026, 1, 1, 0, 15, 0)

    repository.record_failed_login_attempt(user, failed_login_count=3, locked_until=locked_until)

    assert user.failed_login_count == 3
    assert user.locked_until == locked_until


def test_reset_failed_login_state_clears_count_and_lock():
    session = FakeSession()
    repository = UserRepository(session)
    user = repository.add_user(
        _build_user(
            "officer.somchai", failed_login_count=5, locked_until=datetime(2026, 1, 1, 0, 15, 0)
        )
    )

    repository.reset_failed_login_state(user)

    assert user.failed_login_count == 0
    assert user.locked_until is None


def test_repository_never_calls_commit_or_rollback():
    session = FakeSession()
    repository = UserRepository(session)

    user = repository.add_user(_build_user("officer.somchai"))
    repository.record_failed_login_attempt(user, failed_login_count=1, locked_until=None)
    repository.reset_failed_login_state(user)
    repository.find_by_username("officer.somchai")
    repository.find_by_id(user.user_id)

    assert session.commit_count == 0
    assert session.rollback_count == 0


def test_repository_uses_select_not_legacy_query():
    source = Path(__file__).resolve().parent.parent.joinpath(
        "app", "repositories", "user_repository.py"
    ).read_text(encoding="utf-8")

    assert "db.query(" not in source
    assert ".query(" not in source
    assert "select(" in source
    assert "commit()" not in source
    assert "rollback()" not in source
