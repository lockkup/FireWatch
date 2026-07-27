from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import DateTime, Integer
from sqlalchemy.exc import OperationalError

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import hash_password, now_naive_utc
from app.main import app
from app.models.audit_log import AuditLog
from app.models.fire_alert import FireAlert
from app.models.fire_alert_user_state import FireAlertUserState
from app.models.user import AppUser
from app.models.user_session import UserSession

# ---- HTTP contract tests only, via FastAPI's in-process TestClient (no
# real network socket) against the real, unmodified production app
# (app.main.app). get_db is overridden with an in-memory FakeSession
# double -- no real engine, no SQLite, no MySQL, no Docker. Mirrors the
# established convention in tests/test_fire_alert_endpoints.py.

DUMMY_PASSWORD = "correct-horse-battery-staple-12"
_CSRF_HEADER_NAME = "x-csrf-token"


class _NoOpNestedTransaction:
    def __enter__(self) -> "_NoOpNestedTransaction":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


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


class FakeSession:
    def __init__(self) -> None:
        self.commit_count = 0
        self.rollback_count = 0
        self._pending: list = []
        self._users: dict[int, AppUser] = {}
        self._sessions: dict[int, UserSession] = {}
        self._audit_logs: dict[int, AuditLog] = {}
        self._alerts: dict[int, FireAlert] = {}
        self._states: dict[int, FireAlertUserState] = {}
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

        # FireAlert-backed statement (plain entity fetch or a COUNT/MAX
        # aggregate -- see tests/test_fire_alert_repository_notifications.py
        # for the identical dispatch-by-column-description convention).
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
        candidates = list(self._alerts.values())
        for criterion in stmt._where_criteria:
            candidates = [row for row in candidates if _criterion_matches(row, criterion)]
        ordered = sorted(candidates, key=lambda row: row.alert_id)
        limit = stmt._limit_clause.value if stmt._limit_clause is not None else None
        window = ordered if limit is None else ordered[:limit]
        return iter(window)

    def begin_nested(self) -> _NoOpNestedTransaction:
        return _NoOpNestedTransaction()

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
        created_at=datetime(2026, 7, 28, 8, 0, 0),
        updated_at=datetime(2026, 7, 28, 8, 0, 0),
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


def _csrf_headers(client: TestClient) -> dict:
    settings = get_settings()
    csrf_cookie_value = client.cookies.get(settings.AUTH_CSRF_COOKIE_NAME)
    return {_CSRF_HEADER_NAME: csrf_cookie_value} if csrf_cookie_value else {}


# ---- authentication ---------------------------------------------------


def test_summary_requires_authentication(client, fake_db):
    assert client.get("/api/fire-alerts/summary").status_code == 401


def test_updates_requires_authentication(client, fake_db):
    assert client.get("/api/fire-alerts/updates").status_code == 401


def test_seen_requires_authentication(client, fake_db):
    response = client.post("/api/fire-alerts/seen", json={"through_alert_id": 1})
    assert response.status_code == 401


# ---- RBAC: every role allowed for all three endpoints -------------------


@pytest.mark.parametrize("role", ["admin", "operator", "field_officer", "viewer"])
def test_every_role_can_read_summary(client, fake_db, role):
    _seed_user(fake_db, role=role)
    _login(client)
    assert client.get("/api/fire-alerts/summary").status_code == 200


@pytest.mark.parametrize("role", ["admin", "operator", "field_officer", "viewer"])
def test_every_role_can_read_updates(client, fake_db, role):
    _seed_user(fake_db, role=role)
    _login(client)
    assert client.get("/api/fire-alerts/updates").status_code == 200


@pytest.mark.parametrize("role", ["admin", "operator", "field_officer", "viewer"])
def test_every_role_can_mark_seen(client, fake_db, role):
    _seed_user(fake_db, role=role)
    _seed_alert(fake_db)
    _login(client)
    response = client.post(
        "/api/fire-alerts/seen", json={"through_alert_id": 1}, headers=_csrf_headers(client)
    )
    assert response.status_code == 200


# ---- CSRF: required only for the seen mutation ---------------------------


