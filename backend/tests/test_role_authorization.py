from datetime import datetime, timedelta

import pytest
from fastapi import APIRouter, Depends, FastAPI
from fastapi.testclient import TestClient

from app.api.deps import RoleConfigurationError, get_current_user, require_role
from app.api.endpoints.auth import router as auth_router
from app.core.database import get_db
from app.core.security import GENERIC_ROLE_FAILURE_MESSAGE, hash_password, hash_token, now_naive_utc
from app.models.audit_log import AuditLog
from app.models.user import AppUser
from app.models.user_session import UserSession

# ---- HTTP contract tests only, via FastAPI's in-process TestClient (no
# real network socket). get_db is overridden with an in-memory FakeSession
# double -- no real engine, no SQLite, no MySQL, no Docker anywhere here.
#
# This file builds its own throwaway FastAPI app (never app.main.app) that
# mounts the *real, unmodified* auth_router alongside a handful of
# temporary, test-only role-protected routes -- per Phase 2.4b's explicit
# instruction, no test-only route is ever added to the production API
# (app/api/router.py is not touched by this phase).

DUMMY_PASSWORD = "correct-horse-battery-staple-12"


class FakeSession:
    def __init__(self) -> None:
        self.commit_count = 0
        self.rollback_count = 0
        self._pending: list = []
        self._users: dict[int, AppUser] = {}
        self._sessions: dict[int, UserSession] = {}
        self._audit_logs: dict[int, AuditLog] = {}
        self._next_user_id = 1
        self._next_session_id = 1
        self._next_audit_log_id = 1
        self.force_error_on_next_audit_flush: Exception | None = None

    def add(self, obj) -> None:
        self._pending.append(obj)

    def flush(self) -> None:
        for obj in list(self._pending):
            if isinstance(obj, AuditLog) and self.force_error_on_next_audit_flush is not None:
                error = self.force_error_on_next_audit_flush
                self.force_error_on_next_audit_flush = None
                self._pending.remove(obj)
                raise error
            if isinstance(obj, AppUser):
                if obj.user_id is None:
                    obj.user_id = self._next_user_id
                    self._next_user_id += 1
                self._users[obj.user_id] = obj
            elif isinstance(obj, UserSession):
                if obj.session_id is None:
                    obj.session_id = self._next_session_id
                    self._next_session_id += 1
                self._sessions[obj.session_id] = obj
            elif isinstance(obj, AuditLog):
                if obj.audit_log_id is None:
                    obj.audit_log_id = self._next_audit_log_id
                    self._next_audit_log_id += 1
                self._audit_logs[obj.audit_log_id] = obj
            self._pending.remove(obj)

    def scalar(self, stmt):
        entity = stmt.column_descriptions[0]["entity"]
        if entity is AppUser:
            where = stmt.whereclause
            column_key = where.left.key
            value = where.right.value
            for user in self._users.values():
                if getattr(user, column_key) == value:
                    return user
            return None
        if entity is UserSession:
            compiled = stmt.compile()
            token_hash = None
            for key, value in compiled.params.items():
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
        raise NotImplementedError

    def commit(self) -> None:
        self.commit_count += 1

    def rollback(self) -> None:
        self.rollback_count += 1
        self._pending.clear()

    def close(self) -> None:
        pass


# ---- temporary test-only routes -- mounted only on the throwaway app
# built by _build_test_app() below, never on app.main.app.

_test_router = APIRouter()


@_test_router.get("/whoami")
def _whoami(user: AppUser = Depends(get_current_user)) -> dict:
    return {"user_id": user.user_id, "username": user.username, "role": user.role}


@_test_router.get("/operator-only")
def _operator_only(user: AppUser = Depends(require_role("operator"))) -> dict:
    return {"role": user.role}


@_test_router.post("/operator-only")
def _operator_only_post(payload: dict, user: AppUser = Depends(require_role("operator"))) -> dict:
    return {"role": user.role}


@_test_router.get("/field-officer-only")
def _field_officer_only(user: AppUser = Depends(require_role("field_officer"))) -> dict:
    return {"role": user.role}


def _build_test_app() -> FastAPI:
    app = FastAPI()
    api_router = APIRouter()
    api_router.include_router(auth_router)
    app.include_router(api_router, prefix="/api")
    app.include_router(_test_router, prefix="/api/test")
    return app


@pytest.fixture
def fake_db():
    return FakeSession()


@pytest.fixture
def test_app(fake_db):
    app = _build_test_app()

    def _override_get_db():
        yield fake_db

    app.dependency_overrides[get_db] = _override_get_db
    return app


@pytest.fixture
def client(test_app):
    return TestClient(test_app)


def _seed_user(fake_db: FakeSession, **overrides) -> AppUser:
    defaults = dict(
        username="officer.somchai",
        email=None,
        password_hash=hash_password(DUMMY_PASSWORD),
        role="viewer",
        is_active=True,
        failed_login_count=0,
        locked_until=None,
        password_changed_at=datetime(2026, 1, 1),
    )
    defaults.update(overrides)
    user = AppUser(**defaults)
    fake_db.add(user)
    fake_db.flush()
    return user


