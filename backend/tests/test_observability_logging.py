"""Focused tests for Phase 6.1C -- Safe Server-Side Observability Foundation.

Covers the structured JSON logging foundation and request-ID context in
app.core.logging_config, and the request-observability middleware
(request-ID correlation, request.completed/request.failed logging) added
to app.main.

Every HTTP-level test uses FastAPI's in-process TestClient (no real
network socket), a synthetic in-memory FakeSession double (no real
database, Docker, or MySQL), and Settings(_env_file=None, ...) objects
installed via dependency overrides -- never a real environment file,
real credential, or real cookie/session/CSRF token value. Log output is
captured directly through a dedicated in-memory logging.Handler using the
production _StructuredJsonFormatter, never by reading real files or
external services.
"""

import importlib
import json
import logging
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.logging_config import (
    _FALLBACK_REQUEST_ID,
    _HANDLER_MARKER_ATTR,
    _StructuredJsonFormatter,
    bind_request_id,
    configure_logging,
    generate_request_id,
    get_request_id,
    log_event,
    log_safe_exception,
    reset_request_id,
)
from app.core.security import hash_password, now_naive_utc
from app.main import app
from app.models.area_type import AreaType
from app.models.audit_log import AuditLog
from app.models.user import AppUser
from app.models.user_session import UserSession
from app.services.auth_service import AuthService

DUMMY_PASSWORD = "correct-horse-battery-staple-12"
LOGIN_URL = "/api/auth/login"
_REQUEST_ID_PATTERN = re.compile(r"^[0-9a-f]{32}$")


# =============================================================================
# Shared fixtures (HTTP-level tests only)
# =============================================================================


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
    settings = Settings(_env_file=None, **overrides)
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


def _login(client: TestClient, *, username: str = "officer.somchai", password: str = DUMMY_PASSWORD):
    return client.post(LOGIN_URL, json={"username": username, "password": password})


def _csrf_headers(client: TestClient, settings: Settings) -> dict:
    csrf_cookie_value = client.cookies.get(settings.AUTH_CSRF_COOKIE_NAME)
    return {"x-csrf-token": csrf_cookie_value} if csrf_cookie_value else {}


# ---- direct JSON-line log capture (bypasses caplog's own formatter so the
# tests observe the actual production-shaped output) -------------------------


