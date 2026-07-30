"""Focused tests for Phase 6.1B4 -- CSRF Trusted-Origin Hardening.

Covers the canonical Origin comparison helper (app.core.security.origins_match),
its integration into the login Origin check (POST /api/auth/login), and its
integration into the reusable require_csrf dependency -- exercised here via
the already-existing POST /api/area-types mutation endpoint (read-only usage;
no router file is modified by this file).

Every HTTP-level test uses FastAPI's in-process TestClient (no real network
socket), a synthetic in-memory FakeSession double (no real database, Docker,
or MySQL), and Settings(_env_file=None, ...) objects installed via
dependency overrides -- never a real environment file, real credential, or
real cookie/session/CSRF token value. The origins_match() unit tests below
are pure-function tests with no I/O at all.
"""

from datetime import datetime

import pytest
from fastapi.testclient import TestClient

import app.core.login_rate_limiter as login_rate_limiter
import app.services.auth_service as auth_service_module
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.security import hash_password, now_naive_utc, origins_match
from app.main import app
from app.models.area_type import AreaType
from app.models.audit_log import AuditLog
from app.models.user import AppUser
from app.models.user_session import UserSession
from app.services.area_type_service import AreaTypeService
from app.services.auth_service import AuthService

DUMMY_PASSWORD = "correct-horse-battery-staple-12"
LOGIN_URL = "/api/auth/login"
MUTATION_URL = "/api/area-types"
CONFIGURED_ORIGIN = "https://app.firewatch.test"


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


@pytest.fixture(autouse=True)
def _clear_settings_override():
    yield
    app.dependency_overrides.pop(get_settings, None)


def _install_settings(**overrides) -> Settings:
    """Installs a fully synthetic Settings object (never a real
    environment file) as the get_settings dependency override, with
    FRONTEND_ORIGIN defaulted to a distinct, clearly-synthetic test
    origin unless overridden."""
    values = dict(FRONTEND_ORIGIN=CONFIGURED_ORIGIN)
    values.update(overrides)
    settings = Settings(_env_file=None, **values)
    app.dependency_overrides[get_settings] = lambda: settings
    return settings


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


def _login(client: TestClient, *, username: str = "officer.somchai", password: str = DUMMY_PASSWORD, headers=None):
    return client.post(LOGIN_URL, json={"username": username, "password": password}, headers=headers or {})


def _csrf_headers(client: TestClient, settings: Settings) -> dict:
    """Reads the real CSRF cookie set by login and echoes it as the
    matching X-CSRF-Token header. Takes the already-installed synthetic
    settings object directly rather than calling get_settings() (which
    would read a real environment file outside test control)."""
    csrf_cookie_value = client.cookies.get(settings.AUTH_CSRF_COOKIE_NAME)
    return {"x-csrf-token": csrf_cookie_value} if csrf_cookie_value else {}


# =============================================================================
# A. origins_match() -- canonical Origin comparison helper (pure unit tests)
# =============================================================================


def test_exact_matching_origin():
    assert origins_match("https://example.com", "https://example.com") is True


def test_trailing_root_slash_equivalence():
    assert origins_match("https://example.com/", "https://example.com") is True
    assert origins_match("https://example.com", "https://example.com/") is True


def test_scheme_case_normalization():
    assert origins_match("HTTPS://example.com", "https://example.com") is True


def test_hostname_case_normalization():
    assert origins_match("https://EXAMPLE.com", "https://example.com") is True


def test_default_https_port_equivalence():
    assert origins_match("https://example.com:443", "https://example.com") is True


def test_default_http_port_equivalence():
    assert origins_match("http://example.com:80", "http://example.com") is True


def test_matching_non_default_port():
    assert origins_match("https://example.com:8443", "https://example.com:8443") is True


def test_different_scheme_rejected():
    assert origins_match("http://example.com", "https://example.com") is False


def test_different_hostname_rejected():
    assert origins_match("https://evil.com", "https://example.com") is False


def test_deceptive_suffix_hostname_rejected():
    assert origins_match("https://example.com.evil.com", "https://example.com") is False


def test_deceptive_prefix_hostname_rejected():
    assert origins_match("https://evilexample.com", "https://example.com") is False


def test_different_port_rejected():
    assert origins_match("https://example.com:8443", "https://example.com:9443") is False


def test_path_rejected():
    assert origins_match("https://example.com/path", "https://example.com") is False


def test_query_rejected():
    assert origins_match("https://example.com?a=b", "https://example.com") is False


