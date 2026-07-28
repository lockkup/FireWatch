"""HTTP-contract tests for GET /api/operations/map (Phase 4E).

Deliberately backed by a real, ephemeral, in-memory SQLite engine
(overriding get_db) instead of this project's usual hand-rolled
FakeSession -- this endpoint's underlying query (see
tests/test_operational_map_repository.py) involves a ROW_NUMBER()
window/subquery/outer-join that a hand-rolled fake session cannot
faithfully emulate. This extends the same real-SQLite precedent already
established for RiskEvaluationCandidateRepository one layer up, so this
file can prove the full authenticated request path (auth, RBAC, query
validation, response shape, safety) end to end. No real network, no
MySQL, no Docker -- the engine is a fresh `sqlite:///:memory:` per test,
discarded when the test ends.
"""

from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.core.security import hash_password
from app.main import app
from app.models.fire_alert import FireAlert
from app.models.hotspot_risk_evaluation import HotspotRiskEvaluation
from app.models.monitoring_area import MonitoringArea
from app.models.monitoring_zone import MonitoringZone
from app.models.satellite_hotspot import SatelliteHotspot
from app.models.user import AppUser

# No `import app.models` needed here (unlike
# tests/test_operational_map_repository.py) -- `from app.main import
# app` above already imports every endpoint router, which in turn
# imports every model this file needs onto Base.metadata.

DUMMY_PASSWORD = "correct-horse-battery-staple-12"


@pytest.fixture()
def db():
    # StaticPool + check_same_thread=False: FastAPI runs a sync path
    # operation function (like this router's) in a worker thread even
    # under TestClient -- plain `sqlite:///:memory:` hands that thread a
    # brand-new, empty in-memory database (SQLAlchemy's default pool for
    # SQLite is thread-local), so the app would see "no such table:
    # app_user". StaticPool keeps exactly one shared connection across
    # every thread, matching this project's own single-connection-per-
    # test intent.
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = Session(bind=engine)

    def _override_get_db():
        yield session

    app.dependency_overrides[get_db] = _override_get_db
    yield session
    app.dependency_overrides.pop(get_db, None)
    session.close()


@pytest.fixture()
def client(db):
    return TestClient(app)


def _seed_user(db: Session, **overrides) -> AppUser:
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
    db.add(user)
    db.commit()
    return user


def _login(client: TestClient, username: str = "officer.somchai") -> None:
    response = client.post("/api/auth/login", json={"username": username, "password": DUMMY_PASSWORD})
    assert response.status_code == 200


def _hotspot(db: Session, hotspot_id: int, *, detected_at_utc: datetime, lat: float = 18.5, lon: float = 100.5) -> None:
    db.add(
        SatelliteHotspot(
            hotspot_id=hotspot_id,
            provider="NASA_FIRMS",
            source_dataset="VIIRS_NOAA20_NRT",
            latitude=lat,
            longitude=lon,
            acquisition_date=detected_at_utc.date(),
            detected_at_utc=detected_at_utc,
            raw_payload={},
            ingestion_run_id=1,
            dedup_fingerprint=f"{'a' * 63}{hotspot_id % 10}",
        )
    )


def _evaluation(
    db: Session,
    evaluation_id: int,
    hotspot_id: int,
    *,
    status: str = "scored",
    risk_level: str | None = "high",
    final_score: int | None = 75,
    monitoring_area_id: int | None = 1,
    zone_id: int | None = 1,
) -> None:
    is_scored = status == "scored"
    db.add(
        HotspotRiskEvaluation(
            evaluation_id=evaluation_id,
            hotspot_id=hotspot_id,
            policy_id=10,
            policy_version="phase3a-v1",
            input_fingerprint=f"{'b' * 63}{evaluation_id % 10}",
            evaluation_status=status,
            monitoring_area_id=monitoring_area_id if is_scored else None,
            zone_id=zone_id if is_scored else None,
            base_score=10 if is_scored else None,
            zone_adjustment=5 if is_scored else None,
            raw_score=70 if is_scored else None,
            final_score=final_score if is_scored else None,
            risk_level=risk_level if is_scored else None,
            contributions=[],
            reason_codes=[] if is_scored else ["outside_all_monitoring_areas"],
            confirmed_normal_source_ids=[],
            valid_permission_ids=[],
            requires_full_evaluation=True,
        )
    )


