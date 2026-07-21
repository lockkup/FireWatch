from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.security import hash_password
from app.main import app
from app.models.audit_log import AuditLog
from app.models.user import AppUser
from app.models.user_session import UserSession

# ---- HTTP contract tests only, via FastAPI's in-process TestClient (no
# real network socket). get_db is overridden with an in-memory FakeSession
# double -- no real engine, no SQLite, no MySQL, no Docker anywhere here.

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
            self._pending.remove(obj)

    def scalar(self, stmt):
        from app.core.security import now_naive_utc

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


# ---- /health remains public ---------------------------------------------


def test_health_remains_public(client):
    response = client.get("/health")

    assert response.status_code == 200


# ---- /api/auth/login -------------------------------------------------------


def test_login_success_sets_session_and_csrf_cookies(client, fake_db):
    _seed_user(fake_db)

    response = client.post(
        "/api/auth/login", json={"username": "officer.somchai", "password": DUMMY_PASSWORD}
    )

    assert response.status_code == 200
    assert "firewatch_session" in response.cookies
    assert "firewatch_csrf" in response.cookies


def test_login_response_body_contains_no_secret_material(client, fake_db):
    _seed_user(fake_db)

    response = client.post(
        "/api/auth/login", json={"username": "officer.somchai", "password": DUMMY_PASSWORD}
    )
    body_text = response.text.lower()

    assert "password" not in body_text
    assert "session_token" not in body_text
    assert "csrf_token" not in body_text
    assert response.json()["user"]["username"] == "officer.somchai"


def test_session_cookie_is_httponly(client, fake_db):
    _seed_user(fake_db)

    response = client.post(
        "/api/auth/login", json={"username": "officer.somchai", "password": DUMMY_PASSWORD}
    )

    set_cookie_headers = response.headers.get_list("set-cookie")
    session_cookie_header = next(h for h in set_cookie_headers if h.startswith("firewatch_session="))
    csrf_cookie_header = next(h for h in set_cookie_headers if h.startswith("firewatch_csrf="))

    assert "httponly" in session_cookie_header.lower()
    assert "httponly" not in csrf_cookie_header.lower()


def test_login_rejects_wrong_password_with_generic_401(client, fake_db):
    _seed_user(fake_db)

    response = client.post(
        "/api/auth/login", json={"username": "officer.somchai", "password": "wrong-password"}
    )

    assert response.status_code == 401
    assert "firewatch_session" not in response.cookies


def test_login_rejects_nonexistent_username_with_same_status_and_message(client, fake_db):
    response_missing_user = client.post(
        "/api/auth/login", json={"username": "nobody", "password": DUMMY_PASSWORD}
    )
    _seed_user(fake_db)
    response_wrong_password = client.post(
        "/api/auth/login", json={"username": "officer.somchai", "password": "wrong-password"}
    )

    assert response_missing_user.status_code == response_wrong_password.status_code == 401
    assert response_missing_user.json()["detail"] == response_wrong_password.json()["detail"]


def test_login_rejects_malformed_payload_with_422(client, fake_db):
    response = client.post("/api/auth/login", json={"username": "officer.somchai"})

    assert response.status_code == 422


def test_login_rejects_extra_fields(client, fake_db):
    response = client.post(
        "/api/auth/login",
        json={"username": "officer.somchai", "password": DUMMY_PASSWORD, "extra": "nope"},
    )

    assert response.status_code == 422


def test_login_rejects_mismatched_origin(client, fake_db):
    _seed_user(fake_db)

    response = client.post(
        "/api/auth/login",
        json={"username": "officer.somchai", "password": DUMMY_PASSWORD},
        headers={"origin": "https://evil.example.com"},
    )

    assert response.status_code == 401


# ---- /api/auth/me -----------------------------------------------------------


def test_me_requires_authentication(client, fake_db):
    response = client.get("/api/auth/me")

    assert response.status_code == 401


def test_me_returns_current_user_for_valid_session(client, fake_db):
    _seed_user(fake_db)
    login_response = client.post(
        "/api/auth/login", json={"username": "officer.somchai", "password": DUMMY_PASSWORD}
    )

    me_response = client.get("/api/auth/me")

    assert me_response.status_code == 200
    assert me_response.json()["username"] == "officer.somchai"


def test_me_rejects_garbage_session_cookie(client, fake_db):
    client.cookies.set("firewatch_session", "not-a-real-token")

    response = client.get("/api/auth/me")

    assert response.status_code == 401