def test_summary_does_not_require_csrf_header(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    assert client.get("/api/fire-alerts/summary").status_code == 200


def test_updates_does_not_require_csrf_header(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    assert client.get("/api/fire-alerts/updates").status_code == 200


def test_seen_requires_csrf_header(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _login(client)
    response = client.post("/api/fire-alerts/seen", json={"through_alert_id": 1})
    assert response.status_code == 403


# ---- summary response shape/semantics ------------------------------------


def test_summary_response_has_exactly_the_documented_fields(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db, alert_status="open", severity="critical")
    _login(client)
    body = client.get("/api/fire-alerts/summary").json()
    assert set(body.keys()) == {
        "unseen_count",
        "active_count",
        "open_count",
        "critical_open_count",
        "latest_alert_id",
        "last_changed_at",
        "last_seen_alert_id",
    }
    assert body["unseen_count"] == 1
    assert body["critical_open_count"] == 1
    assert body["latest_alert_id"] == 1
    assert body["last_seen_alert_id"] is None


def test_empty_summary_when_no_alerts(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    body = client.get("/api/fire-alerts/summary").json()
    assert body["unseen_count"] == 0
    assert body["latest_alert_id"] is None
    assert body["last_changed_at"] is None


def test_summary_never_exposes_another_users_seen_state(client, fake_db):
    _seed_user(fake_db, username="user.one", role="admin")
    _seed_alert(fake_db)
    _login(client, username="user.one")
    client.post("/api/fire-alerts/seen", json={"through_alert_id": 1}, headers=_csrf_headers(client))

    _seed_user(fake_db, username="user.two", role="admin")
    _login(client, username="user.two")
    body = client.get("/api/fire-alerts/summary").json()
    # user.two has never marked anything seen -- their own cursor, not
    # user.one's, is what comes back.
    assert body["last_seen_alert_id"] is None


# ---- updates response shape/pagination ------------------------------------


def test_updates_response_has_exactly_the_documented_fields(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db, alert_id=1, risk_evaluation_id=1)
    _login(client)
    body = client.get("/api/fire-alerts/updates").json()
    assert set(body.keys()) == {"items", "next_after_alert_id", "has_more"}
    assert len(body["items"]) == 1
    assert body["items"][0]["alert_id"] == 1


def test_updates_ascending_order_and_after_filter(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db, alert_id=1, risk_evaluation_id=1)
    _seed_alert(fake_db, alert_id=2, risk_evaluation_id=2)
    _login(client)
    body = client.get("/api/fire-alerts/updates", params={"after_alert_id": 1}).json()
    assert [item["alert_id"] for item in body["items"]] == [2]


def test_updates_rejects_negative_after_alert_id(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    response = client.get("/api/fire-alerts/updates", params={"after_alert_id": -1})
    assert response.status_code == 422


def test_updates_rejects_limit_above_100(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    response = client.get("/api/fire-alerts/updates", params={"limit": 101})
    assert response.status_code == 422


# ---- seen mutation ----------------------------------------------------


def test_seen_missing_alert_returns_404(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    response = client.post(
        "/api/fire-alerts/seen", json={"through_alert_id": 999}, headers=_csrf_headers(client)
    )
    assert response.status_code == 404


def test_seen_rejects_non_positive_through_alert_id(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    response = client.post(
        "/api/fire-alerts/seen", json={"through_alert_id": 0}, headers=_csrf_headers(client)
    )
    assert response.status_code == 422


def test_seen_updates_summary_and_reduces_unseen_count(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db, alert_id=1, risk_evaluation_id=1)
    _seed_alert(fake_db, alert_id=2, risk_evaluation_id=2)
    _login(client)

    response = client.post(
        "/api/fire-alerts/seen", json={"through_alert_id": 1}, headers=_csrf_headers(client)
    )
    assert response.status_code == 200
    body = response.json()
    assert body["last_seen_alert_id"] == 1
    assert body["unseen_count"] == 1  # only alert_id=2 remains unseen


def test_seen_monotonic_lower_request_does_not_regress_cursor(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db, alert_id=1, risk_evaluation_id=1)
    _seed_alert(fake_db, alert_id=2, risk_evaluation_id=2)
    _login(client)

    client.post("/api/fire-alerts/seen", json={"through_alert_id": 2}, headers=_csrf_headers(client))
    response = client.post(
        "/api/fire-alerts/seen", json={"through_alert_id": 1}, headers=_csrf_headers(client)
    )
    assert response.status_code == 200
    assert response.json()["last_seen_alert_id"] == 2


# ---- exact routes: no create/update/delete alert route added here ---------


def test_no_create_or_delete_alert_route_added():
    routes = [
        (getattr(route, "path", ""), tuple(sorted(getattr(route, "methods", set()) - {"HEAD"})))
        for route in app.routes
        if "fire-alerts" in getattr(route, "path", "")
    ]
    assert ("/api/fire-alerts", ("POST",)) not in routes
    assert ("/api/fire-alerts/{alert_id}", ("DELETE",)) not in routes
    assert ("/api/fire-alerts/{alert_id}", ("PUT",)) not in routes


def test_notification_routes_registered_exactly_once():
    for path in ("/api/fire-alerts/summary", "/api/fire-alerts/updates", "/api/fire-alerts/seen"):
        matching = [route for route in app.routes if getattr(route, "path", None) == path]
        assert len(matching) == 1
