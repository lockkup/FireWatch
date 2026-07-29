"""Tests for app.ai.training_pipeline (Phase 5.2A).

All datasets here are synthetic, built directly as ValidatedDataset
instances (or via app.ai.training_contract.load_validated_dataset from a
synthetic CSV in tmp_path) -- never a real FireWatch dataset, never a
database connection.
"""

import csv
from pathlib import Path

import numpy as np
import pytest
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from app.ai.feature_builder import CSV_COLUMNS, DATASET_SCHEMA_VERSION
from app.ai.training_contract import LABEL_NEGATIVE, LABEL_POSITIVE, load_validated_dataset
from app.ai.training_pipeline import (
    RANDOM_STATE,
    SPLIT_STRATEGY,
    UnsafeSplitError,
    build_model_pipeline,
    build_preprocessing_pipeline,
    compute_metrics,
    grouped_train_test_split,
    positive_class_probability,
    train_model,
)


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


def _write_csv(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(CSV_COLUMNS)
        for row in rows:
            writer.writerow(str(row[column]) for column in CSV_COLUMNS)


def _synthetic_dataset(tmp_path, *, hotspots: int = 40, per_hotspot: int = 3):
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
    csv_path = tmp_path / "synthetic_training.csv"
    _write_csv(csv_path, rows)
    return load_validated_dataset(csv_path)


# ---- preprocessing pipeline structure -------------------------------------


def test_preprocessing_pipeline_is_a_column_transformer():
    preprocessing = build_preprocessing_pipeline()
    assert isinstance(preprocessing, ColumnTransformer)


def _transformers_by_name(preprocessing: ColumnTransformer) -> dict:
    return {name: transformer for name, transformer, _columns in preprocessing.transformers}


def test_numeric_branch_has_imputer_then_scaler():
    preprocessing = build_preprocessing_pipeline()
    numeric_pipeline = _transformers_by_name(preprocessing)["numeric"]
    steps = dict(numeric_pipeline.steps)
    assert isinstance(steps["imputer"], SimpleImputer)
    assert steps["imputer"].strategy == "median"
    assert isinstance(steps["scaler"], StandardScaler)


def test_categorical_branch_has_constant_imputer_then_unknown_tolerant_encoder():
    preprocessing = build_preprocessing_pipeline()
    categorical_pipeline = _transformers_by_name(preprocessing)["categorical"]
    steps = dict(categorical_pipeline.steps)
    assert isinstance(steps["imputer"], SimpleImputer)
    assert steps["imputer"].strategy == "constant"
    assert steps["imputer"].fill_value == "__missing__"
    assert isinstance(steps["encoder"], OneHotEncoder)
    assert steps["encoder"].handle_unknown == "ignore"


def test_boolean_branch_is_passthrough():
    preprocessing = build_preprocessing_pipeline()
    assert _transformers_by_name(preprocessing)["boolean"] == "passthrough"


def test_no_custom_transformer_class_is_used():
    preprocessing = build_preprocessing_pipeline()
    for _name, transformer, _columns in preprocessing.transformers:
        if transformer == "passthrough":
            continue
        for _step_name, step in transformer.steps:
            assert type(step).__module__.startswith("sklearn.")


# ---- logistic regression configuration -------------------------------------


def test_logistic_regression_configuration_is_exact():
    pipeline = build_model_pipeline()
    classifier = pipeline.named_steps["classifier"]
    assert isinstance(classifier, LogisticRegression)
    assert classifier.class_weight == "balanced"
    assert classifier.random_state == 42
    assert classifier.max_iter == 1000
    assert classifier.solver == "lbfgs"


# ---- positive-class probability never assumes an index --------------------


def test_positive_class_probability_uses_classes_lookup_not_a_fixed_index(tmp_path):
    dataset = _synthetic_dataset(tmp_path)
    result = train_model(dataset, test_size=0.20, random_state=42)
    classes = list(result.pipeline.classes_)

    test_X = dataset.feature_matrix[result.split.test_indices]
    probability = positive_class_probability(result.pipeline, test_X)
    full_proba = result.pipeline.predict_proba(test_X)
    expected_index = classes.index(LABEL_POSITIVE)

    assert np.allclose(probability, full_proba[:, expected_index])


def test_classifier_class_order_matches_the_fitted_pipeline(tmp_path):
    dataset = _synthetic_dataset(tmp_path)
    result = train_model(dataset, test_size=0.20, random_state=42)
    assert result.classifier_class_order == [str(c) for c in result.pipeline.classes_]


# ---- grouped split ----------------------------------------------------------


def test_same_hotspot_never_appears_in_both_splits(tmp_path):
    dataset = _synthetic_dataset(tmp_path)
    split = grouped_train_test_split(dataset, test_size=0.20, random_state=42)
    train_groups = set(dataset.hotspot_ids[split.train_indices].tolist())
    test_groups = set(dataset.hotspot_ids[split.test_indices].tolist())
    assert train_groups.isdisjoint(test_groups)


def test_split_is_deterministic_given_the_same_random_state(tmp_path):
    dataset = _synthetic_dataset(tmp_path)
    split_a = grouped_train_test_split(dataset, test_size=0.20, random_state=42)
    split_b = grouped_train_test_split(dataset, test_size=0.20, random_state=42)
    assert split_a.train_indices.tolist() == split_b.train_indices.tolist()
    assert split_a.test_indices.tolist() == split_b.test_indices.tolist()


def test_both_classes_present_in_both_splits(tmp_path):
    dataset = _synthetic_dataset(tmp_path)
    split = grouped_train_test_split(dataset, test_size=0.20, random_state=42)
    train_labels = set(dataset.labels[split.train_indices].tolist())
    test_labels = set(dataset.labels[split.test_indices].tolist())
    assert train_labels == {LABEL_POSITIVE, LABEL_NEGATIVE}
    assert test_labels == {LABEL_POSITIVE, LABEL_NEGATIVE}


def test_split_is_approximately_80_20(tmp_path):
    dataset = _synthetic_dataset(tmp_path, hotspots=40, per_hotspot=3)
    split = grouped_train_test_split(dataset, test_size=0.20, random_state=42)
    total = len(split.train_indices) + len(split.test_indices)
    test_fraction = len(split.test_indices) / total
    assert 0.05 <= test_fraction <= 0.40


def test_unsafe_split_fails_without_row_level_fallback(tmp_path):
    # Only two hotspot groups, one positive-only and one negative-only --
    # any grouped split assigning whole groups to train/test can very
    # easily strand one class entirely on one side.
    rows = []
    verification_id = 1
    for _ in range(30):
        rows.append(
            _row(
                verification_id=verification_id,
                hotspot_id=1,
                training_label=LABEL_POSITIVE,
            )
        )
        verification_id += 1
    for _ in range(30):
        rows.append(
            _row(
                verification_id=verification_id,
                hotspot_id=2,
                training_label=LABEL_NEGATIVE,
            )
        )
        verification_id += 1
    csv_path = tmp_path / "unsafe.csv"
    _write_csv(csv_path, rows)
    dataset = load_validated_dataset(csv_path)

    with pytest.raises(UnsafeSplitError):
        grouped_train_test_split(dataset, test_size=0.20, random_state=42)

    # No fallback: the dataset itself is untouched/unmodified by the
    # failed split attempt.
    assert dataset.total_rows == 60


def test_split_strategy_and_random_state_constants():
    assert SPLIT_STRATEGY == "grouped_shuffle_split_by_hotspot_id"
    assert RANDOM_STATE == 42


# ---- preprocessing fitted only on the training split ------------------------


def test_preprocessing_is_fitted_only_on_the_training_split(tmp_path):
    dataset = _synthetic_dataset(tmp_path)
    result = train_model(dataset, test_size=0.20, random_state=42)

    # Find the fitted numeric sub-pipeline by name.
    fitted_numeric = None
    for name, transformer, _cols in result.pipeline.named_steps["preprocessing"].transformers_:
        if name == "numeric":
            fitted_numeric = transformer
    assert fitted_numeric is not None
    scaler = dict(fitted_numeric.steps)["scaler"]

    train_X = dataset.feature_matrix[result.split.train_indices]
    from app.ai.training_contract import NUMERIC_INDICES

    train_numeric = train_X[:, list(NUMERIC_INDICES)].astype(float)
    expected_mean = np.nanmean(train_numeric, axis=0)

    assert np.allclose(scaler.mean_, expected_mean, equal_nan=True)


# ---- end-to-end synthetic training + metrics --------------------------------


def test_synthetic_training_succeeds(tmp_path):
    dataset = _synthetic_dataset(tmp_path)
    result = train_model(dataset, test_size=0.20, random_state=42)
    assert result.pipeline is not None
    assert len(result.split.train_indices) > 0
    assert len(result.split.test_indices) > 0


def test_expected_metrics_keys_are_produced(tmp_path):
    dataset = _synthetic_dataset(tmp_path)
    result = train_model(dataset, test_size=0.20, random_state=42)
    metrics = result.held_out_test_metrics
    assert set(metrics.keys()) == {
        "accuracy",
        "precision",
        "recall",
        "f1_score",
        "roc_auc",
        "confusion_matrix",
    }
    assert set(metrics["confusion_matrix"].keys()) == {
        "true_negative",
        "false_positive",
        "false_negative",
        "true_positive",
    }


def test_compute_metrics_precision_zero_division_is_safe():
    # Classifier never predicts positive -- precision's denominator
    # (tp + fp) is zero. Both classes are present in true_labels so
    # roc_auc remains well-defined.
    true_labels = np.array([LABEL_POSITIVE, LABEL_NEGATIVE, LABEL_NEGATIVE])
    predicted_labels = np.array([LABEL_NEGATIVE, LABEL_NEGATIVE, LABEL_NEGATIVE])
    positive_probability = np.array([0.4, 0.2, 0.3])
    metrics = compute_metrics(true_labels, predicted_labels, positive_probability)
    assert metrics["precision"] == 0
    assert metrics["roc_auc"] is not None


def test_compute_metrics_roc_auc_is_null_when_only_one_class_present():
    # No actual positives at all -- recall's denominator (tp + fn) is
    # zero and ROC AUC is undefined for a single-class y_true.
    true_labels = np.array([LABEL_NEGATIVE, LABEL_NEGATIVE, LABEL_NEGATIVE])
    predicted_labels = np.array([LABEL_NEGATIVE, LABEL_NEGATIVE, LABEL_NEGATIVE])
    positive_probability = np.array([0.1, 0.2, 0.3])
    metrics = compute_metrics(true_labels, predicted_labels, positive_probability)
    assert metrics["recall"] == 0
    assert metrics["roc_auc"] is None