# ---- /api/auth/logout --------------------------------------------------------


def test_logout_requires_authentication(client, fake_db):
    response = client.post("/api/auth/logout")

    assert response.status_code == 401


def test_logout_requires_csrf_header(client, fake_db):
    _seed_user(fake_db)
    client.post("/api/auth/login", json={"username": "officer.somchai", "password": DUMMY_PASSWORD})

    response = client.post("/api/auth/logout")

    assert response.status_code == 403


def test_logout_succeeds_with_valid_session_and_csrf(client, fake_db):
    _seed_user(fake_db)
    client.post("/api/auth/login", json={"username": "officer.somchai", "password": DUMMY_PASSWORD})
    csrf_token = client.cookies.get("firewatch_csrf")

    response = client.post("/api/auth/logout", headers={"x-csrf-token": csrf_token})

    assert response.status_code == 200


def test_session_is_unusable_immediately_after_logout(client, fake_db):
    _seed_user(fake_db)
    client.post("/api/auth/login", json={"username": "officer.somchai", "password": DUMMY_PASSWORD})
    csrf_token = client.cookies.get("firewatch_csrf")
    client.post("/api/auth/logout", headers={"x-csrf-token": csrf_token})

    response = client.get("/api/auth/me")

    assert response.status_code == 401


# ---- CSRF: cookie/header/stored-hash agreement, exercised over real HTTP ---
#
# These hit the actual /api/auth/logout route through TestClient (a real
# ASGI request/response cycle), not AuthService directly -- they exist
# alongside (not instead of) the service-level CSRF tests in
# test_auth_service.py, which remain unchanged.


def test_logout_rejects_cookie_and_header_mismatch(client, fake_db):
    _seed_user(fake_db)
    client.post("/api/auth/login", json={"username": "officer.somchai", "password": DUMMY_PASSWORD})
    real_csrf_token = client.cookies.get("firewatch_csrf")
    assert real_csrf_token

    response = client.post(
        "/api/auth/logout", headers={"x-csrf-token": "a-completely-different-token-value"}
    )

    assert response.status_code == 403
    # The mismatch must not have revoked the session -- it's still usable.
    me_response = client.get("/api/auth/me")
    assert me_response.status_code == 200


def test_logout_rejects_a_forged_but_well_formed_csrf_token(client, fake_db):
    _seed_user(fake_db)
    client.post("/api/auth/login", json={"username": "officer.somchai", "password": DUMMY_PASSWORD})
    forged_token = "Zx9k2mQpT7vL4nR8wY1sB6cD3eF0gH5iJ_forged-but-well-formed"
    client.cookies.set("firewatch_csrf", forged_token)

    response = client.post("/api/auth/logout", headers={"x-csrf-token": forged_token})

    assert response.status_code == 403
    me_response = client.get("/api/auth/me")
    assert me_response.status_code == 200


def test_logout_accepts_the_genuine_cookie_header_and_stored_hash_combination(client, fake_db):
    _seed_user(fake_db)
    client.post("/api/auth/login", json={"username": "officer.somchai", "password": DUMMY_PASSWORD})
    real_csrf_token = client.cookies.get("firewatch_csrf")

    response = client.post("/api/auth/logout", headers={"x-csrf-token": real_csrf_token})

    assert response.status_code == 200
    me_response = client.get("/api/auth/me")
    assert me_response.status_code == 401


def test_logout_clears_both_cookies_with_consistent_attributes(client, fake_db):
    _seed_user(fake_db)
    client.post("/api/auth/login", json={"username": "officer.somchai", "password": DUMMY_PASSWORD})
    csrf_token = client.cookies.get("firewatch_csrf")

    response = client.post("/api/auth/logout", headers={"x-csrf-token": csrf_token})

    set_cookie_headers = response.headers.get_list("set-cookie")
    session_clear_header = next(h for h in set_cookie_headers if h.startswith("firewatch_session="))
    csrf_clear_header = next(h for h in set_cookie_headers if h.startswith("firewatch_csrf="))

    for header in (session_clear_header, csrf_clear_header):
        assert "Path=/" in header
        # An expiring Set-Cookie clears the cookie set at login (same
        # name + path); Max-Age=0 (or an already-past Expires) signals
        # deletion to the browser.
        assert "Max-Age=0" in header or "max-age=0" in header.lower()

    # HttpOnly distinction must be preserved on deletion too, matching
    # how each cookie was originally set.
    assert "httponly" in session_clear_header.lower()
    assert "httponly" not in csrf_clear_header.lower()