def test_fragment_rejected():
    assert origins_match("https://example.com#frag", "https://example.com") is False


def test_username_rejected():
    assert origins_match("https://user@example.com", "https://example.com") is False


def test_password_rejected():
    assert origins_match("https://user:pass@example.com", "https://example.com") is False


def test_wildcard_rejected():
    assert origins_match("https://*.example.com", "https://example.com") is False


def test_literal_null_rejected():
    assert origins_match("null", "https://example.com") is False


def test_empty_value_rejected():
    assert origins_match("", "https://example.com") is False


def test_surrounding_whitespace_is_tolerated():
    assert origins_match("  https://example.com  ", "https://example.com") is True


def test_internal_whitespace_rejected():
    assert origins_match("https://exa mple.com", "https://example.com") is False


def test_control_characters_rejected():
    assert origins_match("https://example.com\x00", "https://example.com") is False


def test_comma_separated_multiple_values_rejected():
    assert origins_match("https://example.com,https://evil.com", "https://example.com") is False


def test_whitespace_separated_multiple_values_rejected():
    assert origins_match("https://example.com https://evil.com", "https://example.com") is False


def test_backslash_ambiguity_rejected():
    assert origins_match("https://example.com\\@evil.com", "https://example.com") is False


def test_explicit_empty_port_rejected():
    assert origins_match("https://example.com:", "https://example.com") is False


def test_malformed_port_rejected():
    assert origins_match("https://example.com:abc", "https://example.com") is False


def test_out_of_range_port_rejected():
    assert origins_match("https://example.com:99999", "https://example.com") is False
    assert origins_match("https://example.com:0", "https://example.com") is False


def test_valid_ipv4_behavior():
    assert origins_match("http://127.0.0.1:8080", "http://127.0.0.1:8080") is True


def test_valid_bracketed_ipv6_behavior():
    assert origins_match("http://[::1]:8080", "http://[::1]:8080") is True


def test_malformed_ipv4_rejected():
    assert origins_match("http://999.999.999.999", "http://999.999.999.999") is False


def test_malformed_ipv6_rejected():
    assert origins_match("http://[gggg::1]", "http://[gggg::1]") is False


def test_malformed_ipv6_brackets_rejected():
    assert origins_match("http://[::1", "http://[::1") is False


def test_malformed_configured_origin_rejected():
    assert origins_match("https://example.com", "https://example.com:") is False
    assert origins_match("https://example.com", "not-a-valid-origin") is False


def test_no_raw_origin_appears_in_an_exception():
    # origins_match() must never raise at all -- so there is no exception
    # text to ever contain either input, for any of these deliberately
    # hostile/garbage values.
    garbage_values = [None, 123, object(), "http://[", "a" * 5000, "\ud800", "\x00\x01\x02"]
    for value in garbage_values:
        try:
            origins_match(value, "https://example.com")
            origins_match("https://example.com", value)
        except Exception as exc:
            pytest.fail(f"origins_match raised for {value!r}: {exc}")


def test_no_dns_lookup_occurs(monkeypatch):
    import socket

    def _boom(*args, **kwargs):
        raise AssertionError("DNS lookup must not occur")

    monkeypatch.setattr(socket, "getaddrinfo", _boom)

    assert origins_match("https://example.com", "https://example.com") is True
    assert origins_match("https://evil.com", "https://example.com") is False


def test_no_network_call_occurs(monkeypatch):
    import socket

    class _BoomSocket:
        def __init__(self, *args, **kwargs):
            raise AssertionError("network socket must not be created")

    monkeypatch.setattr(socket, "socket", _BoomSocket)

    assert origins_match("https://example.com:8443", "https://example.com:8443") is True


# =============================================================================
# B. Login Origin integration (POST /api/auth/login)
# =============================================================================


def test_login_allows_missing_origin(client, fake_db):
    _install_settings()
    _seed_user(fake_db)

    response = _login(client)

    assert response.status_code == 200


def test_login_allows_one_matching_origin(client, fake_db):
    _install_settings()
    _seed_user(fake_db)

    response = _login(client, headers={"origin": CONFIGURED_ORIGIN})

    assert response.status_code == 200


def test_login_configured_trailing_slash_matches_origin_without_slash(client, fake_db):
    _install_settings(FRONTEND_ORIGIN=CONFIGURED_ORIGIN + "/")
    _seed_user(fake_db)

    response = _login(client, headers={"origin": CONFIGURED_ORIGIN})

    assert response.status_code == 200


