"""Tests for app.ai.inference (Phase 5.3A1).

Every model here is a synthetic, in-memory sklearn Pipeline fitted on
synthetic data -- never a real trained FireWatch model, never a
database connection, never a real dataset.
"""

import math
from pathlib import Path

import numpy as np
import pytest

from app.ai.feature_builder import DATASET_SCHEMA_VERSION
from app.ai.inference import (
    INFERENCE_SCHEMA_VERSION,
    InferenceValidationError,
    build_feature_matrix,
    parse_inference_input,
    predict_fire_probability,
)
from app.ai.model_artifact import ARTIFACT_SCHEMA_VERSION
from app.ai.model_loader import LoadedModelArtifact
from app.ai.training_contract import (
    BOOLEAN_FEATURES,
    CATEGORICAL_FEATURES,
    FEATURE_COLUMNS,
    LABEL_NEGATIVE,
    LABEL_POSITIVE,
    NUMERIC_FEATURES,
)
from app.ai.training_pipeline import build_model_pipeline, positive_class_probability


def _valid_features() -> dict:
    features = {}
    for column in CATEGORICAL_FEATURES:
        features[column] = "a"
    for column in NUMERIC_FEATURES:
        features[column] = 1.0
    for column in BOOLEAN_FEATURES:
        features[column] = False
    return features


def _valid_raw_input(**feature_overrides) -> dict:
    features = _valid_features()
    features.update(feature_overrides)
    return {"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": features}


def _synthetic_training_matrix(n: int = 60, *, seed: int = 0):
    rng = np.random.default_rng(seed)
    X = np.empty((n, len(FEATURE_COLUMNS)), dtype=object)
    y = []
    for i in range(n):
        row = []
        for _ in CATEGORICAL_FEATURES:
            row.append(rng.choice(["a", "b", "c"]))
        for _ in NUMERIC_FEATURES:
            row.append(float(rng.uniform(0, 100)))
        for _ in BOOLEAN_FEATURES:
            row.append(1.0 if rng.random() > 0.5 else 0.0)
        X[i, :] = row
        y.append(LABEL_POSITIVE if rng.random() > 0.5 else LABEL_NEGATIVE)
    return X, y


def _fitted_pipeline():
    X, y = _synthetic_training_matrix()
    pipeline = build_model_pipeline()
    pipeline.fit(X, y)
    return pipeline


def _loaded_artifact(pipeline=None, *, model_version: str = "synthetic-test-model") -> LoadedModelArtifact:
    pipeline = pipeline or _fitted_pipeline()
    manifest = {
        "artifact_schema_version": ARTIFACT_SCHEMA_VERSION,
        "model_version": model_version,
        "dataset_schema_version": DATASET_SCHEMA_VERSION,
        "classifier_class_order": [str(c) for c in pipeline.classes_],
        "model_feature_columns": list(FEATURE_COLUMNS),
        "positive_class": LABEL_POSITIVE,
    }
    return LoadedModelArtifact(
        model_version=model_version,
        pipeline=pipeline,
        manifest=manifest,
        metrics={"held_out_test_metrics": {"accuracy": 0.5}},
        artifact_dir=Path("synthetic-not-a-real-path"),
    )


# ---- 23. exact valid input accepted ----------------------------------------


def test_exact_valid_input_is_accepted():
    inference_input = parse_inference_input(_valid_raw_input())
    assert inference_input.inference_schema_version == INFERENCE_SCHEMA_VERSION
    assert set(inference_input.features.keys()) == set(FEATURE_COLUMNS)


# ---- 24. exact FEATURE_COLUMNS ordering preserved --------------------------


def test_feature_matrix_preserves_exact_feature_columns_order():
    inference_input = parse_inference_input(_valid_raw_input())
    matrix = build_feature_matrix(inference_input)
    assert matrix.shape == (1, len(FEATURE_COLUMNS))
    for index, column in enumerate(FEATURE_COLUMNS):
        expected = inference_input.features[column]
        actual = matrix[0, index]
        if column in BOOLEAN_FEATURES:
            assert actual == (1.0 if expected else 0.0)
        else:
            assert actual == expected


# ---- 25/26. missing / extra feature rejected -------------------------------


def test_missing_feature_is_rejected():
    raw = _valid_raw_input()
    del raw["features"][NUMERIC_FEATURES[0]]
    with pytest.raises(InferenceValidationError):
        parse_inference_input(raw)


