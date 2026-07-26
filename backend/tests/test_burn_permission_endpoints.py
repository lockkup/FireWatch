from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import hash_password, now_naive_utc
from app.main import app
from app.models.audit_log import AuditLog
from app.models.burn_permission import BurnPermission
from app.models.monitoring_zone import MonitoringZone
from app.models.user import AppUser
from app.models.user_session import UserSession

# ---- HTTP contract tests only, via FastAPI's in-process TestClient (no
# real network socket) against the real, unmodified production app
# (app.main.app). get_db is overridden with an in-memory FakeSession
# double -- no real engine, no SQLite, no MySQL, no Docker. Mirrors the
# established convention in tests/test_permanent_heat_source_endpoints.py.

DUMMY_PASSWORD = "correct-horse-battery-staple-12"
_CSRF_HEADER_NAME = "x-csrf-token"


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
    if operator_name == "le":
        return value <= criterion.right.value
    if operator_name == "ge":
        return value >= criterion.right.value
    raise NotImplementedError(f"FakeSession does not support operator {operator_name!r}")


class FakeSession:
    def __init__(self) -> None:
        self.commit_count = 0
        self.rollback_count = 0
        self._pending: list = []
        self._users: dict[int, AppUser] = {}
        self._sessions: dict[int, UserSession] = {}
        self._audit_logs: dict[int, AuditLog] = {}
        self._zones: dict[int, MonitoringZone] = {}
        self._permissions: dict[int, BurnPermission] = {}
        self._next_user_id = 1
        self._next_session_id = 1
        self._next_audit_log_id = 1
        self._next_zone_id = 1
        self._next_permission_id = 1
        self.force_error_on_permission_flush: Exception | None = None

    def add(self, obj) -> None:
        self._pending.append(obj)

    def flush(self) -> None:
        for obj in list(self._pending):
            if isinstance(obj, BurnPermission) and self.force_error_on_permission_flush is not None:
                error = self.force_error_on_permission_flush
                self.force_error_on_permission_flush = None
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
            elif isinstance(obj, MonitoringZone):
                if obj.zone_id is None:
                    obj.zone_id = self._next_zone_id
                    self._next_zone_id += 1
                self._zones[obj.zone_id] = obj
            elif isinstance(obj, BurnPermission):
                if obj.permission_id is None:
                    obj.permission_id = self._next_permission_id
                    self._next_permission_id += 1
                    if obj.permission_status is None:
                        obj.permission_status = "pending"
                    if obj.created_at is None:
                        obj.created_at = now_naive_utc()
                    if obj.updated_at is None:
                        obj.updated_at = now_naive_utc()
                self._permissions[obj.permission_id] = obj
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
        if entity is MonitoringZone:
            where = stmt.whereclause
            column_key = where.left.key
            value = where.right.value
            for zone in self._zones.values():
                if getattr(zone, column_key) == value:
                    return zone
            return None
        if entity is BurnPermission:
            where = stmt.whereclause
            column_key = where.left.key
            value = where.right.value
            for permission in self._permissions.values():
                if getattr(permission, column_key) == value:
                    return permission
            return None
        raise NotImplementedError(f"FakeSession.scalar does not support {entity}")

    def scalars(self, stmt):
        entity = stmt.column_descriptions[0]["entity"]
        assert entity is BurnPermission
        candidates = list(self._permissions.values())
        for criterion in stmt._where_criteria:
            candidates = [row for row in candidates if _criterion_matches(row, criterion)]
        ordered = sorted(candidates, key=lambda row: row.permission_id)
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


def _seed_zone(fake_db: FakeSession, **overrides) -> MonitoringZone:
    defaults = dict(
        monitoring_area_id=1,
        area_type_id=1,
        zone_name="Fictional Zone",
        geometry_type="circle",
        geometry_geojson={"type": "Point", "coordinates": [100.0, 19.0]},
        geometry_version="a" * 64,
        center_latitude=19.0,
        center_longitude=100.0,
        radius_meter=1000.0,
        buffer_meter=None,
        risk_score_adjustment=0,
        priority=0,
        is_active=True,
    )
    defaults.update(overrides)
    zone = MonitoringZone(**defaults)
    fake_db.add(zone)
    fake_db.flush()
    return zone


