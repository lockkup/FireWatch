from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import DateTime, Integer

from app.core.database import get_db
from app.core.security import hash_password, now_naive_utc
from app.main import app
from app.models.alert_generation_worker_status import AlertGenerationWorkerStatus
from app.models.fire_alert import FireAlert
from app.models.fire_alert_user_state import FireAlertUserState
from app.models.provider_sync_status import ProviderSyncStatus
from app.models.risk_evaluation_worker_status import RiskEvaluationWorkerStatus
from app.models.user import AppUser
from app.models.user_session import UserSession

# ---- HTTP contract tests only, via FastAPI's in-process TestClient (no
# real network socket) against the real, unmodified production app
# (app.main.app). get_db is overridden with an in-memory FakeSession
# double -- no real engine, no SQLite, no MySQL, no Docker. Mirrors the
# established convention in tests/test_fire_alert_notification_endpoints.py.

DUMMY_PASSWORD = "correct-horse-battery-staple-12"


def _criterion_matches(row, criterion) -> bool:
    from sqlalchemy.sql.elements import False_, True_

    column_key = criterion.left.key
    value = getattr(row, column_key)
    operator_name = criterion.operator.__name__
    if operator_name == "is_":
        if isinstance(criterion.right, True_):
            return value is True
        if isinstance(criterion.right, False_):
            return value is False
        return value is None
    if operator_name == "eq":
        return value == criterion.right.value
    if operator_name == "ne":
        return value != criterion.right.value
    if operator_name == "gt":
        return value > criterion.right.value
    if operator_name == "in_op":
        return value in criterion.right.value
    raise NotImplementedError(f"FakeSession does not support operator {operator_name!r}")


class _FakeResult:
    def __init__(self, rows: list[tuple]) -> None:
        self._rows = rows

    def all(self) -> list[tuple]:
        return self._rows


class _NoOpNestedTransaction:
    def __enter__(self) -> "_NoOpNestedTransaction":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


class FakeSession:
    def __init__(self) -> None:
        self._pending: list = []
        self._users: dict[int, AppUser] = {}
        self._sessions: dict[int, UserSession] = {}
        self._alerts: dict[int, FireAlert] = {}
        self._states: dict[int, FireAlertUserState] = {}
        self._providers: dict[str, ProviderSyncStatus] = {}
        self._risk_worker: RiskEvaluationWorkerStatus | None = None
        self._alert_worker: AlertGenerationWorkerStatus | None = None
        self._next_user_id = 1
        self._next_session_id = 1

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
            elif isinstance(obj, FireAlertUserState):
                self._states[obj.user_id] = obj
            self._pending.remove(obj)

    def begin_nested(self) -> _NoOpNestedTransaction:
        return _NoOpNestedTransaction()

    def scalar(self, stmt):
        entity = stmt.column_descriptions[0].get("entity")
        name = stmt.column_descriptions[0]["name"]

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
        if entity is FireAlertUserState:
            where = stmt.whereclause
            value = where.right.value
            return self._states.get(value)
        if entity is RiskEvaluationWorkerStatus:
            return self._risk_worker
        if entity is AlertGenerationWorkerStatus:
            return self._alert_worker

        # FireAlert-backed statement -- plain entity fetch or a
        # COUNT/MAX aggregate (Phase 4B notification-summary style).
        candidates = list(self._alerts.values())
        for criterion in stmt._where_criteria:
            candidates = [row for row in candidates if _criterion_matches(row, criterion)]
        if name == "count":
            return len(candidates)
        if name == "max":
            if not candidates:
                return None
            desc_type = stmt.column_descriptions[0]["type"]
            if isinstance(desc_type, Integer):
                return max(row.alert_id for row in candidates)
            if isinstance(desc_type, DateTime):
                return max(row.updated_at for row in candidates)
        return candidates[0] if candidates else None

    def scalars(self, stmt):
        entity = stmt.column_descriptions[0].get("entity")
        if entity is ProviderSyncStatus:
            return iter(sorted(self._providers.values(), key=lambda row: row.provider))

        candidates = list(self._alerts.values())
        for criterion in stmt._where_criteria:
            candidates = [row for row in candidates if _criterion_matches(row, criterion)]
        ordered = sorted(candidates, key=lambda row: (row.created_at, row.alert_id), reverse=True)
        limit = stmt._limit_clause.value if stmt._limit_clause is not None else None
        window = ordered if limit is None else ordered[:limit]
        return iter(window)

    def execute(self, stmt):
        candidates = list(self._alerts.values())
        for criterion in stmt._where_criteria:
            candidates = [row for row in candidates if _criterion_matches(row, criterion)]
        group_column = list(stmt.selected_columns)[0]
        group_key = group_column.key
        groups: dict[str, int] = {}
        for row in candidates:
            value = getattr(row, group_key)
            groups[value] = groups.get(value, 0) + 1
        return _FakeResult(list(groups.items()))

    def commit(self) -> None:
        pass

    def rollback(self) -> None:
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


