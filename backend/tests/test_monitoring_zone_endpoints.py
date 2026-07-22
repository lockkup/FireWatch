from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import hash_password, hash_token, now_naive_utc
from app.main import app
from app.models.area_type import AreaType
from app.models.audit_log import AuditLog
from app.models.monitoring_area import MonitoringArea
from app.models.monitoring_zone import MonitoringZone
from app.models.user import AppUser
from app.models.user_session import UserSession

# ---- HTTP contract tests only, via FastAPI's in-process TestClient (no
# real network socket) against the real, unmodified production app
# (app.main.app). get_db is overridden with an in-memory FakeSession
# double -- no real engine, no SQLite, no MySQL, no Docker.

DUMMY_PASSWORD = "correct-horse-battery-staple-12"
_CSRF_HEADER_NAME = "x-csrf-token"

_SQUARE_POLYGON_GEOJSON = {
    "type": "Polygon",
    "coordinates": [[[100.0, 19.0], [100.2, 19.0], [100.2, 19.2], [100.0, 19.2], [100.0, 19.0]]],
}


class FakeSession:
    def __init__(self) -> None:
        self.commit_count = 0
        self.rollback_count = 0
        self._pending: list = []
        self._users: dict[int, AppUser] = {}
        self._sessions: dict[int, UserSession] = {}
        self._audit_logs: dict[int, AuditLog] = {}
        self._monitoring_areas: dict[int, MonitoringArea] = {}
        self._area_types: dict[int, AreaType] = {}
        self._zones: dict[int, MonitoringZone] = {}
        self._next_user_id = 1
        self._next_session_id = 1
        self._next_audit_log_id = 1
        self._next_zone_id = 1
        self._next_monitoring_area_id = 1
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
            elif isinstance(obj, MonitoringArea):
                if obj.monitoring_area_id is None:
                    obj.monitoring_area_id = self._next_monitoring_area_id
                    self._next_monitoring_area_id += 1
                self._monitoring_areas[obj.monitoring_area_id] = obj
            elif isinstance(obj, AreaType):
                if obj.area_type_id is None:
                    obj.area_type_id = self._next_area_type_id
                    self._next_area_type_id += 1
                self._area_types[obj.area_type_id] = obj
            elif isinstance(obj, MonitoringZone):
                if obj.zone_id is None:
                    obj.zone_id = self._next_zone_id
                    self._next_zone_id += 1
                    if obj.created_at is None:
                        obj.created_at = now_naive_utc()
                    if obj.updated_at is None:
                        obj.updated_at = now_naive_utc()
                self._zones[obj.zone_id] = obj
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
        if entity is AreaType:
            where = stmt.whereclause
            column_key = where.left.key
            value = where.right.value
            for area_type in self._area_types.values():
                if getattr(area_type, column_key) == value:
                    return area_type
            return None
        if entity is MonitoringZone:
            where = stmt.whereclause
            column_key = where.left.key
            value = where.right.value
            for zone in self._zones.values():
                if getattr(zone, column_key) == value:
                    return zone
            return None
        raise NotImplementedError

    def scalars(self, stmt):
        entity = stmt.column_descriptions[0]["entity"]
        assert entity is MonitoringZone
        candidates = list(self._zones.values())
        for criterion in stmt._where_criteria:
            candidates = [zone for zone in candidates if _criterion_matches(zone, criterion)]
        ordered = sorted(candidates, key=lambda z: z.zone_id)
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


def _criterion_matches(zone, criterion) -> bool:
    from sqlalchemy.sql.elements import False_, True_

    column_key = criterion.left.key
    value = getattr(zone, column_key)
    operator_name = criterion.operator.__name__
    if operator_name == "is_":
        if isinstance(criterion.right, True_):
            return value is True
        if isinstance(criterion.right, False_):
            return value is False
        return value is None
    if operator_name == "eq":
        return value == criterion.right.value
    raise NotImplementedError(f"FakeSession does not support operator {operator_name!r}")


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


