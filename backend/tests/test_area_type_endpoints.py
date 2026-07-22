from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import hash_password, hash_token, now_naive_utc
from app.main import app
from app.models.area_type import AreaType
from app.models.audit_log import AuditLog
from app.models.user import AppUser
from app.models.user_session import UserSession

# ---- HTTP contract tests only, via FastAPI's in-process TestClient (no
# real network socket) against the real, unmodified production app
# (app.main.app) -- these endpoints are part of the production API, not
# temporary test-only routes. get_db is overridden with an in-memory
# FakeSession double -- no real engine, no SQLite, no MySQL, no Docker.

DUMMY_PASSWORD = "correct-horse-battery-staple-12"


class FakeSession:
    def __init__(self) -> None:
        self.commit_count = 0
        self.rollback_count = 0
        self._pending: list = []
        self._users: dict[int, AppUser] = {}
        self._sessions: dict[int, UserSession] = {}
        self._audit_logs: dict[int, AuditLog] = {}
        self._area_types: dict[int, AreaType] = {}
        self._next_user_id = 1
        self._next_session_id = 1
        self._next_audit_log_id = 1
        self._next_area_type_id = 1

    def add(self, obj) -> None:
        self._pending.append(obj)

    def flush(self) -> None:
        for obj in list(self._pending):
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
            elif isinstance(obj, AreaType):
                if obj.area_type_id is None:
                    obj.area_type_id = self._next_area_type_id
                    self._next_area_type_id += 1
                    # Simulate server_default=func.now() -- a real INSERT
                    # populates these; a fresh in-memory object has None
                    # until flushed for the first time.
                    if obj.created_at is None:
                        obj.created_at = now_naive_utc()
                    if obj.updated_at is None:
                        obj.updated_at = now_naive_utc()
                self._area_types[obj.area_type_id] = obj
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
        if entity is AreaType:
            where = stmt.whereclause
            column_key = where.left.key
            value = where.right.value
            for area_type in self._area_types.values():
                if getattr(area_type, column_key) == value:
                    return area_type
            return None
        raise NotImplementedError

    def scalars(self, stmt):
        entity = stmt.column_descriptions[0]["entity"]
        assert entity is AreaType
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

    def close(self) -> None:
        pass


@pytest.fixture
def fake_db():
    session_store = FakeSession()

    def _override_get_db():
        yield session_store

    app.dependency_overrides[get_db] = _override_get_db
    yield session_store
    app.dependency_overrides.pop(get_db, None)


@pytest.fixture
def client(fake_db):
    return TestClient(app)


