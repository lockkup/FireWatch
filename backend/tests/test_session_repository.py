from datetime import datetime, timedelta
from pathlib import Path

from app.core.security import hash_token, now_naive_utc
from app.models.user_session import UserSession
from app.repositories.session_repository import SessionRepository

# ---- Repository tests only. FakeSession below is a lightweight,
# purpose-built in-memory stand-in for sqlalchemy.orm.Session: no real
# engine, no real database connection, no SQLite, no MySQL, no Docker.


class FakeSession:
    def __init__(self) -> None:
        self.commit_count = 0
        self.rollback_count = 0
        self._pending: list = []
        self._sessions: dict[int, UserSession] = {}
        self._next_session_id = 1

    def add(self, obj) -> None:
        self._pending.append(obj)

    def flush(self) -> None:
        for obj in list(self._pending):
            if isinstance(obj, UserSession):
                if obj.session_id is None:
                    obj.session_id = self._next_session_id
                    self._next_session_id += 1
                self._sessions[obj.session_id] = obj
                self._pending.remove(obj)

    def scalar(self, stmt):
        # SessionRepository.find_valid_session_by_token_hash() compiles a
        # multi-condition WHERE clause (token hash equality AND
        # revoked_at IS NULL AND expires_at > now); a real, unexecuted
        # SQLAlchemy Select is compiled here to extract each condition's
        # bound value(s) rather than mocking the ORM.
        entity = stmt.column_descriptions[0]["entity"]
        assert entity is UserSession
        compiled = stmt.compile()
        params = compiled.params

        token_hash = None
        for key, value in params.items():
            if key.startswith("session_token_hash"):
                token_hash = value

        for session in self._sessions.values():
            if session.session_token_hash != token_hash:
                continue
            if session.revoked_at is not None:
                continue
            if session.expires_at <= now_naive_utc():
                continue
            return session
        return None

    def commit(self) -> None:
        self.commit_count += 1

    def rollback(self) -> None:
        self.rollback_count += 1
        self._pending.clear()


def _build_session(**overrides) -> UserSession:
    raw_token = "raw-session-token-for-tests-only"
    defaults = dict(
        user_id=1,
        session_token_hash=hash_token(raw_token),
        csrf_token_hash=hash_token("raw-csrf-token-for-tests-only"),
        expires_at=now_naive_utc() + timedelta(hours=12),
        last_seen_at=None,
        revoked_at=None,
        user_agent="pytest-fixture-agent",
        ip_address="127.0.0.1",
    )
    defaults.update(overrides)
    return UserSession(**defaults)


def test_add_session_assigns_session_id():
    session_store = FakeSession()
    repository = SessionRepository(session_store)

    result = repository.add_session(_build_session())

    assert result.session_id == 1


def test_find_valid_session_by_token_hash_returns_none_when_absent():
    session_store = FakeSession()
    repository = SessionRepository(session_store)

    assert repository.find_valid_session_by_token_hash(hash_token("nonexistent")) is None


def test_find_valid_session_by_token_hash_returns_matching_session():
    session_store = FakeSession()
    repository = SessionRepository(session_store)
    token_hash = hash_token("raw-session-token-for-tests-only")
    stored = repository.add_session(_build_session(session_token_hash=token_hash))

    found = repository.find_valid_session_by_token_hash(token_hash)

    assert found is stored


def test_find_valid_session_by_token_hash_excludes_expired_session():
    session_store = FakeSession()
    repository = SessionRepository(session_store)
    token_hash = hash_token("raw-session-token-for-tests-only")
    repository.add_session(
        _build_session(
            session_token_hash=token_hash,
            expires_at=now_naive_utc() - timedelta(minutes=1),
        )
    )

    assert repository.find_valid_session_by_token_hash(token_hash) is None


def test_find_valid_session_by_token_hash_excludes_revoked_session():
    session_store = FakeSession()
    repository = SessionRepository(session_store)
    token_hash = hash_token("raw-session-token-for-tests-only")
    repository.add_session(
        _build_session(session_token_hash=token_hash, revoked_at=now_naive_utc())
    )

    assert repository.find_valid_session_by_token_hash(token_hash) is None


def test_revoke_sets_revoked_at():
    session_store = FakeSession()
    repository = SessionRepository(session_store)
    stored = repository.add_session(_build_session())

    repository.revoke(stored)

    assert stored.revoked_at is not None


def test_touch_last_seen_updates_last_seen_but_not_expires_at():
    session_store = FakeSession()
    repository = SessionRepository(session_store)
    original_expiry = now_naive_utc() + timedelta(hours=12)
    stored = repository.add_session(_build_session(expires_at=original_expiry))

    repository.touch_last_seen(stored)

    assert stored.last_seen_at is not None
    assert stored.expires_at == original_expiry


def test_repository_never_calls_commit_or_rollback():
    session_store = FakeSession()
    repository = SessionRepository(session_store)

    stored = repository.add_session(_build_session())
    repository.touch_last_seen(stored)
    repository.find_valid_session_by_token_hash(stored.session_token_hash)
    repository.revoke(stored)

    assert session_store.commit_count == 0
    assert session_store.rollback_count == 0


def test_repository_uses_select_not_legacy_query():
    source = Path(__file__).resolve().parent.parent.joinpath(
        "app", "repositories", "session_repository.py"
    ).read_text(encoding="utf-8")

    assert "db.query(" not in source
    assert ".query(" not in source
    assert "select(" in source
    assert "commit()" not in source
    assert "rollback()" not in source