def test_login_default_port_equivalence_succeeds(client, fake_db):
    _install_settings(FRONTEND_ORIGIN="https://app.firewatch.test:443")
    _seed_user(fake_db)

    response = _login(client, headers={"origin": CONFIGURED_ORIGIN})

    assert response.status_code == 200


def test_login_mismatched_origin_keeps_existing_generic_rejection(client, fake_db):
    _install_settings()
    _seed_user(fake_db)

    response = _login(client, headers={"origin": "https://evil.example.com"})

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid username or password."


def test_login_malformed_origin_keeps_existing_generic_rejection(client, fake_db):
    _install_settings()
    _seed_user(fake_db)

    response = _login(client, headers={"origin": "not-a-valid-origin"})

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid username or password."


def test_login_multiple_origin_headers_rejected(client, fake_db):
    _install_settings()
    _seed_user(fake_db)

    response = client.post(
        LOGIN_URL,
        json={"username": "officer.somchai", "password": DUMMY_PASSWORD},
        headers=[("origin", CONFIGURED_ORIGIN), ("origin", "https://evil.example.com")],
    )

    assert response.status_code == 401


def test_login_multiple_origin_headers_rejected_even_when_one_matches(client, fake_db):
    _install_settings()
    _seed_user(fake_db)

    response = client.post(
        LOGIN_URL,
        json={"username": "officer.somchai", "password": DUMMY_PASSWORD},
        headers=[("origin", CONFIGURED_ORIGIN), ("origin", CONFIGURED_ORIGIN)],
    )

    assert response.status_code == 401


def test_login_origin_rejection_occurs_before_rate_limiting(fake_db, monkeypatch):
    _install_settings(AUTH_LOGIN_RATE_LIMIT_ENABLED=True, AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=1)
    _seed_user(fake_db)
    client = TestClient(app)

    calls = []
    original = login_rate_limiter.LoginRateLimiter.check_and_consume_login

    def _spy(self, **kwargs):
        calls.append(1)
        return original(self, **kwargs)

    monkeypatch.setattr(login_rate_limiter.LoginRateLimiter, "check_and_consume_login", _spy)

    response = client.post(
        LOGIN_URL,
        json={"username": "officer.somchai", "password": DUMMY_PASSWORD},
        headers={"origin": "https://evil.example.com"},
    )

    assert response.status_code == 401
    assert calls == []


def test_login_rejected_origin_consumes_no_rate_limit_quota(fake_db):
    _install_settings(AUTH_LOGIN_RATE_LIMIT_ENABLED=True, AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=1)
    _seed_user(fake_db)
    client = TestClient(app)

    for _ in range(5):
        response = client.post(
            LOGIN_URL,
            json={"username": "officer.somchai", "password": DUMMY_PASSWORD},
            headers={"origin": "https://evil.example.com"},
        )
        assert response.status_code == 401

    real_response = client.post(LOGIN_URL, json={"username": "officer.somchai", "password": DUMMY_PASSWORD})
    assert real_response.status_code == 200


def test_login_origin_rejection_does_not_call_auth_service(fake_db, monkeypatch):
    _install_settings()
    _seed_user(fake_db)
    client = TestClient(app)

    calls = []
    monkeypatch.setattr(AuthService, "login", lambda self, **kwargs: calls.append(1))

    response = client.post(
        LOGIN_URL,
        json={"username": "officer.somchai", "password": DUMMY_PASSWORD},
        headers={"origin": "https://evil.example.com"},
    )

    assert response.status_code == 401
    assert calls == []


def test_login_origin_rejection_does_not_perform_password_verification(fake_db, monkeypatch):
    _install_settings()
    _seed_user(fake_db)
    client = TestClient(app)

    def _boom(password, password_hash):
        raise AssertionError("password verification must not occur")

    monkeypatch.setattr(auth_service_module, "verify_password", _boom)

    response = client.post(
        LOGIN_URL,
        json={"username": "officer.somchai", "password": DUMMY_PASSWORD},
        headers={"origin": "https://evil.example.com"},
    )

    assert response.status_code == 401


def test_login_origin_rejection_response_never_contains_raw_origin(fake_db):
    _install_settings()
    _seed_user(fake_db)
    client = TestClient(app)

    malicious_origin = "https://distinctive-evil-marker.example"
    response = client.post(
        LOGIN_URL,
        json={"username": "officer.somchai", "password": DUMMY_PASSWORD},
        headers={"origin": malicious_origin},
    )

    assert response.status_code == 401
    assert malicious_origin not in response.text
    assert CONFIGURED_ORIGIN not in response.text


