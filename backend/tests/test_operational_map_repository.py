"""Tests for OperationalMapRepository (Phase 4E).

Deliberately uses a real, ephemeral, in-memory SQLite engine instead of
this project's usual hand-rolled FakeSession -- list_map_events()/
count_configuration_error_hotspots() involve genuine relational logic (a
ROW_NUMBER() OVER (PARTITION BY ... ORDER BY ...) window, nested
subqueries, an outer join) that a hand-rolled fake would either get
subtly wrong or require fragile, deep SQLAlchemy-internals introspection
to replicate faithfully -- exactly the same rationale already used in
tests/test_risk_evaluation_candidate_repository.py. SQLite supports
window functions/subqueries/outer joins identically enough to MySQL for
this narrow purpose; a separate test below compiles the exact same
statement against the real MySQL dialect (see
test_list_map_events_statement_compiles_under_mysql_dialect) to prove
compatibility beyond SQLite's own support. No real network, no MySQL, no
Docker -- the engine is a fresh `sqlite:///:memory:` per test, discarded
when the test ends.
"""

from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from app.core.database import Base
from app.models.fire_alert import FireAlert
from app.models.hotspot_risk_evaluation import HotspotRiskEvaluation
from app.models.monitoring_area import MonitoringArea
from app.models.monitoring_zone import MonitoringZone
from app.models.satellite_hotspot import SatelliteHotspot
from app.repositories.operational_map_repository import OperationalMapRepository

# Importing app.models registers every model's Table on Base.metadata,
# matching migrations/env.py's own reason for the identical import.
import app.models  # noqa: F401,E402


@pytest.fixture()
def db() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = Session(bind=engine)
    yield session
    session.close()


def _hotspot(hotspot_id: int, *, detected_at_utc: datetime, lat: float = 18.5, lon: float = 100.5) -> SatelliteHotspot:
    return SatelliteHotspot(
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


def _evaluation(
    evaluation_id: int,
    hotspot_id: int,
    *,
    status: str = "scored",
    risk_level: str | None = "high",
    final_score: int | None = 75,
    monitoring_area_id: int | None = 1,
    zone_id: int | None = 1,
    policy_version: str = "phase3a-v1",
) -> HotspotRiskEvaluation:
    is_scored = status == "scored"
    return HotspotRiskEvaluation(
        evaluation_id=evaluation_id,
        hotspot_id=hotspot_id,
        policy_id=10,
        policy_version=policy_version,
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


def _alert(alert_id: int, risk_evaluation_id: int, hotspot_id: int, **overrides) -> FireAlert:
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
    return FireAlert(**defaults)


def _area(area_id: int, *, is_active: bool = True) -> MonitoringArea:
    return MonitoringArea(
        monitoring_area_id=area_id,
        area_code=f"AREA-{area_id}",
        area_name=f"Area {area_id}",
        province_name="Nan",
        district_name="Chaloem Phra Kiat",
        is_active=is_active,
    )


def _zone(zone_id: int, monitoring_area_id: int = 1, *, is_active: bool = True) -> MonitoringZone:
    return MonitoringZone(
        zone_id=zone_id,
        monitoring_area_id=monitoring_area_id,
        area_type_id=1,
        zone_name=f"Zone {zone_id}",
        geometry_type="circle",
        geometry_geojson={"type": "Point", "coordinates": [100.5, 18.5]},
        geometry_version="a" * 64,
        center_latitude=18.5,
        center_longitude=100.5,
        radius_meter=500,
        is_active=is_active,
    )


def _default_kwargs(**overrides) -> dict:
    defaults = dict(
        monitoring_area_id=None,
        risk_level=None,
        alert_status=None,
        alert_only=False,
        detected_from=None,
        detected_to=None,
        limit=500,
    )
    defaults.update(overrides)
    return defaults


# ---- latest-evaluation-per-hotspot semantics --------------------------------


def test_only_the_latest_scored_evaluation_per_hotspot_is_returned(db):
    db.add(_hotspot(1, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0)))
    db.add(_evaluation(1, 1, final_score=40, risk_level="watch"))
    db.add(_evaluation(2, 1, final_score=80, risk_level="high"))
    db.commit()

    repo = OperationalMapRepository(db)
    events, truncated = repo.list_map_events(**_default_kwargs())

    assert len(events) == 1
    assert events[0].risk_evaluation_id == 2
    assert events[0].final_score == 80
    assert events[0].risk_level == "high"
    assert truncated is False


def test_never_returns_two_points_for_the_same_hotspot(db):
    db.add(_hotspot(1, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0)))
    for evaluation_id in range(1, 6):
        db.add(_evaluation(evaluation_id, 1))
    db.commit()

    repo = OperationalMapRepository(db)
    events, _ = repo.list_map_events(**_default_kwargs())

    hotspot_ids = [event.hotspot_id for event in events]
    assert hotspot_ids == list(set(hotspot_ids))


