from pathlib import Path

from app.models.audit_log import AuditLog
from app.repositories.audit_log_repository import AuditLogRepository

# ---- Repository tests only. FakeSession below is a lightweight,
# purpose-built in-memory stand-in for sqlalchemy.orm.Session: no real
# engine, no real database connection, no SQLite, no MySQL, no Docker.


class FakeSession:
    def __init__(self) -> None:
        self.commit_count = 0
        self.rollback_count = 0
        self._pending: list = []
        self._audit_logs: dict[int, AuditLog] = {}
        self._next_audit_log_id = 1

    def add(self, obj) -> None:
        self._pending.append(obj)

    def flush(self) -> None:
        for obj in list(self._pending):
            if isinstance(obj, AuditLog):
                if obj.audit_log_id is None:
                    obj.audit_log_id = self._next_audit_log_id
                    self._next_audit_log_id += 1
                self._audit_logs[obj.audit_log_id] = obj
                self._pending.remove(obj)

    def commit(self) -> None:
        self.commit_count += 1

    def rollback(self) -> None:
        self.rollback_count += 1
        self._pending.clear()


def _build_audit_log(**overrides) -> AuditLog:
    defaults = dict(
        actor_user_id=1,
        action="auth.login.success",
        resource_type="app_user",
        resource_id="1",
        request_id="req-1",
        http_method="POST",
        route="/api/auth/login",
        result="success",
        source_ip="127.0.0.1",
        user_agent="pytest-fixture-agent",
        metadata_json=None,
    )
    defaults.update(overrides)
    return AuditLog(**defaults)


def test_add_audit_log_assigns_audit_log_id():
    session_store = FakeSession()
    repository = AuditLogRepository(session_store)

    result = repository.add_audit_log(_build_audit_log())

    assert result.audit_log_id == 1


def test_add_audit_log_persists_the_row():
    session_store = FakeSession()
    repository = AuditLogRepository(session_store)

    repository.add_audit_log(_build_audit_log(action="auth.logout.success"))

    (stored,) = session_store._audit_logs.values()
    assert stored.action == "auth.logout.success"


def test_repository_never_calls_commit_or_rollback():
    session_store = FakeSession()
    repository = AuditLogRepository(session_store)

    repository.add_audit_log(_build_audit_log())

    assert session_store.commit_count == 0
    assert session_store.rollback_count == 0


def test_repository_has_no_update_method():
    assert not hasattr(AuditLogRepository, "update_audit_log")
    assert not hasattr(AuditLogRepository, "update")


def test_repository_has_no_delete_method():
    assert not hasattr(AuditLogRepository, "delete_audit_log")
    assert not hasattr(AuditLogRepository, "delete")


def test_repository_source_uses_no_query_no_commit_no_rollback_no_update_no_delete():
    source = Path(__file__).resolve().parent.parent.joinpath(
        "app", "repositories", "audit_log_repository.py"
    ).read_text(encoding="utf-8")

    assert "db.query(" not in source
    assert ".query(" not in source
    assert "commit()" not in source
    assert "rollback()" not in source
    assert "def update" not in source
    assert "def delete" not in source
