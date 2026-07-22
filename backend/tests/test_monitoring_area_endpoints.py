from datetime import datetime

import pytest
from fastapi.testclient import TestClient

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

    response = client.post("/api/monitoring-areas", json=_CREATE_PAYLOAD)

    assert response.status_code == 201


def test_role_cannot_be_spoofed_by_request_body(client, fake_db):
    _seed_user(fake_db, role="viewer")
    _login(client)

    response = client.post(
        "/api/monitoring-areas", json={**_CREATE_PAYLOAD, "role": "admin"}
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

    response = client.post("/api/monitoring-areas", json=_CREATE_PAYLOAD)

    assert response.status_code == 201
    assert response.json()["area_code"] == "AREA-001"


def test_create_rejects_boundary_geojson_with_422(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.post(
        "/api/monitoring-areas",
        json={**_CREATE_PAYLOAD, "boundary_geojson": {"type": "Polygon", "coordinates": []}},
    )

    assert response.status_code == 422


def test_create_duplicate_area_code_returns_409(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_monitoring_area(fake_db, area_code="AREA-001")
    _login(client)

    response = client.post("/api/monitoring-areas", json=_CREATE_PAYLOAD)

    assert response.status_code == 409


def test_create_writes_exactly_one_audit_row(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    audit_count_after_login = len(fake_db._audit_logs)

    client.post("/api/monitoring-areas", json=_CREATE_PAYLOAD)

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
        f"/api/monitoring-areas/{seeded.monitoring_area_id}", json={"buffer_meter": 999}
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
    )

    assert response.status_code == 422


def test_update_missing_monitoring_area_returns_404(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.put("/api/monitoring-areas/999", json={"buffer_meter": 1})

    assert response.status_code == 404


def test_update_empty_payload_returns_422(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_monitoring_area(fake_db)
    _login(client)

    response = client.put(f"/api/monitoring-areas/{seeded.monitoring_area_id}", json={})

    assert response.status_code == 422


# ---- deactivate (DELETE) -----------------------------------------------------


def test_deactivate_returns_204(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_monitoring_area(fake_db, is_active=True)
    _login(client)

    response = client.delete(f"/api/monitoring-areas/{seeded.monitoring_area_id}")

    assert response.status_code == 204
    assert response.content == b""


def test_deactivate_does_not_hard_delete(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_monitoring_area(fake_db, is_active=True)
    _login(client)

    client.delete(f"/api/monitoring-areas/{seeded.monitoring_area_id}")

    assert seeded.monitoring_area_id in fake_db._monitoring_areas
    assert fake_db._monitoring_areas[seeded.monitoring_area_id].is_active is False


def test_deactivate_missing_monitoring_area_returns_404(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.delete("/api/monitoring-areas/999")

    assert response.status_code == 404


def test_repeated_deactivate_is_deterministic(client, fake_db):
    _seed_user(fake_db, role="admin")
    seeded = _seed_monitoring_area(fake_db, is_active=True)
    _login(client)

    first = client.delete(f"/api/monitoring-areas/{seeded.monitoring_area_id}")
    second = client.delete(f"/api/monitoring-areas/{seeded.monitoring_area_id}")

    assert first.status_code == 204
    assert second.status_code == 204


# ---- regression: existing behavior unaffected --------------------------------


def test_health_remains_public(client):
    response = client.get("/health")

    assert response.status_code == 200