def test_logout_cookie_deletion_reflects_configured_secure_and_samesite(fake_db):
    # Regression guard for the specific bug found in the Phase 2.4a
    # security review: Response.delete_cookie() defaults to
    # secure=False, samesite="lax" when called without those arguments
    # explicitly. Because the project's own *development* defaults
    # happen to be secure=False/samesite="lax" too, that bug was
    # invisible under default settings -- it only shows up once
    # AUTH_COOKIE_SECURE/AUTH_COOKIE_SAMESITE are configured to anything
    # else, e.g. a production-like secure=True/samesite="strict" setup.
    #
    # A Secure cookie set over a plain http:// connection is dropped by
    # httpx's own client-side cookie jar (not a server-side concern), so
    # this test uses an https:// base_url TestClient instead of the
    # module's default http:// `client` fixture -- purely to let the test
    # itself carry the session/CSRF cookies between requests; it does not
    # change anything about how the server sets or clears cookies.
    custom_settings = Settings(AUTH_COOKIE_SECURE=True, AUTH_COOKIE_SAMESITE="strict")
    app.dependency_overrides[get_settings] = lambda: custom_settings
    try:
        _seed_user(fake_db)
        https_client = TestClient(app, base_url="https://testserver")
        https_client.post(
            "/api/auth/login", json={"username": "officer.somchai", "password": DUMMY_PASSWORD}
        )
        csrf_token = https_client.cookies.get("firewatch_csrf")
        assert csrf_token

        response = https_client.post("/api/auth/logout", headers={"x-csrf-token": csrf_token})

        set_cookie_headers = response.headers.get_list("set-cookie")
        session_clear_header = next(
            h for h in set_cookie_headers if h.startswith("firewatch_session=")
        )
        csrf_clear_header = next(h for h in set_cookie_headers if h.startswith("firewatch_csrf="))

        for header in (session_clear_header, csrf_clear_header):
            assert "secure" in header.lower()
            assert "samesite=strict" in header.lower()
    finally:
        app.dependency_overrides.pop(get_settings, None)


# ---- audit logging (Phase 2.4c), exercised over real HTTP -----------------


def test_successful_login_over_http_creates_a_success_audit_row(client, fake_db):
    _seed_user(fake_db)

    client.post("/api/auth/login", json={"username": "officer.somchai", "password": DUMMY_PASSWORD})

    assert len(fake_db._audit_logs) == 1
    (audit_log,) = fake_db._audit_logs.values()
    assert audit_log.action == "auth.login.success"
    assert audit_log.route == "/api/auth/login"
    assert audit_log.http_method == "POST"


def test_failed_login_over_http_creates_a_failure_audit_row(client, fake_db):
    response = client.post("/api/auth/login", json={"username": "nobody", "password": DUMMY_PASSWORD})

    assert response.status_code == 401
    assert len(fake_db._audit_logs) == 1
    (audit_log,) = fake_db._audit_logs.values()
    assert audit_log.action == "auth.login.failure"
    assert audit_log.actor_user_id is None


def test_successful_logout_over_http_creates_a_success_audit_row(client, fake_db):
    _seed_user(fake_db)
    client.post("/api/auth/login", json={"username": "officer.somchai", "password": DUMMY_PASSWORD})
    csrf_token = client.cookies.get("firewatch_csrf")
    audit_count_after_login = len(fake_db._audit_logs)

    client.post("/api/auth/logout", headers={"x-csrf-token": csrf_token})

    assert len(fake_db._audit_logs) == audit_count_after_login + 1
    logout_audit = next(
        log for log in fake_db._audit_logs.values() if log.action == "auth.logout.success"
    )
    assert logout_audit.route == "/api/auth/logout"


def test_getting_me_does_not_create_any_audit_row(client, fake_db):
    _seed_user(fake_db)
    client.post("/api/auth/login", json={"username": "officer.somchai", "password": DUMMY_PASSWORD})
    audit_count_after_login = len(fake_db._audit_logs)

    client.get("/api/auth/me")

    assert len(fake_db._audit_logs) == audit_count_after_login


# ---- CORS remains restricted --------------------------------------------------


def test_cors_does_not_introduce_a_wildcard_origin(client):
    response = client.options(
        "/api/auth/login",
        headers={
            "origin": "https://evil.example.com",
            "access-control-request-method": "POST",
        },
    )

    allow_origin = response.headers.get("access-control-allow-origin")
    assert allow_origin != "*"
    assert allow_origin != "https://evil.example.com"