def test_extra_feature_is_rejected():
    raw = _valid_raw_input()
    raw["features"]["totally_unexpected_field"] = "x"
    with pytest.raises(InferenceValidationError):
        parse_inference_input(raw)


# ---- 27. forbidden identifier rejected -------------------------------------


@pytest.mark.parametrize(
    "forbidden_key",
    ["training_label", "verification_id", "alert_id", "risk_evaluation_id", "hotspot_id", "detected_at_utc"],
)
def test_forbidden_identifier_field_is_rejected(forbidden_key):
    raw = _valid_raw_input()
    raw["features"][forbidden_key] = "should-not-be-allowed"
    with pytest.raises(InferenceValidationError):
        parse_inference_input(raw)


def test_forbidden_top_level_field_is_rejected():
    raw = _valid_raw_input()
    raw["verification_id"] = 123
    with pytest.raises(InferenceValidationError):
        parse_inference_input(raw)


def test_wrong_inference_schema_version_is_rejected():
    raw = _valid_raw_input()
    raw["inference_schema_version"] = "some_other_schema"
    with pytest.raises(InferenceValidationError):
        parse_inference_input(raw)


# ---- 28. invalid categorical type rejected ---------------------------------


@pytest.mark.parametrize("bad_value", [123, 1.5, ["a"], {"x": 1}])
def test_invalid_categorical_type_is_rejected(bad_value):
    raw = _valid_raw_input(**{CATEGORICAL_FEATURES[0]: bad_value})
    with pytest.raises(InferenceValidationError):
        parse_inference_input(raw)


def test_categorical_null_is_accepted():
    raw = _valid_raw_input(**{CATEGORICAL_FEATURES[0]: None})
    inference_input = parse_inference_input(raw)
    assert inference_input.features[CATEGORICAL_FEATURES[0]] is None


# ---- 29. invalid numeric type rejected --------------------------------------


@pytest.mark.parametrize("bad_value", ["not-a-number", ["1"], {"x": 1}])
def test_invalid_numeric_type_is_rejected(bad_value):
    raw = _valid_raw_input(**{NUMERIC_FEATURES[0]: bad_value})
    with pytest.raises(InferenceValidationError):
        parse_inference_input(raw)


def test_numeric_null_is_accepted():
    raw = _valid_raw_input(**{NUMERIC_FEATURES[0]: None})
    inference_input = parse_inference_input(raw)
    assert inference_input.features[NUMERIC_FEATURES[0]] is None


# ---- 30. bool-as-number rejected --------------------------------------------


def test_bool_as_numeric_value_is_rejected():
    raw = _valid_raw_input(**{NUMERIC_FEATURES[0]: True})
    with pytest.raises(InferenceValidationError):
        parse_inference_input(raw)


# ---- 31. invalid boolean type rejected --------------------------------------


@pytest.mark.parametrize("bad_value", [1, 0, "true", "false", None, 1.0])
def test_invalid_boolean_type_is_rejected(bad_value):
    raw = _valid_raw_input(**{BOOLEAN_FEATURES[0]: bad_value})
    with pytest.raises(InferenceValidationError):
        parse_inference_input(raw)


def test_actual_json_boolean_is_accepted():
    raw = _valid_raw_input(**{BOOLEAN_FEATURES[0]: True})
    inference_input = parse_inference_input(raw)
    assert inference_input.features[BOOLEAN_FEATURES[0]] is True


# ---- 32/33. NaN and infinity rejected ---------------------------------------


@pytest.mark.parametrize("bad_value", [math.nan, math.inf, -math.inf])
def test_nan_and_infinity_are_rejected(bad_value):
    raw = _valid_raw_input(**{NUMERIC_FEATURES[0]: bad_value})
    with pytest.raises(InferenceValidationError):
        parse_inference_input(raw)


# ---- 34. invalid threshold rejected ------------------------------------------


@pytest.mark.parametrize("bad_threshold", [-0.1, 1.1, math.nan, math.inf, -math.inf, True, "0.5"])
def test_invalid_threshold_is_rejected(bad_threshold):
    inference_input = parse_inference_input(_valid_raw_input())
    artifact = _loaded_artifact()
    with pytest.raises(InferenceValidationError):
        predict_fire_probability(artifact, inference_input, threshold=bad_threshold)


