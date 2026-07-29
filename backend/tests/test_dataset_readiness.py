"""Tests for app.ai.dataset_readiness (Phase 5.2B1).

Every dataset here is a synthetic CSV written to pytest's own tmp_path --
never a real FireWatch dataset, never a database connection, never
model training or a model artifact.
"""

import csv
from pathlib import Path

import pytest

from app.ai.dataset_readiness import (
    FAILURE_CONFLICTING_HOTSPOT_LABELS,
    FAILURE_GROUPED_SPLIT_NOT_FEASIBLE,
    FAILURE_INSUFFICIENT_HOTSPOT_GROUPS,
    FAILURE_INSUFFICIENT_NEGATIVE_HOTSPOT_GROUPS,
    FAILURE_INSUFFICIENT_NEGATIVE_ROWS,
    FAILURE_INSUFFICIENT_POSITIVE_HOTSPOT_GROUPS,
    FAILURE_INSUFFICIENT_POSITIVE_ROWS,
    FAILURE_INSUFFICIENT_TOTAL_ROWS,
    FAILURE_INVALID_DATASET_CONTRACT,
    ReadinessReport,
    assess_dataset_readiness,
    readiness_report_to_dict,
)
from app.ai.feature_builder import CSV_COLUMNS, DATASET_SCHEMA_VERSION
from app.ai.training_contract import LABEL_NEGATIVE, LABEL_POSITIVE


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


def _ready_rows(*, hotspots: int = 40, per_hotspot: int = 3) -> list[dict]:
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
                    detected_hour_utc=(hotspot_id + k) % 24,
                    monitoring_area_id=1 + hotspot_id % 3,
                    zone_id=1 + hotspot_id % 5,
                    satellite="SYNTH-SAT" if k != 2 else "",
                )
            )
            verification_id += 1
    return rows


def _assess(tmp_path, rows, filename="dataset.csv", **kwargs) -> ReadinessReport:
    csv_path = tmp_path / filename
    _write_csv(csv_path, rows, **kwargs)
    return assess_dataset_readiness(csv_path)


# ---- dataset contract -------------------------------------------------


def test_valid_ready_synthetic_dataset_is_ready(tmp_path):
    report = _assess(tmp_path, _ready_rows())
    assert report.ready is True
    assert report.readiness_failures == []


def test_exact_header_is_required(tmp_path):
    report = _assess(tmp_path, [_row()], header=tuple(reversed(CSV_COLUMNS)))
    assert report.ready is False
    assert report.readiness_failures == [FAILURE_INVALID_DATASET_CONTRACT]


def test_wrong_schema_version_is_rejected(tmp_path):
    report = _assess(tmp_path, [_row(dataset_schema_version="some_other_schema_v2")])
    assert report.ready is False
    assert report.readiness_failures == [FAILURE_INVALID_DATASET_CONTRACT]


def test_unknown_label_is_rejected(tmp_path):
    report = _assess(tmp_path, [_row(training_label="inconclusive")])
    assert report.ready is False
    assert report.readiness_failures == [FAILURE_INVALID_DATASET_CONTRACT]


def test_duplicate_verification_id_is_rejected(tmp_path):
    rows = [
        _row(verification_id=1, hotspot_id=1),
        _row(verification_id=1, hotspot_id=2, training_label=LABEL_NEGATIVE),
    ]
    report = _assess(tmp_path, rows)
    assert report.ready is False
    assert report.readiness_failures == [FAILURE_INVALID_DATASET_CONTRACT]


def test_malformed_numeric_value_is_rejected(tmp_path):
    report = _assess(tmp_path, [_row(latitude="not-a-number")])
    assert report.ready is False
    assert report.readiness_failures == [FAILURE_INVALID_DATASET_CONTRACT]


@pytest.mark.parametrize("bad_value", ["nan", "inf", "-inf", "Infinity"])
def test_nan_and_infinite_values_are_rejected(tmp_path, bad_value):
    report = _assess(tmp_path, [_row(frp=bad_value)])
    assert report.ready is False
    assert report.readiness_failures == [FAILURE_INVALID_DATASET_CONTRACT]


def test_invalid_contract_report_exposes_only_zeroed_safe_aggregates(tmp_path):
    report = _assess(tmp_path, [_row(training_label="inconclusive")])
    assert report.total_rows == 0
    assert report.positive_rows == 0
    assert report.negative_rows == 0
    assert report.distinct_hotspot_groups == 0
    assert report.missing_value_counts == {}
    assert report.categorical_cardinality == {}
    assert len(report.dataset_sha256) == 64


# ---- readiness gates ------------------------------------------------------


def test_insufficient_total_rows_fails(tmp_path):
    report = _assess(tmp_path, _ready_rows(hotspots=10, per_hotspot=2))
    assert report.ready is False
    assert FAILURE_INSUFFICIENT_TOTAL_ROWS in report.readiness_failures


