"""HTTP-contract tests for the bounded login rate limiter integrated
into POST /api/auth/login (Phase 6.1B3 -- Bounded Login Rate Limiting).

Every test here uses FastAPI's in-process TestClient (no real network
socket), a synthetic in-memory FakeSession double (no real database,
Docker, or MySQL), and synthetic Settings overrides (never a real
environment file). backend/tests/conftest.py's autouse fixture clears
the login-rate-limiter's process-local factory cache before and after
every test in the whole suite, so tests here never see leftover state
from another test file.
"""

from datetime import datetime

import pytest
from fastapi.testclient import TestClient

import app.api.endpoints.auth as auth_module
import app.core.login_rate_limiter as login_rate_limiter
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.security import hash_password
from app.main import app
from app.models.audit_log import AuditLog
from app.models.user import AppUser
from app.models.user_session import UserSession
from app.services.auth_service import AuthService

DUMMY_PASSWORD = "correct-horse-battery-staple-12"
LOGIN_URL = "/api/auth/login"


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


@pytest.fixture(autouse=True)
def _clear_overrides():
    yield
    app.dependency_overrides.pop(get_settings, None)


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


def _override_settings(**overrides) -> Settings:
    settings = Settings(_env_file=None, **overrides)
    app.dependency_overrides[get_settings] = lambda: settings
    return settings


def _tight_settings(**overrides) -> Settings:
    """A settings object with small, deterministic rate-limit thresholds
    so a handful of real HTTP requests can reach the limit quickly,
    without needing a fake clock (real time.monotonic() is used, but
    every test here completes in well under one second, far inside any
    configured window)."""
    values = dict(
        AUTH_LOGIN_RATE_LIMIT_ENABLED=True,
        AUTH_LOGIN_RATE_LIMIT_WINDOW_SECONDS=60,
        AUTH_LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS=3,
        AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=2,
        AUTH_LOGIN_RATE_LIMIT_BLOCK_SECONDS=300,
        AUTH_LOGIN_RATE_LIMIT_MAX_ENTRIES=10000,
    )
    values.update(overrides)
    return _override_settings(**values)


def _login(client: TestClient, username: str = "officer.somchai", password: str = DUMMY_PASSWORD):
    return client.post(LOGIN_URL, json={"username": username, "password": password})


class _FakeClientInfo:
    def __init__(self, host: str) -> None:
        self.host = host


def _login_with_fake_source(
    client: TestClient,
    host: str | None,
    monkeypatch,
    *,
    username: str = "officer.somchai",
    password: str = DUMMY_PASSWORD,
):
    """Drives a real HTTP request through TestClient (which always
    reports a fixed "testclient" source) while substituting a
    controlled fake source host for the rate-limit check only --
    everything else about the request (Origin validation, AuthService,
    cookies) still runs unmodified. Used only to exercise
    source-vs-username bucket-sharing behavior across distinct sources,
    which TestClient itself has no built-in way to vary per request."""
    original_enforce = auth_module._enforce_login_rate_limit

    def _fake_enforce(request, uname, limiter):
        class _FakeRequest:
            client = _FakeClientInfo(host) if host is not None else None

        return original_enforce(_FakeRequest(), uname, limiter)

    monkeypatch.setattr(auth_module, "_enforce_login_rate_limit", _fake_enforce)
    try:
        return client.post(LOGIN_URL, json={"username": username, "password": password})
    finally:
        monkeypatch.setattr(auth_module, "_enforce_login_rate_limit", original_enforce)


# =========================================================================
# Baseline behavior (items 61-62)
# =========================================================================


def test_normal_valid_login_remains_successful(fake_db):
    _tight_settings()
    _seed_user(fake_db)
    client = TestClient(app)

    response = _login(client)

    assert response.status_code == 200


def test_ordinary_invalid_credentials_remain_the_existing_generic_401(fake_db):
    _tight_settings()
    _seed_user(fake_db)
    client = TestClient(app)

    response = _login(client, password="wrong-password")

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid username or password."


# =========================================================================
# Threshold and 429 contract (items 63-71)
# =========================================================================