@pytest.mark.parametrize("good_threshold", [0.0, 1.0, 0.5])
def test_boundary_thresholds_are_accepted(good_threshold):
    inference_input = parse_inference_input(_valid_raw_input())
    artifact = _loaded_artifact()
    result = predict_fire_probability(artifact, inference_input, threshold=good_threshold)
    assert result.threshold == good_threshold


# ---- 35. deterministic probability returned ---------------------------------


def test_deterministic_probability_for_identical_input():
    pipeline = _fitted_pipeline()
    artifact = _loaded_artifact(pipeline)
    inference_input = parse_inference_input(_valid_raw_input())

    result_a = predict_fire_probability(artifact, inference_input)
    result_b = predict_fire_probability(artifact, inference_input)

    assert result_a.positive_probability == result_b.positive_probability


# ---- 36/37. threshold-based labeling ----------------------------------------


def test_positive_label_when_probability_at_or_above_threshold(monkeypatch):
    import app.ai.inference as inference_module

    monkeypatch.setattr(inference_module, "positive_class_probability", lambda pipeline, matrix: np.array([0.7]))
    artifact = _loaded_artifact()
    inference_input = parse_inference_input(_valid_raw_input())

    result = predict_fire_probability(artifact, inference_input, threshold=0.5)
    assert result.predicted_label == LABEL_POSITIVE
    assert result.positive_probability == 0.7


def test_negative_label_when_probability_below_threshold(monkeypatch):
    import app.ai.inference as inference_module

    monkeypatch.setattr(inference_module, "positive_class_probability", lambda pipeline, matrix: np.array([0.3]))
    artifact = _loaded_artifact()
    inference_input = parse_inference_input(_valid_raw_input())

    result = predict_fire_probability(artifact, inference_input, threshold=0.5)
    assert result.predicted_label == LABEL_NEGATIVE
    assert result.positive_probability == 0.3


def test_exact_threshold_boundary_is_positive(monkeypatch):
    import app.ai.inference as inference_module

    monkeypatch.setattr(inference_module, "positive_class_probability", lambda pipeline, matrix: np.array([0.5]))
    artifact = _loaded_artifact()
    inference_input = parse_inference_input(_valid_raw_input())

    result = predict_fire_probability(artifact, inference_input, threshold=0.5)
    assert result.predicted_label == LABEL_POSITIVE


# ---- 38. input remains unchanged --------------------------------------------


def test_prediction_never_mutates_the_inference_input():
    inference_input = parse_inference_input(_valid_raw_input())
    features_before = dict(inference_input.features)
    artifact = _loaded_artifact()

    predict_fire_probability(artifact, inference_input)

    assert inference_input.features == features_before


def test_feature_matrix_build_never_mutates_the_inference_input():
    inference_input = parse_inference_input(_valid_raw_input())
    features_before = dict(inference_input.features)

    build_feature_matrix(inference_input)

    assert inference_input.features == features_before


# ---- 39. result contains no input features or coordinates ------------------


def test_result_contains_no_input_features_or_coordinates():
    artifact = _loaded_artifact()
    inference_input = parse_inference_input(_valid_raw_input(latitude=18.512345, longitude=100.512345))

    result = predict_fire_probability(artifact, inference_input)

    result_fields = {
        "inference_schema_version",
        "artifact_schema_version",
        "model_version",
        "predicted_label",
        "positive_probability",
        "threshold",
    }
    from dataclasses import fields

    assert {f.name for f in fields(result)} == result_fields
    result_text = repr(result)
    assert "18.512345" not in result_text
    assert "100.512345" not in result_text
    assert "latitude" not in result_text
    assert "longitude" not in result_text


# ---- 40. positive_class_probability() is reused, not reimplemented ---------


def test_predict_fire_probability_reuses_positive_class_probability(monkeypatch):
    import app.ai.inference as inference_module

    calls = []

    def _tracking(pipeline, matrix):
        calls.append((pipeline, matrix))
        return positive_class_probability(pipeline, matrix)

    monkeypatch.setattr(inference_module, "positive_class_probability", _tracking)

    artifact = _loaded_artifact()
    inference_input = parse_inference_input(_valid_raw_input())
    predict_fire_probability(artifact, inference_input)

    assert len(calls) == 1


def test_inference_module_never_reimplements_positive_index_lookup():
    import app.ai.inference as inference_module

    source = Path(inference_module.__file__).read_text(encoding="utf-8")
    assert "classes_.index(" not in source
    assert ".classes_[" not in source
