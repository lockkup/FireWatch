"""Tests for training_dataset_export_service (Phase 5.1).

Uses a real, ephemeral, in-memory SQLite engine (same convention as
tests/test_training_dataset_repository.py) plus a real temporary
directory (pytest's tmp_path) for CSV output -- no real network, no
MySQL, no Docker, no real dataset file left behind after the test run.
"""

import csv
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.ai.feature_builder import CSV_COLUMNS, DATASET_SCHEMA_VERSION
from app.core.database import Base
from app.models.fire_alert import FireAlert
from app.models.fire_alert_verification import FireAlertVerification
from app.models.hotspot_risk_evaluation import HotspotRiskEvaluation
from app.models.satellite_hotspot import SatelliteHotspot
from app.services.training_dataset_export_service import (
    TrainingDatasetLineageError,
    export_training_dataset,
)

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
) -> HotspotRiskEvaluation:
    is_scored = status == "scored"
    return HotspotRiskEvaluation(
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


def _seed_eligible_chain(db: Session, *, verification_id: int = 1, alert_id: int = 1, evaluation_id: int = 1, hotspot_id: int = 1, outcome: str = "confirmed_fire", **overrides) -> None:
    db.add(_hotspot(hotspot_id))
    db.add(_evaluation(evaluation_id, hotspot_id))
    db.add(_alert(alert_id, evaluation_id, hotspot_id))
    db.add(_verification(verification_id, alert_id, outcome=outcome, **overrides))
    db.commit()


def _read_csv(path: Path) -> list[dict]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


# ---- eligibility (end-to-end) ------------------------------------------------------------


def test_approved_confirmed_fire_is_exported_as_positive(db, tmp_path):
    _seed_eligible_chain(db, outcome="confirmed_fire")
    output = tmp_path / "out.csv"
    result = export_training_dataset(db, output_path=output)

    rows = _read_csv(output)
    assert result.exported_rows == 1
    assert rows[0]["training_label"] == "positive"
    assert rows[0]["dataset_schema_version"] == DATASET_SCHEMA_VERSION


def test_approved_no_fire_is_exported_as_negative(db, tmp_path):
    _seed_eligible_chain(db, outcome="no_fire")
    output = tmp_path / "out.csv"
    result = export_training_dataset(db, output_path=output)

    rows = _read_csv(output)
    assert result.exported_rows == 1
    assert rows[0]["training_label"] == "negative"


def test_approved_inconclusive_is_excluded(db, tmp_path):
    _seed_eligible_chain(db, outcome="inconclusive")
    output = tmp_path / "out.csv"
    result = export_training_dataset(db, output_path=output)
    assert result.exported_rows == 0


def test_pending_review_is_excluded(db, tmp_path):
    _seed_eligible_chain(
        db, review_status="pending_review", reviewed_by=None, reviewed_at=None, review_note=None
    )
    output = tmp_path / "out.csv"
    result = export_training_dataset(db, output_path=output)
    assert result.exported_rows == 0


def test_rejected_is_excluded(db, tmp_path):
    _seed_eligible_chain(db, review_status="rejected")
    output = tmp_path / "out.csv"
    result = export_training_dataset(db, output_path=output)
    assert result.exported_rows == 0


# ---- lineage validation aborts the whole export ------------------------------------------------------------


def test_alert_evaluation_hotspot_mismatch_aborts_before_writing(db, tmp_path):
    db.add(_hotspot(1))
    db.add(_hotspot(2))
    db.add(_evaluation(1, 1))
    db.add(_alert(1, 1, 2))  # mismatched hotspot_id
    db.add(_verification(1, 1))
    db.commit()

    output = tmp_path / "out.csv"
    with pytest.raises(TrainingDatasetLineageError):
        export_training_dataset(db, output_path=output)
    assert not output.exists()


def test_non_scored_evaluation_aborts_before_writing(db, tmp_path):
    db.add(_hotspot(1))
    db.add(_evaluation(1, 1, status="configuration_error"))
    db.add(_alert(1, 1, 1))
    db.add(_verification(1, 1))
    db.commit()

    output = tmp_path / "out.csv"
    with pytest.raises(TrainingDatasetLineageError):
        export_training_dataset(db, output_path=output)
    assert not output.exists()


def test_lineage_error_never_leaves_a_partial_file_when_output_already_existed(db, tmp_path):
    output = tmp_path / "out.csv"
    output.write_text("pre-existing content\n", encoding="utf-8")

    db.add(_hotspot(1))
    db.add(_hotspot(2))
    db.add(_evaluation(1, 1))
    db.add(_alert(1, 1, 2))
    db.add(_verification(1, 1))
    db.commit()

    with pytest.raises(TrainingDatasetLineageError):
        export_training_dataset(db, output_path=output)

    assert output.read_text(encoding="utf-8") == "pre-existing content\n"
    assert list(tmp_path.iterdir()) == [output]


def test_consistent_lineage_exports_successfully(db, tmp_path):
    _seed_eligible_chain(db)
    output = tmp_path / "out.csv"
    result = export_training_dataset(db, output_path=output)
    assert result.exported_rows == 1
    assert output.exists()


# ---- empty and invalid data ------------------------------------------------------------


def test_no_eligible_verification_writes_header_only_csv(db, tmp_path):
    output = tmp_path / "out.csv"
    result = export_training_dataset(db, output_path=output)

    assert result.exported_rows == 0
    with output.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle)
        header = next(reader)
        assert header == list(CSV_COLUMNS)
        assert list(reader) == []