def _seed_session(fake_db: FakeSession, user: AppUser, raw_token: str, **overrides) -> UserSession:
    defaults = dict(
        user_id=user.user_id,
        session_token_hash=hash_token(raw_token),
        csrf_token_hash=hash_token("unused-csrf-token"),
        expires_at=now_naive_utc() + timedelta(hours=12),
        revoked_at=None,
    )
    defaults.update(overrides)
    session = UserSession(**defaults)
    fake_db.add(session)
    fake_db.flush()
    return session


def _login(client: TestClient, username: str = "officer.somchai") -> None:
    response = client.post(
        "/api/auth/login", json={"username": username, "password": DUMMY_PASSWORD}
    )
    assert response.status_code == 200


# ---- authentication (401) cases, inherited from get_current_user --------


def test_missing_session_returns_401(client, fake_db):
    response = client.get("/api/test/operator-only")

    assert response.status_code == 401


def test_invalid_session_returns_401(client, fake_db):
    client.cookies.set("firewatch_session", "not-a-real-session-token")

    response = client.get("/api/test/operator-only")

    assert response.status_code == 401


def test_expired_session_returns_401(client, fake_db):
    user = _seed_user(fake_db, role="operator")
    raw_token = "expired-session-raw-token"
    _seed_session(fake_db, user, raw_token, expires_at=now_naive_utc() - timedelta(minutes=1))
    client.cookies.set("firewatch_session", raw_token)

    response = client.get("/api/test/operator-only")

    assert response.status_code == 401


def test_revoked_session_returns_401(client, fake_db):
    user = _seed_user(fake_db, role="operator")
    raw_token = "revoked-session-raw-token"
    _seed_session(fake_db, user, raw_token, revoked_at=now_naive_utc())
    client.cookies.set("firewatch_session", raw_token)

    response = client.get("/api/test/operator-only")

    assert response.status_code == 401


def test_inactive_user_returns_401(client, fake_db):
    user = _seed_user(fake_db, role="operator", is_active=False)
    raw_token = "inactive-user-session-raw-token"
    _seed_session(fake_db, user, raw_token)
    client.cookies.set("firewatch_session", raw_token)

    response = client.get("/api/test/operator-only")

    assert response.status_code == 401


# ---- role authorization (200 / 403) --------------------------------------


def test_allowed_role_returns_200(client, fake_db):
    _seed_user(fake_db, role="operator")
    _login(client)

    response = client.get("/api/test/operator-only")

    assert response.status_code == 200
    assert response.json()["role"] == "operator"


def test_disallowed_role_returns_403(client, fake_db):
    _seed_user(fake_db, role="viewer")
    _login(client)

    response = client.get("/api/test/operator-only")

    assert response.status_code == 403


def test_forbidden_response_body_is_generic_and_reveals_nothing(client, fake_db):
    _seed_user(fake_db, role="viewer")
    _login(client)

    response = client.get("/api/test/operator-only")
    detail = response.json()["detail"]

    assert response.status_code == 403
    assert detail == GENERIC_ROLE_FAILURE_MESSAGE
    assert "viewer" not in detail.lower()
    assert "operator" not in detail.lower()
    assert "password" not in detail.lower()
    assert "hash" not in detail.lower()
    assert "session" not in detail.lower()


def test_authenticated_user_is_returned_by_the_dependency(client, fake_db):
    seeded = _seed_user(fake_db, role="operator", username="field.agent")
    _login(client, username="field.agent")

    response = client.get("/api/test/whoami")

    assert response.status_code == 200
    body = response.json()
    assert body["user_id"] == seeded.user_id
    assert body["username"] == "field.agent"
    assert body["role"] == "operator"


# ---- admin override -------------------------------------------------------