# =============================================================================
# C. require_csrf Origin integration (via the existing POST /api/area-types
# mutation endpoint -- read-only usage; area_types.py itself is unmodified)
# =============================================================================


def test_require_csrf_matching_origin_and_valid_csrf_passes(client, fake_db):
    settings = _install_settings()
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.post(
        MUTATION_URL,
        json={"type_code": "forest", "type_name": "Forest area"},
        headers={**_csrf_headers(client, settings), "origin": CONFIGURED_ORIGIN},
    )

    assert response.status_code == 201


def test_require_csrf_without_origin_and_valid_csrf_passes(client, fake_db):
    settings = _install_settings()
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.post(
        MUTATION_URL,
        json={"type_code": "forest", "type_name": "Forest area"},
        headers=_csrf_headers(client, settings),
    )

    assert response.status_code == 201


def test_require_csrf_configured_trailing_slash_equivalence_passes(client, fake_db):
    settings = _install_settings(FRONTEND_ORIGIN=CONFIGURED_ORIGIN + "/")
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.post(
        MUTATION_URL,
        json={"type_code": "forest", "type_name": "Forest area"},
        headers={**_csrf_headers(client, settings), "origin": CONFIGURED_ORIGIN},
    )

    assert response.status_code == 201


def test_require_csrf_default_port_equivalence_passes(client, fake_db):
    settings = _install_settings(FRONTEND_ORIGIN="https://app.firewatch.test:443")
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.post(
        MUTATION_URL,
        json={"type_code": "forest", "type_name": "Forest area"},
        headers={**_csrf_headers(client, settings), "origin": CONFIGURED_ORIGIN},
    )

    assert response.status_code == 201