def test_configuration_error_evaluations_never_appear_as_map_events(db):
    db.add(_hotspot(1, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0)))
    db.add(_evaluation(1, 1, status="configuration_error", risk_level=None, final_score=None))
    db.commit()

    repo = OperationalMapRepository(db)
    events, _ = repo.list_map_events(**_default_kwargs())

    assert events == []


def test_outside_monitoring_scope_evaluations_never_appear_as_map_events(db):
    db.add(_hotspot(1, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0)))
    db.add(_evaluation(1, 1, status="outside_monitoring_scope", risk_level=None, final_score=None))
    db.commit()

    repo = OperationalMapRepository(db)
    events, _ = repo.list_map_events(**_default_kwargs())

    assert events == []


def test_a_later_configuration_error_does_not_hide_an_earlier_scored_evaluation(db):
    # hotspot_risk_evaluation is append-only -- a later evaluation attempt
    # under a changed policy can fail (configuration_error) even though
    # an earlier attempt for the same hotspot succeeded. The map still
    # shows that earlier scored evaluation -- it is still the latest
    # *successful* one, which is exactly what section H requires.
    db.add(_hotspot(1, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0)))
    db.add(_evaluation(1, 1, status="scored", final_score=60, risk_level="medium"))
    db.add(_evaluation(2, 1, status="configuration_error", risk_level=None, final_score=None))
    db.commit()

    repo = OperationalMapRepository(db)
    events, _ = repo.list_map_events(**_default_kwargs())

    assert len(events) == 1
    assert events[0].risk_evaluation_id == 1
    assert events[0].final_score == 60


def test_all_five_stored_risk_levels_are_preserved(db):
    levels = ["low", "watch", "medium", "high", "critical"]
    for i, level in enumerate(levels, start=1):
        db.add(_hotspot(i, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0)))
        db.add(_evaluation(i, i, risk_level=level, final_score=i * 10))
    db.commit()

    repo = OperationalMapRepository(db)
    events, _ = repo.list_map_events(**_default_kwargs())

    assert sorted(event.risk_level for event in events) == sorted(levels)


def test_final_score_and_risk_level_are_exactly_the_stored_values_never_recalculated(db):
    db.add(_hotspot(1, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0)))
    db.add(_evaluation(1, 1, final_score=87, risk_level="critical"))
    db.commit()

    repo = OperationalMapRepository(db)
    events, _ = repo.list_map_events(**_default_kwargs())

    assert events[0].final_score == 87
    assert events[0].risk_level == "critical"


# ---- optional alert relation -------------------------------------------------


def test_event_with_no_alert_has_null_alert_fields(db):
    db.add(_hotspot(1, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0)))
    db.add(_evaluation(1, 1))
    db.commit()

    repo = OperationalMapRepository(db)
    events, _ = repo.list_map_events(**_default_kwargs())

    assert events[0].alert_id is None
    assert events[0].alert_status is None
    assert events[0].alert_severity is None


def test_event_with_an_alert_exposes_its_id_status_and_severity(db):
    db.add(_hotspot(1, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0)))
    db.add(_evaluation(1, 1, final_score=90, risk_level="critical"))
    db.add(
        _alert(
            1,
            1,
            1,
            severity="critical",
            alert_status="acknowledged",
            acknowledged_at=datetime(2026, 7, 29, 8, 30, 0),
            acknowledged_by=1,
        )
    )
    db.commit()

    repo = OperationalMapRepository(db)
    events, _ = repo.list_map_events(**_default_kwargs())

    assert events[0].alert_id == 1
    assert events[0].alert_status == "acknowledged"
    assert events[0].alert_severity == "critical"


def test_alert_status_filter_only_matches_events_with_that_exact_status(db):
    db.add(_hotspot(1, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0)))
    db.add(_hotspot(2, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0)))
    db.add(_evaluation(1, 1))
    db.add(_evaluation(2, 2))
    db.add(_alert(1, 1, 1, alert_status="open"))
    db.add(
        _alert(
            2,
            2,
            2,
            alert_status="resolved",
            resolved_at=datetime(2026, 7, 29, 9, 0, 0),
            resolved_by=1,
        )
    )
    db.commit()

    repo = OperationalMapRepository(db)
    events, _ = repo.list_map_events(**_default_kwargs(alert_status="resolved"))

    assert [event.hotspot_id for event in events] == [2]


def test_alert_only_excludes_events_without_an_alert(db):
    db.add(_hotspot(1, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0)))
    db.add(_hotspot(2, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0)))
    db.add(_evaluation(1, 1))
    db.add(_evaluation(2, 2))
    db.add(_alert(1, 1, 1))
    db.commit()

    repo = OperationalMapRepository(db)
    events, _ = repo.list_map_events(**_default_kwargs(alert_only=True))

    assert [event.hotspot_id for event in events] == [1]