def _alert(db: Session, alert_id: int, risk_evaluation_id: int, hotspot_id: int, **overrides) -> None:
    defaults = dict(
        alert_id=alert_id,
        risk_evaluation_id=risk_evaluation_id,
        hotspot_id=hotspot_id,
        monitoring_area_id=1,
        zone_id=1,
        alert_type="fire_risk",
        severity="high",
        risk_score=75,
        alert_status="open",
        generation_policy_version="phase3c-v1",
        created_at=datetime(2026, 7, 29, 8, 0, 0),
        updated_at=datetime(2026, 7, 29, 8, 0, 0),
    )
    defaults.update(overrides)
    db.add(FireAlert(**defaults))


def _area(db: Session, area_id: int = 1, **overrides) -> None:
    defaults = dict(
        monitoring_area_id=area_id,
        area_code=f"AREA-{area_id}",
        area_name="Area",
        province_name="Nan",
        district_name="Chaloem Phra Kiat",
        is_active=True,
    )
    defaults.update(overrides)
    db.add(MonitoringArea(**defaults))


def _zone(db: Session, zone_id: int = 1, monitoring_area_id: int = 1, **overrides) -> None:
    defaults = dict(
        zone_id=zone_id,
        monitoring_area_id=monitoring_area_id,
        area_type_id=1,
        zone_name="Zone",
        geometry_type="circle",
        geometry_geojson={"type": "Point", "coordinates": [100.5, 18.5]},
        geometry_version="a" * 64,
        center_latitude=18.5,
        center_longitude=100.5,
        radius_meter=500,
        is_active=True,
    )
    defaults.update(overrides)
    db.add(MonitoringZone(**defaults))


# ---- authentication / RBAC --------------------------------------------------


def test_requires_authentication(client, db):
    assert client.get("/api/operations/map").status_code == 401


@pytest.mark.parametrize("role", ["admin", "operator", "field_officer", "viewer"])
def test_every_role_receives_200(client, db, role):
    _seed_user(db, role=role)
    _login(client)
    assert client.get("/api/operations/map").status_code == 200


def test_no_csrf_header_required_for_get(client, db):
    _seed_user(db, role="viewer")
    _login(client)
    assert client.get("/api/operations/map").status_code == 200


# ---- response shape ----------------------------------------------------------


def test_response_has_exactly_the_documented_top_level_fields(client, db):
    _seed_user(db, role="admin")
    _login(client)
    body = client.get("/api/operations/map").json()
    assert set(body.keys()) == {
        "generated_at_utc",
        "monitoring_areas",
        "monitoring_zones",
        "events",
        "configuration_error_count",
        "truncated",
    }


def test_empty_database_returns_empty_lists(client, db):
    _seed_user(db, role="admin")
    _login(client)
    body = client.get("/api/operations/map").json()
    assert body["monitoring_areas"] == []
    assert body["monitoring_zones"] == []
    assert body["events"] == []
    assert body["configuration_error_count"] == 0
    assert body["truncated"] is False


def test_event_has_exactly_the_documented_fields(client, db):
    _seed_user(db, role="admin")
    _area(db)
    _zone(db)
    _hotspot(db, 1, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0))
    _evaluation(db, 1, 1)
    db.commit()
    _login(client)

    body = client.get("/api/operations/map").json()
    event = body["events"][0]
    assert set(event.keys()) == {
        "risk_evaluation_id",
        "hotspot_id",
        "monitoring_area_id",
        "zone_id",
        "latitude",
        "longitude",
        "detected_at_utc",
        "risk_level",
        "final_score",
        "evaluation_status",
        "policy_version",
        "alert_id",
        "alert_status",
        "alert_severity",
    }


# ---- latest-evaluation / configuration-error semantics -----------------------


