"""Tests for app.ai.training_contract (Phase 5.2A).

All dataset fixtures here are synthetic CSV files written to pytest's
own temporary directories (tmp_path) -- never a real FireWatch dataset,
never data/training, never a database connection.
"""

import csv
import math
from pathlib import Path

import pytest

from app.ai.feature_builder import CSV_COLUMNS, DATASET_SCHEMA_VERSION
from app.ai.training_contract import (
    BOOLEAN_FEATURES,
    CATEGORICAL_FEATURES,
    DataQualityError,
    DatasetPathError,
    DatasetValidationError,
    EXCLUDED_DATASET_COLUMNS,
    FEATURE_COLUMNS,
    LABEL_NEGATIVE,
    LABEL_POSITIVE,
    MINIMUM_HOTSPOT_GROUPS,
    MINIMUM_HOTSPOT_GROUPS_PER_CLASS,
    MINIMUM_NEGATIVE_ROWS,
    MINIMUM_POSITIVE_ROWS,
    MINIMUM_TOTAL_ROWS,
    NUMERIC_FEATURES,
    check_quality_gates,
    load_validated_dataset,
    resolve_dataset_path,
)

REPO_ROOT = Path(r"D:\FireWatch")


def _row(**overrides) -> dict:
    defaults = dict(
        dataset_schema_version=DATASET_SCHEMA_VERSION,
        verification_id=1,
        alert_id=1,
        risk_evaluation_id=1,
        hotspot_id=1,
        training_label=LABEL_POSITIVE,
        provider="SYNTH_PROVIDER",
        source_dataset="SYNTH_DATASET",
        satellite="SYNTH-SAT",
        instrument="SYNTH-INSTR",
        latitude="18.500000",
        longitude="100.500000",
        detected_at_utc="2026-03-15T06:30:00",
        detected_hour_utc=6,
        detected_month=3,
        confidence_normalized=80,
        frp="12.34",
        brightness_primary="330.50",
        brightness_secondary="290.10",
        day_night="D",
        scan="1.200",
        track="1.100",
        monitoring_area_id=1,
        zone_id=1,
        has_valid_burn_permission="false",
        has_confirmed_normal_source="false",
    )
    defaults.update(overrides)
    return defaults


def _write_csv(path: Path, rows: list[dict], *, header: tuple = CSV_COLUMNS) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(header)
        for row in rows:
            writer.writerow(str(row[column]) for column in header if column in row)


def _synthetic_training_rows(*, hotspots: int = 40, per_hotspot: int = 3) -> list[dict]:
    rows = []
    verification_id = 1
    for hotspot_id in range(1, hotspots + 1):
        label = LABEL_POSITIVE if hotspot_id % 2 == 0 else LABEL_NEGATIVE
        for k in range(per_hotspot):
            rows.append(
                _row(
                    verification_id=verification_id,
                    alert_id=verification_id,
                    risk_evaluation_id=verification_id,
                    hotspot_id=hotspot_id,
                    training_label=label,
                    detected_hour_utc=hotspot_id % 24,
                    monitoring_area_id=1 + hotspot_id % 3,
                    zone_id=1 + hotspot_id % 5,
                )
            )
            verification_id += 1
    return rows


# ---- header / schema-version validation -----------------------------------


def test_exact_valid_header_is_accepted(tmp_path):
    csv_path = tmp_path / "valid.csv"
    _write_csv(csv_path, [_row()])
    dataset = load_validated_dataset(csv_path)
    assert dataset.total_rows == 1


def test_missing_column_is_rejected(tmp_path):
    csv_path = tmp_path / "missing_column.csv"
    truncated_header = CSV_COLUMNS[:-1]
    _write_csv(csv_path, [_row()], header=truncated_header)
    with pytest.raises(DatasetValidationError):
        load_validated_dataset(csv_path)


def test_extra_column_is_rejected(tmp_path):
    csv_path = tmp_path / "extra_column.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(list(CSV_COLUMNS) + ["extra_column"])
        row = _row()
        writer.writerow([str(row[c]) for c in CSV_COLUMNS] + ["unexpected"])
    with pytest.raises(DatasetValidationError):
        load_validated_dataset(csv_path)