def test_insufficient_positive_rows_fails(tmp_path):
    rows = [
        _row(verification_id=i, hotspot_id=i, training_label=LABEL_NEGATIVE)
        for i in range(1, 101)
    ]
    rows += [
        _row(verification_id=200 + i, hotspot_id=200 + i, training_label=LABEL_POSITIVE)
        for i in range(5)
    ]
    report = _assess(tmp_path, rows)
    assert report.ready is False
    assert FAILURE_INSUFFICIENT_POSITIVE_ROWS in report.readiness_failures


def test_insufficient_negative_rows_fails(tmp_path):
    rows = [
        _row(verification_id=i, hotspot_id=i, training_label=LABEL_POSITIVE)
        for i in range(1, 101)
    ]
    rows += [
        _row(verification_id=200 + i, hotspot_id=200 + i, training_label=LABEL_NEGATIVE)
        for i in range(5)
    ]
    report = _assess(tmp_path, rows)
    assert report.ready is False
    assert FAILURE_INSUFFICIENT_NEGATIVE_ROWS in report.readiness_failures


def test_insufficient_hotspot_groups_fails(tmp_path):
    rows = []
    for i in range(100):
        hotspot_id = (i % 10) + 1
        label = LABEL_POSITIVE if i % 2 == 0 else LABEL_NEGATIVE
        rows.append(_row(verification_id=i + 1, hotspot_id=hotspot_id, training_label=label))
    report = _assess(tmp_path, rows)
    assert report.ready is False
    assert FAILURE_INSUFFICIENT_HOTSPOT_GROUPS in report.readiness_failures


def test_insufficient_positive_hotspot_groups_fails(tmp_path):
    rows = []
    verification_id = 1
    for hotspot_id in range(1, 24):
        for _ in range(4):
            rows.append(_row(verification_id=verification_id, hotspot_id=hotspot_id, training_label=LABEL_NEGATIVE))
            verification_id += 1
    for hotspot_id in (24, 25):
        for _ in range(11):
            rows.append(_row(verification_id=verification_id, hotspot_id=hotspot_id, training_label=LABEL_POSITIVE))
            verification_id += 1
    report = _assess(tmp_path, rows)
    assert report.ready is False
    assert FAILURE_INSUFFICIENT_POSITIVE_HOTSPOT_GROUPS in report.readiness_failures


def test_insufficient_negative_hotspot_groups_fails(tmp_path):
    rows = []
    verification_id = 1
    for hotspot_id in range(1, 24):
        for _ in range(4):
            rows.append(_row(verification_id=verification_id, hotspot_id=hotspot_id, training_label=LABEL_POSITIVE))
            verification_id += 1
    for hotspot_id in (24, 25):
        for _ in range(11):
            rows.append(_row(verification_id=verification_id, hotspot_id=hotspot_id, training_label=LABEL_NEGATIVE))
            verification_id += 1
    report = _assess(tmp_path, rows)
    assert report.ready is False
    assert FAILURE_INSUFFICIENT_NEGATIVE_HOTSPOT_GROUPS in report.readiness_failures


def test_all_gates_passing_returns_ready_true(tmp_path):
    report = _assess(tmp_path, _ready_rows())
    assert report.ready is True


# ---- group safety ----------------------------------------------------------


def test_hotspot_with_both_labels_fails(tmp_path):
    rows = _ready_rows()
    # Force hotspot_id=2 (already positive-only in _ready_rows) to also
    # carry a negative-labeled row.
    rows.append(
        _row(
            verification_id=99999,
            hotspot_id=2,
            training_label=LABEL_NEGATIVE,
        )
    )
    report = _assess(tmp_path, rows)
    assert report.ready is False
    assert FAILURE_CONFLICTING_HOTSPOT_LABELS in report.readiness_failures
    assert report.conflicting_hotspot_groups == 1


def test_repeated_rows_same_hotspot_same_label_are_allowed(tmp_path):
    rows = _ready_rows()
    # hotspot_id=2 is already positive-only in _ready_rows() -- repeat
    # it several more times with the SAME label, never the other one.
    rows += [
        _row(verification_id=90000 + i, hotspot_id=2, training_label=LABEL_POSITIVE)
        for i in range(5)
    ]
    report = _assess(tmp_path, rows)
    assert FAILURE_CONFLICTING_HOTSPOT_LABELS not in report.readiness_failures
    assert report.conflicting_hotspot_groups == 0


def test_grouped_split_feasibility_succeeds_for_a_ready_dataset(tmp_path):
    report = _assess(tmp_path, _ready_rows())
    assert report.grouped_split_feasible is True
    assert FAILURE_GROUPED_SPLIT_NOT_FEASIBLE not in report.readiness_failures


