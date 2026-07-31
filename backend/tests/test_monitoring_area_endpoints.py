from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import hash_password, hash_token, now_naive_utc
from app.main import app
from app.models.audit_log import AuditLog
from app.models.monitoring_area import MonitoringArea
from app.models.user import AppUser
from app.models.user_session import UserSession

# ---- HTTP contract tests only, via FastAPI's in-process TestClient (no
# real network socket) against the real, unmodified production app
# (app.main.app). get_db is overridden with an in-memory FakeSession
# double -- no real engine, no SQLite, no MySQL, no Docker.

DUMMY_PASSWORD = "correct-horse-battery-staple-12"


class FakeSession:
    def __init__(self) -> None:
        self.commit_count = 0
        self.rollback_count = 0
        self._pending: list = []
        self._users: dict[int, AppUser] = {}
        self._sessions: dict[int, UserSession] = {}
        self._audit_logs: dict[int, AuditLog] = {}
        self._monitoring_areas: dict[int, MonitoringArea] = {}
        self._next_user_id = 1
        self._next_session_id = 1
        self._next_audit_log_id = 1
        self._next_monitoring_area_id = 1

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
            elif isinstance(obj, MonitoringArea):
                if obj.monitoring_area_id is None:
                    obj.monitoring_area_id = self._next_monitoring_area_id
                    self._next_monitoring_area_id += 1
                    # Simulate server_default=func.now() -- a real INSERT
                    # populates these.
                    if obj.created_at is None:
                        obj.created_at = now_naive_utc()
                    if obj.updated_at is None:
                        obj.updated_at = now_naive_utc()
                self._monitoring_areas[obj.monitoring_area_id] = obj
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
        if entity is MonitoringArea:
            where = stmt.whereclause
            column_key = where.left.key
            value = where.right.value
            for area in self._monitoring_areas.values():
                if getattr(area, column_key) == value:
                    return area
            return None
        raise NotImplementedError

    def scalars(self, stmt):
        entity = stmt.column_descriptions[0]["entity"]
        assert entity is MonitoringArea
        ordered = sorted(self._monitoring_areas.values(), key=lambda a: a.monitoring_area_id)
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


def _seed_monitoring_area(fake_db: FakeSession, **overrides) -> MonitoringArea:
    defaults = dict(
        area_code="AREA-001",
        area_name="Khun Nan",
        province_name="Nan",
        district_name="Chaloem Phra Kiat",
        boundary_geojson=None,
        boundary_source=None,
        boundary_version=None,
        buffer_meter=500,
        is_active=True,
    )
    defaults.update(overrides)
    area = MonitoringArea(**defaults)
    fake_db.add(area)
    fake_db.flush()
    return area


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


_CREATE_PAYLOAD = {
    "area_code": "AREA-001",
    "area_name": "Khun Nan",
    "province_name": "Nan",
    "district_name": "Chaloem Phra Kiat",
    "buffer_meter": 500,
}


# ---- authentication / authorization -----------------------------------------


def test_list_requires_authentication(client, fake_db):
    response = client.get("/api/monitoring-areas")

    assert response.status_code == 401