def test_reordered_header_is_rejected(tmp_path):
    csv_path = tmp_path / "reordered.csv"
    reordered_header = tuple(reversed(CSV_COLUMNS))
    _write_csv(csv_path, [_row()], header=reordered_header)
    with pytest.raises(DatasetValidationError):
        load_validated_dataset(csv_path)


def test_wrong_schema_version_is_rejected(tmp_path):
    csv_path = tmp_path / "wrong_version.csv"
    _write_csv(csv_path, [_row(dataset_schema_version="some_other_schema_v2")])
    with pytest.raises(DatasetValidationError):
        load_validated_dataset(csv_path)


def test_mixed_schema_version_is_rejected(tmp_path):
    csv_path = tmp_path / "mixed_version.csv"
    rows = [
        _row(verification_id=1),
        _row(verification_id=2, dataset_schema_version="some_other_schema_v2"),
    ]
    _write_csv(csv_path, rows)
    with pytest.raises(DatasetValidationError):
        load_validated_dataset(csv_path)


# ---- label / identifier validation -----------------------------------------


def test_unknown_label_is_rejected(tmp_path):
    csv_path = tmp_path / "unknown_label.csv"
    _write_csv(csv_path, [_row(training_label="inconclusive")])
    with pytest.raises(DatasetValidationError):
        load_validated_dataset(csv_path)


def test_duplicate_verification_id_is_rejected(tmp_path):
    csv_path = tmp_path / "duplicate.csv"
    rows = [
        _row(verification_id=1, hotspot_id=1),
        _row(verification_id=1, hotspot_id=2, training_label=LABEL_NEGATIVE),
    ]
    _write_csv(csv_path, rows)
    with pytest.raises(DatasetValidationError):
        load_validated_dataset(csv_path)


# ---- malformed value validation ---------------------------------------------


def test_malformed_datetime_is_rejected(tmp_path):
    csv_path = tmp_path / "bad_datetime.csv"
    _write_csv(csv_path, [_row(detected_at_utc="not-a-datetime")])
    with pytest.raises(DatasetValidationError):
        load_validated_dataset(csv_path)


def test_malformed_numeric_value_is_rejected(tmp_path):
    csv_path = tmp_path / "bad_numeric.csv"
    _write_csv(csv_path, [_row(latitude="not-a-number")])
    with pytest.raises(DatasetValidationError):
        load_validated_dataset(csv_path)


@pytest.mark.parametrize("bad_value", ["nan", "NaN", "inf", "Infinity", "-inf", "-Infinity"])
def test_nan_and_infinite_numeric_values_are_rejected(tmp_path, bad_value):
    csv_path = tmp_path / "nonfinite.csv"
    _write_csv(csv_path, [_row(frp=bad_value)])
    with pytest.raises(DatasetValidationError):
        load_validated_dataset(csv_path)


@pytest.mark.parametrize("bad_value", ["True", "1", "yes", "TRUE", "0", ""])
def test_malformed_boolean_is_rejected(tmp_path, bad_value):
    csv_path = tmp_path / "bad_boolean.csv"
    _write_csv(csv_path, [_row(has_valid_burn_permission=bad_value)])
    with pytest.raises(DatasetValidationError):
        load_validated_dataset(csv_path)


def test_blank_required_value_is_rejected(tmp_path):
    csv_path = tmp_path / "blank_required.csv"
    _write_csv(csv_path, [_row(provider="")])
    with pytest.raises(DatasetValidationError):
        load_validated_dataset(csv_path)


def test_nullable_sensor_field_may_be_blank(tmp_path):
    csv_path = tmp_path / "nullable_blank.csv"
    _write_csv(csv_path, [_row(satellite="", frp="", confidence_normalized="")])
    dataset = load_validated_dataset(csv_path)
    assert dataset.total_rows == 1
    assert math.isnan(dataset.feature_matrix[0][FEATURE_COLUMNS.index("satellite")])
    assert math.isnan(dataset.feature_matrix[0][FEATURE_COLUMNS.index("frp")])


