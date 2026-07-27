"""Tests for AlertCandidateRepository (Phase 3C).

Deliberately uses a real, ephemeral, in-memory SQLite engine instead of
this project's usual hand-rolled FakeSession -- this repository's two
queries involve genuine relational logic (a correlated NOT EXISTS
subquery, strict ascending ordering, keyset-pagination LIMIT) that a
hand-rolled fake would either get subtly wrong or require fragile, deep
SQLAlchemy-internals introspection to replicate faithfully. SQLite
supports NOT EXISTS/ORDER BY/LIMIT identically enough to MySQL for this
narrow purpose, matching
tests/test_risk_evaluation_candidate_repository.py's own established
convention. No real network, no MySQL, no Docker -- the engine is a
fresh `sqlite:///:memory:` per test, discarded when the test ends.
"""

from datetime import datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.database import Base
from app.models.fire_alert import FireAlert
from app.models.hotspot_risk_evaluation import HotspotRiskEvaluation
from app.models.satellite_hotspot import SatelliteHotspot
from app.repositories.alert_candidate_repository import AlertCandidateRepository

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


def _make_hotspot(hotspot_id: int) -> SatelliteHotspot:
    return SatelliteHotspot(
        hotspot_id=hotspot_id,
        provider="NASA_FIRMS",
        source_dataset="VIIRS_NOAA20_NRT",
        latitude=18.5,
        longitude=100.5,
        acquisition_date=datetime(2026, 1, 1).date(),
        detected_at_utc=datetime(2026, 1, 1, 6, 0, 0),
        raw_payload={},
        ingestion_run_id=1,
        dedup_fingerprint=f"{'a' * 63}{hotspot_id % 10}",
    )


def _make_evaluation(
    evaluation_id: int, *, hotspot_id: int, evaluation_status: str, risk_level: str | None
) -> HotspotRiskEvaluation:
    is_scored = evaluation_status == "scored"
    return HotspotRiskEvaluation(
        evaluation_id=evaluation_id,
        hotspot_id=hotspot_id,
        policy_id=1,
        policy_version="phase3a-v1",
        input_fingerprint=f"{'b' * 63}{evaluation_id % 10}",
        evaluation_status=evaluation_status,
        monitoring_area_id=1 if is_scored else None,
        zone_id=1 if is_scored else None,
        base_score=40 if is_scored else None,
        zone_adjustment=0 if is_scored else None,
        raw_score=70 if is_scored else None,
        final_score=70 if is_scored else None,
        risk_level=risk_level if is_scored else None,
        contributions=[],
        reason_codes=[],
        confirmed_normal_source_ids=[],
        valid_permission_ids=[],
        requires_full_evaluation=True,
    )


def _make_alert(risk_evaluation_id: int, hotspot_id: int) -> FireAlert:
    return FireAlert(
        risk_evaluation_id=risk_evaluation_id,
        hotspot_id=hotspot_id,
        monitoring_area_id=1,
        zone_id=1,
        alert_type="fire_risk",
        severity="high",
        risk_score=70,
        alert_status="open",
        generation_policy_version="phase3c-v1",
    )


# ---- incremental candidate selection ---------------------------------------


def test_incremental_excludes_evaluations_that_already_have_an_alert(db):
    db.add(_make_hotspot(1))
    db.add(_make_evaluation(1, hotspot_id=1, evaluation_status="scored", risk_level="high"))
    db.add(_make_evaluation(2, hotspot_id=1, evaluation_status="scored", risk_level="critical"))
    db.add(_make_alert(risk_evaluation_id=1, hotspot_id=1))
    db.commit()

    repo = AlertCandidateRepository(db)
    candidates = repo.list_incremental_candidates(after_evaluation_id=None, limit=100)

    assert candidates == [2]


def test_incremental_excludes_low_watch_medium_risk_levels(db):
    db.add(_make_hotspot(1))
    db.add(_make_evaluation(1, hotspot_id=1, evaluation_status="scored", risk_level="low"))
    db.add(_make_evaluation(2, hotspot_id=1, evaluation_status="scored", risk_level="watch"))
    db.add(_make_evaluation(3, hotspot_id=1, evaluation_status="scored", risk_level="medium"))
    db.add(_make_evaluation(4, hotspot_id=1, evaluation_status="scored", risk_level="high"))
    db.commit()

    repo = AlertCandidateRepository(db)
    candidates = repo.list_incremental_candidates(after_evaluation_id=None, limit=100)

    assert candidates == [4]


def test_incremental_excludes_outside_scope_and_configuration_error(db):
    db.add(_make_hotspot(1))
    db.add(
        _make_evaluation(
            1, hotspot_id=1, evaluation_status="outside_monitoring_scope", risk_level=None
        )
    )
    db.add(_make_evaluation(2, hotspot_id=1, evaluation_status="configuration_error", risk_level=None))
    db.add(_make_evaluation(3, hotspot_id=1, evaluation_status="scored", risk_level="critical"))
    db.commit()

    repo = AlertCandidateRepository(db)
    candidates = repo.list_incremental_candidates(after_evaluation_id=None, limit=100)

    assert candidates == [3]