def test_require_csrf_mismatched_origin_returns_existing_generic_403(client, fake_db):
    settings = _install_settings()
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.post(
        MUTATION_URL,
        json={"type_code": "forest", "type_name": "Forest area"},
        headers={**_csrf_headers(client, settings), "origin": "https://evil.example.com"},
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "CSRF validation failed."


def test_require_csrf_malformed_origin_returns_existing_generic_403(client, fake_db):
    settings = _install_settings()
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.post(
        MUTATION_URL,
        json={"type_code": "forest", "type_name": "Forest area"},
        headers={**_csrf_headers(client, settings), "origin": "not-a-valid-origin"},
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "CSRF validation failed."


def test_require_csrf_multiple_origin_headers_return_existing_generic_403(client, fake_db):
    settings = _install_settings()
    _seed_user(fake_db, role="admin")
    _login(client)

    header_list = list(_csrf_headers(client, settings).items())
    header_list.append(("origin", CONFIGURED_ORIGIN))
    header_list.append(("origin", "https://evil.example.com"))

    response = client.post(
        MUTATION_URL, json={"type_code": "forest", "type_name": "Forest area"}, headers=header_list
    )

    assert response.status_code == 403


def test_require_csrf_multiple_origin_headers_rejected_even_if_one_matches(client, fake_db):
    settings = _install_settings()
    _seed_user(fake_db, role="admin")
    _login(client)

    header_list = list(_csrf_headers(client, settings).items())
    header_list.append(("origin", CONFIGURED_ORIGIN))
    header_list.append(("origin", CONFIGURED_ORIGIN))

    response = client.post(
        MUTATION_URL, json={"type_code": "forest", "type_name": "Forest area"}, headers=header_list
    )

    assert response.status_code == 403


def test_require_csrf_origin_rejection_does_not_reach_service_logic(client, fake_db, monkeypatch):
    settings = _install_settings()
    _seed_user(fake_db, role="admin")
    _login(client)

    monkeypatch.setattr(
        AreaTypeService,
        "create",
        lambda self, **kwargs: (_ for _ in ()).throw(AssertionError("must not reach service logic")),
    )

    response = client.post(
        MUTATION_URL,
        json={"type_code": "forest", "type_name": "Forest area"},
        headers={**_csrf_headers(client, settings), "origin": "https://evil.example.com"},
    )

    assert response.status_code == 403


def test_require_csrf_missing_token_still_returns_existing_generic_403(client, fake_db):
    _install_settings()
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.post(MUTATION_URL, json={"type_code": "forest", "type_name": "Forest area"})

    assert response.status_code == 403
    assert response.json()["detail"] == "CSRF validation failed."


def test_require_csrf_mismatched_token_still_returns_existing_generic_403(client, fake_db):
    _install_settings()
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.post(
        MUTATION_URL,
        json={"type_code": "forest", "type_name": "Forest area"},
        headers={"x-csrf-token": "a-completely-different-synthetic-token-value"},
    )

    assert response.status_code == 403


def test_require_csrf_unauthenticated_request_returns_existing_401_before_origin_validation(client, fake_db):
    _install_settings()

    response = client.post(
        MUTATION_URL,
        json={"type_code": "forest", "type_name": "Forest area"},
        headers={"origin": "https://evil.example.com"},
    )

    assert response.status_code == 401


def test_require_csrf_unauthenticated_request_does_not_reveal_origin_validity(client, fake_db):
    _install_settings()

    matching_origin_response = client.post(
        MUTATION_URL,
        json={"type_code": "forest", "type_name": "Forest area"},
        headers={"origin": CONFIGURED_ORIGIN},
    )
    mismatched_origin_response = client.post(
        MUTATION_URL,
        json={"type_code": "forest", "type_name": "Forest area"},
        headers={"origin": "https://evil.example.com"},
    )

    assert matching_origin_response.status_code == mismatched_origin_response.status_code == 401
    assert matching_origin_response.json()["detail"] == mismatched_origin_response.json()["detail"]


def test_require_csrf_response_never_leaks_sensitive_values(client, fake_db):
    settings = _install_settings()
    _seed_user(fake_db, role="admin")
    _login(client)
    csrf_cookie_value = client.cookies.get(settings.AUTH_CSRF_COOKIE_NAME)
    session_cookie_value = client.cookies.get(settings.AUTH_SESSION_COOKIE_NAME)

    response = client.post(
        MUTATION_URL,
        json={"type_code": "forest", "type_name": "Forest area"},
        headers={"origin": "https://evil.example.com", "x-csrf-token": csrf_cookie_value},
    )

    assert response.status_code == 403
    assert CONFIGURED_ORIGIN not in response.text
    assert "evil.example.com" not in response.text
    assert csrf_cookie_value not in response.text
    assert session_cookie_value not in response.text


# =============================================================================
# D. Regression coverage
# =============================================================================


def test_existing_mutation_endpoints_remain_registered():
    paths = {route.path for route in app.routes}
    for expected in (
        "/api/area-types",
        "/api/monitoring-areas",
        "/api/monitoring-zones",
        "/api/permanent-heat-sources",
        "/api/burn-permissions",
    ):
        assert expected in paths


def test_representative_require_csrf_route_still_works(client, fake_db):
    settings = _install_settings()
    _seed_user(fake_db, role="admin")
    _login(client)

    missing_csrf_response = client.post(MUTATION_URL, json={"type_code": "forest", "type_name": "Forest area"})
    assert missing_csrf_response.status_code == 403

    valid_csrf_response = client.post(
        MUTATION_URL,
        json={"type_code": "grassland", "type_name": "Grassland area"},
        headers=_csrf_headers(client, settings),
    )
    assert valid_csrf_response.status_code == 201


def test_logout_behavior_remains_unchanged(client, fake_db):
    _install_settings()
    _seed_user(fake_db)
    _login(client)
    csrf_token = client.cookies.get("firewatch_csrf")

    response = client.post("/api/auth/logout", headers={"x-csrf-token": csrf_token})

    assert response.status_code == 200


def test_login_rate_limiting_remains_unchanged(fake_db):
    _install_settings(AUTH_LOGIN_RATE_LIMIT_ENABLED=True, AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=1)
    _seed_user(fake_db)
    client = TestClient(app)

    first = client.post(LOGIN_URL, json={"username": "officer.somchai", "password": "wrong-password"})
    assert first.status_code == 401
    second = client.post(LOGIN_URL, json={"username": "officer.somchai", "password": "wrong-password"})
    assert second.status_code == 429


def test_existing_double_submit_csrf_validation_remains_active(client, fake_db):
    _install_settings()
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.post(
        MUTATION_URL,
        json={"type_code": "forest", "type_name": "Forest area"},
        headers={"x-csrf-token": "a-completely-different-token-value"},
    )

    assert response.status_code == 403


def test_no_database_docker_environment_file_or_network_access_introduced():
    # The FakeSession double above (never a real Engine/connection) and
    # _env_file=None on every Settings construction in this module are
    # the structural guarantee; this only re-confirms the contract.
    settings = Settings(_env_file=None)
    assert settings.DATABASE_URL == ""