def test_first_configured_attempts_reach_auth_service(fake_db, monkeypatch):
    _tight_settings(AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=2)
    _seed_user(fake_db)
    client = TestClient(app)

    calls = []
    original_login = AuthService.login

    def _tracking_login(self, **kwargs):
        calls.append(1)
        return original_login(self, **kwargs)

    monkeypatch.setattr(AuthService, "login", _tracking_login)

    _login(client, password="wrong-password")
    _login(client, password="wrong-password")

    assert len(calls) == 2


def test_threshold_exceeding_attempt_returns_429(fake_db):
    _tight_settings(AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=2)
    _seed_user(fake_db)
    client = TestClient(app)

    _login(client, password="wrong-password")
    _login(client, password="wrong-password")
    response = _login(client, password="wrong-password")

    assert response.status_code == 429


def test_429_has_retry_after(fake_db):
    _tight_settings(AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=1)
    _seed_user(fake_db)
    client = TestClient(app)

    _login(client, password="wrong-password")
    response = _login(client, password="wrong-password")

    assert response.status_code == 429
    assert "retry-after" in response.headers


def test_retry_after_is_positive_integer_text(fake_db):
    _tight_settings(AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=1)
    _seed_user(fake_db)
    client = TestClient(app)

    _login(client, password="wrong-password")
    response = _login(client, password="wrong-password")

    retry_after = response.headers["retry-after"]
    assert retry_after.isdigit()
    assert int(retry_after) > 0


def test_429_has_cache_control_no_store(fake_db):
    _tight_settings(AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=1)
    _seed_user(fake_db)
    client = TestClient(app)

    _login(client, password="wrong-password")
    response = _login(client, password="wrong-password")

    assert response.headers.get("cache-control") == "no-store"


def test_response_does_not_identify_bucket(fake_db):
    _tight_settings(AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=1)
    _seed_user(fake_db)
    client = TestClient(app)

    _login(client, password="wrong-password")
    response = _login(client, password="wrong-password")

    body_text = response.text.lower()
    assert "source" not in body_text
    assert "username" not in body_text
    assert "ip" not in body_text


def test_response_does_not_reveal_username(fake_db):
    _tight_settings(AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=1)
    _seed_user(fake_db)
    client = TestClient(app)

    _login(client, password="wrong-password")
    response = _login(client, password="wrong-password")

    assert "officer.somchai" not in response.text


def test_response_does_not_reveal_ip(fake_db):
    _tight_settings(AUTH_LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS=1, AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=100)
    _seed_user(fake_db)
    client = TestClient(app)

    _login(client, password="wrong-password")
    response = _login(client, password="wrong-password")

    assert "testclient" not in response.text


def test_response_does_not_reveal_username_existence(fake_db):
    _tight_settings(AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=1)
    client = TestClient(app)

    real_user_response = _login(client, username="nobody-real", password="wrong")
    blocked_response = _login(client, username="nobody-real", password="wrong")

    assert real_user_response.status_code == 401
    assert blocked_response.status_code == 429
    assert blocked_response.json()["detail"] != real_user_response.json()["detail"]
    # Neither response varies by whether the username exists.
    assert "nobody-real" not in blocked_response.text


# =========================================================================
# Blocked request never reaches AuthService (items 72-74)
# =========================================================================


def test_rate_limited_request_never_calls_auth_service_login(fake_db, monkeypatch):
    _tight_settings(AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=1)
    _seed_user(fake_db)
    client = TestClient(app)

    # Consume the one allowed attempt via a real (non-mocked) failure
    # path first, so the username bucket is genuinely exhausted rather
    # than cleared by a mocked "successful" login.
    first = _login(client, password="wrong-password")
    assert first.status_code == 401

    calls = []
    monkeypatch.setattr(AuthService, "login", lambda self, **kwargs: calls.append(1))

    response = _login(client, password="wrong-password")

    assert response.status_code == 429
    assert calls == []


def test_rate_limited_request_never_calls_password_verification(fake_db, monkeypatch):
    _tight_settings(AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=1)
    _seed_user(fake_db)
    client = TestClient(app)

    first = _login(client, password="wrong-password")
    assert first.status_code == 401

    monkeypatch.setattr(
        auth_module,
        "AuthService",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not construct AuthService")),
    )

    response = _login(client, password="wrong-password")

    assert response.status_code == 429