def test_incremental_second_run_finds_no_candidates_after_full_pass(db):
    db.add(_make_hotspot(1))
    db.add(_make_evaluation(1, hotspot_id=1, evaluation_status="scored", risk_level="high"))
    db.add(_make_alert(risk_evaluation_id=1, hotspot_id=1))
    db.commit()

    repo = AlertCandidateRepository(db)
    candidates = repo.list_incremental_candidates(after_evaluation_id=None, limit=100)

    assert candidates == []


def test_incremental_deterministic_ascending_order(db):
    db.add(_make_hotspot(1))
    for evaluation_id in (5, 1, 3, 2, 4):
        db.add(_make_evaluation(evaluation_id, hotspot_id=1, evaluation_status="scored", risk_level="high"))
    db.commit()

    repo = AlertCandidateRepository(db)
    candidates = repo.list_incremental_candidates(after_evaluation_id=None, limit=100)

    assert candidates == [1, 2, 3, 4, 5]


def test_incremental_keyset_pagination_continues_after_last_seen_id(db):
    db.add(_make_hotspot(1))
    for evaluation_id in range(1, 6):
        db.add(_make_evaluation(evaluation_id, hotspot_id=1, evaluation_status="scored", risk_level="critical"))
    db.commit()

    repo = AlertCandidateRepository(db)
    first_page = repo.list_incremental_candidates(after_evaluation_id=None, limit=2)
    assert first_page == [1, 2]

    second_page = repo.list_incremental_candidates(after_evaluation_id=first_page[-1], limit=2)
    assert second_page == [3, 4]

    third_page = repo.list_incremental_candidates(after_evaluation_id=second_page[-1], limit=2)
    assert third_page == [5]


def test_incremental_bounded_batch_size(db):
    db.add(_make_hotspot(1))
    for evaluation_id in range(1, 11):
        db.add(_make_evaluation(evaluation_id, hotspot_id=1, evaluation_status="scored", risk_level="high"))
    db.commit()

    repo = AlertCandidateRepository(db)
    page = repo.list_incremental_candidates(after_evaluation_id=None, limit=3)

    assert page == [1, 2, 3]


def test_incremental_empty_when_no_evaluations_exist(db):
    repo = AlertCandidateRepository(db)
    assert repo.list_incremental_candidates(after_evaluation_id=None, limit=100) == []


# ---- backfill candidate selection ------------------------------------------


def test_backfill_includes_previously_alerted_evaluations(db):
    db.add(_make_hotspot(1))
    db.add(_make_evaluation(1, hotspot_id=1, evaluation_status="scored", risk_level="high"))
    db.add(_make_evaluation(2, hotspot_id=1, evaluation_status="scored", risk_level="critical"))
    db.add(_make_alert(risk_evaluation_id=1, hotspot_id=1))
    db.commit()

    repo = AlertCandidateRepository(db)
    candidates = repo.list_backfill_candidates(after_evaluation_id=None, limit=100)

    assert candidates == [1, 2]


def test_backfill_excludes_ineligible_evaluations(db):
    db.add(_make_hotspot(1))
    db.add(_make_evaluation(1, hotspot_id=1, evaluation_status="scored", risk_level="low"))
    db.add(_make_evaluation(2, hotspot_id=1, evaluation_status="scored", risk_level="high"))
    db.commit()

    repo = AlertCandidateRepository(db)
    candidates = repo.list_backfill_candidates(after_evaluation_id=None, limit=100)

    assert candidates == [2]


def test_backfill_deterministic_ascending_order_and_pagination(db):
    db.add(_make_hotspot(1))
    for evaluation_id in (3, 1, 2):
        db.add(_make_evaluation(evaluation_id, hotspot_id=1, evaluation_status="scored", risk_level="critical"))
    db.commit()

    repo = AlertCandidateRepository(db)
    first_page = repo.list_backfill_candidates(after_evaluation_id=None, limit=2)
    assert first_page == [1, 2]

    second_page = repo.list_backfill_candidates(after_evaluation_id=first_page[-1], limit=2)
    assert second_page == [3]


def test_backfill_bounded_batch_size(db):
    db.add(_make_hotspot(1))
    for evaluation_id in range(1, 8):
        db.add(_make_evaluation(evaluation_id, hotspot_id=1, evaluation_status="scored", risk_level="high"))
    db.commit()

    repo = AlertCandidateRepository(db)
    page = repo.list_backfill_candidates(after_evaluation_id=None, limit=4)

    assert page == [1, 2, 3, 4]


# ---- read-only ----------------------------------------------------------


def test_repository_never_writes():
    from pathlib import Path

    source = (
        Path(__file__).resolve().parent.parent
        / "app"
        / "repositories"
        / "alert_candidate_repository.py"
    ).read_text(encoding="utf-8")
    assert "db.add(" not in source
    assert ".flush()" not in source
    assert ".commit()" not in source
    assert ".rollback()" not in source