def test_only_latest_scored_evaluation_is_returned(client, db):
    _seed_user(db, role="admin")
    _area(db)
    _zone(db)
    _hotspot(db, 1, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0))
    _evaluation(db, 1, 1, final_score=30, risk_level="watch")
    _evaluation(db, 2, 1, final_score=90, risk_level="critical")
    db.commit()
    _login(client)

    body = client.get("/api/operations/map").json()
    assert len(body["events"]) == 1
    assert body["events"][0]["risk_evaluation_id"] == 2
    assert body["events"][0]["final_score"] == 90


def test_configuration_error_evaluation_is_not_a_map_event_but_is_counted(client, db):
    _seed_user(db, role="admin")
    _hotspot(db, 1, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0))
    _evaluation(db, 1, 1, status="configuration_error", risk_level=None, final_score=None)
    db.commit()
    _login(client)

    body = client.get("/api/operations/map").json()
    assert body["events"] == []
    assert body["configuration_error_count"] == 1


# ---- alert relation / filters ------------------------------------------------


def test_event_with_alert_exposes_alert_fields(client, db):
    _seed_user(db, role="admin")
    _area(db)
    _zone(db)
    _hotspot(db, 1, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0))
    _evaluation(db, 1, 1, final_score=90, risk_level="critical")
    _alert(db, 1, 1, 1, severity="critical", alert_status="open")
    db.commit()
    _login(client)

    body = client.get("/api/operations/map").json()
    event = body["events"][0]
    assert event["alert_id"] == 1
    assert event["alert_status"] == "open"
    assert event["alert_severity"] == "critical"


def test_alert_only_filter(client, db):
    _seed_user(db, role="admin")
    _area(db)
    _zone(db)
    _hotspot(db, 1, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0))
    _hotspot(db, 2, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0))
    _evaluation(db, 1, 1)
    _evaluation(db, 2, 2)
    _alert(db, 1, 1, 1)
    db.commit()
    _login(client)

    body = client.get("/api/operations/map", params={"alert_only": "true"}).json()
    assert [event["hotspot_id"] for event in body["events"]] == [1]


def test_alert_status_filter(client, db):
    _seed_user(db, role="admin")
    _area(db)
    _zone(db)
    _hotspot(db, 1, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0))
    _hotspot(db, 2, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0))
    _evaluation(db, 1, 1)
    _evaluation(db, 2, 2)
    _alert(db, 1, 1, 1, alert_status="open")
    _alert(
        db,
        2,
        2,
        2,
        alert_status="resolved",
        resolved_at=datetime(2026, 7, 29, 9, 0, 0),
        resolved_by=1,
    )
    db.commit()
    _login(client)

    body = client.get("/api/operations/map", params={"alert_status": "open"}).json()
    assert [event["hotspot_id"] for event in body["events"]] == [1]


def test_monitoring_area_filter(client, db):
    _seed_user(db, role="admin")
    _area(db, 1)
    _area(db, 2)
    _hotspot(db, 1, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0))
    _hotspot(db, 2, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0))
    _evaluation(db, 1, 1, monitoring_area_id=1, zone_id=1)
    _evaluation(db, 2, 2, monitoring_area_id=2, zone_id=1)
    db.commit()
    _login(client)

    body = client.get("/api/operations/map", params={"monitoring_area_id": 2}).json()
    assert [event["hotspot_id"] for event in body["events"]] == [2]


def test_risk_level_filter(client, db):
    _seed_user(db, role="admin")
    _hotspot(db, 1, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0))
    _hotspot(db, 2, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0))
    _evaluation(db, 1, 1, risk_level="low", final_score=5)
    _evaluation(db, 2, 2, risk_level="critical", final_score=95)
    db.commit()
    _login(client)

    body = client.get("/api/operations/map", params={"risk_level": "critical"}).json()
    assert [event["hotspot_id"] for event in body["events"]] == [2]


# ---- query validation ---------------------------------------------------------


def test_invalid_risk_level_returns_422(client, db):
    _seed_user(db, role="admin")
    _login(client)
    response = client.get("/api/operations/map", params={"risk_level": "not-a-level"})
    assert response.status_code == 422