def _login(client: TestClient, username: str = "officer.somchai") -> None:
    response = client.post("/api/auth/login", json={"username": username, "password": DUMMY_PASSWORD})
    assert response.status_code == 200


def _csrf_headers(client: TestClient) -> dict:
    settings = get_settings()
    csrf_cookie_value = client.cookies.get(settings.AUTH_CSRF_COOKIE_NAME)
    return {_CSRF_HEADER_NAME: csrf_cookie_value} if csrf_cookie_value else {}


_CREATE_PAYLOAD = {
    "zone_id": 1,
    "approval_reference": "FICTIONAL-REF-0001",
    "permission_type": "agricultural",
    "start_datetime": "2026-01-10T06:00:00",
    "end_datetime": "2026-01-10T10:00:00",
    "responsible_name": "Fictional Responsible Person",
}


def _seed_prereqs(fake_db: FakeSession) -> None:
    _seed_zone(fake_db)


def _create_permission(client: TestClient) -> dict:
    return client.post(
        "/api/burn-permissions", json=_CREATE_PAYLOAD, headers=_csrf_headers(client)
    ).json()


# ---- 53. authentication (GET) --------------------------------------------------------


def test_list_requires_authentication(client, fake_db):
    response = client.get("/api/burn-permissions")
    assert response.status_code == 401


# ---- 48-52. RBAC ------------------------------------------------------------------------