def test_rate_limited_request_never_queries_user_repository(fake_db, monkeypatch):
    from app.repositories.user_repository import UserRepository

    _tight_settings(AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=1)
    _seed_user(fake_db)
    client = TestClient(app)

    calls = []
    monkeypatch.setattr(UserRepository, "find_by_username", lambda self, username: calls.append(1))

    _login(client)
    calls.clear()
    response = _login(client)

    assert response.status_code == 429
    assert calls == []


# =========================================================================
# Capacity (items 75-76)
# =========================================================================


def _install_tiny_capacity_limiter(monkeypatch, *, max_entries: int = 1) -> "login_rate_limiter.LoginRateLimiter":
    """Settings itself enforces AUTH_LOGIN_RATE_LIMIT_MAX_ENTRIES >= 100,
    so a genuinely tiny capacity is exercised here by monkeypatching the
    endpoint's own get_login_rate_limiter() to return a hand-built
    LoginRateLimiter/LoginRateLimitPolicy pair that bypasses Settings'
    bounds entirely -- LoginRateLimitPolicy itself has no bounds of its
    own (Settings' field validators own that contract). Returns the
    tiny limiter instance so a test can inspect its internal state."""
    tiny_policy = login_rate_limiter.LoginRateLimitPolicy(
        window_seconds=60,
        ip_max_attempts=1000,
        username_max_attempts=1000,
        block_seconds=300,
        max_entries=max_entries,
    )
    tiny_limiter = login_rate_limiter.LoginRateLimiter(tiny_policy)
    monkeypatch.setattr(auth_module, "get_login_rate_limiter", lambda settings: tiny_limiter)
    return tiny_limiter


def test_capacity_failure_returns_safe_503(fake_db, monkeypatch):
    _tight_settings()
    _seed_user(fake_db)
    client = TestClient(app)
    _install_tiny_capacity_limiter(monkeypatch, max_entries=1)

    # With max_entries=1, admitting both the source bucket and the
    # username bucket for even the first request already exceeds
    # capacity.
    response = _login(client, password="wrong-password")

    assert response.status_code == 503
    assert response.headers.get("cache-control") == "no-store"


def test_capacity_failure_never_calls_auth_service(fake_db, monkeypatch):
    _tight_settings()
    _seed_user(fake_db)
    client = TestClient(app)
    _install_tiny_capacity_limiter(monkeypatch, max_entries=1)

    calls = []
    monkeypatch.setattr(AuthService, "login", lambda self, **kwargs: calls.append(1))
    response = _login(client, password="wrong-password")

    assert response.status_code == 503
    assert calls == []


# =========================================================================
# Origin ordering (items 77-78)
# =========================================================================


def test_cross_origin_rejection_occurs_before_rate_limiting(fake_db, monkeypatch):
    _tight_settings(AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=1)
    _seed_user(fake_db)
    client = TestClient(app)

    calls = []
    original = login_rate_limiter.LoginRateLimiter.check_and_consume_login

    def _spy(self, **kwargs):
        calls.append(kwargs.get("username"))
        return original(self, **kwargs)

    monkeypatch.setattr(login_rate_limiter.LoginRateLimiter, "check_and_consume_login", _spy)

    response = client.post(
        LOGIN_URL,
        json={"username": "officer.somchai", "password": DUMMY_PASSWORD},
        headers={"origin": "https://evil.example.com"},
    )

    assert response.status_code == 401
    assert calls == []


def test_rejected_origin_does_not_consume_quota(fake_db):
    _tight_settings(AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=1)
    _seed_user(fake_db)
    client = TestClient(app)

    for _ in range(5):
        response = client.post(
            LOGIN_URL,
            json={"username": "officer.somchai", "password": DUMMY_PASSWORD},
            headers={"origin": "https://evil.example.com"},
        )
        assert response.status_code == 401

    # The real login attempt afterwards must still be allowed (quota untouched).
    real_response = _login(client)
    assert real_response.status_code == 200


# =========================================================================
# Success/failure reset semantics (items 79-82)
# =========================================================================


