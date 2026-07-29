"""Tests for TrainingDatasetRepository (Phase 5.1).

Uses a real, ephemeral, in-memory SQLite engine (matching
tests/test_operational_map_repository.py's own convention) -- the join
across fire_alert_verification -> fire_alert -> hotspot_risk_evaluation ->
satellite_hotspot is genuine relational logic a hand-rolled FakeSession
would get subtly wrong. No real network, no MySQL, no Docker.
"""

from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from app.core.database import Base
from app.models.fire_alert import FireAlert
from app.models.fire_alert_verification import FireAlertVerification
from app.models.hotspot_risk_evaluation import HotspotRiskEvaluation
from app.models.satellite_hotspot import SatelliteHotspot
from app.repositories.training_dataset_repository import TrainingDatasetRepository

import app.models  # noqa: F401,E402


@pytest.fixture()
def db() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = Session(bind=engine)
    yield session
    session.close()


def _hotspot(hotspot_id: int, *, detected_at_utc: datetime = datetime(2026, 3, 15, 6, 30, 0), **overrides) -> SatelliteHotspot:
    defaults = dict(
        hotspot_id=hotspot_id,
        provider="NASA_FIRMS",
        source_dataset="VIIRS_NOAA20_NRT",
        satellite="NOAA-20",
        instrument="VIIRS",
        latitude=Decimal("18.500000"),
        longitude=Decimal("100.500000"),
        acquisition_date=detected_at_utc.date(),
        detected_at_utc=detected_at_utc,
        confidence_normalized=80,
        frp=Decimal("12.34"),
        brightness_primary=Decimal("330.50"),
        brightness_secondary=Decimal("290.10"),
        day_night="D",
        scan=Decimal("1.200"),
        track=Decimal("1.100"),
        raw_payload={"secret": "never exported"},
        ingestion_run_id=1,
        dedup_fingerprint=f"{'a' * 63}{hotspot_id % 10}",
    )
    defaults.update(overrides)
    return SatelliteHotspot(**defaults)


def _evaluation(
    evaluation_id: int,
    hotspot_id: int,
    *,
    status: str = "scored",
    monitoring_area_id: int | None = 1,
    zone_id: int | None = 1,
    valid_permission_ids: list | None = None,
    confirmed_normal_source_ids: list | None = None,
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
        final_score=75 if is_scored else None,
        risk_level="high" if is_scored else None,
        contributions=[],
        reason_codes=[] if is_scored else ["outside_all_monitoring_areas"],
        confirmed_normal_source_ids=confirmed_normal_source_ids or [],
        valid_permission_ids=valid_permission_ids or [],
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
    )
    defaults.update(overrides)
    return FireAlert(**defaults)


def _verification(verification_id: int, alert_id: int, **overrides) -> FireAlertVerification:
    defaults = dict(
        verification_id=verification_id,
        alert_id=alert_id,
        outcome="confirmed_fire",
        observation_method="field_visit",
        observed_at_utc=datetime(2026, 3, 15, 8, 0, 0),
        verification_note="a free-text note that must never be exported",
        review_status="approved",
        submitted_by=1,
        submitted_at=datetime(2026, 3, 15, 8, 0, 0),
        reviewed_by=2,
        reviewed_at=datetime(2026, 3, 15, 9, 0, 0),
        review_note="a review note that must never be exported",
    )
    defaults.update(overrides)
    return FireAlertVerification(**defaults)


def _seed_one_eligible_chain(db: Session, *, verification_id: int = 1, alert_id: int = 1, evaluation_id: int = 1, hotspot_id: int = 1, **verification_overrides) -> None:
    db.add(_hotspot(hotspot_id))
    db.add(_evaluation(evaluation_id, hotspot_id))
    db.add(_alert(alert_id, evaluation_id, hotspot_id))
    db.add(_verification(verification_id, alert_id, **verification_overrides))
    db.commit()


# ---- eligibility ------------------------------------------------------------


def test_approved_confirmed_fire_is_included(db):
    _seed_one_eligible_chain(db, outcome="confirmed_fire", review_status="approved")
    rows = TrainingDatasetRepository(db).list_eligible_source_rows()
    assert [r.verification_id for r in rows] == [1]
    assert rows[0].outcome == "confirmed_fire"
    assert rows[0].review_status == "approved"


def test_approved_no_fire_is_included(db):
    _seed_one_eligible_chain(db, outcome="no_fire", review_status="approved")
    rows = TrainingDatasetRepository(db).list_eligible_source_rows()
    assert [r.verification_id for r in rows] == [1]


def test_approved_inconclusive_is_excluded(db):
    _seed_one_eligible_chain(db, outcome="inconclusive", review_status="approved")
    rows = TrainingDatasetRepository(db).list_eligible_source_rows()
    assert rows == []


def test_pending_review_is_excluded(db):
    _seed_one_eligible_chain(
        db, outcome="confirmed_fire", review_status="pending_review", reviewed_by=None, reviewed_at=None, review_note=None
    )
    rows = TrainingDatasetRepository(db).list_eligible_source_rows()
    assert rows == []


def test_rejected_is_excluded(db):
    _seed_one_eligible_chain(db, outcome="confirmed_fire", review_status="rejected")
    rows = TrainingDatasetRepository(db).list_eligible_source_rows()
    assert rows == []


# ---- lineage ------------------------------------------------------------