def test_admin_override_on_operator_only_route(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.get("/api/test/operator-only")

    assert response.status_code == 200


def test_admin_override_on_field_officer_only_route(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.get("/api/test/field-officer-only")

    assert response.status_code == 200


def test_field_officer_cannot_reach_operator_only_route(client, fake_db):
    _seed_user(fake_db, role="field_officer")
    _login(client)

    response = client.get("/api/test/operator-only")

    assert response.status_code == 403


def test_operator_cannot_reach_field_officer_only_route(client, fake_db):
    _seed_user(fake_db, role="operator")
    _login(client)

    response = client.get("/api/test/field-officer-only")

    assert response.status_code == 403


def test_viewer_cannot_reach_either_protected_route(client, fake_db):
    _seed_user(fake_db, role="viewer")
    _login(client)

    assert client.get("/api/test/operator-only").status_code == 403
    assert client.get("/api/test/field-officer-only").status_code == 403


# ---- authorization-denial audit logging (Phase 2.4c) -----------------------


def test_disallowed_role_creates_exactly_one_denial_audit_row(client, fake_db):
    _seed_user(fake_db, role="viewer")
    _login(client)
    audit_count_after_login = len(fake_db._audit_logs)  # login itself is audited

    response = client.get("/api/test/operator-only")

    assert response.status_code == 403
    assert len(fake_db._audit_logs) == audit_count_after_login + 1
    denial_audit = next(
        log for log in fake_db._audit_logs.values() if log.action == "auth.authorization.denied"
    )
    assert denial_audit.result == "failure"
    assert denial_audit.resource_type == "route"
    assert denial_audit.resource_id == "/api/test/operator-only"


def test_disallowed_role_denial_audit_metadata_only_contains_required_roles(client, fake_db):
    _seed_user(fake_db, role="viewer")
    _login(client)

    client.get("/api/test/operator-only")

    denial_audit = next(
        log for log in fake_db._audit_logs.values() if log.action == "auth.authorization.denied"
    )
    assert denial_audit.metadata_json == {"required_roles": ["operator"]}


def test_denial_audit_never_stores_cookies_headers_body_or_query_values(client, fake_db):
    _seed_user(fake_db, role="viewer")
    _login(client)
    session_cookie = client.cookies.get("firewatch_session")
    csrf_cookie = client.cookies.get("firewatch_csrf")

    client.post(
        "/api/test/operator-only",
        json={"role": "admin", "secret": "should-not-be-stored"},
        params={"role": "admin"},
        headers={"X-Role": "admin"},
    )

    denial_audit = next(
        log for log in fake_db._audit_logs.values() if log.action == "auth.authorization.denied"
    )
    serialized = str(denial_audit.metadata_json) + denial_audit.route + denial_audit.action
    assert session_cookie not in serialized
    assert csrf_cookie not in serialized
    assert "should-not-be-stored" not in serialized
    assert denial_audit.metadata_json == {"required_roles": ["operator"]}


def test_allowed_role_creates_no_denial_audit_row(client, fake_db):
    _seed_user(fake_db, role="operator")
    _login(client)
    audit_count_after_login = len(fake_db._audit_logs)

    response = client.get("/api/test/operator-only")

    assert response.status_code == 200
    assert len(fake_db._audit_logs) == audit_count_after_login
    assert not any(log.action == "auth.authorization.denied" for log in fake_db._audit_logs.values())


def test_admin_override_creates_no_denial_audit_row(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    audit_count_after_login = len(fake_db._audit_logs)

    response = client.get("/api/test/operator-only")

    assert response.status_code == 200
    assert len(fake_db._audit_logs) == audit_count_after_login
    assert not any(log.action == "auth.authorization.denied" for log in fake_db._audit_logs.values())


def test_audit_persistence_failure_never_permits_access(client, fake_db):
    _seed_user(fake_db, role="viewer")
    _login(client)
    fake_db.force_error_on_next_audit_flush = RuntimeError("simulated audit write failure")

    response = client.get("/api/test/operator-only")

    # Access is denied either way, but the failure must surface as a
    # generic 503 (audit could not be recorded), never a 200, and never
    # a 403 that silently swallowed the persistence failure.
    assert response.status_code == 503
    assert "database" not in response.json()["detail"].lower()
    assert "sql" not in response.json()["detail"].lower()


# ---- role cannot be spoofed via request body/query/header -----------------


def test_role_cannot_be_overridden_by_request_body(client, fake_db):
    _seed_user(fake_db, role="viewer")
    _login(client)

    response = client.post("/api/test/operator-only", json={"role": "admin"})

    assert response.status_code == 403


def test_role_cannot_be_overridden_by_query_parameter(client, fake_db):
    _seed_user(fake_db, role="viewer")
    _login(client)

    response = client.get("/api/test/operator-only", params={"role": "admin"})

    assert response.status_code == 403


def test_role_cannot_be_overridden_by_header(client, fake_db):
    _seed_user(fake_db, role="viewer")
    _login(client)

    response = client.get("/api/test/operator-only", headers={"X-Role": "admin"})

    assert response.status_code == 403


# ---- require_role() configuration validation -------------------------------


def test_require_role_with_unknown_role_fails_immediately():
    with pytest.raises(RoleConfigurationError):
        require_role("superuser")


def test_require_role_with_empty_role_set_fails_immediately():
    with pytest.raises(RoleConfigurationError):
        require_role()


def test_require_role_with_one_unknown_role_among_valid_ones_fails_immediately():
    with pytest.raises(RoleConfigurationError):
        require_role("operator", "not-a-real-role")


def test_require_role_does_not_raise_for_every_approved_role():
    for role in ("admin", "operator", "field_officer", "viewer"):
        require_role(role)  # must not raise


# ---- existing behavior must remain unchanged -------------------------------


def test_me_endpoint_behavior_is_unchanged_by_the_deps_refactor(client, fake_db):
    _seed_user(fake_db, role="operator")
    _login(client)

    response = client.get("/api/auth/me")

    assert response.status_code == 200
    assert response.json()["username"] == "officer.somchai"


def test_me_endpoint_still_requires_authentication(client, fake_db):
    response = client.get("/api/auth/me")

    assert response.status_code == 401


def test_health_remains_public():
    # Uses the real, unmodified production app -- app/main.py and
    # app/api/router.py are not touched by Phase 2.4b.
    from app.main import app as production_app

    response = TestClient(production_app).get("/health")

    assert response.status_code == 200