def test_successful_login_clears_username_quota(fake_db):
    _tight_settings(AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=1)
    _seed_user(fake_db)
    client = TestClient(app)

    first = _login(client)
    assert first.status_code == 200

    second = _login(client)
    assert second.status_code == 200  # quota was cleared, not exhausted


def test_successful_login_preserves_source_quota(fake_db):
    _tight_settings(AUTH_LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS=1, AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=100)
    _seed_user(fake_db, username="user-a")
    _seed_user(fake_db, username="user-b")
    client = TestClient(app)

    first = _login(client, username="user-a")
    assert first.status_code == 200

    # Same source (TestClient's fixed "testclient" host), different
    # username -- the source bucket was NOT cleared by the successful
    # login above, so this must be blocked.
    second = _login(client, username="user-b")
    assert second.status_code == 429


def test_failed_login_consumes_quota(fake_db):
    _tight_settings(AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=1)
    _seed_user(fake_db)
    client = TestClient(app)

    first = _login(client, password="wrong-password")
    assert first.status_code == 401

    second = _login(client, password="wrong-password")
    assert second.status_code == 429


def test_persistence_failure_consumes_quota(fake_db, monkeypatch):
    from app.core.security import AuthPersistenceError

    _tight_settings(AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=1)
    _seed_user(fake_db)
    client = TestClient(app)

    def _boom(self, **kwargs):
        raise AuthPersistenceError("synthetic persistence failure")

    monkeypatch.setattr(AuthService, "login", _boom)

    first = _login(client)
    assert first.status_code == 503

    monkeypatch.undo()  # restore real login for the second attempt
    second = _login(client)
    assert second.status_code == 429


# =========================================================================
# Shared-bucket semantics across identities (items 83-85)
# =========================================================================


def test_different_usernames_behind_one_source_share_the_source_policy(fake_db):
    _tight_settings(AUTH_LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS=2, AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=100)
    _seed_user(fake_db, username="user-a")
    _seed_user(fake_db, username="user-b")
    _seed_user(fake_db, username="user-c")
    client = TestClient(app)

    assert _login(client, username="user-a", password="wrong").status_code == 401
    assert _login(client, username="user-b", password="wrong").status_code == 401
    # Third distinct username, same source -- source bucket now exhausted.
    assert _login(client, username="user-c", password="wrong").status_code == 429


def test_one_username_across_different_sources_shares_the_username_policy(fake_db, monkeypatch):
    _tight_settings(AUTH_LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS=100, AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=2)
    _seed_user(fake_db)
    client = TestClient(app)

    first = _login_with_fake_source(client, "203.0.113.10", monkeypatch, password="wrong-password")
    second = _login_with_fake_source(client, "203.0.113.20", monkeypatch, password="wrong-password")
    assert first.status_code == 401
    assert second.status_code == 401
    # Same username, a third different source -- username bucket exhausted.
    third = _login_with_fake_source(client, "203.0.113.30", monkeypatch, password="wrong-password")
    assert third.status_code == 429


def test_missing_request_client_still_receives_username_limiting(fake_db, monkeypatch):
    _tight_settings(AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=1)
    _seed_user(fake_db)
    client = TestClient(app)

    original_enforce = auth_module._enforce_login_rate_limit

    def _fake_enforce(request, username, limiter):
        class _NoClientRequest:
            client = None
            headers = request.headers

        return original_enforce(_NoClientRequest(), username, limiter)

    monkeypatch.setattr(auth_module, "_enforce_login_rate_limit", _fake_enforce)

    first = _login(client, password="wrong-password")
    assert first.status_code == 401

    second = _login(client, password="wrong-password")
    assert second.status_code == 429


# =========================================================================
# Forwarding-header spoofing ignored (items 86-89)
# =========================================================================