def test_invalid_alert_status_returns_422(client, db):
    _seed_user(db, role="admin")
    _login(client)
    response = client.get("/api/operations/map", params={"alert_status": "not-a-status"})
    assert response.status_code == 422


def test_zero_monitoring_area_id_returns_422(client, db):
    _seed_user(db, role="admin")
    _login(client)
    response = client.get("/api/operations/map", params={"monitoring_area_id": 0})
    assert response.status_code == 422


def test_negative_limit_returns_422(client, db):
    _seed_user(db, role="admin")
    _login(client)
    response = client.get("/api/operations/map", params={"limit": -1})
    assert response.status_code == 422


def test_limit_over_maximum_returns_422(client, db):
    _seed_user(db, role="admin")
    _login(client)
    response = client.get("/api/operations/map", params={"limit": 1001})
    assert response.status_code == 422


def test_invalid_date_range_returns_422(client, db):
    _seed_user(db, role="admin")
    _login(client)
    response = client.get(
        "/api/operations/map",
        params={
            "detected_from": "2026-07-29T10:00:00",
            "detected_to": "2026-07-29T06:00:00",
        },
    )
    assert response.status_code == 422


def test_equal_date_range_is_valid(client, db):
    _seed_user(db, role="admin")
    _login(client)
    response = client.get(
        "/api/operations/map",
        params={
            "detected_from": "2026-07-29T06:00:00",
            "detected_to": "2026-07-29T06:00:00",
        },
    )
    assert response.status_code == 200


# ---- limit / truncation -------------------------------------------------------


def test_truncated_true_when_more_events_exist_than_the_limit(client, db):
    _seed_user(db, role="admin")
    for hotspot_id in range(1, 6):
        _hotspot(db, hotspot_id, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0))
        _evaluation(db, hotspot_id, hotspot_id)
    db.commit()
    _login(client)

    body = client.get("/api/operations/map", params={"limit": 3}).json()
    assert len(body["events"]) == 3
    assert body["truncated"] is True


# ---- deactivated area/zone still shows the event -----------------------------


def test_deactivated_area_does_not_remove_its_event(client, db):
    _seed_user(db, role="admin")
    _area(db, 1, is_active=False)
    _hotspot(db, 1, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0))
    _evaluation(db, 1, 1, monitoring_area_id=1, zone_id=1)
    db.commit()
    _login(client)

    body = client.get("/api/operations/map").json()
    assert len(body["events"]) == 1
    area = next(a for a in body["monitoring_areas"] if a["monitoring_area_id"] == 1)
    assert area["is_active"] is False


# ---- safety: never leaks secrets/ORM/exceptions -----------------------------


def test_response_never_contains_forbidden_fields(client, db):
    _seed_user(db, role="admin")
    _area(db)
    _zone(db)
    _hotspot(db, 1, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0))
    _evaluation(db, 1, 1)
    _alert(db, 1, 1, 1)
    db.commit()
    _login(client)

    response = client.get("/api/operations/map")
    body_text = response.text
    for forbidden in (
        "DATABASE_URL",
        "FIRMS_MAP_KEY",
        "password",
        "secret",
        "Traceback",
        "mysql+pymysql",
        "<app.models",
        "dedup_fingerprint",
        "input_fingerprint",
        "raw_payload",
    ):
        assert forbidden not in body_text


# ---- route registration ------------------------------------------------------


def test_route_registered_exactly_once():
    matching = [route for route in app.routes if getattr(route, "path", None) == "/api/operations/map"]
    assert len(matching) == 1


def test_no_other_operations_routes_exist_besides_dashboard_and_map():
    all_operations_routes = sorted(
        (getattr(route, "path", ""), tuple(sorted(getattr(route, "methods", set()) - {"HEAD"})))
        for route in app.routes
        if "operations" in getattr(route, "path", "")
    )
    assert all_operations_routes == [
        ("/api/operations/dashboard", ("GET",)),
        ("/api/operations/map", ("GET",)),
    ]
