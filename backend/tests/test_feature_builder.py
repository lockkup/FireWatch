"""Tests for app.ai.feature_builder (Phase 5.1).

Pure unit tests only -- no database, no file I/O, no network. Every test
constructs a TrainingDatasetSourceRow directly and asserts on the
TrainingDatasetRecord build_dataset_record() returns.
"""

from dataclasses import fields
from datetime import datetime
from decimal import Decimal

import pytest

from app.ai.feature_builder import (
    CSV_COLUMNS,
    DATASET_SCHEMA_VERSION,
    TrainingDatasetRecord,
    TrainingDatasetSourceRow,
    build_dataset_record,
)


def _source_row(**overrides) -> TrainingDatasetSourceRow:
    defaults = dict(
        verification_id=1,
        alert_id=10,
        review_status="approved",
        outcome="confirmed_fire",
        risk_evaluation_id=100,
        alert_hotspot_id=1000,
        evaluation_hotspot_id=1000,
        evaluation_status="scored",
        monitoring_area_id=5,
        zone_id=7,
        valid_permission_ids=[],
        confirmed_normal_source_ids=[],
        provider="NASA_FIRMS",
        source_dataset="VIIRS_NOAA20_NRT",
        satellite="NOAA-20",
        instrument="VIIRS",
        latitude=Decimal("18.500000"),
        longitude=Decimal("100.500000"),
        detected_at_utc=datetime(2026, 3, 15, 6, 30, 0),
        confidence_normalized=80,
        frp=Decimal("12.34"),
        brightness_primary=Decimal("330.50"),
        brightness_secondary=Decimal("290.10"),
        day_night="D",
        scan=Decimal("1.200"),
        track=Decimal("1.100"),
    )
    defaults.update(overrides)
    return TrainingDatasetSourceRow(**defaults)


# ---- eligibility / label mapping ------------------------------------------


def test_approved_confirmed_fire_maps_to_positive_label():
    record = build_dataset_record(_source_row(review_status="approved", outcome="confirmed_fire"))
    assert record.training_label == "positive"


def test_approved_no_fire_maps_to_negative_label():
    record = build_dataset_record(_source_row(review_status="approved", outcome="no_fire"))
    assert record.training_label == "negative"


def test_approved_inconclusive_is_rejected():
    with pytest.raises(ValueError):
        build_dataset_record(_source_row(review_status="approved", outcome="inconclusive"))


def test_pending_review_is_rejected():
    with pytest.raises(ValueError):
        build_dataset_record(_source_row(review_status="pending_review", outcome="confirmed_fire"))


def test_rejected_is_rejected():
    with pytest.raises(ValueError):
        build_dataset_record(_source_row(review_status="rejected", outcome="confirmed_fire"))


# ---- lineage passthrough ---------------------------------------------------


def test_lineage_columns_map_correctly():
    record = build_dataset_record(
        _source_row(verification_id=42, alert_id=7, risk_evaluation_id=9, evaluation_hotspot_id=123)
    )
    assert record.dataset_schema_version == DATASET_SCHEMA_VERSION
    assert record.verification_id == 42
    assert record.alert_id == 7
    assert record.risk_evaluation_id == 9
    assert record.hotspot_id == 123


def test_hotspot_id_uses_the_evaluation_hotspot_id_not_the_alert_hotspot_id():
    record = build_dataset_record(_source_row(alert_hotspot_id=999, evaluation_hotspot_id=123))
    assert record.hotspot_id == 123


# ---- every required feature maps correctly --------------------------------


def test_every_required_feature_maps_correctly():
    row = _source_row(
        provider="NASA_FIRMS",
        source_dataset="VIIRS_NOAA20_NRT",
        satellite="NOAA-20",
        instrument="VIIRS",
        latitude=Decimal("18.500000"),
        longitude=Decimal("100.500000"),
        confidence_normalized=80,
        frp=Decimal("12.34"),
        brightness_primary=Decimal("330.50"),
        brightness_secondary=Decimal("290.10"),
        day_night="D",
        scan=Decimal("1.200"),
        track=Decimal("1.100"),
        monitoring_area_id=5,
        zone_id=7,
    )
    record = build_dataset_record(row)

    assert record.provider == "NASA_FIRMS"
    assert record.source_dataset == "VIIRS_NOAA20_NRT"
    assert record.satellite == "NOAA-20"
    assert record.instrument == "VIIRS"
    assert record.latitude == Decimal("18.500000")
    assert record.longitude == Decimal("100.500000")
    assert record.confidence_normalized == 80
    assert record.frp == Decimal("12.34")
    assert record.brightness_primary == Decimal("330.50")
    assert record.brightness_secondary == Decimal("290.10")
    assert record.day_night == "D"
    assert record.scan == Decimal("1.200")
    assert record.track == Decimal("1.100")
    assert record.monitoring_area_id == 5
    assert record.zone_id == 7


# ---- derived time features --------------------------------------------------