def test_admin_is_allowed(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.get("/api/monitoring-areas")

    assert response.status_code == 200


def test_operator_is_allowed(client, fake_db):
    _seed_user(fake_db, role="operator")
    _login(client)

    response = client.get("/api/monitoring-areas")

    assert response.status_code == 200


def test_field_officer_is_denied(client, fake_db):
    _seed_user(fake_db, role="field_officer")
    _login(client)

    response = client.get("/api/monitoring-areas")

    assert response.status_code == 403


def test_viewer_is_denied(client, fake_db):
    _seed_user(fake_db, role="viewer")
    _login(client)

    response = client.get("/api/monitoring-areas")

    assert response.status_code == 403


def test_admin_override_still_works_for_write_endpoints(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.post(
        "/api/monitoring-areas", json=_CREATE_PAYLOAD, headers=_csrf_headers(client)
    )

    assert response.status_code == 201


def test_role_cannot_be_spoofed_by_request_body(client, fake_db):
    _seed_user(fake_db, role="viewer")
    _login(client)

    response = client.post(
        "/api/monitoring-areas",
        json={**_CREATE_PAYLOAD, "role": "admin"},
        headers=_csrf_headers(client),
    )

    assert response.status_code == 403


# ---- list / pagination -------------------------------------------------------


def test_list_returns_created_monitoring_areas(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_monitoring_area(fake_db, area_code="A")
    _seed_monitoring_area(fake_db, area_code="B")
    _login(client)

    response = client.get("/api/monitoring-areas")

    assert response.status_code == 200
    codes = {row["area_code"] for row in response.json()}
    assert codes == {"A", "B"}


def test_list_rejects_limit_above_100(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.get("/api/monitoring-areas", params={"limit": 101})

    assert response.status_code == 422


# ---- get by id ----------------------------------------------------------------


def test_get_missing_monitoring_area_returns_404(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.get("/api/monitoring-areas/999")

    assert response.status_code == 404


def test_get_existing_monitoring_area_exposes_boundary_geojson(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_monitoring_area(
        fake_db, boundary_geojson={"type": "Polygon", "coordinates": []}
    )
    _login(client)

    response = client.get(f"/api/monitoring-areas/{seeded.monitoring_area_id}")

    assert response.status_code == 200
    assert response.json()["boundary_geojson"]["type"] == "Polygon"


# ---- create ---------------------------------------------------------------------


def test_create_returns_201_and_the_created_row(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.post(
        "/api/monitoring-areas", json=_CREATE_PAYLOAD, headers=_csrf_headers(client)
    )

    assert response.status_code == 201
    assert response.json()["area_code"] == "AREA-001"


def test_create_rejects_boundary_geojson_with_422(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.post(
        "/api/monitoring-areas",
        json={**_CREATE_PAYLOAD, "boundary_geojson": {"type": "Polygon", "coordinates": []}},
        headers=_csrf_headers(client),
    )

    assert response.status_code == 422


def test_create_duplicate_area_code_returns_409(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_monitoring_area(fake_db, area_code="AREA-001")
    _login(client)

    response = client.post(
        "/api/monitoring-areas", json=_CREATE_PAYLOAD, headers=_csrf_headers(client)
    )

    assert response.status_code == 409


def test_create_writes_exactly_one_audit_row(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    audit_count_after_login = len(fake_db._audit_logs)

    client.post("/api/monitoring-areas", json=_CREATE_PAYLOAD, headers=_csrf_headers(client))

    assert len(fake_db._audit_logs) == audit_count_after_login + 1
    created_audit = next(
        log for log in fake_db._audit_logs.values() if log.action == "monitoring_area.created"
    )
    assert created_audit.result == "success"


def test_get_does_not_create_an_audit_row(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_monitoring_area(fake_db)
    _login(client)
    audit_count_after_login = len(fake_db._audit_logs)

    client.get(f"/api/monitoring-areas/{seeded.monitoring_area_id}")

    assert len(fake_db._audit_logs) == audit_count_after_login


# ---- update -----------------------------------------------------------------


def test_update_returns_200_and_applies_changes(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_monitoring_area(fake_db, buffer_meter=500)
    _login(client)

    response = client.put(
        f"/api/monitoring-areas/{seeded.monitoring_area_id}",
        json={"buffer_meter": 999},
        headers=_csrf_headers(client),
    )

    assert response.status_code == 200
    assert response.json()["buffer_meter"] == 999


def test_update_rejects_boundary_geojson_with_422(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_monitoring_area(fake_db)
    _login(client)

    response = client.put(
        f"/api/monitoring-areas/{seeded.monitoring_area_id}",
        json={"boundary_geojson": {"type": "Polygon", "coordinates": []}},
        headers=_csrf_headers(client),
    )

    assert response.status_code == 422


def test_update_missing_monitoring_area_returns_404(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.put(
        "/api/monitoring-areas/999", json={"buffer_meter": 1}, headers=_csrf_headers(client)
    )

    assert response.status_code == 404


def test_update_empty_payload_returns_422(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_monitoring_area(fake_db)
    _login(client)

    response = client.put(
        f"/api/monitoring-areas/{seeded.monitoring_area_id}",
        json={},
        headers=_csrf_headers(client),
    )

    assert response.status_code == 422


# ---- deactivate (DELETE) -----------------------------------------------------


def test_deactivate_returns_204(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_monitoring_area(fake_db, is_active=True)
    _login(client)

    response = client.delete(
        f"/api/monitoring-areas/{seeded.monitoring_area_id}", headers=_csrf_headers(client)
    )

    assert response.status_code == 204
    assert response.content == b""


def test_deactivate_does_not_hard_delete(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_monitoring_area(fake_db, is_active=True)
    _login(client)

    client.delete(f"/api/monitoring-areas/{seeded.monitoring_area_id}", headers=_csrf_headers(client))

    assert seeded.monitoring_area_id in fake_db._monitoring_areas
    assert fake_db._monitoring_areas[seeded.monitoring_area_id].is_active is False


def test_deactivate_missing_monitoring_area_returns_404(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.delete("/api/monitoring-areas/999", headers=_csrf_headers(client))

    assert response.status_code == 404


def test_repeated_deactivate_is_deterministic(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_monitoring_area(fake_db, is_active=True)
    _login(client)

    first = client.delete(
        f"/api/monitoring-areas/{seeded.monitoring_area_id}", headers=_csrf_headers(client)
    )
    second = client.delete(
        f"/api/monitoring-areas/{seeded.monitoring_area_id}", headers=_csrf_headers(client)
    )

    assert first.status_code == 204
    assert second.status_code == 204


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

    response = client.post("/api/monitoring-areas", json=_CREATE_PAYLOAD)  # no CSRF header

    assert response.status_code == 403


def test_update_requires_csrf_header(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_monitoring_area(fake_db)
    _login(client)

    response = client.put(
        f"/api/monitoring-areas/{seeded.monitoring_area_id}", json={"buffer_meter": 1}
    )

    assert response.status_code == 403


def test_deactivate_requires_csrf_header(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_monitoring_area(fake_db)
    _login(client)

    response = client.delete(f"/api/monitoring-areas/{seeded.monitoring_area_id}")

    assert response.status_code == 403


def test_create_rejects_csrf_cookie_without_matching_header(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    # The CSRF cookie is present (set at login) but no header is ever sent.

    response = client.post("/api/monitoring-areas", json=_CREATE_PAYLOAD)

    assert response.status_code == 403


def test_create_rejects_csrf_header_without_matching_cookie(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    settings = get_settings()
    client.cookies.delete(settings.AUTH_CSRF_COOKIE_NAME)

    response = client.post(
        "/api/monitoring-areas", json=_CREATE_PAYLOAD, headers={"x-csrf-token": "some-token-value"}
    )

    assert response.status_code == 403


def test_create_rejects_mismatched_csrf_cookie_and_header(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.post(
        "/api/monitoring-areas", json=_CREATE_PAYLOAD, headers={"x-csrf-token": "mismatched-token"}
    )

    assert response.status_code == 403


def test_csrf_failure_never_exposes_the_expected_token_or_reason(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.post(
        "/api/monitoring-areas", json=_CREATE_PAYLOAD, headers={"x-csrf-token": "mismatched-token"}
    )

    body = response.text
    assert "mismatched-token" not in body
    csrf_cookie_value = client.cookies.get(get_settings().AUTH_CSRF_COOKIE_NAME)
    assert csrf_cookie_value not in body


def test_create_admin_with_valid_csrf_succeeds(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.post(
        "/api/monitoring-areas", json=_CREATE_PAYLOAD, headers=_csrf_headers(client)
    )

    assert response.status_code == 201


def test_create_non_admin_rejected_even_with_valid_csrf(client, fake_db):
    _seed_user(fake_db, role="viewer")
    _login(client)

    response = client.post(
        "/api/monitoring-areas", json=_CREATE_PAYLOAD, headers=_csrf_headers(client)
    )

    assert response.status_code == 403


def test_create_rejected_when_unauthenticated(client, fake_db):
    response = client.post("/api/monitoring-areas", json=_CREATE_PAYLOAD)

    assert response.status_code == 401


def test_list_does_not_require_csrf(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_monitoring_area(fake_db)
    _login(client)

    response = client.get("/api/monitoring-areas")  # no CSRF header

    assert response.status_code == 200


def test_get_does_not_require_csrf(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_monitoring_area(fake_db)
    _login(client)

    response = client.get(f"/api/monitoring-areas/{seeded.monitoring_area_id}")  # no CSRF header

    assert response.status_code == 200


# ---- boundary editor (Phase 6.1E-R3) -----------------------------------------
#
# PUT /api/monitoring-areas/{id}/boundary -- dedicated Area-boundary
# mutation endpoint. Deliberately separate from PUT /{id} above (which
# still 422s on any boundary_* field -- see
# test_update_rejects_boundary_geojson_with_422).

# Synthetic, fictional boundary fixtures only -- not a real
# administrative boundary.
_SQUARE_POLYGON = {
    "type": "Polygon",
    "coordinates": [
        [[100.0, 19.0], [100.2, 19.0], [100.2, 19.2], [100.0, 19.2], [100.0, 19.0]]
    ],
}
_SQUARE_MULTIPOLYGON = {"type": "MultiPolygon", "coordinates": [_SQUARE_POLYGON["coordinates"]]}
_SELF_INTERSECTING_POLYGON = {
    "type": "Polygon",
    "coordinates": [
        [[100.0, 19.0], [100.2, 19.2], [100.2, 19.0], [100.0, 19.2], [100.0, 19.0]]
    ],
}
_A_POINT = {"type": "Point", "coordinates": [100.1, 19.1]}


def test_boundary_update_requires_authentication(client, fake_db):
    seeded = _seed_monitoring_area(fake_db)

    response = client.put(
        f"/api/monitoring-areas/{seeded.monitoring_area_id}/boundary",
        json={"geojson": _SQUARE_POLYGON, "expected_boundary_version": None},
    )

    assert response.status_code == 401


def test_boundary_update_field_officer_is_denied(client, fake_db):
    _seed_user(fake_db, role="field_officer")
    seeded = _seed_monitoring_area(fake_db)
    _login(client)

    response = client.put(
        f"/api/monitoring-areas/{seeded.monitoring_area_id}/boundary",
        json={"geojson": _SQUARE_POLYGON, "expected_boundary_version": None},
        headers=_csrf_headers(client),
    )

    assert response.status_code == 403


def test_boundary_update_viewer_is_denied(client, fake_db):
    _seed_user(fake_db, role="viewer")
    seeded = _seed_monitoring_area(fake_db)
    _login(client)

    response = client.put(
        f"/api/monitoring-areas/{seeded.monitoring_area_id}/boundary",
        json={"geojson": _SQUARE_POLYGON, "expected_boundary_version": None},
        headers=_csrf_headers(client),
    )

    assert response.status_code == 403


def test_boundary_update_admin_is_allowed(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_monitoring_area(fake_db)
    _login(client)

    response = client.put(
        f"/api/monitoring-areas/{seeded.monitoring_area_id}/boundary",
        json={"geojson": _SQUARE_POLYGON, "expected_boundary_version": None},
        headers=_csrf_headers(client),
    )

    assert response.status_code == 200


def test_boundary_update_operator_is_allowed(client, fake_db):
    _seed_user(fake_db, role="operator")
    seeded = _seed_monitoring_area(fake_db)
    _login(client)

    response = client.put(
        f"/api/monitoring-areas/{seeded.monitoring_area_id}/boundary",
        json={"geojson": _SQUARE_POLYGON, "expected_boundary_version": None},
        headers=_csrf_headers(client),
    )

    assert response.status_code == 200


def test_boundary_update_requires_csrf_header(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_monitoring_area(fake_db)
    _login(client)

    response = client.put(
        f"/api/monitoring-areas/{seeded.monitoring_area_id}/boundary",
        json={"geojson": _SQUARE_POLYGON, "expected_boundary_version": None},
    )

    assert response.status_code == 403


def test_boundary_update_accepts_polygon(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_monitoring_area(fake_db)
    _login(client)

    response = client.put(
        f"/api/monitoring-areas/{seeded.monitoring_area_id}/boundary",
        json={"geojson": _SQUARE_POLYGON, "expected_boundary_version": None},
        headers=_csrf_headers(client),
    )

    assert response.status_code == 200
    assert response.json()["boundary_geojson"]["type"] == "Polygon"


def test_boundary_update_accepts_multipolygon(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_monitoring_area(fake_db)
    _login(client)

    response = client.put(
        f"/api/monitoring-areas/{seeded.monitoring_area_id}/boundary",
        json={"geojson": _SQUARE_MULTIPOLYGON, "expected_boundary_version": None},
        headers=_csrf_headers(client),
    )

    assert response.status_code == 200
    assert response.json()["boundary_geojson"]["type"] == "MultiPolygon"


def test_boundary_update_rejects_self_intersecting_geometry_with_422(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_monitoring_area(fake_db)
    _login(client)

    response = client.put(
        f"/api/monitoring-areas/{seeded.monitoring_area_id}/boundary",
        json={"geojson": _SELF_INTERSECTING_POLYGON, "expected_boundary_version": None},
        headers=_csrf_headers(client),
    )

    assert response.status_code == 422


def test_boundary_update_rejects_wrong_geometry_type_with_422(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_monitoring_area(fake_db)
    _login(client)

    response = client.put(
        f"/api/monitoring-areas/{seeded.monitoring_area_id}/boundary",
        json={"geojson": _A_POINT, "expected_boundary_version": None},
        headers=_csrf_headers(client),
    )

    assert response.status_code == 422


def test_boundary_update_rejects_extra_fields_with_422(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_monitoring_area(fake_db)
    _login(client)

    response = client.put(
        f"/api/monitoring-areas/{seeded.monitoring_area_id}/boundary",
        json={
            "geojson": _SQUARE_POLYGON,
            "expected_boundary_version": None,
            "boundary_source": "operator-supplied",
        },
        headers=_csrf_headers(client),
    )

    assert response.status_code == 422


def test_boundary_update_missing_monitoring_area_returns_404(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.put(
        "/api/monitoring-areas/999/boundary",
        json={"geojson": _SQUARE_POLYGON, "expected_boundary_version": None},
        headers=_csrf_headers(client),
    )

    assert response.status_code == 404


def test_boundary_update_stale_expected_version_returns_409(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_monitoring_area(
        fake_db, boundary_geojson=_SQUARE_POLYGON, boundary_source="import_v1", boundary_version="a" * 64
    )
    _login(client)

    response = client.put(
        f"/api/monitoring-areas/{seeded.monitoring_area_id}/boundary",
        json={"geojson": _SQUARE_POLYGON, "expected_boundary_version": "b" * 64},
        headers=_csrf_headers(client),
    )

    assert response.status_code == 409


def test_boundary_update_server_controls_boundary_source(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_monitoring_area(fake_db)
    _login(client)

    response = client.put(
        f"/api/monitoring-areas/{seeded.monitoring_area_id}/boundary",
        json={"geojson": _SQUARE_POLYGON, "expected_boundary_version": None},
        headers=_csrf_headers(client),
    )

    assert response.json()["boundary_source"] == "interactive_editor"


def test_boundary_update_returns_computed_boundary_version(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_monitoring_area(fake_db)
    _login(client)

    response = client.put(
        f"/api/monitoring-areas/{seeded.monitoring_area_id}/boundary",
        json={"geojson": _SQUARE_POLYGON, "expected_boundary_version": None},
        headers=_csrf_headers(client),
    )

    assert len(response.json()["boundary_version"]) == 64


def test_boundary_update_writes_exactly_one_audit_row(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_monitoring_area(fake_db)
    _login(client)
    audit_count_before = len(fake_db._audit_logs)

    client.put(
        f"/api/monitoring-areas/{seeded.monitoring_area_id}/boundary",
        json={"geojson": _SQUARE_POLYGON, "expected_boundary_version": None},
        headers=_csrf_headers(client),
    )

    assert len(fake_db._audit_logs) == audit_count_before + 1
    edited_audit = next(
        log for log in fake_db._audit_logs.values() if log.action == "monitoring_area.boundary.edited"
    )
    assert edited_audit.result == "success"
    assert edited_audit.actor_user_id is not None


def test_boundary_update_route_registered_exactly_once(client, fake_db):
    matching_routes = [
        route
        for route in app.routes
        if getattr(route, "path", None) == "/api/monitoring-areas/{monitoring_area_id}/boundary"
    ]
    assert len(matching_routes) == 1


def test_general_update_still_rejects_boundary_fields_after_boundary_endpoint_exists(client, fake_db):
    """Regression guard: adding the dedicated boundary endpoint must not
    loosen PUT /{id}'s existing schema-level rejection of boundary_*."""
    _seed_user(fake_db, role="admin")
    seeded = _seed_monitoring_area(fake_db)
    _login(client)

    response = client.put(
        f"/api/monitoring-areas/{seeded.monitoring_area_id}",
        json={"boundary_source": "operator-supplied"},
        headers=_csrf_headers(client),
    )

    assert response.status_code == 422


# ---- regression: existing behavior unaffected --------------------------------


def test_health_remains_public(client):
    response = client.get("/health")

    assert response.status_code == 200