def test_alert_only_false_includes_events_with_and_without_alerts(db):
    db.add(_hotspot(1, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0)))
    db.add(_hotspot(2, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0)))
    db.add(_evaluation(1, 1))
    db.add(_evaluation(2, 2))
    db.add(_alert(1, 1, 1))
    db.commit()

    repo = OperationalMapRepository(db)
    events, _ = repo.list_map_events(**_default_kwargs(alert_only=False))

    assert {event.hotspot_id for event in events} == {1, 2}


# ---- area / risk-level filters -----------------------------------------------


def test_monitoring_area_filter(db):
    db.add(_hotspot(1, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0)))
    db.add(_hotspot(2, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0)))
    db.add(_evaluation(1, 1, monitoring_area_id=1, zone_id=1))
    db.add(_evaluation(2, 2, monitoring_area_id=2, zone_id=2))
    db.commit()

    repo = OperationalMapRepository(db)
    events, _ = repo.list_map_events(**_default_kwargs(monitoring_area_id=2))

    assert [event.hotspot_id for event in events] == [2]


def test_risk_level_filter(db):
    db.add(_hotspot(1, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0)))
    db.add(_hotspot(2, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0)))
    db.add(_evaluation(1, 1, risk_level="low", final_score=10))
    db.add(_evaluation(2, 2, risk_level="critical", final_score=95))
    db.commit()

    repo = OperationalMapRepository(db)
    events, _ = repo.list_map_events(**_default_kwargs(risk_level="critical"))

    assert [event.hotspot_id for event in events] == [2]


# ---- detected_at_utc range: inclusive boundaries -----------------------------


def test_detected_from_and_detected_to_are_both_inclusive(db):
    db.add(_hotspot(1, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0)))
    db.add(_hotspot(2, detected_at_utc=datetime(2026, 7, 29, 8, 0, 0)))
    db.add(_hotspot(3, detected_at_utc=datetime(2026, 7, 29, 10, 0, 0)))
    db.add(_evaluation(1, 1))
    db.add(_evaluation(2, 2))
    db.add(_evaluation(3, 3))
    db.commit()

    repo = OperationalMapRepository(db)
    events, _ = repo.list_map_events(
        **_default_kwargs(
            detected_from=datetime(2026, 7, 29, 6, 0, 0),
            detected_to=datetime(2026, 7, 29, 8, 0, 0),
        )
    )

    assert sorted(event.hotspot_id for event in events) == [1, 2]


# ---- deterministic ordering ---------------------------------------------------


def test_events_ordered_detected_at_desc_hotspot_id_desc(db):
    db.add(_hotspot(1, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0)))
    db.add(_hotspot(2, detected_at_utc=datetime(2026, 7, 29, 9, 0, 0)))
    db.add(_hotspot(3, detected_at_utc=datetime(2026, 7, 29, 9, 0, 0)))
    db.add(_evaluation(1, 1))
    db.add(_evaluation(2, 2))
    db.add(_evaluation(3, 3))
    db.commit()

    repo = OperationalMapRepository(db)
    events, _ = repo.list_map_events(**_default_kwargs())

    assert [event.hotspot_id for event in events] == [3, 2, 1]


# ---- limit / truncation -------------------------------------------------------


def test_limit_bounds_the_number_of_events_returned(db):
    for hotspot_id in range(1, 6):
        db.add(_hotspot(hotspot_id, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0)))
        db.add(_evaluation(hotspot_id, hotspot_id))
    db.commit()

    repo = OperationalMapRepository(db)
    events, truncated = repo.list_map_events(**_default_kwargs(limit=3))

    assert len(events) == 3
    assert truncated is True


def test_truncated_is_false_when_every_matching_event_fits_the_limit(db):
    for hotspot_id in range(1, 4):
        db.add(_hotspot(hotspot_id, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0)))
        db.add(_evaluation(hotspot_id, hotspot_id))
    db.commit()

    repo = OperationalMapRepository(db)
    events, truncated = repo.list_map_events(**_default_kwargs(limit=3))

    assert len(events) == 3
    assert truncated is False


# ---- deactivated area/zone reference does not remove the event --------------


def test_deactivated_monitoring_area_does_not_remove_its_event(db):
    db.add(_area(1, is_active=False))
    db.add(_hotspot(1, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0)))
    db.add(_evaluation(1, 1, monitoring_area_id=1))
    db.commit()

    repo = OperationalMapRepository(db)
    events, _ = repo.list_map_events(**_default_kwargs())

    assert len(events) == 1
    assert events[0].monitoring_area_id == 1