def test_detected_hour_utc_is_derived_from_detected_at_utc():
    record = build_dataset_record(_source_row(detected_at_utc=datetime(2026, 1, 1, 23, 45, 0)))
    assert record.detected_hour_utc == 23


def test_detected_month_is_derived_from_detected_at_utc():
    record = build_dataset_record(_source_row(detected_at_utc=datetime(2026, 11, 5, 0, 0, 0)))
    assert record.detected_month == 11


def test_detected_at_utc_is_preserved_unchanged():
    stamp = datetime(2026, 6, 20, 14, 10, 30)
    record = build_dataset_record(_source_row(detected_at_utc=stamp))
    assert record.detected_at_utc == stamp


# ---- burn permission / normal source booleans -----------------------------


def test_nonempty_valid_permission_ids_maps_to_true():
    record = build_dataset_record(_source_row(valid_permission_ids=[1, 2]))
    assert record.has_valid_burn_permission is True


def test_empty_valid_permission_ids_maps_to_false():
    record = build_dataset_record(_source_row(valid_permission_ids=[]))
    assert record.has_valid_burn_permission is False


def test_nonempty_confirmed_normal_source_ids_maps_to_true():
    record = build_dataset_record(_source_row(confirmed_normal_source_ids=[3]))
    assert record.has_confirmed_normal_source is True


def test_empty_confirmed_normal_source_ids_maps_to_false():
    record = build_dataset_record(_source_row(confirmed_normal_source_ids=[]))
    assert record.has_confirmed_normal_source is False


def test_valid_permission_ids_maps_to_boolean_only_never_the_list_itself():
    record = build_dataset_record(_source_row(valid_permission_ids=[1, 2, 3]))
    assert isinstance(record.has_valid_burn_permission, bool)
    assert not hasattr(record, "valid_permission_ids")


def test_confirmed_normal_source_ids_maps_to_boolean_only_never_the_list_itself():
    record = build_dataset_record(_source_row(confirmed_normal_source_ids=[4, 5]))
    assert isinstance(record.has_confirmed_normal_source, bool)
    assert not hasattr(record, "confirmed_normal_source_ids")


# ---- nullable sensor fields stay empty/None, never zero --------------------


def test_nullable_numeric_fields_stay_none_when_absent():
    record = build_dataset_record(
        _source_row(
            satellite=None,
            instrument=None,
            confidence_normalized=None,
            frp=None,
            brightness_primary=None,
            brightness_secondary=None,
            day_night=None,
            scan=None,
            track=None,
        )
    )
    assert record.satellite is None
    assert record.instrument is None
    assert record.confidence_normalized is None
    assert record.frp is None
    assert record.brightness_primary is None
    assert record.brightness_secondary is None
    assert record.day_night is None
    assert record.scan is None
    assert record.track is None


def test_nullable_numeric_fields_are_never_replaced_with_zero():
    record = build_dataset_record(_source_row(frp=None, confidence_normalized=None))
    assert record.frp != 0
    assert record.confidence_normalized != 0
    assert record.frp is None
    assert record.confidence_normalized is None


# ---- decimal values are preserved as Decimal (deterministic str()) --------


def test_decimal_values_are_preserved_as_decimal_instances():
    record = build_dataset_record(
        _source_row(latitude=Decimal("18.512345"), frp=Decimal("99.99"))
    )
    assert isinstance(record.latitude, Decimal)
    assert isinstance(record.frp, Decimal)
    assert str(record.latitude) == "18.512345"
    assert str(record.frp) == "99.99"


# ---- no leakage-sensitive field anywhere on TrainingDatasetRecord ---------


_FORBIDDEN_RECORD_FIELDS = {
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
    "acknowledged_at",
    "acknowledged_by",
    "resolved_at",
    "resolved_by",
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
    "valid_permission_ids",
    "confirmed_normal_source_ids",
}


def test_dataset_record_has_no_leakage_sensitive_field():
    record_fields = {f.name for f in fields(TrainingDatasetRecord)}
    assert record_fields.isdisjoint(_FORBIDDEN_RECORD_FIELDS)


def test_dataset_record_fields_match_csv_columns_exactly():
    record_fields = tuple(f.name for f in fields(TrainingDatasetRecord))
    assert record_fields == CSV_COLUMNS


def test_csv_columns_is_the_exact_authorized_header_order():
    assert CSV_COLUMNS == (
        "dataset_schema_version",
        "verification_id",
        "alert_id",
        "risk_evaluation_id",
        "hotspot_id",
        "training_label",
        "provider",
        "source_dataset",
        "satellite",
        "instrument",
        "latitude",
        "longitude",
        "detected_at_utc",
        "detected_hour_utc",
        "detected_month",
        "confidence_normalized",
        "frp",
        "brightness_primary",
        "brightness_secondary",
        "day_night",
        "scan",
        "track",
        "monitoring_area_id",
        "zone_id",
        "has_valid_burn_permission",
        "has_confirmed_normal_source",
    )