# ---- path safety ---------------------------------------------------------


def test_path_traversal_is_rejected():
    with pytest.raises(DatasetPathError):
        resolve_dataset_path("../outside_the_repository.csv")


def test_absolute_path_outside_the_repository_is_rejected(tmp_path):
    outside = tmp_path / "outside.csv"
    outside.write_text("not a real dataset", encoding="utf-8")
    with pytest.raises(DatasetPathError):
        resolve_dataset_path(str(outside))


def test_nonexistent_path_is_rejected():
    with pytest.raises(DatasetPathError):
        resolve_dataset_path("data/training/does_not_exist_12345.csv")


def test_non_csv_extension_is_rejected(tmp_path, monkeypatch):
    import app.ai.training_contract as contract

    monkeypatch.setattr(contract, "_REPO_ROOT", tmp_path)
    monkeypatch.setattr(contract, "_FORBIDDEN_DATASET_PATHS", ())
    not_csv = tmp_path / "dataset.txt"
    not_csv.write_text("x", encoding="utf-8")
    with pytest.raises(DatasetPathError):
        contract.resolve_dataset_path(str(not_csv))


def test_backend_env_path_is_rejected_without_being_read():
    # backend/.env is a real credential file in this repository -- this
    # test must never open or read its content. resolve_dataset_path()
    # only stats/resolves the path and checks its name; it never calls
    # .read_bytes() or .read_text() on the candidate.
    with pytest.raises(DatasetPathError):
        resolve_dataset_path("backend/.env")


# ---- model feature contract (Phase 5.2A section G) -------------------------


def test_excluded_columns_are_exactly_metadata_identifiers_and_target():
    assert set(EXCLUDED_DATASET_COLUMNS) == {
        "dataset_schema_version",
        "verification_id",
        "alert_id",
        "risk_evaluation_id",
        "hotspot_id",
        "training_label",
        "detected_at_utc",
    }


def test_categorical_features_are_exact():
    assert CATEGORICAL_FEATURES == (
        "provider",
        "source_dataset",
        "satellite",
        "instrument",
        "day_night",
        "monitoring_area_id",
        "zone_id",
    )


def test_numeric_features_are_exact():
    assert NUMERIC_FEATURES == (
        "latitude",
        "longitude",
        "detected_hour_utc",
        "detected_month",
        "confidence_normalized",
        "frp",
        "brightness_primary",
        "brightness_secondary",
        "scan",
        "track",
    )


def test_boolean_features_are_exact():
    assert BOOLEAN_FEATURES == ("has_valid_burn_permission", "has_confirmed_normal_source")


def test_monitoring_area_and_zone_are_categorical_not_numeric():
    assert "monitoring_area_id" in CATEGORICAL_FEATURES
    assert "zone_id" in CATEGORICAL_FEATURES
    assert "monitoring_area_id" not in NUMERIC_FEATURES
    assert "zone_id" not in NUMERIC_FEATURES


def test_feature_columns_cover_every_csv_column_exactly_once():
    assert set(EXCLUDED_DATASET_COLUMNS) | set(FEATURE_COLUMNS) == set(CSV_COLUMNS)
    assert len(set(FEATURE_COLUMNS)) == len(FEATURE_COLUMNS)


_FORBIDDEN_FEATURE_NAMES = {
    "risk_score",
    "risk_level",
    "final_score",
    "raw_score",
    "base_score",
    "zone_adjustment",
    "alert_status",
    "severity",
    "acknowledged_at",
    "acknowledged_by",
    "resolved_at",
    "resolved_by",
    "verification_note",
    "review_note",
    "submitted_by",
    "reviewed_by",
    "raw_payload",
    "prediction",
}


def test_no_risk_or_alert_lifecycle_feature_exists():
    assert _FORBIDDEN_FEATURE_NAMES.isdisjoint(FEATURE_COLUMNS)
    assert _FORBIDDEN_FEATURE_NAMES.isdisjoint(EXCLUDED_DATASET_COLUMNS)


# ---- quality gates ------------------------------------------------------