def test_exact_risk_evaluation_id_is_used_not_the_latest(db):
    db.add(_hotspot(1))
    db.add(_evaluation(1, 1, valid_permission_ids=[]))
    db.add(_evaluation(2, 1, valid_permission_ids=[99]))  # a later, unrelated evaluation
    db.add(_alert(1, 1, 1))  # alert references evaluation 1, not the later evaluation 2
    db.add(_verification(1, 1))
    db.commit()

    rows = TrainingDatasetRepository(db).list_eligible_source_rows()
    assert len(rows) == 1
    assert rows[0].risk_evaluation_id == 1
    assert rows[0].valid_permission_ids == []


def test_alert_evaluation_hotspot_mismatch_is_surfaced_not_hidden(db):
    db.add(_hotspot(1))
    db.add(_hotspot(2))
    db.add(_evaluation(1, 1))
    # alert claims hotspot_id=2 even though its risk_evaluation_id=1 evaluation was for hotspot_id=1
    db.add(_alert(1, 1, 2))
    db.add(_verification(1, 1))
    db.commit()

    rows = TrainingDatasetRepository(db).list_eligible_source_rows()
    assert len(rows) == 1
    assert rows[0].alert_hotspot_id == 2
    assert rows[0].evaluation_hotspot_id == 1


def test_non_scored_evaluation_status_is_surfaced_not_silently_dropped(db):
    db.add(_hotspot(1))
    db.add(_evaluation(1, 1, status="configuration_error"))
    db.add(_alert(1, 1, 1))
    db.add(_verification(1, 1))
    db.commit()

    rows = TrainingDatasetRepository(db).list_eligible_source_rows()
    assert len(rows) == 1
    assert rows[0].evaluation_status == "configuration_error"


def test_one_verification_produces_exactly_one_row(db):
    _seed_one_eligible_chain(db)
    rows = TrainingDatasetRepository(db).list_eligible_source_rows()
    assert len(rows) == 1


def test_burn_permission_and_normal_source_id_lists_pass_through(db):
    db.add(_hotspot(1))
    db.add(_evaluation(1, 1, valid_permission_ids=[7, 8], confirmed_normal_source_ids=[3]))
    db.add(_alert(1, 1, 1))
    db.add(_verification(1, 1))
    db.commit()

    rows = TrainingDatasetRepository(db).list_eligible_source_rows()
    assert rows[0].valid_permission_ids == [7, 8]
    assert rows[0].confirmed_normal_source_ids == [3]


# ---- ordering and limit ------------------------------------------------------------


def test_ordering_is_deterministic_by_verification_id_ascending(db):
    db.add(_hotspot(1))
    db.add(_evaluation(1, 1))
    db.add(_alert(1, 1, 1))
    db.add(_verification(3, 1))
    db.add(_verification(1, 1))
    db.add(_verification(2, 1))
    db.commit()

    rows = TrainingDatasetRepository(db).list_eligible_source_rows()
    assert [r.verification_id for r in rows] == [1, 2, 3]


def test_limit_bounds_the_result_set(db):
    db.add(_hotspot(1))
    db.add(_evaluation(1, 1))
    db.add(_alert(1, 1, 1))
    for verification_id in (1, 2, 3):
        db.add(_verification(verification_id, 1))
    db.commit()

    rows = TrainingDatasetRepository(db).list_eligible_source_rows(limit=2)
    assert [r.verification_id for r in rows] == [1, 2]


# ---- one bounded query, no N+1 ------------------------------------------------------------


def test_list_eligible_source_rows_issues_exactly_one_query(db):
    db.add(_hotspot(1))
    db.add(_evaluation(1, 1))
    db.add(_alert(1, 1, 1))
    for verification_id in (1, 2, 3):
        db.add(_verification(verification_id, 1))
    db.commit()

    statements = []
    event.listen(
        db.bind,
        "before_cursor_execute",
        lambda conn, cursor, statement, parameters, context, executemany: statements.append(statement),
    )
    TrainingDatasetRepository(db).list_eligible_source_rows()

    select_statements = [s for s in statements if s.strip().upper().startswith("SELECT")]
    assert len(select_statements) == 1


# ---- read-only proof ------------------------------------------------------------


def test_repository_performs_no_session_mutation(db):
    _seed_one_eligible_chain(db)
    TrainingDatasetRepository(db).list_eligible_source_rows()
    assert db.new == set() or len(db.new) == 0
    assert db.dirty == set() or len(db.dirty) == 0
    assert db.deleted == set() or len(db.deleted) == 0


def test_repository_source_has_no_mutation_calls():
    source = (
        Path(__file__).resolve().parent.parent
        / "app"
        / "repositories"
        / "training_dataset_repository.py"
    ).read_text(encoding="utf-8")
    for forbidden in (
        "self._db.add(",
        "self._db.flush(",
        "self._db.commit(",
        "self._db.rollback(",
        "self._db.delete(",
        ".with_for_update(",
    ):
        assert forbidden not in source


def test_repository_exposes_exactly_the_approved_public_methods():
    public_methods = {
        name for name in dir(TrainingDatasetRepository) if not name.startswith("_")
    }
    assert public_methods == {"list_eligible_source_rows"}


# ---- MySQL dialect compilation ------------------------------------------------------------


def test_statement_compiles_under_mysql_dialect():
    from sqlalchemy.dialects import mysql

    repo = TrainingDatasetRepository(db=None)
    stmt = repo._build_statement(limit=None)
    compiled = str(stmt.compile(dialect=mysql.dialect(), compile_kwargs={"literal_binds": True}))
    assert "fire_alert_verification" in compiled
    assert "fire_alert" in compiled
    assert "hotspot_risk_evaluation" in compiled
    assert "satellite_hotspot" in compiled