def test_nullable_sensor_fields_stay_empty_not_rejected(db, tmp_path):
    _seed_eligible_chain(db)
    hotspot = db.query(SatelliteHotspot).filter_by(hotspot_id=1).one()
    hotspot.satellite = None
    hotspot.frp = None
    hotspot.confidence_normalized = None
    db.commit()

    output = tmp_path / "out.csv"
    result = export_training_dataset(db, output_path=output)
    rows = _read_csv(output)

    assert result.exported_rows == 1
    assert rows[0]["satellite"] == ""
    assert rows[0]["frp"] == ""
    assert rows[0]["confidence_normalized"] == ""


# ---- determinism ------------------------------------------------------------


def test_same_state_produces_byte_identical_output(db, tmp_path):
    _seed_eligible_chain(db)

    output_a = tmp_path / "a.csv"
    output_b = tmp_path / "b.csv"
    export_training_dataset(db, output_path=output_a)
    export_training_dataset(db, output_path=output_b)

    assert output_a.read_bytes() == output_b.read_bytes()


def test_csv_header_order_matches_the_authorized_contract(db, tmp_path):
    _seed_eligible_chain(db)
    output = tmp_path / "out.csv"
    export_training_dataset(db, output_path=output)

    with output.open("r", encoding="utf-8", newline="") as handle:
        header = next(csv.reader(handle))
    assert header == list(CSV_COLUMNS)


def test_boolean_fields_serialize_as_lowercase_true_false(db, tmp_path):
    db.add(_hotspot(1))
    db.add(_evaluation(1, 1, valid_permission_ids=[1], confirmed_normal_source_ids=[]))
    db.add(_alert(1, 1, 1))
    db.add(_verification(1, 1))
    db.commit()

    output = tmp_path / "out.csv"
    export_training_dataset(db, output_path=output)
    rows = _read_csv(output)

    assert rows[0]["has_valid_burn_permission"] == "true"
    assert rows[0]["has_confirmed_normal_source"] == "false"


def test_decimal_fields_serialize_deterministically(db, tmp_path):
    db.add(_hotspot(1, latitude=Decimal("18.512345"), frp=Decimal("9.10")))
    db.add(_evaluation(1, 1))
    db.add(_alert(1, 1, 1))
    db.add(_verification(1, 1))
    db.commit()

    output = tmp_path / "out.csv"
    export_training_dataset(db, output_path=output)
    rows = _read_csv(output)

    assert rows[0]["latitude"] == "18.512345"
    assert rows[0]["frp"] == "9.10"


def test_no_generated_at_or_current_timestamp_column_appears(db, tmp_path):
    _seed_eligible_chain(db)
    output = tmp_path / "out.csv"
    export_training_dataset(db, output_path=output)

    with output.open("r", encoding="utf-8", newline="") as handle:
        header = next(csv.reader(handle))
    assert not any("generated" in column for column in header)


# ---- anti-leakage ------------------------------------------------------------


_FORBIDDEN_COLUMNS = {
    "verification_note",
    "review_note",
    "submitted_by",
    "reviewed_by",
    "submitted_at",
    "reviewed_at",
    "created_at",
    "updated_at",
    "alert_status",
    "severity",
    "base_score",
    "zone_adjustment",
    "raw_score",
    "final_score",
    "risk_level",
    "policy_version",
    "reason_codes",
    "contributions",
    "raw_payload",
    "dedup_fingerprint",
    "input_fingerprint",
}


def test_no_leakage_sensitive_column_in_header(db, tmp_path):
    _seed_eligible_chain(db)
    output = tmp_path / "out.csv"
    export_training_dataset(db, output_path=output)

    with output.open("r", encoding="utf-8", newline="") as handle:
        header = set(next(csv.reader(handle)))
    assert header.isdisjoint(_FORBIDDEN_COLUMNS)


def test_no_note_or_user_identifier_value_appears_anywhere_in_output(db, tmp_path):
    _seed_eligible_chain(db)
    output = tmp_path / "out.csv"
    export_training_dataset(db, output_path=output)

    content = output.read_text(encoding="utf-8")
    assert "must never be exported" not in content


# ---- atomic write / no partial file on failure ------------------------------------------------------------


def test_write_failure_leaves_no_temporary_file_behind(db, tmp_path, monkeypatch):
    _seed_eligible_chain(db)
    output = tmp_path / "out.csv"

    import app.services.training_dataset_export_service as export_service_module

    def _boom(*args, **kwargs):
        raise OSError("simulated disk failure")

    monkeypatch.setattr(export_service_module.os, "replace", _boom)

    with pytest.raises(OSError):
        export_training_dataset(db, output_path=output)

    assert not output.exists()
    assert list(tmp_path.iterdir()) == []