def _seed_area_type(fake_db: FakeSession, **overrides) -> AreaType:
    defaults = dict(
        type_code="FOREST",
        type_name="Forest",
        default_risk_score=0,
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
    settings = get_settings()
    csrf_cookie_value = client.cookies.get(settings.AUTH_CSRF_COOKIE_NAME)
    return {_CSRF_HEADER_NAME: csrf_cookie_value} if csrf_cookie_value else {}


_CREATE_PAYLOAD = {
    "monitoring_area_id": 1,
    "area_type_id": 1,
    "zone_name": "Khun Nan Forest",
    "geometry_type": "polygon",
    "geojson": _SQUARE_POLYGON_GEOJSON,
}


def _seed_prereqs(fake_db: FakeSession) -> None:
    _seed_monitoring_area(fake_db)
    _seed_area_type(fake_db)


# ---- authentication / authorization (GET) -----------------------------------


def test_list_requires_authentication(client, fake_db):
    response = client.get("/api/monitoring-zones")

    assert response.status_code == 401


def test_admin_is_allowed_to_read(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.get("/api/monitoring-zones")

    assert response.status_code == 200


def test_operator_is_allowed_to_read(client, fake_db):
    _seed_user(fake_db, role="operator")
    _login(client)

    response = client.get("/api/monitoring-zones")

    assert response.status_code == 200


def test_field_officer_is_denied_read(client, fake_db):
    _seed_user(fake_db, role="field_officer")
    _login(client)

    response = client.get("/api/monitoring-zones")

    assert response.status_code == 403


def test_viewer_is_denied_read(client, fake_db):
    _seed_user(fake_db, role="viewer")
    _login(client)

    response = client.get("/api/monitoring-zones")

    assert response.status_code == 403


def test_expired_session_is_rejected(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    (session,) = fake_db._sessions.values()
    session.expires_at = now_naive_utc() - timedelta(hours=1)

    response = client.get("/api/monitoring-zones")

    assert response.status_code == 401


def test_revoked_session_is_rejected(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    (session,) = fake_db._sessions.values()
    session.revoked_at = now_naive_utc()

    response = client.get("/api/monitoring-zones")

    assert response.status_code == 401


# ---- list / get ---------------------------------------------------------


def test_list_returns_created_zones(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    client.post("/api/monitoring-zones", json=_CREATE_PAYLOAD, headers=_csrf_headers(client))

    response = client.get("/api/monitoring-zones")

    assert response.status_code == 200
    assert len(response.json()) == 1


def test_list_filters_by_monitoring_area_id(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _seed_monitoring_area(fake_db, area_code="AREA-002")
    _login(client)
    client.post("/api/monitoring-zones", json=_CREATE_PAYLOAD, headers=_csrf_headers(client))
    other_payload = dict(_CREATE_PAYLOAD, monitoring_area_id=2)
    client.post("/api/monitoring-zones", json=other_payload, headers=_csrf_headers(client))

    response = client.get("/api/monitoring-zones", params={"monitoring_area_id": 1})

    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["monitoring_area_id"] == 1


def test_list_filters_active_only(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    created = client.post(
        "/api/monitoring-zones", json=_CREATE_PAYLOAD, headers=_csrf_headers(client)
    ).json()
    client.delete(f"/api/monitoring-zones/{created['zone_id']}", headers=_csrf_headers(client))

    response = client.get("/api/monitoring-zones", params={"is_active": True})

    assert response.status_code == 200
    assert response.json() == []


def test_list_rejects_limit_above_100(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.get("/api/monitoring-zones", params={"limit": 101})

    assert response.status_code == 422


def test_get_missing_zone_returns_404(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.get("/api/monitoring-zones/999")

    assert response.status_code == 404


def test_get_existing_zone_returns_full_contract(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    created = client.post(
        "/api/monitoring-zones", json=_CREATE_PAYLOAD, headers=_csrf_headers(client)
    ).json()

    response = client.get(f"/api/monitoring-zones/{created['zone_id']}")

    assert response.status_code == 200
    body = response.json()
    assert body["geometry_type"] == "polygon"
    assert len(body["geometry_version"]) == 64
    assert "geojson" not in body  # raw input field never appears in the response contract


def test_get_does_not_create_an_audit_row(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    created = client.post(
        "/api/monitoring-zones", json=_CREATE_PAYLOAD, headers=_csrf_headers(client)
    ).json()
    audit_count_before = len(fake_db._audit_logs)

    client.get(f"/api/monitoring-zones/{created['zone_id']}")

    assert len(fake_db._audit_logs) == audit_count_before


# ---- create -------------------------------------------------------------


def test_create_returns_201_and_the_created_row(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)

    response = client.post("/api/monitoring-zones", json=_CREATE_PAYLOAD, headers=_csrf_headers(client))

    assert response.status_code == 201
    assert response.json()["zone_name"] == "Khun Nan Forest"


def test_create_rejects_unsupported_point_geometry_type_with_422(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    payload = dict(_CREATE_PAYLOAD, geometry_type="point", geojson=None,
                   center_latitude=19.0, center_longitude=100.0)

    response = client.post("/api/monitoring-zones", json=payload, headers=_csrf_headers(client))

    assert response.status_code == 422


def test_create_rejects_invalid_shape_combination_with_422(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    payload = dict(_CREATE_PAYLOAD, radius_meter=500)  # polygon + radius_meter

    response = client.post("/api/monitoring-zones", json=payload, headers=_csrf_headers(client))

    assert response.status_code == 422


def test_create_rejects_extra_fields_with_422(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    payload = dict(_CREATE_PAYLOAD, unexpected_field="x")

    response = client.post("/api/monitoring-zones", json=payload, headers=_csrf_headers(client))

    assert response.status_code == 422


def test_create_rejects_client_supplied_geometry_version(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    payload = dict(_CREATE_PAYLOAD, geometry_version="a" * 64)

    response = client.post("/api/monitoring-zones", json=payload, headers=_csrf_headers(client))

    assert response.status_code == 422


def test_create_rejects_client_supplied_zone_id(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    payload = dict(_CREATE_PAYLOAD, zone_id=999)

    response = client.post("/api/monitoring-zones", json=payload, headers=_csrf_headers(client))

    assert response.status_code == 422


def test_create_invalid_monitoring_area_reference_returns_422(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_area_type(fake_db)
    _login(client)

    response = client.post("/api/monitoring-zones", json=_CREATE_PAYLOAD, headers=_csrf_headers(client))

    assert response.status_code == 422


def test_create_invalid_area_type_reference_returns_422(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_monitoring_area(fake_db)
    _login(client)

    response = client.post("/api/monitoring-zones", json=_CREATE_PAYLOAD, headers=_csrf_headers(client))

    assert response.status_code == 422


def test_create_requires_csrf_header(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)

    response = client.post("/api/monitoring-zones", json=_CREATE_PAYLOAD)  # no CSRF header

    assert response.status_code == 403


def test_create_rejects_wrong_csrf_header(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)

    response = client.post(
        "/api/monitoring-zones", json=_CREATE_PAYLOAD, headers={_CSRF_HEADER_NAME: "wrong-token"}
    )

    assert response.status_code == 403


def test_create_non_admin_non_operator_rejected_with_403(client, fake_db):
    _seed_user(fake_db, role="viewer")
    _seed_prereqs(fake_db)
    _login(client)

    response = client.post("/api/monitoring-zones", json=_CREATE_PAYLOAD, headers=_csrf_headers(client))

    assert response.status_code == 403


def test_create_operator_with_valid_csrf_succeeds(client, fake_db):
    _seed_user(fake_db, role="operator")
    _seed_prereqs(fake_db)
    _login(client)

    response = client.post("/api/monitoring-zones", json=_CREATE_PAYLOAD, headers=_csrf_headers(client))

    assert response.status_code == 201


def test_create_writes_exactly_one_audit_row(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    audit_count_after_login = len(fake_db._audit_logs)

    client.post("/api/monitoring-zones", json=_CREATE_PAYLOAD, headers=_csrf_headers(client))

    assert len(fake_db._audit_logs) == audit_count_after_login + 1
    created_audit = next(
        log for log in fake_db._audit_logs.values() if log.action == "monitoring_zone.created"
    )
    assert created_audit.result == "success"
    assert created_audit.actor_user_id == 1


def test_create_audit_metadata_excludes_full_geojson(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)

    client.post("/api/monitoring-zones", json=_CREATE_PAYLOAD, headers=_csrf_headers(client))

    created_audit = next(
        log for log in fake_db._audit_logs.values() if log.action == "monitoring_zone.created"
    )
    assert "coordinates" not in str(created_audit.metadata_json)
    assert set(created_audit.metadata_json.keys()) == {
        "monitoring_area_id",
        "area_type_id",
        "geometry_type",
        "geometry_version",
        "priority",
    }


# ---- update ---------------------------------------------------------------


def test_update_returns_200_and_applies_changes(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    created = client.post(
        "/api/monitoring-zones", json=_CREATE_PAYLOAD, headers=_csrf_headers(client)
    ).json()

    response = client.put(
        f"/api/monitoring-zones/{created['zone_id']}",
        json={"priority": 7},
        headers=_csrf_headers(client),
    )

    assert response.status_code == 200
    assert response.json()["priority"] == 7


def test_update_recomputes_geometry_version_on_geometry_change(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    created = client.post(
        "/api/monitoring-zones", json=_CREATE_PAYLOAD, headers=_csrf_headers(client)
    ).json()
    changed_geojson = {
        "type": "Polygon",
        "coordinates": [[[101.0, 20.0], [101.2, 20.0], [101.2, 20.2], [101.0, 20.2], [101.0, 20.0]]],
    }

    response = client.put(
        f"/api/monitoring-zones/{created['zone_id']}",
        json={"geojson": changed_geojson},
        headers=_csrf_headers(client),
    )

    assert response.status_code == 200
    assert response.json()["geometry_version"] != created["geometry_version"]


def test_update_preserves_geometry_version_for_non_geometry_change(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    created = client.post(
        "/api/monitoring-zones", json=_CREATE_PAYLOAD, headers=_csrf_headers(client)
    ).json()

    response = client.put(
        f"/api/monitoring-zones/{created['zone_id']}",
        json={"risk_score_adjustment": -30},
        headers=_csrf_headers(client),
    )

    assert response.status_code == 200
    assert response.json()["geometry_version"] == created["geometry_version"]


def test_update_missing_zone_returns_404(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.put(
        "/api/monitoring-zones/999", json={"priority": 1}, headers=_csrf_headers(client)
    )

    assert response.status_code == 404


def test_update_empty_payload_returns_422(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    created = client.post(
        "/api/monitoring-zones", json=_CREATE_PAYLOAD, headers=_csrf_headers(client)
    ).json()

    response = client.put(
        f"/api/monitoring-zones/{created['zone_id']}", json={}, headers=_csrf_headers(client)
    )

    assert response.status_code == 422


def test_update_requires_csrf_header(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    created = client.post(
        "/api/monitoring-zones", json=_CREATE_PAYLOAD, headers=_csrf_headers(client)
    ).json()

    response = client.put(f"/api/monitoring-zones/{created['zone_id']}", json={"priority": 1})

    assert response.status_code == 403


def test_update_non_admin_non_operator_rejected_with_403(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    created = client.post(
        "/api/monitoring-zones", json=_CREATE_PAYLOAD, headers=_csrf_headers(client)
    ).json()
    client.post("/api/auth/logout", headers=_csrf_headers(client))
    _seed_user(fake_db, username="viewer.wichai", role="viewer")
    _login(client, username="viewer.wichai")

    response = client.put(
        f"/api/monitoring-zones/{created['zone_id']}",
        json={"priority": 1},
        headers=_csrf_headers(client),
    )

    assert response.status_code == 403


# ---- deactivate (DELETE) ------------------------------------------------


def test_deactivate_returns_204_with_empty_body(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    created = client.post(
        "/api/monitoring-zones", json=_CREATE_PAYLOAD, headers=_csrf_headers(client)
    ).json()

    response = client.delete(f"/api/monitoring-zones/{created['zone_id']}", headers=_csrf_headers(client))

    assert response.status_code == 204
    assert response.content == b""


def test_deactivate_does_not_hard_delete(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    created = client.post(
        "/api/monitoring-zones", json=_CREATE_PAYLOAD, headers=_csrf_headers(client)
    ).json()

    client.delete(f"/api/monitoring-zones/{created['zone_id']}", headers=_csrf_headers(client))

    assert created["zone_id"] in fake_db._zones
    assert fake_db._zones[created["zone_id"]].is_active is False


def test_deactivate_missing_zone_returns_404(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.delete("/api/monitoring-zones/999", headers=_csrf_headers(client))

    assert response.status_code == 404


def test_deactivate_requires_csrf_header(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    created = client.post(
        "/api/monitoring-zones", json=_CREATE_PAYLOAD, headers=_csrf_headers(client)
    ).json()

    response = client.delete(f"/api/monitoring-zones/{created['zone_id']}")

    assert response.status_code == 403


def test_repeated_deactivate_is_deterministic(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    created = client.post(
        "/api/monitoring-zones", json=_CREATE_PAYLOAD, headers=_csrf_headers(client)
    ).json()

    first = client.delete(f"/api/monitoring-zones/{created['zone_id']}", headers=_csrf_headers(client))
    second = client.delete(f"/api/monitoring-zones/{created['zone_id']}", headers=_csrf_headers(client))

    assert first.status_code == 204
    assert second.status_code == 204


def test_deactivate_writes_exactly_one_audit_row(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_prereqs(fake_db)
    _login(client)
    created = client.post(
        "/api/monitoring-zones", json=_CREATE_PAYLOAD, headers=_csrf_headers(client)
    ).json()
    audit_count_before = len(fake_db._audit_logs)

    client.delete(f"/api/monitoring-zones/{created['zone_id']}", headers=_csrf_headers(client))

    assert len(fake_db._audit_logs) == audit_count_before + 1
    deactivate_audit = next(
        log for log in fake_db._audit_logs.values() if log.action == "monitoring_zone.deactivated"
    )
    assert deactivate_audit.result == "success"


# ---- no test-only / point-classification routes ----------------------------


def test_no_point_classification_endpoint_exists(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)

    response = client.post(
        "/api/monitoring-zones/classify",
        json={"longitude": 100.0, "latitude": 19.0},
        headers=_csrf_headers(client),
    )

    assert response.status_code in (404, 405)


def test_production_router_exposes_exactly_five_monitoring_zone_routes():
    zone_routes = [
        (route.path, tuple(sorted(route.methods)))
        for route in app.routes
        if getattr(route, "path", "").startswith("/api/monitoring-zones")
    ]
    assert set(zone_routes) == {
        ("/api/monitoring-zones", ("GET",)),
        ("/api/monitoring-zones", ("POST",)),
        ("/api/monitoring-zones/{zone_id}", ("GET",)),
        ("/api/monitoring-zones/{zone_id}", ("PUT",)),
        ("/api/monitoring-zones/{zone_id}", ("DELETE",)),
    }


# ---- regression: existing behavior unaffected --------------------------------


def test_health_remains_public(client):
    response = client.get("/health")

    assert response.status_code == 200