def _seed_alert(fake_db: FakeSession, **overrides) -> FireAlert:
    defaults = dict(
        alert_id=len(fake_db._alerts) + 1,
        risk_evaluation_id=len(fake_db._alerts) + 1,
        hotspot_id=1,
        monitoring_area_id=1,
        zone_id=1,
        alert_type="fire_risk",
        severity="high",
        risk_score=80,
        alert_status="open",
        generation_policy_version="phase3c-v1",
        created_at=datetime(2026, 7, 29, 8, 0, 0),
        updated_at=datetime(2026, 7, 29, 8, 0, 0),
        acknowledged_at=None,
        acknowledged_by=None,
        resolved_at=None,
        resolved_by=None,
    )
    defaults.update(overrides)
    alert = FireAlert(**defaults)
    fake_db._alerts[alert.alert_id] = alert
    return alert


def _login(client: TestClient, username: str = "officer.somchai") -> None:
    response = client.post("/api/auth/login", json={"username": username, "password": DUMMY_PASSWORD})
    assert response.status_code == 200


# ---- authentication / RBAC --------------------------------------------------


def test_requires_authentication(client, fake_db):
    assert client.get("/api/operations/dashboard").status_code == 401


@pytest.mark.parametrize("role", ["admin", "operator", "field_officer", "viewer"])
def test_every_role_receives_200(client, fake_db, role):
    _seed_user(fake_db, role=role)
    _login(client)
    assert client.get("/api/operations/dashboard").status_code == 200


def test_no_csrf_header_required_for_get(client, fake_db):
    _seed_user(fake_db, role="viewer")
    _login(client)
    # Deliberately no X-CSRF-Token header.
    assert client.get("/api/operations/dashboard").status_code == 200


# ---- response shape and semantics -------------------------------------------