def test_admin_is_allowed_to_read(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    assert client.get("/api/burn-permissions").status_code == 200


def test_operator_is_allowed_to_read(client, fake_db):
    _seed_user(fake_db, role="operator")
    _login(client)
    assert client.get("/api/burn-permissions").status_code == 200


def test_field_officer_is_denied_read(client, fake_db):
    _seed_user(fake_db, role="field_officer")
    _login(client)
    assert client.get("/api/burn-permissions").status_code == 403


def test_viewer_is_denied_read(client, fake_db):
    _seed_user(fake_db, role="viewer")
    _login(client)
    assert client.get("/api/burn-permissions").status_code == 403


def test_operator_can_create(client, fake_db):
    _seed_user(fake_db, role="operator")
    _seed_prereqs(fake_db)
    _login(client)
    response = client.post("/api/burn-permissions", json=_CREATE_PAYLOAD, headers=_csrf_headers(client))
    assert response.status_code == 201


def test_operator_can_update_pending(client, fake_db):
    _seed_user(fake_db, role="operator")
    _seed_prereqs(fake_db)
    _login(client)
    created = _create_permission(client)
    response = client.put(
        f"/api/burn-permissions/{created['permission_id']}",
        json={"responsible_name": "New Name"},
        headers=_csrf_headers(client),
    )
    assert response.status_code == 200


def test_operator_can_cancel_pending(client, fake_db):
    _seed_user(fake_db, role="operator")
    _seed_prereqs(fake_db)
    _login(client)
    created = _create_permission(client)
    response = client.post(
        f"/api/burn-permissions/{created['permission_id']}/cancel", headers=_csrf_headers(client)
    )
    assert response.status_code == 200
    assert response.json()["permission_status"] == "cancelled"


def test_operator_denied_approve(client, fake_db):
    _seed_user(fake_db, role="operator")
    _seed_prereqs(fake_db)
    _login(client)
    created = _create_permission(client)
    response = client.post(
        f"/api/burn-permissions/{created['permission_id']}/approve", headers=_csrf_headers(client)
    )
    assert response.status_code == 403


def test_operator_denied_revoke(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    created = _create_permission(client)
    client.post(f"/api/burn-permissions/{created['permission_id']}/approve", headers=_csrf_headers(client))

    _seed_user(fake_db, username="operator.two", role="operator")
    _login(client, username="operator.two")
    response = client.post(
        f"/api/burn-permissions/{created['permission_id']}/revoke", headers=_csrf_headers(client)
    )
    assert response.status_code == 403


def test_admin_can_approve(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    created = _create_permission(client)
    response = client.post(
        f"/api/burn-permissions/{created['permission_id']}/approve", headers=_csrf_headers(client)
    )
    assert response.status_code == 200
    assert response.json()["permission_status"] == "approved"


def test_admin_can_revoke(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    created = _create_permission(client)
    client.post(f"/api/burn-permissions/{created['permission_id']}/approve", headers=_csrf_headers(client))
    response = client.post(
        f"/api/burn-permissions/{created['permission_id']}/revoke", headers=_csrf_headers(client)
    )
    assert response.status_code == 200
    assert response.json()["permission_status"] == "revoked"


def test_field_officer_denied_create(client, fake_db):
    _seed_user(fake_db, role="field_officer")
    _seed_prereqs(fake_db)
    _login(client)
    response = client.post("/api/burn-permissions", json=_CREATE_PAYLOAD, headers=_csrf_headers(client))
    assert response.status_code == 403


def test_viewer_denied_create(client, fake_db):
    _seed_user(fake_db, role="viewer")
    _seed_prereqs(fake_db)
    _login(client)
    response = client.post("/api/burn-permissions", json=_CREATE_PAYLOAD, headers=_csrf_headers(client))
    assert response.status_code == 403


# ---- 42, 45. all seven routes / response schemas -----------------------------------------


def test_create_returns_201_with_response_schema(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)

    response = client.post("/api/burn-permissions", json=_CREATE_PAYLOAD, headers=_csrf_headers(client))

    assert response.status_code == 201
    body = response.json()
    assert body["permission_id"] == 1
    assert body["zone_id"] == 1
    assert body["approval_reference"] == "FICTIONAL-REF-0001"
    assert body["permission_status"] == "pending"
    assert "created_at" in body and "updated_at" in body


def test_list_returns_created_permissions(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    _create_permission(client)

    response = client.get("/api/burn-permissions")
    assert response.status_code == 200
    assert len(response.json()) == 1


def test_get_by_id_returns_permission(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    created = _create_permission(client)

    response = client.get(f"/api/burn-permissions/{created['permission_id']}")
    assert response.status_code == 200
    assert response.json()["permission_id"] == created["permission_id"]


def test_get_missing_permission_returns_404(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    assert client.get("/api/burn-permissions/999").status_code == 404


def test_update_returns_200_with_updated_field(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    created = _create_permission(client)

    response = client.put(
        f"/api/burn-permissions/{created['permission_id']}",
        json={"responsible_name": "Renamed"},
        headers=_csrf_headers(client),
    )
    assert response.status_code == 200
    assert response.json()["responsible_name"] == "Renamed"


def test_update_missing_permission_returns_404(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    response = client.put(
        "/api/burn-permissions/999", json={"responsible_name": "X"}, headers=_csrf_headers(client)
    )
    assert response.status_code == 404


# ---- 43. no DELETE route exists ----------------------------------------------------------


def test_no_delete_route_exists(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    created = _create_permission(client)

    response = client.delete(f"/api/burn-permissions/{created['permission_id']}", headers=_csrf_headers(client))
    assert response.status_code == 405  # method not allowed -- route simply does not exist


def test_no_delete_route_registered_in_app():
    delete_routes = [
        route
        for route in app.routes
        if "burn-permissions" in getattr(route, "path", "")
        and "DELETE" in getattr(route, "methods", set())
    ]
    assert delete_routes == []


# ---- 44. router registered exactly once ---------------------------------------------------


def test_router_registered_exactly_once():
    matching_routes = [
        route
        for route in app.routes
        if getattr(route, "path", None) == "/api/burn-permissions"
        and "POST" in getattr(route, "methods", set())
    ]
    assert len(matching_routes) == 1


# ---- 58. action endpoints accept no body ---------------------------------------------------


def test_approve_accepts_no_body(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    created = _create_permission(client)

    response = client.post(
        f"/api/burn-permissions/{created['permission_id']}/approve", headers=_csrf_headers(client)
    )
    assert response.status_code == 200


def test_action_endpoint_with_unexpected_body_still_succeeds_and_ignores_it(client, fake_db):
    # Action endpoints declare no request-body parameter -- FastAPI
    # simply ignores an unexpected body rather than erroring.
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    created = _create_permission(client)

    response = client.post(
        f"/api/burn-permissions/{created['permission_id']}/approve",
        json={"ignored": "value"},
        headers=_csrf_headers(client),
    )
    assert response.status_code == 200
    assert response.json()["permission_status"] == "approved"


# ---- 56. invalid transition returns 409 ----------------------------------------------------


def test_approve_already_approved_returns_409(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    created = _create_permission(client)
    client.post(f"/api/burn-permissions/{created['permission_id']}/approve", headers=_csrf_headers(client))

    response = client.post(
        f"/api/burn-permissions/{created['permission_id']}/approve", headers=_csrf_headers(client)
    )
    assert response.status_code == 409


def test_revoke_pending_returns_409(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    created = _create_permission(client)

    response = client.post(
        f"/api/burn-permissions/{created['permission_id']}/revoke", headers=_csrf_headers(client)
    )
    assert response.status_code == 409


def test_update_approved_permission_returns_409(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    created = _create_permission(client)
    client.post(f"/api/burn-permissions/{created['permission_id']}/approve", headers=_csrf_headers(client))

    response = client.put(
        f"/api/burn-permissions/{created['permission_id']}",
        json={"responsible_name": "X"},
        headers=_csrf_headers(client),
    )
    assert response.status_code == 409


# ---- validation failures -------------------------------------------------------------------


def test_create_rejects_status_field_in_payload(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)

    payload = dict(_CREATE_PAYLOAD, permission_status="approved")
    response = client.post("/api/burn-permissions", json=payload, headers=_csrf_headers(client))
    assert response.status_code == 422


def test_create_missing_zone_reference_returns_422(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)  # no zone seeded

    response = client.post("/api/burn-permissions", json=_CREATE_PAYLOAD, headers=_csrf_headers(client))
    assert response.status_code == 422


def test_create_start_after_end_returns_422(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)

    payload = dict(_CREATE_PAYLOAD, start_datetime="2026-01-10T10:00:00", end_datetime="2026-01-10T06:00:00")
    response = client.post("/api/burn-permissions", json=payload, headers=_csrf_headers(client))
    assert response.status_code == 422


def test_create_timezone_aware_datetime_returns_422(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)

    payload = dict(_CREATE_PAYLOAD, start_datetime="2026-01-10T06:00:00+00:00")
    response = client.post("/api/burn-permissions", json=payload, headers=_csrf_headers(client))
    assert response.status_code == 422


def test_update_empty_payload_returns_422(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    created = _create_permission(client)

    response = client.put(
        f"/api/burn-permissions/{created['permission_id']}", json={}, headers=_csrf_headers(client)
    )
    assert response.status_code == 422


# ---- 46-47. list filters / pagination / query validation -----------------------------------


def test_list_filters_by_zone_id(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_zone(fake_db)
    _seed_zone(fake_db)
    _login(client)
    client.post("/api/burn-permissions", json=_CREATE_PAYLOAD, headers=_csrf_headers(client))
    other_payload = dict(_CREATE_PAYLOAD, zone_id=2)
    client.post("/api/burn-permissions", json=other_payload, headers=_csrf_headers(client))

    response = client.get("/api/burn-permissions", params={"zone_id": 1})
    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["zone_id"] == 1


def test_list_filters_by_permission_status(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    created = _create_permission(client)
    client.post(f"/api/burn-permissions/{created['permission_id']}/approve", headers=_csrf_headers(client))
    _create_permission(client)  # stays pending

    response = client.get("/api/burn-permissions", params={"permission_status": "approved"})
    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["permission_status"] == "approved"


def test_list_filters_by_valid_at(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    _create_permission(client)

    response = client.get("/api/burn-permissions", params={"valid_at": "2026-01-10T08:00:00"})
    assert response.status_code == 200
    assert len(response.json()) == 1

    response_outside = client.get("/api/burn-permissions", params={"valid_at": "2026-01-11T08:00:00"})
    assert response_outside.status_code == 200
    assert response_outside.json() == []


def test_list_rejects_invalid_permission_status(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    response = client.get("/api/burn-permissions", params={"permission_status": "not-a-real-status"})
    assert response.status_code == 422


def test_list_rejects_non_positive_zone_id(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    response = client.get("/api/burn-permissions", params={"zone_id": 0})
    assert response.status_code == 422


def test_list_rejects_negative_skip(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    response = client.get("/api/burn-permissions", params={"skip": -1})
    assert response.status_code == 422


def test_list_rejects_limit_above_100(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    response = client.get("/api/burn-permissions", params={"limit": 101})
    assert response.status_code == 422


def test_list_rejects_timezone_aware_valid_at(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    response = client.get("/api/burn-permissions", params={"valid_at": "2026-01-10T08:00:00+00:00"})
    assert response.status_code == 422


# ---- 54-55. CSRF -----------------------------------------------------------------------------


def test_create_requires_csrf_header(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    response = client.post("/api/burn-permissions", json=_CREATE_PAYLOAD)
    assert response.status_code == 403


def test_update_requires_csrf_header(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    created = _create_permission(client)
    response = client.put(
        f"/api/burn-permissions/{created['permission_id']}", json={"responsible_name": "X"}
    )
    assert response.status_code == 403


def test_approve_requires_csrf_header(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    created = _create_permission(client)
    response = client.post(f"/api/burn-permissions/{created['permission_id']}/approve")
    assert response.status_code == 403


def test_revoke_requires_csrf_header(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    created = _create_permission(client)
    client.post(f"/api/burn-permissions/{created['permission_id']}/approve", headers=_csrf_headers(client))
    response = client.post(f"/api/burn-permissions/{created['permission_id']}/revoke")
    assert response.status_code == 403


def test_cancel_requires_csrf_header(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    created = _create_permission(client)
    response = client.post(f"/api/burn-permissions/{created['permission_id']}/cancel")
    assert response.status_code == 403


def test_get_does_not_require_csrf_header(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    created = _create_permission(client)
    response = client.get(f"/api/burn-permissions/{created['permission_id']}")  # no CSRF header
    assert response.status_code == 200


# ---- 39-40 / 59. audit --------------------------------------------------------------------


def test_create_writes_exactly_one_audit_row(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    audit_count_after_login = len(fake_db._audit_logs)

    client.post("/api/burn-permissions", json=_CREATE_PAYLOAD, headers=_csrf_headers(client))

    assert len(fake_db._audit_logs) == audit_count_after_login + 1
    created_audit = next(
        log for log in fake_db._audit_logs.values() if log.action == "burn_permission.created"
    )
    assert created_audit.result == "success"
    assert created_audit.actor_user_id == 1


def test_create_audit_metadata_excludes_sensitive_fields(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)

    client.post("/api/burn-permissions", json=_CREATE_PAYLOAD, headers=_csrf_headers(client))

    created_audit = next(
        log for log in fake_db._audit_logs.values() if log.action == "burn_permission.created"
    )
    assert set(created_audit.metadata_json.keys()) == {"zone_id", "permission_type", "permission_status"}
    assert "FICTIONAL-REF-0001" not in str(created_audit.metadata_json)
    assert "Fictional Responsible Person" not in str(created_audit.metadata_json)
    assert "2026-01-10" not in str(created_audit.metadata_json)


# ---- persistence failure sanitized ---------------------------------------------------------


def test_create_persistence_error_returns_503_without_raw_text(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    fake_db.force_error_on_permission_flush = OperationalError(
        "INSERT INTO burn_permission (secret_column) VALUES ('sensitive-value')",
        {},
        Exception("simulated connection lost: password=hunter2"),
    )

    response = client.post("/api/burn-permissions", json=_CREATE_PAYLOAD, headers=_csrf_headers(client))

    assert response.status_code == 503
    body_text = response.text
    assert "sensitive-value" not in body_text
    assert "hunter2" not in body_text
    assert "INSERT INTO" not in body_text


# ---- 60. existing permanent-source routes remain available ---------------------------------


def test_permanent_heat_source_routes_still_registered():
    matching_routes = [
        route
        for route in app.routes
        if getattr(route, "path", None) == "/api/permanent-heat-sources"
        and "POST" in getattr(route, "methods", set())
    ]
    assert len(matching_routes) == 1


# ---- 61. no frontend/network access ---------------------------------------------------------


def test_no_network_or_frontend_reference_in_endpoint_module():
    from pathlib import Path

    source_text = (
        Path(__file__).resolve().parent.parent
        / "app"
        / "api"
        / "endpoints"
        / "burn_permissions.py"
    ).read_text(encoding="utf-8")
    for forbidden in ("import requests", "import httpx", "urllib.request", "socket.", "fetch(", ".jsx", ".tsx"):
        assert forbidden not in source_text