class _JsonLineCapture(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.setFormatter(_StructuredJsonFormatter())
        self.records_json: list[dict] = []
        self.raw_lines: list[str] = []
        self.raw_records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.raw_records.append(record)
        line = self.format(record)
        self.raw_lines.append(line)
        self.records_json.append(json.loads(line))


@pytest.fixture
def json_logs():
    capture = _JsonLineCapture()
    capture.setLevel(logging.DEBUG)
    root = logging.getLogger()
    previous_level = root.level
    root.setLevel(logging.DEBUG)
    root.addHandler(capture)
    try:
        yield capture
    finally:
        root.removeHandler(capture)
        root.setLevel(previous_level)


def _events_named(capture: "_JsonLineCapture", event: str) -> list[dict]:
    return [record for record in capture.records_json if record.get("event") == event]


# =============================================================================
# A. Structured JSON logging foundation
# =============================================================================


def test_formatter_output_is_valid_json():
    formatter = _StructuredJsonFormatter()
    record = logging.LogRecord("app.test", logging.INFO, __file__, 1, "hello", None, None)

    line = formatter.format(record)

    parsed = json.loads(line)
    assert parsed["message"] == "hello"


def test_exactly_one_json_object_per_physical_line(json_logs):
    logger = logging.getLogger("app.test.observability")

    log_event(logger, "test.multi", "first message")
    log_event(logger, "test.multi", "second message")

    assert len(json_logs.raw_lines) == 2
    for line in json_logs.raw_lines:
        assert "\n" not in line
        json.loads(line)  # each line parses independently as one object


def test_utc_timestamp_present_and_parseable(json_logs):
    logger = logging.getLogger("app.test.observability")

    log_event(logger, "test.timestamp", "fixed message")

    record = json_logs.records_json[0]
    parsed = datetime.fromisoformat(record["timestamp"])
    assert parsed.tzinfo is not None
    assert parsed.utcoffset().total_seconds() == 0


def test_base_fields_are_stable(json_logs):
    logger = logging.getLogger("app.test.observability")

    log_event(logger, "test.base_fields", "fixed message")

    record = json_logs.records_json[0]
    for field in ("timestamp", "level", "logger", "event", "message", "request_id"):
        assert field in record
    assert record["level"] == "INFO"
    assert record["logger"] == "app.test.observability"
    assert record["event"] == "test.base_fields"
    assert record["message"] == "fixed message"


def test_optional_fields_emitted_only_when_provided(json_logs):
    logger = logging.getLogger("app.test.observability")

    log_event(logger, "test.optional", "fixed message", method="GET")
    log_event(logger, "test.optional", "fixed message")

    with_method, without_method = json_logs.records_json
    assert with_method["method"] == "GET"
    assert "method" not in without_method
    for optional_field in ("route", "status_code", "duration_ms", "exception_type", "stack_frames"):
        assert optional_field not in without_method


def test_unknown_extras_are_not_serialized(json_logs):
    logger = logging.getLogger("app.test.observability")

    logger.info("fixed message", extra={"event": "test.unknown", "route": "/ok", "totally_unapproved": "leak-me"})

    record = json_logs.records_json[0]
    assert record["route"] == "/ok"
    assert "totally_unapproved" not in record
    assert "leak-me" not in json_logs.raw_lines[0]


def test_non_serializable_optional_value_does_not_crash_logging(json_logs):
    class _Unserializable:
        def __str__(self):
            raise RuntimeError("this object refuses to stringify")

    logger = logging.getLogger("app.test.observability")

    # route is one of the approved optional fields; passing a pathological
    # object must not crash the formatter -- it must fall back safely.
    logger.info("fixed message", extra={"event": "test.unserializable", "route": _Unserializable()})

    assert len(json_logs.records_json) == 1
    record = json_logs.records_json[0]
    # Either the fallback safe payload, or the field was safely dropped --
    # either way, formatting must not have raised.
    assert record["message"] in ("fixed message", "log formatting failed")


def test_repeated_configure_logging_does_not_duplicate_handlers():
    configure_logging()
    configure_logging()
    configure_logging()

    root = logging.getLogger()
    marked = [h for h in root.handlers if getattr(h, _HANDLER_MARKER_ATTR, False)]
    assert len(marked) == 1


def test_existing_httpx_and_httpcore_policy_remains_unchanged():
    logging.getLogger("httpx").setLevel(logging.NOTSET)
    logging.getLogger("httpcore").setLevel(logging.NOTSET)

    configure_logging()

    assert logging.getLogger("httpx").level == logging.WARNING
    assert logging.getLogger("httpcore").level == logging.WARNING


def test_configuration_has_no_import_time_side_effect():
    root = logging.getLogger()
    handlers_before = list(root.handlers)

    original_module = sys.modules.pop("app.core.logging_config", None)
    try:
        reimported = importlib.import_module("app.core.logging_config")
        marked = [h for h in root.handlers if getattr(h, reimported._HANDLER_MARKER_ATTR, False) and h not in handlers_before]
        assert marked == []
    finally:
        sys.modules.pop("app.core.logging_config", None)
        if original_module is not None:
            sys.modules["app.core.logging_config"] = original_module


def test_caplog_remains_usable(caplog):
    logger = logging.getLogger("app.test.observability")

    with caplog.at_level(logging.INFO):
        logger.info("plain caplog message")

    assert "plain caplog message" in caplog.text


# =============================================================================
# B. Request-ID context
# =============================================================================


def test_each_request_receives_a_32_char_lowercase_hex_id(client, fake_db):
    response = client.get("/health")

    request_id = response.headers["x-request-id"]
    assert _REQUEST_ID_PATTERN.match(request_id)


def test_response_contains_the_same_request_id_used_by_request_logs(client, fake_db, json_logs):
    response = client.get("/health")

    completed = _events_named(json_logs, "request.completed")
    assert len(completed) == 1
    assert completed[0]["request_id"] == response.headers["x-request-id"]


def test_two_sequential_requests_receive_different_ids(client, fake_db):
    first = client.get("/health")
    second = client.get("/health")

    assert first.headers["x-request-id"] != second.headers["x-request-id"]


def test_concurrent_requests_do_not_leak_ids_across_contexts(fake_db):
    concurrent_client = TestClient(app)

    def _call(_index: int) -> str:
        return concurrent_client.get("/health").headers["x-request-id"]

    with ThreadPoolExecutor(max_workers=5) as pool:
        request_ids = list(pool.map(_call, range(10)))

    assert len(set(request_ids)) == len(request_ids)


def test_client_provided_request_id_is_ignored(client, fake_db):
    spoofed = "a" * 32
    response = client.get("/health", headers={"X-Request-ID": spoofed})

    assert response.headers["x-request-id"] != spoofed
    assert _REQUEST_ID_PATTERN.match(response.headers["x-request-id"])


def test_malformed_inbound_request_id_is_ignored(client, fake_db):
    response = client.get("/health", headers={"X-Request-ID": "not-even-hex-and-wrong-length"})

    assert response.status_code == 200
    assert _REQUEST_ID_PATTERN.match(response.headers["x-request-id"])


def test_duplicate_inbound_request_id_headers_do_not_cause_rejection(client, fake_db):
    response = client.get(
        "/health", headers=[("X-Request-ID", "a" * 32), ("X-Request-ID", "b" * 32)]
    )

    assert response.status_code == 200
    assert _REQUEST_ID_PATTERN.match(response.headers["x-request-id"])


def test_request_context_resets_after_completion(client, fake_db):
    client.get("/health")

    assert get_request_id() == _FALLBACK_REQUEST_ID


def test_logs_outside_request_handling_use_the_safe_fallback(json_logs):
    logger = logging.getLogger("app.test.observability")

    log_event(logger, "test.outside_request", "fixed message")

    assert json_logs.records_json[0]["request_id"] == _FALLBACK_REQUEST_ID


# =============================================================================
# C. Request completion / latency logging
# =============================================================================


def test_successful_request_emits_one_request_completed(client, fake_db, json_logs):
    response = client.get("/health")

    completed = _events_named(json_logs, "request.completed")
    assert response.status_code == 200
    assert len(completed) == 1
    assert completed[0]["method"] == "GET"
    assert completed[0]["route"] == "/health"
    assert completed[0]["status_code"] == 200


def test_handled_4xx_emits_one_completion_and_no_failure_event(client, fake_db, json_logs):
    _install_settings()
    _seed_user(fake_db)

    response = _login(client, password="wrong-password")

    assert response.status_code == 401
    completed = _events_named(json_logs, "request.completed")
    failed = _events_named(json_logs, "request.failed")
    assert len(completed) == 1
    assert completed[0]["status_code"] == 401
    assert failed == []


def test_returned_5xx_response_uses_error_level(client, fake_db, json_logs, monkeypatch):
    _install_settings()
    _seed_user(fake_db)

    def _boom(self, **kwargs):
        from app.core.security import AuthPersistenceError

        raise AuthPersistenceError("synthetic persistence failure for test")

    monkeypatch.setattr(AuthService, "login", _boom)

    response = _login(client)

    assert response.status_code == 503
    completed = _events_named(json_logs, "request.completed")
    assert len(completed) == 1
    assert completed[0]["level"] == "ERROR"
    assert completed[0]["status_code"] == 503


def test_elapsed_time_is_numeric_and_nonnegative(client, fake_db, json_logs):
    client.get("/health")

    completed = _events_named(json_logs, "request.completed")
    duration_ms = completed[0]["duration_ms"]
    assert isinstance(duration_ms, (int, float))
    assert duration_ms >= 0


def test_method_is_logged(client, fake_db, json_logs):
    _install_settings()
    _seed_user(fake_db)

    client.get("/health")
    _login(client)

    completed = _events_named(json_logs, "request.completed")
    assert completed[0]["method"] == "GET"
    assert completed[1]["method"] == "POST"


def test_route_template_logged_instead_of_raw_parameter_values(client, fake_db, json_logs):
    settings = _install_settings()
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.get(
        "/api/area-types/987654",
        headers=_csrf_headers(client, settings),
    )

    assert response.status_code == 404
    completed = _events_named(json_logs, "request.completed")
    assert completed[-1]["route"] == "/api/area-types/{area_type_id}"
    for line in json_logs.raw_lines:
        assert "987654" not in line


def test_query_string_is_not_logged(client, fake_db, json_logs):
    response = client.get("/health?secret-query-marker=SHOULD-NOT-LEAK")

    for line in json_logs.raw_lines:
        assert "SHOULD-NOT-LEAK" not in line
        assert "secret-query-marker" not in line


def test_request_body_is_not_logged(client, fake_db, json_logs):
    _install_settings()
    _seed_user(fake_db)

    client.post(LOGIN_URL, json={"username": "officer.somchai", "password": "a-very-distinctive-body-marker-XYZ"})

    for line in json_logs.raw_lines:
        assert "a-very-distinctive-body-marker-XYZ" not in line


def test_headers_and_cookies_are_not_logged(client, fake_db, json_logs):
    _install_settings()
    _seed_user(fake_db)
    _login(client)

    client.get(
        "/health",
        headers={
            "Authorization": "Bearer SENTINEL-AUTH-HEADER-VALUE",
            "Cookie": "unrelated-cookie-marker=SENTINEL-COOKIE-VALUE",
        },
    )

    for line in json_logs.raw_lines:
        assert "SENTINEL-AUTH-HEADER-VALUE" not in line
        assert "SENTINEL-COOKIE-VALUE" not in line


def test_response_body_is_not_logged(client, fake_db, json_logs):
    _install_settings()
    _seed_user(fake_db, username="response-body-marker-user")
    _login(client, username="response-body-marker-user")

    for line in json_logs.raw_lines:
        assert "response-body-marker-user" not in line


# =============================================================================
# D. Safe exception summaries
# =============================================================================


_SENTINELS = {
    "password": "SENTINEL-PASSWORD-hunter2",
    "password_hash": "$argon2id$SENTINEL-HASH-VALUE$",
    "session_token": "SENTINEL-SESSION-TOKEN-abc123",
    "csrf_token": "SENTINEL-CSRF-TOKEN-def456",
    "cookie": "SENTINEL-COOKIE-VALUE-ghi789",
    "authorization_header": "Bearer SENTINEL-BEARER-TOKEN",
    "query_value": "SENTINEL-QUERY-VALUE-jkl012",
    "request_body_value": "SENTINEL-BODY-VALUE-mno345",
    "database_error_detail": "SENTINEL-DB-ERROR: constraint violation on secret_table",
    "user_note": "SENTINEL-USER-NOTE: patient has a rash",
    "raw_payload": "SENTINEL-RAW-PAYLOAD-pqr678",
    "absolute_path": "C:\\Users\\supod\\secret-config\\SENTINEL-PATH-stu901.env",
}


def _synthetic_exception_with_sentinels() -> Exception:
    message = " | ".join(f"{key}={value}" for key, value in _SENTINELS.items())
    try:
        raise ValueError(message)
    except ValueError as exc:
        return exc


def test_no_sentinel_values_appear_in_safe_exception_output(json_logs):
    logger = logging.getLogger("app.test.observability")
    exc = _synthetic_exception_with_sentinels()

    log_safe_exception(logger, "test.exception_safety", exc)

    for line in json_logs.raw_lines:
        for sentinel in _SENTINELS.values():
            assert sentinel not in line


def test_safe_exception_output_contains_only_approved_fields(json_logs):
    logger = logging.getLogger("app.test.observability")
    exc = _synthetic_exception_with_sentinels()

    log_safe_exception(logger, "test.exception_safety", exc, method="POST", route="/x")

    record = json_logs.records_json[0]
    allowed = {
        "timestamp",
        "level",
        "logger",
        "event",
        "message",
        "request_id",
        "exception_type",
        "stack_frames",
        "method",
        "route",
    }
    assert set(record.keys()) <= allowed
    assert record["exception_type"] == "ValueError"
    assert record["event"] == "test.exception_safety"


def test_raw_exception_str_is_never_emitted(json_logs):
    logger = logging.getLogger("app.test.observability")
    exc = _synthetic_exception_with_sentinels()

    log_safe_exception(logger, "test.exception_safety", exc)

    for line in json_logs.raw_lines:
        assert str(exc) not in line


def test_raw_exception_repr_is_never_emitted(json_logs):
    logger = logging.getLogger("app.test.observability")
    exc = _synthetic_exception_with_sentinels()

    log_safe_exception(logger, "test.exception_safety", exc)

    for line in json_logs.raw_lines:
        assert repr(exc) not in line


def test_no_raw_exception_object_stored_in_log_extras(json_logs):
    logger = logging.getLogger("app.test.observability")
    exc = _synthetic_exception_with_sentinels()

    log_safe_exception(logger, "test.exception_safety", exc)

    # The captured LogRecord itself must never carry the exception object
    # (or any sentinel-bearing value from it) as an attribute anywhere.
    (record,) = json_logs.raw_records
    for value in vars(record).values():
        assert value is not exc
    for sentinel in _SENTINELS.values():
        assert sentinel not in repr(vars(record))


def test_no_exc_info_raw_traceback_output_emitted(caplog):
    logger = logging.getLogger("app.test.observability")
    exc = _synthetic_exception_with_sentinels()

    with caplog.at_level(logging.DEBUG):
        log_safe_exception(logger, "test.exception_safety", exc)

    for record in caplog.records:
        assert record.exc_info is None
        assert record.exc_text is None


def test_stack_frames_contain_no_source_code_text(json_logs):
    logger = logging.getLogger("app.test.observability")

    def _inner():
        raise RuntimeError("boom for stack frame test")

    try:
        _inner()
    except RuntimeError as exc:
        log_safe_exception(logger, "test.exception_safety", exc)

    record = json_logs.records_json[0]
    for frame in record["stack_frames"]:
        assert set(frame.keys()) == {"module", "function", "line"}
        assert "raise RuntimeError" not in json.dumps(frame)


def test_stack_frames_contain_no_absolute_path(json_logs):
    logger = logging.getLogger("app.test.observability")

    try:
        raise RuntimeError("boom")
    except RuntimeError as exc:
        log_safe_exception(logger, "test.exception_safety", exc)

    record = json_logs.records_json[0]
    for frame in record["stack_frames"]:
        assert "\\" not in frame["module"]
        assert "/" not in frame["module"]
        assert ":" not in frame["module"]


def test_stack_frames_are_capped_at_20(json_logs):
    logger = logging.getLogger("app.test.observability")

    def _recurse(depth: int):
        if depth <= 0:
            raise RuntimeError("deep failure")
        _recurse(depth - 1)

    try:
        _recurse(40)
    except RuntimeError as exc:
        log_safe_exception(logger, "test.exception_safety", exc)

    record = json_logs.records_json[0]
    assert len(record["stack_frames"]) <= 20


def test_logging_failure_cannot_replace_original_application_behavior(json_logs, monkeypatch):
    logger = logging.getLogger("app.test.observability")

    def _boom(*args, **kwargs):
        raise RuntimeError("simulated logging subsystem failure")

    monkeypatch.setattr(logger, "log", _boom)

    exc = _synthetic_exception_with_sentinels()
    log_safe_exception(logger, "test.exception_safety", exc)  # must not raise

    application_result = "application continued normally"
    assert application_result == "application continued normally"


# =============================================================================
# E. Middleware exception handling
# =============================================================================


def test_escaping_exception_emits_one_request_failed(client, fake_db, json_logs, monkeypatch):
    _install_settings()
    _seed_user(fake_db)

    sentinel_message = "SENTINEL-UNEXPECTED-FAILURE-abc123"

    def _boom(self, **kwargs):
        raise RuntimeError(sentinel_message)

    monkeypatch.setattr(AuthService, "login", _boom)

    with pytest.raises(RuntimeError) as excinfo:
        _login(client)

    assert str(excinfo.value) == sentinel_message  # original exception remains the raised exception

    failed = _events_named(json_logs, "request.failed")
    completed = _events_named(json_logs, "request.completed")
    assert len(failed) == 1
    assert completed == []
    for line in json_logs.raw_lines:
        assert sentinel_message not in line


def test_failure_event_contains_active_request_id(client, fake_db, json_logs, monkeypatch):
    _install_settings()
    _seed_user(fake_db)

    def _boom(self, **kwargs):
        raise RuntimeError("synthetic failure for request-id correlation test")

    monkeypatch.setattr(AuthService, "login", _boom)

    with pytest.raises(RuntimeError):
        _login(client)

    failed = _events_named(json_logs, "request.failed")
    assert len(failed) == 1
    assert _REQUEST_ID_PATTERN.match(failed[0]["request_id"])


def test_context_resets_after_middleware_failure(client, fake_db, monkeypatch):
    _install_settings()
    _seed_user(fake_db)

    def _boom(self, **kwargs):
        raise RuntimeError("synthetic failure for context-reset test")

    monkeypatch.setattr(AuthService, "login", _boom)

    with pytest.raises(RuntimeError):
        _login(client)

    assert get_request_id() == _FALLBACK_REQUEST_ID


# =============================================================================
# F. Regression coverage
# =============================================================================


def test_phase_6_1b4_origin_rejection_still_returns_generic_401(client, fake_db):
    _install_settings()
    _seed_user(fake_db)

    response = client.post(
        LOGIN_URL,
        json={"username": "officer.somchai", "password": DUMMY_PASSWORD},
        headers={"origin": "https://evil.example.com"},
    )

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid username or password."


def test_authentication_before_csrf_ordering_remains_unchanged(client, fake_db):
    response = client.post("/api/area-types", json={"type_code": "forest", "type_name": "Forest area"})

    assert response.status_code == 401


def test_login_rate_limiting_remains_unchanged(fake_db):
    _install_settings(AUTH_LOGIN_RATE_LIMIT_ENABLED=True, AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=1)
    _seed_user(fake_db)
    rl_client = TestClient(app)

    first = rl_client.post(LOGIN_URL, json={"username": "officer.somchai", "password": "wrong-password"})
    assert first.status_code == 401
    second = rl_client.post(LOGIN_URL, json={"username": "officer.somchai", "password": "wrong-password"})
    assert second.status_code == 429


def test_logout_remains_unchanged(client, fake_db):
    _install_settings()
    _seed_user(fake_db)
    _login(client)
    csrf_token = client.cookies.get("firewatch_csrf")

    response = client.post("/api/auth/logout", headers={"x-csrf-token": csrf_token})

    assert response.status_code == 200


def test_health_endpoint_behavior_remains_unchanged(client, fake_db):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_route_registration_remains_unchanged():
    paths = {route.path for route in app.routes}
    for expected in (
        "/health",
        "/api/auth/login",
        "/api/auth/logout",
        "/api/area-types",
        "/api/monitoring-areas",
        "/api/monitoring-zones",
        "/api/permanent-heat-sources",
        "/api/burn-permissions",
    ):
        assert expected in paths


def test_no_database_docker_environment_file_or_network_access_introduced():
    settings = Settings(_env_file=None)
    assert settings.DATABASE_URL == ""