def _seed_user(fake_db: FakeSession, **overrides) -> AppUser:
    defaults = dict(
        username="officer.somchai",
        email=None,
        password_hash=hash_password(DUMMY_PASSWORD),
        role="admin",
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


def _seed_area_type(fake_db: FakeSession, **overrides) -> AreaType:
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
    area_type = AreaType(**defaults)
    fake_db.add(area_type)
    fake_db.flush()
    return area_type


def _login(client: TestClient, username: str = "officer.somchai") -> None:
    response = client.post(
        "/api/auth/login", json={"username": username, "password": DUMMY_PASSWORD}
    )
    assert response.status_code == 200


def _csrf_headers(client: TestClient) -> dict:
    """Reads the real CSRF cookie set by login and echoes it as the
    matching X-CSRF-Token header -- the double-submit pattern
    require_csrf validates (Phase 2.7B security correction)."""
    settings = get_settings()
    csrf_cookie_value = client.cookies.get(settings.AUTH_CSRF_COOKIE_NAME)
    return {"x-csrf-token": csrf_cookie_value} if csrf_cookie_value else {}


# ---- authentication / authorization -----------------------------------------


def test_list_requires_authentication(client, fake_db):
    response = client.get("/api/area-types")

    assert response.status_code == 401


def test_admin_is_allowed(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.get("/api/area-types")

    assert response.status_code == 200


def test_operator_is_allowed(client, fake_db):
    _seed_user(fake_db, role="operator")
    _login(client)

    response = client.get("/api/area-types")

    assert response.status_code == 200


def test_field_officer_is_denied(client, fake_db):
    _seed_user(fake_db, role="field_officer")
    _login(client)

    response = client.get("/api/area-types")

    assert response.status_code == 403


def test_viewer_is_denied(client, fake_db):
    _seed_user(fake_db, role="viewer")
    _login(client)

    response = client.get("/api/area-types")

    assert response.status_code == 403


def test_denial_still_creates_the_phase_24c_denial_audit_row(client, fake_db):
    _seed_user(fake_db, role="viewer")
    _login(client)
    audit_count_after_login = len(fake_db._audit_logs)

    client.get("/api/area-types")

    assert len(fake_db._audit_logs) == audit_count_after_login + 1
    denial_audit = next(
        log for log in fake_db._audit_logs.values() if log.action == "auth.authorization.denied"
    )
    assert denial_audit.resource_id == "/api/area-types"


def test_role_cannot_be_spoofed_by_header(client, fake_db):
    _seed_user(fake_db, role="viewer")
    _login(client)

    response = client.get("/api/area-types", headers={"X-Role": "admin"})

    assert response.status_code == 403


# ---- list / pagination -------------------------------------------------------


def test_list_returns_created_area_types(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_area_type(fake_db, type_code="forest")
    _seed_area_type(fake_db, type_code="wetland")
    _login(client)

    response = client.get("/api/area-types")

    assert response.status_code == 200
    codes = {row["type_code"] for row in response.json()}
    assert codes == {"forest", "wetland"}


def test_list_respects_skip_and_limit(client, fake_db):
    _seed_user(fake_db, role="admin")
    for i in range(5):
        _seed_area_type(fake_db, type_code=f"type-{i}")
    _login(client)

    response = client.get("/api/area-types", params={"skip": 2, "limit": 2})

    assert response.status_code == 200
    assert len(response.json()) == 2


def test_list_rejects_limit_above_100(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.get("/api/area-types", params={"limit": 101})

    assert response.status_code == 422


def test_list_rejects_negative_skip(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.get("/api/area-types", params={"skip": -1})

    assert response.status_code == 422


# ---- get by id ----------------------------------------------------------------


def test_get_missing_area_type_returns_404(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.get("/api/area-types/999")

    assert response.status_code == 404


def test_get_existing_area_type_returns_200(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_area_type(fake_db)
    _login(client)

    response = client.get(f"/api/area-types/{seeded.area_type_id}")

    assert response.status_code == 200
    assert response.json()["type_code"] == "forest"


# ---- create ---------------------------------------------------------------------


def test_create_returns_201_and_the_created_row(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.post(
        "/api/area-types",
        json={"type_code": "forest", "type_name": "Forest area"},
        headers=_csrf_headers(client),
    )

    assert response.status_code == 201
    assert response.json()["type_code"] == "forest"


def test_create_rejects_invalid_payload_with_422(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.post(
        "/api/area-types", json={"type_code": "forest"}, headers=_csrf_headers(client)
    )

    assert response.status_code == 422


def test_create_duplicate_type_code_returns_409(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_area_type(fake_db, type_code="forest")
    _login(client)

    response = client.post(
        "/api/area-types",
        json={"type_code": "forest", "type_name": "Another forest"},
        headers=_csrf_headers(client),
    )

    assert response.status_code == 409


def test_create_writes_exactly_one_audit_row(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    audit_count_after_login = len(fake_db._audit_logs)

    client.post(
        "/api/area-types",
        json={"type_code": "forest", "type_name": "Forest area"},
        headers=_csrf_headers(client),
    )

    assert len(fake_db._audit_logs) == audit_count_after_login + 1
    created_audit = next(
        log for log in fake_db._audit_logs.values() if log.action == "area_type.created"
    )
    assert created_audit.result == "success"


def test_get_does_not_create_an_audit_row(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_area_type(fake_db)
    _login(client)
    audit_count_after_login = len(fake_db._audit_logs)

    client.get(f"/api/area-types/{seeded.area_type_id}")

    assert len(fake_db._audit_logs) == audit_count_after_login


# ---- update -----------------------------------------------------------------


def test_update_returns_200_and_applies_changes(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_area_type(fake_db, type_name="Forest area")
    _login(client)

    response = client.put(
        f"/api/area-types/{seeded.area_type_id}",
        json={"type_name": "Renamed forest"},
        headers=_csrf_headers(client),
    )

    assert response.status_code == 200
    assert response.json()["type_name"] == "Renamed forest"


def test_update_missing_area_type_returns_404(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.put(
        "/api/area-types/999", json={"type_name": "x"}, headers=_csrf_headers(client)
    )

    assert response.status_code == 404


def test_update_empty_payload_returns_422(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_area_type(fake_db)
    _login(client)

    response = client.put(
        f"/api/area-types/{seeded.area_type_id}", json={}, headers=_csrf_headers(client)
    )

    assert response.status_code == 422


# ---- deactivate (DELETE) -----------------------------------------------------


def test_deactivate_returns_204(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_area_type(fake_db, is_active=True)
    _login(client)

    response = client.delete(
        f"/api/area-types/{seeded.area_type_id}", headers=_csrf_headers(client)
    )

    assert response.status_code == 204
    assert response.content == b""


def test_deactivate_does_not_hard_delete(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_area_type(fake_db, is_active=True)
    _login(client)

    client.delete(f"/api/area-types/{seeded.area_type_id}", headers=_csrf_headers(client))

    assert seeded.area_type_id in fake_db._area_types
    assert fake_db._area_types[seeded.area_type_id].is_active is False


def test_deactivate_missing_area_type_returns_404(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.delete("/api/area-types/999", headers=_csrf_headers(client))

    assert response.status_code == 404


# ---- CSRF protection (Phase 2.7B security correction) -----------------------
#
# Phase 2.5 originally shipped with no CSRF enforcement on its mutation
# endpoints -- every test above that expects a mutation to succeed now
# explicitly attaches a matching CSRF cookie/header via _csrf_headers().
# The tests below exercise the require_csrf dependency itself (reused
# unmodified from app/api/deps.py, the same dependency already applied
# to monitoring-zone endpoints).


def test_create_requires_csrf_header(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.post(
        "/api/area-types", json={"type_code": "forest", "type_name": "Forest area"}
    )  # no CSRF header

    assert response.status_code == 403


def test_update_requires_csrf_header(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_area_type(fake_db)
    _login(client)

    response = client.put(f"/api/area-types/{seeded.area_type_id}", json={"type_name": "x"})

    assert response.status_code == 403


def test_deactivate_requires_csrf_header(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_area_type(fake_db)
    _login(client)

    response = client.delete(f"/api/area-types/{seeded.area_type_id}")

    assert response.status_code == 403


def test_create_rejects_csrf_cookie_without_matching_header(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    # The CSRF cookie is present (set at login) but no header is ever sent.

    response = client.post(
        "/api/area-types", json={"type_code": "forest", "type_name": "Forest area"}
    )

    assert response.status_code == 403


def test_create_rejects_csrf_header_without_matching_cookie(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    settings = get_settings()
    client.cookies.delete(settings.AUTH_CSRF_COOKIE_NAME)

    response = client.post(
        "/api/area-types",
        json={"type_code": "forest", "type_name": "Forest area"},
        headers={"x-csrf-token": "some-token-value"},
    )

    assert response.status_code == 403


def test_create_rejects_mismatched_csrf_cookie_and_header(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.post(
        "/api/area-types",
        json={"type_code": "forest", "type_name": "Forest area"},
        headers={"x-csrf-token": "mismatched-token"},
    )

    assert response.status_code == 403


def test_create_admin_with_valid_csrf_succeeds(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.post(
        "/api/area-types",
        json={"type_code": "forest", "type_name": "Forest area"},
        headers=_csrf_headers(client),
    )

    assert response.status_code == 201


def test_create_non_admin_rejected_even_with_valid_csrf(client, fake_db):
    _seed_user(fake_db, role="viewer")
    _login(client)

    response = client.post(
        "/api/area-types",
        json={"type_code": "forest", "type_name": "Forest area"},
        headers=_csrf_headers(client),
    )

    assert response.status_code == 403


def test_create_rejected_when_unauthenticated(client, fake_db):
    response = client.post(
        "/api/area-types", json={"type_code": "forest", "type_name": "Forest area"}
    )

    assert response.status_code == 401


def test_list_does_not_require_csrf(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_area_type(fake_db)
    _login(client)

    response = client.get("/api/area-types")  # no CSRF header

    assert response.status_code == 200


def test_get_does_not_require_csrf(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_area_type(fake_db)
    _login(client)

    response = client.get(f"/api/area-types/{seeded.area_type_id}")  # no CSRF header

    assert response.status_code == 200


# ---- regression: existing behavior unaffected --------------------------------


def test_health_remains_public(client):
    response = client.get("/health")

    assert response.status_code == 200


def test_me_endpoint_still_works(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.get("/api/auth/me")

    assert response.status_code == 200