def test_grouped_split_infeasibility_is_a_safe_failure(tmp_path):
    # Only two hotspot groups, one positive-only and one negative-only.
    rows = [
        _row(verification_id=i, hotspot_id=1, training_label=LABEL_POSITIVE)
        for i in range(1, 31)
    ]
    rows += [
        _row(verification_id=100 + i, hotspot_id=2, training_label=LABEL_NEGATIVE)
        for i in range(30)
    ]
    report = _assess(tmp_path, rows)
    assert report.grouped_split_feasible is False
    assert FAILURE_GROUPED_SPLIT_NOT_FEASIBLE in report.readiness_failures
    # Safe failure only -- the dataset's own aggregate counts are still
    # reported, never raising past assess_dataset_readiness().
    assert report.total_rows == 60


def test_no_row_level_random_fallback_occurs_on_infeasible_split(tmp_path):
    import app.ai.dataset_readiness as dataset_readiness

    source = Path(dataset_readiness.__file__).read_text(encoding="utf-8")
    # The plain, non-grouped sklearn splitter is never imported here --
    # only grouped_train_test_split (imported from training_pipeline) is
    # ever called.
    assert "import train_test_split" not in source
    assert "GroupShuffleSplit" not in source
    assert "shuffle=True" not in source
    assert "np.random" not in source
    assert "random.shuffle" not in source


# ---- aggregate report: no leakage -------------------------------------


def test_no_identifiers_are_exposed_in_the_report(tmp_path):
    # Field names/column-name keys (e.g. "monitoring_area_id" as a
    # missing_value_counts key) are safe schema labels, not row
    # identifiers -- only actual verification/alert/risk-evaluation/
    # hotspot ID *values* would be a leak, and this report never
    # includes any individual row's id at all (only aggregate counts).
    report = _assess(tmp_path, _ready_rows())
    report_text = repr(readiness_report_to_dict(report))
    assert "verification_id" not in report_text
    assert "alert_id" not in report_text
    assert "risk_evaluation_id" not in report_text
    assert "hotspot_id" not in report_text


def test_no_coordinates_are_exposed_in_the_report(tmp_path):
    report = _assess(tmp_path, _ready_rows())
    report_text = repr(readiness_report_to_dict(report))
    assert "18.5" not in report_text
    assert "100.5" not in report_text


def test_no_category_names_are_exposed_only_cardinality_counts(tmp_path):
    report = _assess(tmp_path, _ready_rows())
    assert report.categorical_cardinality["provider"] == 1
    report_text = repr(readiness_report_to_dict(report))
    assert "SYNTH_PROVIDER" not in report_text
    assert "SYNTH-SAT" not in report_text


def test_missing_value_counts_are_correct(tmp_path):
    rows = _ready_rows()  # every 3rd row (k==2) has a blank satellite
    report = _assess(tmp_path, rows)
    expected_missing_satellite = sum(1 for _ in range(1, 41) for k in range(3) if k == 2)
    assert report.missing_value_counts["satellite"] == expected_missing_satellite
    assert report.missing_value_counts["frp"] == 0


def test_categorical_cardinalities_are_correct(tmp_path):
    report = _assess(tmp_path, _ready_rows())
    assert report.categorical_cardinality["monitoring_area_id"] == 3
    assert report.categorical_cardinality["zone_id"] == 5
    assert report.categorical_cardinality["provider"] == 1


def test_dataset_sha256_is_deterministic(tmp_path):
    rows = _ready_rows()
    report_a = _assess(tmp_path, rows, filename="a.csv")
    report_b = _assess(tmp_path, rows, filename="b.csv")
    assert report_a.dataset_sha256 == report_b.dataset_sha256


def test_failure_codes_are_deterministic(tmp_path):
    rows = _ready_rows(hotspots=10, per_hotspot=2)
    report_a = _assess(tmp_path, rows, filename="a.csv")
    report_b = _assess(tmp_path, rows, filename="b.csv")
    assert report_a.readiness_failures == report_b.readiness_failures


def test_warnings_are_deterministic(tmp_path):
    rows = _ready_rows()
    report_a = _assess(tmp_path, rows, filename="a.csv")
    report_b = _assess(tmp_path, rows, filename="b.csv")
    assert report_a.readiness_warnings == report_b.readiness_warnings


def test_readiness_report_to_dict_is_stable(tmp_path):
    report = _assess(tmp_path, _ready_rows())
    assert readiness_report_to_dict(report) == readiness_report_to_dict(report)


# ---- no database, no environment, no model fitting -------------------------


def test_module_source_never_touches_database_or_environment_or_model_fitting():
    import app.ai.dataset_readiness as dataset_readiness

    source = Path(dataset_readiness.__file__).read_text(encoding="utf-8")
    for forbidden in (
        "sqlalchemy",
        "Session",
        "os.environ",
        ".fit(",
        "joblib.dump",
        "LogisticRegression(",
    ):
        assert forbidden not in source