def _dataset_from_rows(tmp_path, rows):
    csv_path = tmp_path / "gate_test.csv"
    _write_csv(csv_path, rows)
    return load_validated_dataset(csv_path)


def test_sufficient_synthetic_dataset_passes_quality_gates(tmp_path):
    dataset = _dataset_from_rows(tmp_path, _synthetic_training_rows(hotspots=40, per_hotspot=3))
    check_quality_gates(dataset)


def test_insufficient_total_rows_is_rejected(tmp_path):
    dataset = _dataset_from_rows(tmp_path, _synthetic_training_rows(hotspots=10, per_hotspot=2))
    with pytest.raises(DataQualityError):
        check_quality_gates(dataset)


def test_insufficient_positive_rows_is_rejected(tmp_path):
    rows = [
        _row(verification_id=i, hotspot_id=i, training_label=LABEL_NEGATIVE)
        for i in range(1, 101)
    ]
    rows += [
        _row(verification_id=200 + i, hotspot_id=200 + i, training_label=LABEL_POSITIVE)
        for i in range(5)
    ]
    dataset = _dataset_from_rows(tmp_path, rows)
    with pytest.raises(DataQualityError):
        check_quality_gates(dataset)


def test_insufficient_negative_rows_is_rejected(tmp_path):
    rows = [
        _row(verification_id=i, hotspot_id=i, training_label=LABEL_POSITIVE)
        for i in range(1, 101)
    ]
    rows += [
        _row(verification_id=200 + i, hotspot_id=200 + i, training_label=LABEL_NEGATIVE)
        for i in range(5)
    ]
    dataset = _dataset_from_rows(tmp_path, rows)
    with pytest.raises(DataQualityError):
        check_quality_gates(dataset)


def test_insufficient_hotspot_groups_is_rejected(tmp_path):
    # 100 rows but only 10 distinct hotspots -- fails the 20-group gate.
    rows = []
    for i in range(100):
        hotspot_id = (i % 10) + 1
        label = LABEL_POSITIVE if i % 2 == 0 else LABEL_NEGATIVE
        rows.append(_row(verification_id=i + 1, hotspot_id=hotspot_id, training_label=label))
    dataset = _dataset_from_rows(tmp_path, rows)
    with pytest.raises(DataQualityError):
        check_quality_gates(dataset)


def test_insufficient_groups_per_class_is_rejected(tmp_path):
    # 25 distinct hotspots overall, but only 2 of them ever carry a
    # positive label -- fails the per-class group gate even though total
    # rows/positive rows/hotspot groups all pass.
    rows = []
    verification_id = 1
    for hotspot_id in range(1, 24):
        for _ in range(4):
            rows.append(
                _row(
                    verification_id=verification_id,
                    hotspot_id=hotspot_id,
                    training_label=LABEL_NEGATIVE,
                )
            )
            verification_id += 1
    for hotspot_id in (24, 25):
        for _ in range(11):
            rows.append(
                _row(
                    verification_id=verification_id,
                    hotspot_id=hotspot_id,
                    training_label=LABEL_POSITIVE,
                )
            )
            verification_id += 1
    dataset = _dataset_from_rows(tmp_path, rows)
    with pytest.raises(DataQualityError):
        check_quality_gates(dataset)


def test_gate_thresholds_match_the_committed_minimums():
    assert MINIMUM_TOTAL_ROWS == 100
    assert MINIMUM_POSITIVE_ROWS == 20
    assert MINIMUM_NEGATIVE_ROWS == 20
    assert MINIMUM_HOTSPOT_GROUPS == 20
    assert MINIMUM_HOTSPOT_GROUPS_PER_CLASS == 5


def test_quality_gate_error_never_includes_a_row_identifier(tmp_path):
    dataset = _dataset_from_rows(tmp_path, _synthetic_training_rows(hotspots=10, per_hotspot=2))
    with pytest.raises(DataQualityError) as excinfo:
        check_quality_gates(dataset)
    message = str(excinfo.value)
    assert "verification_id" not in message
    assert "hotspot_id=" not in message