def test_response_has_exactly_the_documented_top_level_fields(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    body = client.get("/api/operations/dashboard").json()
    assert set(body.keys()) == {
        "generated_at_utc",
        "alert_summary",
        "active_alerts_by_severity",
        "alerts_by_status",
        "recent_alerts",
        "provider_sync_statuses",
        "risk_evaluation_worker_status",
        "alert_generation_worker_status",
    }


def test_alert_summary_uses_the_authenticated_users_own_cursor(client, fake_db):
    _seed_user(fake_db, username="user.one", role="admin")
    _seed_alert(fake_db, alert_id=1, risk_evaluation_id=1)
    _login(client, username="user.one")
    client.post("/api/fire-alerts/seen", json={"through_alert_id": 1}, headers=_csrf_headers(client))

    _seed_user(fake_db, username="user.two", role="admin")
    _login(client, username="user.two")
    body = client.get("/api/operations/dashboard").json()
    # user.two never marked anything seen -- their own null cursor, not
    # user.one's, is what comes back.
    assert body["alert_summary"]["last_seen_alert_id"] is None


def _csrf_headers(client: TestClient) -> dict:
    from app.core.config import get_settings

    settings = get_settings()
    csrf_cookie_value = client.cookies.get(settings.AUTH_CSRF_COOKIE_NAME)
    return {"x-csrf-token": csrf_cookie_value} if csrf_cookie_value else {}


def test_exact_active_open_critical_unseen_counts(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db, alert_id=1, alert_status="open", severity="high")
    _seed_alert(fake_db, alert_id=2, alert_status="open", severity="critical")
    _seed_alert(fake_db, alert_id=3, alert_status="acknowledged", severity="critical")
    _seed_alert(fake_db, alert_id=4, alert_status="resolved", severity="high")
    _login(client)

    body = client.get("/api/operations/dashboard").json()
    summary = body["alert_summary"]
    assert summary["active_count"] == 3
    assert summary["open_count"] == 2
    assert summary["critical_open_count"] == 1
    assert summary["unseen_count"] == 3  # every unresolved alert, no cursor yet


def test_exact_severity_buckets(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db, alert_id=1, alert_status="open", severity="high")
    _seed_alert(fake_db, alert_id=2, alert_status="acknowledged", severity="critical")
    _seed_alert(fake_db, alert_id=3, alert_status="resolved", severity="critical")
    _login(client)

    body = client.get("/api/operations/dashboard").json()
    assert body["active_alerts_by_severity"] == {
        "low": 0,
        "watch": 0,
        "medium": 0,
        "high": 1,
        "critical": 1,
    }


def test_resolved_alerts_excluded_from_active_severity_counts(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db, alert_id=1, alert_status="resolved", severity="critical")
    _login(client)

    body = client.get("/api/operations/dashboard").json()
    assert body["active_alerts_by_severity"]["critical"] == 0


def test_exact_status_buckets(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db, alert_id=1, alert_status="open")
    _seed_alert(fake_db, alert_id=2, alert_status="acknowledged")
    _seed_alert(fake_db, alert_id=3, alert_status="resolved")
    _seed_alert(fake_db, alert_id=4, alert_status="resolved")
    _login(client)

    body = client.get("/api/operations/dashboard").json()
    assert body["alerts_by_status"] == {"open": 1, "acknowledged": 1, "resolved": 2}


def test_recent_alerts_limited_to_five(client, fake_db):
    _seed_user(fake_db, role="admin")
    for i in range(1, 8):
        _seed_alert(
            fake_db, alert_id=i, risk_evaluation_id=i, created_at=datetime(2026, 7, 29, 8, i, 0)
        )
    _login(client)

    body = client.get("/api/operations/dashboard").json()
    assert len(body["recent_alerts"]) == 5


def test_recent_alerts_ordered_created_at_desc_alert_id_desc(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db, alert_id=1, risk_evaluation_id=1, created_at=datetime(2026, 7, 29, 8, 0, 0))
    _seed_alert(fake_db, alert_id=2, risk_evaluation_id=2, created_at=datetime(2026, 7, 29, 9, 0, 0))
    _seed_alert(fake_db, alert_id=3, risk_evaluation_id=3, created_at=datetime(2026, 7, 29, 9, 0, 0))
    _login(client)

    body = client.get("/api/operations/dashboard").json()
    ids = [item["alert_id"] for item in body["recent_alerts"]]
    assert ids == [3, 2, 1]


def test_recent_alerts_empty_when_no_alerts(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    body = client.get("/api/operations/dashboard").json()
    assert body["recent_alerts"] == []


def test_recent_alert_uses_safe_fire_alert_response_fields_only(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db, alert_id=1, risk_evaluation_id=1)
    _login(client)
    body = client.get("/api/operations/dashboard").json()
    item = body["recent_alerts"][0]
    assert set(item.keys()) == {
        "alert_id",
        "risk_evaluation_id",
        "hotspot_id",
        "monitoring_area_id",
        "zone_id",
        "alert_type",
        "severity",
        "risk_score",
        "alert_status",
        "generation_policy_version",
        "created_at",
        "updated_at",
        "acknowledged_at",
        "acknowledged_by",
        "resolved_at",
        "resolved_by",
    }


# ---- worker status: missing/present -----------------------------------------


def test_missing_worker_status_rows_are_null(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    body = client.get("/api/operations/dashboard").json()
    assert body["risk_evaluation_worker_status"] is None
    assert body["alert_generation_worker_status"] is None


def test_present_risk_evaluation_worker_status_fields(client, fake_db):
    _seed_user(fake_db, role="admin")
    fake_db._risk_worker = RiskEvaluationWorkerStatus(
        worker_name="risk_evaluation",
        is_enabled=True,
        is_running=False,
        last_status="success",
        consecutive_failures=0,
    )
    _login(client)
    body = client.get("/api/operations/dashboard").json()
    row = body["risk_evaluation_worker_status"]
    assert row["worker_name"] == "risk_evaluation"
    assert row["last_status"] == "success"
    assert row["needs_attention"] is False


def test_present_alert_generation_worker_status_needs_attention_on_failure(client, fake_db):
    _seed_user(fake_db, role="admin")
    fake_db._alert_worker = AlertGenerationWorkerStatus(
        worker_name="alert_generation",
        is_enabled=True,
        is_running=False,
        last_status="failed",
        consecutive_failures=3,
    )
    _login(client)
    body = client.get("/api/operations/dashboard").json()
    row = body["alert_generation_worker_status"]
    assert row["needs_attention"] is True
    assert row["consecutive_failures"] == 3


# ---- provider sync statuses --------------------------------------------------


def test_multiple_provider_sync_status_rows_ordered_deterministically(client, fake_db):
    _seed_user(fake_db, role="admin")
    fake_db._providers["ZZZ_PROVIDER"] = ProviderSyncStatus(
        provider="ZZZ_PROVIDER", is_enabled=True, is_running=False, last_status="success", consecutive_failures=0
    )
    fake_db._providers["NASA_FIRMS"] = ProviderSyncStatus(
        provider="NASA_FIRMS", is_enabled=True, is_running=False, last_status="success", consecutive_failures=0
    )
    _login(client)
    body = client.get("/api/operations/dashboard").json()
    providers = [row["provider"] for row in body["provider_sync_statuses"]]
    assert providers == ["NASA_FIRMS", "ZZZ_PROVIDER"]


def test_provider_needs_attention_when_consecutive_failures_positive(client, fake_db):
    _seed_user(fake_db, role="admin")
    fake_db._providers["NASA_FIRMS"] = ProviderSyncStatus(
        provider="NASA_FIRMS", is_enabled=True, is_running=False, last_status="success", consecutive_failures=2
    )
    _login(client)
    body = client.get("/api/operations/dashboard").json()
    assert body["provider_sync_statuses"][0]["needs_attention"] is True


# ---- safety: never leaks secrets/ORM/exceptions -----------------------------


def test_response_never_contains_forbidden_fields(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db, alert_id=1, risk_evaluation_id=1)
    fake_db._risk_worker = RiskEvaluationWorkerStatus(
        worker_name="risk_evaluation", is_enabled=True, is_running=False, last_status="success", consecutive_failures=0
    )
    _login(client)
    response = client.get("/api/operations/dashboard")
    body_text = response.text
    for forbidden in (
        "DATABASE_URL",
        "FIRMS_MAP_KEY",
        "password",
        "secret",
        "Traceback",
        "mysql+pymysql",
        "<app.models",
    ):
        assert forbidden not in body_text


# ---- route registration ------------------------------------------------------


def test_route_registered_exactly_once():
    matching = [route for route in app.routes if getattr(route, "path", None) == "/api/operations/dashboard"]
    assert len(matching) == 1


def test_no_other_operations_routes_exist():
    # Phase 4E adds GET /api/operations/map to this same router -- see
    # tests/test_operational_map_endpoints.py's own
    # test_no_other_operations_routes_exist_besides_dashboard_and_map for
    # the up-to-date, exhaustive version of this assertion.
    all_operations_routes = [
        (getattr(route, "path", ""), tuple(sorted(getattr(route, "methods", set()) - {"HEAD"})))
        for route in app.routes
        if "operations" in getattr(route, "path", "")
    ]
    assert all_operations_routes == [
        ("/api/operations/dashboard", ("GET",)),
        ("/api/operations/map", ("GET",)),
    ]
