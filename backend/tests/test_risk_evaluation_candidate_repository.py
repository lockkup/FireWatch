"""Tests for RiskEvaluationCandidateRepository (Phase 3B3).

Deliberately uses a real, ephemeral, in-memory SQLite engine instead of
this project's usual hand-rolled FakeSession -- this repository's two
queries involve genuine relational logic (a correlated NOT EXISTS
subquery, strict ascending ordering, keyset-pagination LIMIT) that a
hand-rolled fake would either get subtly wrong or require fragile,
deep SQLAlchemy-internals introspection to replicate faithfully. SQLite
supports NOT EXISTS/ORDER BY/LIMIT identically enough to MySQL for this
narrow purpose. This exact query logic is additionally proven against
real MySQL 8.4 in Scratch validation (see the Phase 3B3 final report).
No real network, no MySQL, no Docker -- the engine is a fresh
`sqlite:///:memory:` per test, discarded when the test ends.
"""

from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.database import Base
from app.models.hotspot_risk_evaluation import HotspotRiskEvaluation
from app.models.satellite_hotspot import SatelliteHotspot
from app.repositories.risk_evaluation_candidate_repository import RiskEvaluationCandidateRepository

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


def _make_evaluation(hotspot_id: int, policy_id: int) -> HotspotRiskEvaluation:
    return HotspotRiskEvaluation(
        hotspot_id=hotspot_id,
        policy_id=policy_id,
        policy_version="phase3a-v1",
        input_fingerprint=f"{'b' * 63}{hotspot_id % 10}",
        evaluation_status="outside_monitoring_scope",
        monitoring_area_id=None,
        zone_id=None,
        base_score=None,
        zone_adjustment=None,
        raw_score=None,
        final_score=None,
        risk_level=None,
        contributions=[],
        reason_codes=["outside_all_monitoring_areas"],
        confirmed_normal_source_ids=[],
        valid_permission_ids=[],
        requires_full_evaluation=True,
    )


# ---- incremental candidate selection ---------------------------------------


def test_incremental_excludes_hotspots_already_evaluated_under_this_policy(db):
    for hotspot_id in (1, 2, 3):
        db.add(_make_hotspot(hotspot_id))
    db.add(_make_evaluation(hotspot_id=1, policy_id=10))
    db.commit()

    repo = RiskEvaluationCandidateRepository(db)
    candidates = repo.list_incremental_candidates(10, after_hotspot_id=None, limit=100)

    assert candidates == [2, 3]


def test_incremental_includes_hotspot_evaluated_under_a_different_policy(db):
    db.add(_make_hotspot(1))
    db.add(_make_evaluation(hotspot_id=1, policy_id=999))  # a different, non-active policy
    db.commit()

    repo = RiskEvaluationCandidateRepository(db)
    candidates = repo.list_incremental_candidates(10, after_hotspot_id=None, limit=100)

    assert candidates == [1]


def test_incremental_second_run_finds_no_candidates_after_full_pass(db):
    for hotspot_id in (1, 2):
        db.add(_make_hotspot(hotspot_id))
        db.add(_make_evaluation(hotspot_id=hotspot_id, policy_id=10))
    db.commit()

    repo = RiskEvaluationCandidateRepository(db)
    candidates = repo.list_incremental_candidates(10, after_hotspot_id=None, limit=100)

    assert candidates == []


def test_incremental_deterministic_ascending_order(db):
    for hotspot_id in (5, 1, 3, 2, 4):
        db.add(_make_hotspot(hotspot_id))
    db.commit()

    repo = RiskEvaluationCandidateRepository(db)
    candidates = repo.list_incremental_candidates(10, after_hotspot_id=None, limit=100)

    assert candidates == [1, 2, 3, 4, 5]


def test_incremental_keyset_pagination_continues_after_last_seen_id(db):
    for hotspot_id in range(1, 6):
        db.add(_make_hotspot(hotspot_id))
    db.commit()

    repo = RiskEvaluationCandidateRepository(db)
    first_page = repo.list_incremental_candidates(10, after_hotspot_id=None, limit=2)
    assert first_page == [1, 2]

    second_page = repo.list_incremental_candidates(10, after_hotspot_id=first_page[-1], limit=2)
    assert second_page == [3, 4]

    third_page = repo.list_incremental_candidates(10, after_hotspot_id=second_page[-1], limit=2)
    assert third_page == [5]


def test_incremental_bounded_batch_size(db):
    for hotspot_id in range(1, 11):
        db.add(_make_hotspot(hotspot_id))
    db.commit()

    repo = RiskEvaluationCandidateRepository(db)
    page = repo.list_incremental_candidates(10, after_hotspot_id=None, limit=3)

    assert page == [1, 2, 3]


def test_incremental_empty_when_no_hotspots_exist(db):
    repo = RiskEvaluationCandidateRepository(db)
    assert repo.list_incremental_candidates(10, after_hotspot_id=None, limit=100) == []


# ---- backfill candidate selection ------------------------------------------


def test_backfill_includes_previously_evaluated_hotspots(db):
    for hotspot_id in (1, 2, 3):
        db.add(_make_hotspot(hotspot_id))
    db.add(_make_evaluation(hotspot_id=1, policy_id=10))
    db.add(_make_evaluation(hotspot_id=2, policy_id=10))
    db.commit()

    repo = RiskEvaluationCandidateRepository(db)
    candidates = repo.list_backfill_candidates(after_hotspot_id=None, limit=100)

    assert candidates == [1, 2, 3]


def test_backfill_deterministic_ascending_order_and_pagination(db):
    for hotspot_id in (3, 1, 2):
        db.add(_make_hotspot(hotspot_id))
    db.commit()

    repo = RiskEvaluationCandidateRepository(db)
    first_page = repo.list_backfill_candidates(after_hotspot_id=None, limit=2)
    assert first_page == [1, 2]

    second_page = repo.list_backfill_candidates(after_hotspot_id=first_page[-1], limit=2)
    assert second_page == [3]


def test_backfill_bounded_batch_size(db):
    for hotspot_id in range(1, 8):
        db.add(_make_hotspot(hotspot_id))
    db.commit()

    repo = RiskEvaluationCandidateRepository(db)
    page = repo.list_backfill_candidates(after_hotspot_id=None, limit=4)

    assert page == [1, 2, 3, 4]


# ---- read-only ----------------------------------------------------------


def test_repository_never_writes():
    source = (
        Path(__file__).resolve().parent.parent
        / "app"
        / "repositories"
        / "risk_evaluation_candidate_repository.py"
    ).read_text(encoding="utf-8")
    assert "db.add(" not in source
    assert ".flush()" not in source
    assert ".commit()" not in source
    assert ".rollback()" not in source
