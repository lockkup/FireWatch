from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import hash_password, now_naive_utc
from app.main import app
from app.models.audit_log import AuditLog
from app.models.fire_alert import FireAlert
from app.models.hotspot_risk_evaluation import HotspotRiskEvaluation
from app.models.monitoring_area import MonitoringArea
from app.models.monitoring_zone import MonitoringZone
from app.models.satellite_hotspot import SatelliteHotspot
from app.models.user import AppUser
from app.models.user_session import UserSession

# ---- HTTP contract tests only, via FastAPI's in-process TestClient (no
# real network socket) against the real, unmodified production app
# (app.main.app). get_db is overridden with an in-memory FakeSession
# double -- no real engine, no SQLite, no MySQL, no Docker. Mirrors the
# established convention in tests/test_burn_permission_endpoints.py.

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
        self._alerts: dict[int, FireAlert] = {}
        self._hotspots: dict[int, SatelliteHotspot] = {}
        self._areas: dict[int, MonitoringArea] = {}
        self._zones: dict[int, MonitoringZone] = {}
        self._evaluations: dict[int, HotspotRiskEvaluation] = {}
        self._next_user_id = 1
        self._next_session_id = 1
        self._next_audit_log_id = 1
        self.force_error_on_alert_flush: Exception | None = None

    def add(self, obj) -> None:
        self._pending.append(obj)

    def flush(self) -> None:
        if self.force_error_on_alert_flush is not None:
            error = self.force_error_on_alert_flush
            self.force_error_on_alert_flush = None
            raise error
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
            elif isinstance(obj, FireAlert):
                self._alerts[obj.alert_id] = obj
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
        table = {
            FireAlert: self._alerts,
            SatelliteHotspot: self._hotspots,
            MonitoringArea: self._areas,
            MonitoringZone: self._zones,
            HotspotRiskEvaluation: self._evaluations,
        }.get(entity)
        if table is None:
            raise NotImplementedError(f"FakeSession.scalar does not support {entity}")
        candidates = list(table.values())
        for criterion in stmt._where_criteria:
            candidates = [row for row in candidates if _criterion_matches(row, criterion)]
        return candidates[0] if candidates else None

    def scalars(self, stmt):
        entity = stmt.column_descriptions[0]["entity"]
        assert entity is FireAlert
        candidates = list(self._alerts.values())
        for criterion in stmt._where_criteria:
            candidates = [row for row in candidates if _criterion_matches(row, criterion)]
        ordered = sorted(candidates, key=lambda row: (row.created_at, row.alert_id), reverse=True)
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
        created_at=datetime(2026, 7, 27, 8, 0, 0),
        updated_at=datetime(2026, 7, 27, 8, 0, 0),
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


def test_list_requires_authentication(client, fake_db):
    assert client.get("/api/fire-alerts").status_code == 401


def test_detail_requires_authentication(client, fake_db):
    _seed_alert(fake_db)
    assert client.get("/api/fire-alerts/1").status_code == 401


def test_acknowledge_requires_authentication(client, fake_db):
    _seed_alert(fake_db)
    assert client.post("/api/fire-alerts/1/acknowledge").status_code == 401


def test_resolve_requires_authentication(client, fake_db):
    _seed_alert(fake_db)
    assert client.post("/api/fire-alerts/1/resolve").status_code == 401


# ---- RBAC: GET list/detail -- every role allowed -----------------------


@pytest.mark.parametrize("role", ["admin", "operator", "field_officer", "viewer"])
def test_every_role_can_list(client, fake_db, role):
    _seed_user(fake_db, role=role)
    _login(client)
    assert client.get("/api/fire-alerts").status_code == 200


@pytest.mark.parametrize("role", ["admin", "operator", "field_officer", "viewer"])
def test_every_role_can_get_detail(client, fake_db, role):
    _seed_user(fake_db, role=role)
    _seed_alert(fake_db)
    _login(client)
    assert client.get("/api/fire-alerts/1").status_code == 200


# ---- RBAC: acknowledge --------------------------------------------------


@pytest.mark.parametrize("role", ["admin", "operator", "field_officer"])
def test_acknowledge_allowed_roles(client, fake_db, role):
    _seed_user(fake_db, role=role)
    _seed_alert(fake_db)
    _login(client)
    response = client.post("/api/fire-alerts/1/acknowledge", headers=_csrf_headers(client))
    assert response.status_code == 200


def test_acknowledge_denies_viewer(client, fake_db):
    _seed_user(fake_db, role="viewer")
    _seed_alert(fake_db)
    _login(client)
    response = client.post("/api/fire-alerts/1/acknowledge", headers=_csrf_headers(client))
    assert response.status_code == 403