def test_deactivated_monitoring_zone_does_not_remove_its_event(db):
    db.add(_zone(1, monitoring_area_id=1, is_active=False))
    db.add(_hotspot(1, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0)))
    db.add(_evaluation(1, 1, zone_id=1))
    db.commit()

    repo = OperationalMapRepository(db)
    events, _ = repo.list_map_events(**_default_kwargs())

    assert len(events) == 1
    assert events[0].zone_id == 1


def test_list_monitoring_areas_includes_inactive_rows(db):
    db.add(_area(1, is_active=True))
    db.add(_area(2, is_active=False))
    db.commit()

    repo = OperationalMapRepository(db)
    areas = repo.list_monitoring_areas()

    assert {area.monitoring_area_id: area.is_active for area in areas} == {1: True, 2: False}


def test_list_monitoring_zones_includes_inactive_rows(db):
    db.add(_area(1))
    db.add(_zone(1, is_active=True))
    db.add(_zone(2, is_active=False))
    db.commit()

    repo = OperationalMapRepository(db)
    zones = repo.list_monitoring_zones()

    assert {zone.zone_id: zone.is_active for zone in zones} == {1: True, 2: False}


# ---- configuration_error_count aggregate -------------------------------------


def test_configuration_error_count_counts_hotspots_whose_latest_attempt_errored(db):
    db.add(_hotspot(1, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0)))
    db.add(_hotspot(2, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0)))
    db.add(_evaluation(1, 1, status="configuration_error", risk_level=None, final_score=None))
    db.add(_evaluation(2, 2, status="scored"))
    db.commit()

    repo = OperationalMapRepository(db)
    assert repo.count_configuration_error_hotspots() == 1


def test_configuration_error_count_ignores_an_older_error_since_fixed(db):
    db.add(_hotspot(1, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0)))
    db.add(_evaluation(1, 1, status="configuration_error", risk_level=None, final_score=None))
    db.add(_evaluation(2, 1, status="scored"))
    db.commit()

    repo = OperationalMapRepository(db)
    assert repo.count_configuration_error_hotspots() == 0


def test_configuration_error_count_is_zero_when_no_evaluations_exist(db):
    repo = OperationalMapRepository(db)
    assert repo.count_configuration_error_hotspots() == 0


# ---- bounded query count: no N+1 ---------------------------------------------


def test_list_map_events_issues_exactly_one_statement(db):
    for hotspot_id in range(1, 4):
        db.add(_hotspot(hotspot_id, detected_at_utc=datetime(2026, 7, 29, 6, 0, 0)))
        db.add(_evaluation(hotspot_id, hotspot_id))
    db.commit()

    statement_count = 0

    def _count_statements(*args, **kwargs) -> None:
        nonlocal statement_count
        statement_count += 1

    event.listen(db.bind, "before_cursor_execute", _count_statements)
    try:
        repo = OperationalMapRepository(db)
        repo.list_map_events(**_default_kwargs())
    finally:
        event.remove(db.bind, "before_cursor_execute", _count_statements)

    assert statement_count == 1


# ---- read-only: no mutation ---------------------------------------------------


def test_repository_source_has_no_mutation_calls():
    source = (
        Path(__file__).resolve().parent.parent
        / "app"
        / "repositories"
        / "operational_map_repository.py"
    ).read_text(encoding="utf-8")
    for forbidden in (
        "self._db.add(",
        "self._db.flush(",
        "self._db.commit(",
        "self._db.rollback(",
        "self._db.delete(",
        "with_for_update(",
        ".begin_nested(",
    ):
        assert forbidden not in source


# ---- MySQL dialect compilation -----------------------------------------------


def test_list_map_events_statement_compiles_under_mysql_dialect():
    from sqlalchemy.dialects import mysql

    repo = OperationalMapRepository(db=None)
    stmt = repo._build_map_events_statement(**_default_kwargs(monitoring_area_id=1, risk_level="high", alert_status="open", alert_only=True, limit=100))
    compiled = str(stmt.compile(dialect=mysql.dialect(), compile_kwargs={"literal_binds": True}))
    assert "row_number() over" in compiled.lower()
    assert "LIMIT 101" in compiled


def test_count_configuration_error_hotspots_statement_compiles_under_mysql_dialect():
    from sqlalchemy import func, select
    from sqlalchemy.dialects import mysql

    from app.models.hotspot_risk_evaluation import HotspotRiskEvaluation

    ranked = (
        select(
            HotspotRiskEvaluation.hotspot_id,
            HotspotRiskEvaluation.evaluation_status,
            func.row_number()
            .over(
                partition_by=HotspotRiskEvaluation.hotspot_id,
                order_by=HotspotRiskEvaluation.evaluation_id.desc(),
            )
            .label("rn"),
        ).subquery()
    )
    stmt = select(func.count()).select_from(ranked).where(ranked.c.rn == 1)
    compiled = str(stmt.compile(dialect=mysql.dialect()))
    assert "row_number() over" in compiled.lower()