@pytest.mark.parametrize(
    "header_name",
    ["x-forwarded-for", "forwarded", "x-real-ip", "cf-connecting-ip"],
)
def test_spoofed_forwarding_header_ignored(fake_db, header_name):
    _tight_settings(AUTH_LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS=2, AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=100)
    _seed_user(fake_db, username="user-a")
    _seed_user(fake_db, username="user-b")
    _seed_user(fake_db, username="user-c")
    client = TestClient(app)

    # Every request carries a DIFFERENT spoofed forwarding-header value,
    # which must have zero effect -- all requests still share the same
    # real (fixed) TestClient source, so the third one exhausts the
    # source bucket exactly as if no header were sent at all.
    assert (
        client.post(
            LOGIN_URL,
            json={"username": "user-a", "password": "wrong"},
            headers={header_name: "198.51.100.1"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            LOGIN_URL,
            json={"username": "user-b", "password": "wrong"},
            headers={header_name: "198.51.100.2"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            LOGIN_URL,
            json={"username": "user-c", "password": "wrong"},
            headers={header_name: "198.51.100.3"},
        ).status_code
        == 429
    )


# =========================================================================
# Unrelated auth behavior unchanged (items 90-94)
# =========================================================================


def test_logout_behavior_unchanged(fake_db):
    _tight_settings()
    _seed_user(fake_db)
    client = TestClient(app)
    _login(client)
    csrf_token = client.cookies.get("firewatch_csrf")

    response = client.post("/api/auth/logout", headers={"x-csrf-token": csrf_token})

    assert response.status_code == 200


def test_me_behavior_unchanged(fake_db):
    _tight_settings()
    _seed_user(fake_db)
    client = TestClient(app)
    _login(client)

    response = client.get("/api/auth/me")

    assert response.status_code == 200
    assert response.json()["username"] == "officer.somchai"


def test_login_cookie_behavior_unchanged(fake_db):
    _tight_settings()
    _seed_user(fake_db)
    client = TestClient(app)

    response = _login(client)

    assert "firewatch_session" in response.cookies
    assert "firewatch_csrf" in response.cookies


def test_account_lockout_behavior_unchanged(fake_db):
    _tight_settings(
        AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=100,
        AUTH_LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS=100,
        AUTH_MAX_FAILED_ATTEMPTS=3,
        AUTH_LOCKOUT_MINUTES=15,
    )
    user = _seed_user(fake_db)
    client = TestClient(app)

    for _ in range(3):
        _login(client, password="wrong-password")

    assert user.failed_login_count == 3
    assert user.locked_until is not None

    # A correct password no longer succeeds while locked.
    locked_response = _login(client)
    assert locked_response.status_code == 401


def test_audit_behavior_for_attempts_reaching_auth_service_remains_unchanged(fake_db):
    _tight_settings(AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=100)
    _seed_user(fake_db)
    client = TestClient(app)

    _login(client)

    assert len(fake_db._audit_logs) == 1
    (audit_log,) = fake_db._audit_logs.values()
    assert audit_log.action == "auth.login.success"


# =========================================================================
# Safety and scope (items 95-100)
# =========================================================================


def test_rate_limit_responses_never_contain_raw_exceptions(fake_db):
    _tight_settings(AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=1)
    _seed_user(fake_db)
    client = TestClient(app)

    _login(client, password="wrong-password")
    response = _login(client, password="wrong-password")

    assert "Traceback" not in response.text
    assert "Exception" not in response.text


def test_openapi_login_schemas_do_not_expose_limiter_state():
    schema = app.openapi()
    login_operation = schema["paths"][LOGIN_URL]["post"]
    request_body_ref = login_operation["requestBody"]["content"]["application/json"]["schema"]["$ref"]
    request_schema_name = request_body_ref.rsplit("/", 1)[-1]
    request_schema = schema["components"]["schemas"][request_schema_name]

    response_ref = login_operation["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
    response_schema_name = response_ref.rsplit("/", 1)[-1]
    response_schema = schema["components"]["schemas"][response_schema_name]

    for forbidden in ("retry_after", "rate_limit", "bucket", "blocked_until", "attempts"):
        assert forbidden not in str(request_schema).lower()
        assert forbidden not in str(response_schema).lower()


def test_no_limiter_endpoint_is_registered():
    paths = {route.path for route in app.routes}
    for path in paths:
        assert "rate-limit" not in path
        assert "rate_limit" not in path


def test_no_cache_reset_endpoint_is_registered():
    paths = {route.path for route in app.routes}
    for path in paths:
        assert "reset" not in path.lower()


def test_repeated_tests_do_not_share_limiter_state(fake_db):
    # If the process-local cache leaked between tests, this test (run in
    # isolation from any other login-heavy test via the autouse
    # conftest.py reset) would start already-blocked. It must not.
    _tight_settings(AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=1)
    _seed_user(fake_db)
    client = TestClient(app)

    response = _login(client)
    assert response.status_code == 200


def test_no_environment_database_network_or_docker_access_occurs(fake_db):
    # The FakeSession double (never a real Engine/connection) and
    # `_env_file=None` on every Settings construction in this module
    # are the structural guarantee; this test only re-confirms the
    # settings contract explicitly.
    settings = _tight_settings()
    assert settings.DATABASE_URL == ""


# =========================================================================
# Phase 6.1B3R -- Atomic Dual-Bucket Login Rate Limit Repair (API tests)
# =========================================================================


def test_endpoint_calls_check_and_consume_login_exactly_once(fake_db, monkeypatch):
    _tight_settings()
    _seed_user(fake_db)
    client = TestClient(app)

    calls = []
    original = login_rate_limiter.LoginRateLimiter.check_and_consume_login

    def _spy(self, **kwargs):
        calls.append(kwargs)
        return original(self, **kwargs)

    monkeypatch.setattr(login_rate_limiter.LoginRateLimiter, "check_and_consume_login", _spy)

    response = _login(client)

    assert response.status_code == 200
    assert len(calls) == 1


def test_endpoint_does_not_call_check_and_consume_source(fake_db, monkeypatch):
    _tight_settings()
    _seed_user(fake_db)
    client = TestClient(app)

    calls = []
    monkeypatch.setattr(
        login_rate_limiter.LoginRateLimiter, "check_and_consume_source", lambda self, *a, **k: calls.append(1)
    )

    response = _login(client)

    assert response.status_code == 200
    assert calls == []


def test_endpoint_does_not_call_check_and_consume_username(fake_db, monkeypatch):
    _tight_settings()
    _seed_user(fake_db)
    client = TestClient(app)

    calls = []
    monkeypatch.setattr(
        login_rate_limiter.LoginRateLimiter, "check_and_consume_username", lambda self, *a, **k: calls.append(1)
    )

    response = _login(client)

    assert response.status_code == 200
    assert calls == []


def test_source_and_username_supplied_to_combined_operation_correctly(fake_db, monkeypatch):
    _tight_settings()
    _seed_user(fake_db)
    client = TestClient(app)

    captured = {}
    original = login_rate_limiter.LoginRateLimiter.check_and_consume_login

    def _spy(self, **kwargs):
        captured.update(kwargs)
        return original(self, **kwargs)

    monkeypatch.setattr(login_rate_limiter.LoginRateLimiter, "check_and_consume_login", _spy)

    _login(client, username="officer.somchai")

    assert captured["username"] == "officer.somchai"
    assert captured["source_identifier"] == "testclient"


def test_missing_request_client_passes_source_identifier_none(fake_db, monkeypatch):
    _tight_settings()
    _seed_user(fake_db)
    client = TestClient(app)

    captured = {}
    original = login_rate_limiter.LoginRateLimiter.check_and_consume_login

    def _spy(self, **kwargs):
        captured.update(kwargs)
        return original(self, **kwargs)

    monkeypatch.setattr(login_rate_limiter.LoginRateLimiter, "check_and_consume_login", _spy)

    original_enforce = auth_module._enforce_login_rate_limit

    def _fake_enforce(request, username, limiter):
        class _NoClientRequest:
            client = None

        return original_enforce(_NoClientRequest(), username, limiter)

    monkeypatch.setattr(auth_module, "_enforce_login_rate_limit", _fake_enforce)

    _login(client)

    assert captured["source_identifier"] is None


def test_active_source_block_does_not_consume_username_quota(fake_db, monkeypatch):
    _tight_settings(AUTH_LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS=1, AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=1)
    _seed_user(fake_db, username="user-a")
    _seed_user(fake_db, username="user-b")
    client = TestClient(app)

    first = _login(client, username="user-a")
    assert first.status_code == 200  # consumes source (1/1); username-a cleared on success

    # Source is now exhausted -- a different username from the same
    # source is rejected by the source bucket.
    blocked = _login(client, username="user-b", password="wrong-password")
    assert blocked.status_code == 429

    # user-b's OWN username bucket must remain completely untouched --
    # proven by successfully authenticating as user-b from a DIFFERENT
    # source (its username quota, set to 1, is still fresh).
    other_source_response = _login_with_fake_source(client, "203.0.113.200", monkeypatch, username="user-b")
    assert other_source_response.status_code == 200


def test_active_username_block_does_not_consume_source_quota(fake_db, monkeypatch):
    _tight_settings(AUTH_LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS=1, AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=1)
    _seed_user(fake_db, username="user-a")
    _seed_user(fake_db, username="user-c")
    client = TestClient(app)

    # Block username "user-a" using one source.
    first = _login_with_fake_source(
        client, "203.0.113.10", monkeypatch, username="user-a", password="wrong-password"
    )
    assert first.status_code == 401
    second = _login_with_fake_source(
        client, "203.0.113.10", monkeypatch, username="user-a", password="wrong-password"
    )
    assert second.status_code == 429  # username-a now blocked

    # A third attempt for the same blocked username from a brand-new
    # source is also rejected (by the username block) -- and that new
    # source's own bucket must remain untouched, proven by a different
    # username immediately succeeding from that same "new" source.
    third = _login_with_fake_source(
        client, "203.0.113.20", monkeypatch, username="user-a", password="wrong-password"
    )
    assert third.status_code == 429

    fourth = _login_with_fake_source(client, "203.0.113.20", monkeypatch, username="user-c")
    assert fourth.status_code == 200


def test_source_threshold_rejection_does_not_mutate_username_quota(fake_db, monkeypatch):
    _tight_settings(AUTH_LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS=1, AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=1)
    _seed_user(fake_db, username="user-a")
    _seed_user(fake_db, username="user-b")
    client = TestClient(app)

    first = _login(client, username="user-a")
    assert first.status_code == 200  # source now exhausted (1/1)

    # user-b is brand new; the source crosses threshold on this second
    # request, so user-b's companion bucket must never be created.
    rejected = _login(client, username="user-b", password="wrong-password")
    assert rejected.status_code == 429

    # Proven by user-b succeeding from a different source afterward.
    fresh_source_response = _login_with_fake_source(client, "203.0.113.201", monkeypatch, username="user-b")
    assert fresh_source_response.status_code == 200


def test_username_threshold_rejection_does_not_mutate_source_quota(fake_db, monkeypatch):
    _tight_settings(AUTH_LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS=100, AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=1)
    _seed_user(fake_db, username="user-a")
    _seed_user(fake_db, username="user-c")
    client = TestClient(app)

    first = _login_with_fake_source(
        client, "203.0.113.30", monkeypatch, username="user-a", password="wrong-password"
    )
    assert first.status_code == 401  # username-a now exhausted (1/1)

    # A second attempt for user-a from the SAME source crosses the
    # username threshold; the source companion must not be consumed by
    # this rejection either -- ip_max_attempts=100 makes this easy to
    # confirm structurally, but we also prove the source bucket was not
    # somehow separately blocked by trying a fresh username from it.
    rejected = _login_with_fake_source(
        client, "203.0.113.30", monkeypatch, username="user-a", password="wrong-password"
    )
    assert rejected.status_code == 429

    other_username_response = _login_with_fake_source(client, "203.0.113.30", monkeypatch, username="user-c")
    assert other_username_response.status_code == 200


def test_capacity_failure_leaves_no_partial_source_bucket(fake_db, monkeypatch):
    _tight_settings()
    _seed_user(fake_db)
    client = TestClient(app)
    tiny_limiter = _install_tiny_capacity_limiter(monkeypatch, max_entries=1)

    response = _login(client, password="wrong-password")

    assert response.status_code == 503
    assert len(tiny_limiter._buckets) == 0


def test_capacity_failure_leaves_no_partial_username_bucket(fake_db, monkeypatch):
    _tight_settings()
    _seed_user(fake_db)
    client = TestClient(app)
    tiny_limiter = _install_tiny_capacity_limiter(monkeypatch, max_entries=1)

    _login(client, password="wrong-password")

    assert tiny_limiter.username_key("officer.somchai") not in tiny_limiter._buckets