# ---- RBAC: resolve -------------------------------------------------------


@pytest.mark.parametrize("role", ["admin", "operator"])
def test_resolve_allowed_roles(client, fake_db, role):
    _seed_user(fake_db, role=role)
    _seed_alert(fake_db)
    _login(client)
    response = client.post("/api/fire-alerts/1/resolve", headers=_csrf_headers(client))
    assert response.status_code == 200


@pytest.mark.parametrize("role", ["field_officer", "viewer"])
def test_resolve_denies_roles(client, fake_db, role):
    _seed_user(fake_db, role=role)
    _seed_alert(fake_db)
    _login(client)
    response = client.post("/api/fire-alerts/1/resolve", headers=_csrf_headers(client))
    assert response.status_code == 403


# ---- CSRF -----------------------------------------------------------------


def test_acknowledge_requires_csrf_header(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _login(client)
    response = client.post("/api/fire-alerts/1/acknowledge")
    assert response.status_code == 403


def test_resolve_requires_csrf_header(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _login(client)
    response = client.post("/api/fire-alerts/1/resolve")
    assert response.status_code == 403


def test_list_does_not_require_csrf_header(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    assert client.get("/api/fire-alerts").status_code == 200


def test_detail_does_not_require_csrf_header(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _login(client)
    assert client.get("/api/fire-alerts/1").status_code == 200


# ---- action endpoints accept no body -------------------------------------


def test_acknowledge_accepts_no_body(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _login(client)
    response = client.post("/api/fire-alerts/1/acknowledge", headers=_csrf_headers(client))
    assert response.status_code == 200


def test_acknowledge_with_unexpected_body_still_succeeds_and_ignores_it(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _login(client)
    response = client.post(
        "/api/fire-alerts/1/acknowledge", json={"ignored": "value"}, headers=_csrf_headers(client)
    )
    assert response.status_code == 200
    assert response.json()["alert_status"] == "acknowledged"


# ---- 404 / 409 --------------------------------------------------------


def test_get_missing_alert_returns_404(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    assert client.get("/api/fire-alerts/999").status_code == 404


def test_acknowledge_missing_alert_returns_404(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    response = client.post("/api/fire-alerts/999/acknowledge", headers=_csrf_headers(client))
    assert response.status_code == 404


def test_acknowledge_already_acknowledged_returns_409(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db, alert_status="acknowledged", acknowledged_at=datetime(2026, 7, 27, 9, 0, 0), acknowledged_by=1)
    _login(client)
    response = client.post("/api/fire-alerts/1/acknowledge", headers=_csrf_headers(client))
    assert response.status_code == 409


def test_resolve_already_resolved_returns_409(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db, alert_status="resolved", resolved_at=datetime(2026, 7, 27, 9, 0, 0), resolved_by=1)
    _login(client)
    response = client.post("/api/fire-alerts/1/resolve", headers=_csrf_headers(client))
    assert response.status_code == 409


def test_acknowledge_resolved_returns_409(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db, alert_status="resolved", resolved_at=datetime(2026, 7, 27, 9, 0, 0), resolved_by=1)
    _login(client)
    response = client.post("/api/fire-alerts/1/acknowledge", headers=_csrf_headers(client))
    assert response.status_code == 409


# ---- direct open->resolved and acknowledged->resolved --------------------


def test_direct_open_to_resolved_leaves_acknowledgement_null(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db, alert_status="open")
    _login(client)
    response = client.post("/api/fire-alerts/1/resolve", headers=_csrf_headers(client))
    assert response.status_code == 200
    body = response.json()
    assert body["alert_status"] == "resolved"
    assert body["acknowledged_at"] is None
    assert body["acknowledged_by"] is None
    assert body["resolved_at"] is not None


def test_acknowledged_then_resolved(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db, alert_status="open")
    _login(client)
    client.post("/api/fire-alerts/1/acknowledge", headers=_csrf_headers(client))
    response = client.post("/api/fire-alerts/1/resolve", headers=_csrf_headers(client))
    assert response.status_code == 200
    body = response.json()
    assert body["alert_status"] == "resolved"
    assert body["acknowledged_at"] is not None
    assert body["resolved_at"] is not None


# ---- validation errors -----------------------------------------------------


def test_list_rejects_invalid_alert_status(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    response = client.get("/api/fire-alerts", params={"alert_status": "not-a-real-status"})
    assert response.status_code == 422


def test_list_rejects_invalid_severity(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    response = client.get("/api/fire-alerts", params={"severity": "low"})
    assert response.status_code == 422


def test_list_rejects_negative_skip(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    assert client.get("/api/fire-alerts", params={"skip": -1}).status_code == 422


def test_list_rejects_limit_above_100(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    assert client.get("/api/fire-alerts", params={"limit": 101}).status_code == 422


def test_list_rejects_non_positive_monitoring_area_id(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    assert client.get("/api/fire-alerts", params={"monitoring_area_id": 0}).status_code == 422


# ---- list filters -----------------------------------------------------------


def test_list_filters_by_alert_status(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db, alert_id=1, risk_evaluation_id=1, alert_status="open")
    _seed_alert(fake_db, alert_id=2, risk_evaluation_id=2, alert_status="resolved", resolved_at=datetime(2026, 7, 27, 9, 0, 0), resolved_by=1)
    _login(client)
    response = client.get("/api/fire-alerts", params={"alert_status": "resolved"})
    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["alert_status"] == "resolved"


def test_list_returns_newest_first(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db, alert_id=1, risk_evaluation_id=1, created_at=datetime(2026, 7, 27, 8, 0, 0))
    _seed_alert(fake_db, alert_id=2, risk_evaluation_id=2, created_at=datetime(2026, 7, 27, 9, 0, 0))
    _login(client)
    response = client.get("/api/fire-alerts")
    assert response.status_code == 200
    ids = [row["alert_id"] for row in response.json()]
    assert ids == [2, 1]


# ---- safe detail projection ---------------------------------------------


def test_detail_includes_safe_context_and_no_forbidden_fields(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    fake_db._hotspots[1] = SatelliteHotspot(
        hotspot_id=1,
        provider="NASA_FIRMS",
        source_dataset="VIIRS",
        latitude=19.0,
        longitude=100.0,
        acquisition_date=datetime(2026, 7, 27).date(),
        detected_at_utc=datetime(2026, 7, 27, 7, 30, 0),
        raw_payload={"secret": "should-not-leak"},
        monitoring_area_id=1,
        is_within_monitoring_scope=True,
        ingestion_run_id=1,
        dedup_fingerprint="a" * 64,
    )
    fake_db._areas[1] = MonitoringArea(
        monitoring_area_id=1,
        area_code="AREA-1",
        area_name="Fictional Area",
        province_name="Fictional Province",
        district_name="Fictional District",
        buffer_meter=0,
        is_active=True,
        boundary_geojson={"type": "Polygon", "coordinates": [[[0, 0]]]},
    )
    fake_db._evaluations[1] = HotspotRiskEvaluation(
        evaluation_id=1,
        hotspot_id=1,
        policy_id=1,
        policy_version="phase3b-v1",
        input_fingerprint="c" * 64,
        evaluation_status="scored",
        monitoring_area_id=1,
        zone_id=1,
        base_score=50,
        zone_adjustment=10,
        raw_score=60,
        final_score=80,
        risk_level="high",
        contributions=[{"factor": "frp", "value": 10}],
        reason_codes=["high_frp"],
        confirmed_normal_source_ids=[],
        valid_permission_ids=[],
        requires_full_evaluation=True,
    )
    _login(client)

    response = client.get("/api/fire-alerts/1")
    assert response.status_code == 200
    body = response.json()
    assert body["context"]["latitude"] == 19.0
    assert body["context"]["reason_codes"] == ["high_frp"]
    body_text = response.text
    for forbidden in ("password", "secret", "should-not-leak", "boundary", "Polygon"):
        assert forbidden not in body_text


# ---- audit -----------------------------------------------------------


def test_acknowledge_writes_exactly_one_audit_row(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _login(client)
    audit_count_after_login = len(fake_db._audit_logs)

    client.post("/api/fire-alerts/1/acknowledge", headers=_csrf_headers(client))

    assert len(fake_db._audit_logs) == audit_count_after_login + 1
    audit = next(log for log in fake_db._audit_logs.values() if log.action == "fire_alert.acknowledged")
    assert audit.result == "success"


def test_failed_acknowledge_writes_no_extra_audit_row(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db, alert_status="resolved", resolved_at=datetime(2026, 7, 27, 9, 0, 0), resolved_by=1)
    _login(client)
    audit_count_after_login = len(fake_db._audit_logs)

    client.post("/api/fire-alerts/1/acknowledge", headers=_csrf_headers(client))

    assert len(fake_db._audit_logs) == audit_count_after_login


def test_acknowledge_audit_metadata_excludes_sensitive_fields(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _login(client)

    client.post("/api/fire-alerts/1/acknowledge", headers=_csrf_headers(client))

    audit = next(log for log in fake_db._audit_logs.values() if log.action == "fire_alert.acknowledged")
    assert set(audit.metadata_json.keys()) == {
        "previous_status",
        "new_status",
        "severity",
        "monitoring_area_id",
        "zone_id",
    }


# ---- persistence failure sanitized ---------------------------------------


def test_acknowledge_persistence_error_returns_503_without_raw_text(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _login(client)
    fake_db.force_error_on_alert_flush = OperationalError(
        "UPDATE fire_alert SET secret='x'", {}, Exception("simulated connection lost: hunter2")
    )

    response = client.post("/api/fire-alerts/1/acknowledge", headers=_csrf_headers(client))

    assert response.status_code == 503
    body_text = response.text
    assert "hunter2" not in body_text
    assert "UPDATE" not in body_text


# ---- exactly four routes, no create/update/delete/reopen ------------------


def test_no_create_route_registered():
    routes = [
        route
        for route in app.routes
        if getattr(route, "path", None) == "/api/fire-alerts"
        and "POST" in getattr(route, "methods", set())
    ]
    assert routes == []


def test_no_put_patch_delete_route_on_detail():
    for method in ("PUT", "PATCH", "DELETE"):
        routes = [
            route
            for route in app.routes
            if getattr(route, "path", None) == "/api/fire-alerts/{alert_id}"
            and method in getattr(route, "methods", set())
        ]
        assert routes == []


def test_no_reopen_or_notification_route():
    fire_alert_routes = [
        getattr(route, "path", "") for route in app.routes if "fire-alerts" in getattr(route, "path", "")
    ]
    for path in fire_alert_routes:
        assert "reopen" not in path
        assert "notify" not in path
        assert "notification" not in path


def test_exactly_the_approved_fire_alert_routes():
    # Phase 3D's original four routes, Phase 4B's three read-only/
    # seen-mutation notification routes (summary/updates/seen), and
    # Phase 4F1's four field-verification routes (list/submit/approve/
    # reject) -- no create/update/delete Alert route was ever added, and
    # verification never gains its own acknowledge/resolve-style route.
    fire_alert_route_method_pairs = set()
    for route in app.routes:
        path = getattr(route, "path", "")
        if "fire-alerts" not in path:
            continue
        for method in getattr(route, "methods", set()):
            if method == "HEAD":
                continue
            fire_alert_route_method_pairs.add((path, method))
    assert fire_alert_route_method_pairs == {
        ("/api/fire-alerts", "GET"),
        ("/api/fire-alerts/{alert_id}", "GET"),
        ("/api/fire-alerts/{alert_id}/acknowledge", "POST"),
        ("/api/fire-alerts/{alert_id}/resolve", "POST"),
        ("/api/fire-alerts/summary", "GET"),
        ("/api/fire-alerts/updates", "GET"),
        ("/api/fire-alerts/seen", "POST"),
        ("/api/fire-alerts/{alert_id}/verifications", "GET"),
        ("/api/fire-alerts/{alert_id}/verifications", "POST"),
        ("/api/fire-alerts/{alert_id}/verifications/{verification_id}/approve", "POST"),
        ("/api/fire-alerts/{alert_id}/verifications/{verification_id}/reject", "POST"),
    }


def test_router_registered_exactly_once():
    matching_routes = [
        route
        for route in app.routes
        if getattr(route, "path", None) == "/api/fire-alerts"
        and "GET" in getattr(route, "methods", set())
    ]
    assert len(matching_routes) == 1


# ---- existing routes remain available --------------------------------------


def test_burn_permission_routes_still_registered():
    matching_routes = [
        route
        for route in app.routes
        if getattr(route, "path", None) == "/api/burn-permissions"
        and "GET" in getattr(route, "methods", set())
    ]
    assert len(matching_routes) == 1


# ---- no frontend/network/FIRMS reference in endpoint module ----------------


def test_no_network_or_frontend_reference_in_endpoint_module():
    from pathlib import Path

    source_text = (
        Path(__file__).resolve().parent.parent / "app" / "api" / "endpoints" / "fire_alerts.py"
    ).read_text(encoding="utf-8")
    for forbidden in (
        "import requests",
        "import httpx",
        "urllib.request",
        "socket.",
        "fetch(",
        ".jsx",
        ".tsx",
        "FIRMS",
        "line_notify",
        "webhook",
    ):
        assert forbidden not in source_text
