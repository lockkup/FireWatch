"""Tests for app.ai.explainability (Phase 5.3A2).

Every model here is a synthetic, in-memory sklearn Pipeline fitted on
synthetic data -- never a real trained FireWatch model, never a
database connection, never a real dataset.
"""

import math
from dataclasses import fields
from pathlib import Path

import numpy as np
import pytest
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sklearn.tree import DecisionTreeClassifier

from app.ai.explainability import (
    DIRECTION_DECREASES,
    DIRECTION_INCREASES,
    DIRECTION_NEUTRAL,
    EXPLANATION_SCHEMA_VERSION,
    ExplanationReconstructionError,
    ExplanationValidationError,
    FeatureContribution,
    PredictionExplanation,
    UnsupportedModelError,
    explain_fire_prediction,
)
from app.ai.feature_builder import DATASET_SCHEMA_VERSION
from app.ai.inference import (
    INFERENCE_SCHEMA_VERSION,
    build_feature_matrix,
    parse_inference_input,
    predict_fire_probability,
)
from app.ai.model_artifact import ARTIFACT_SCHEMA_VERSION
from app.ai.model_loader import LoadedModelArtifact
from app.ai.training_contract import (
    BOOLEAN_FEATURES,
    BOOLEAN_INDICES,
    CATEGORICAL_FEATURES,
    CATEGORICAL_INDICES,
    FEATURE_COLUMNS,
    LABEL_NEGATIVE,
    LABEL_POSITIVE,
    NUMERIC_FEATURES,
    NUMERIC_INDICES,
)
from app.ai.training_pipeline import build_model_pipeline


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


def _synthetic_training_matrix(n: int = 80, *, seed: int = 0):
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


def _fitted_pipeline(*, seed: int = 0):
    X, y = _synthetic_training_matrix(seed=seed)
    pipeline = build_model_pipeline()
    pipeline.fit(X, y)
    return pipeline


def _loaded_artifact(pipeline=None, *, model_version: str = "synthetic-test-model") -> LoadedModelArtifact:
    pipeline = pipeline if pipeline is not None else _fitted_pipeline()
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


def _sklearn_pipeline(preprocessing=None, classifier=None, *, fit: bool = True, seed: int = 0):
    """Assembles a Pipeline with the committed preprocessing.transformers_
    shape overridden as needed for a specific negative test."""
    X, y = _synthetic_training_matrix(seed=seed)
    if preprocessing is None:
        preprocessing = build_model_pipeline().named_steps["preprocessing"]
    if classifier is None:
        classifier = LogisticRegression()
    pipeline = Pipeline(steps=[("preprocessing", preprocessing), ("classifier", classifier)])
    if fit:
        pipeline.fit(X, y)
    return pipeline, X, y


# ---- 1/2. valid artifact explained, exact result fields --------------------


def test_valid_synthetic_artifact_is_explained():
    artifact = _loaded_artifact()
    inference_input = parse_inference_input(_valid_raw_input())
    explanation = explain_fire_prediction(artifact, inference_input)
    assert isinstance(explanation, PredictionExplanation)
    assert explanation.explanation_schema_version == EXPLANATION_SCHEMA_VERSION


def test_result_has_exactly_the_approved_fields():
    expected_fields = {
        "explanation_schema_version",
        "inference_schema_version",
        "artifact_schema_version",
        "model_version",
        "predicted_label",
        "positive_probability",
        "threshold",
        "positive_log_odds",
        "base_log_odds",
        "top_contributions",
        "omitted_contribution_total",
    }
    assert {f.name for f in fields(PredictionExplanation)} == expected_fields
    assert {f.name for f in fields(FeatureContribution)} == {"feature_name", "contribution", "direction"}


# ---- 3. prediction fields match predict_fire_probability() ----------------


def test_prediction_fields_match_predict_fire_probability():
    pipeline = _fitted_pipeline()
    artifact = _loaded_artifact(pipeline)
    inference_input = parse_inference_input(_valid_raw_input())

    prediction_result = predict_fire_probability(artifact, inference_input, threshold=0.5)
    explanation = explain_fire_prediction(artifact, inference_input, threshold=0.5)

    assert explanation.predicted_label == prediction_result.predicted_label
    assert explanation.positive_probability == prediction_result.positive_probability
    assert explanation.threshold == prediction_result.threshold
    assert explanation.model_version == prediction_result.model_version
    assert explanation.artifact_schema_version == prediction_result.artifact_schema_version
    assert explanation.inference_schema_version == prediction_result.inference_schema_version


# ---- 4-7. no leakage in the result ------------------------------------------


def test_no_input_features_appear_in_the_result():
    artifact = _loaded_artifact()
    inference_input = parse_inference_input(_valid_raw_input())
    explanation = explain_fire_prediction(artifact, inference_input)
    result_text = repr(explanation)
    for column in FEATURE_COLUMNS:
        assert f"'{column}':" not in result_text  # no raw features dict serialized


def test_no_raw_categorical_values_appear():
    artifact = _loaded_artifact()
    inference_input = parse_inference_input(_valid_raw_input(provider="UNIQUE_SENTINEL_CATEGORY"))
    explanation = explain_fire_prediction(artifact, inference_input)
    assert "UNIQUE_SENTINEL_CATEGORY" not in repr(explanation)


def test_no_coordinates_appear():
    artifact = _loaded_artifact()
    inference_input = parse_inference_input(_valid_raw_input(latitude=18.512345, longitude=100.512345))
    explanation = explain_fire_prediction(artifact, inference_input)
    result_text = repr(explanation)
    assert "18.512345" not in result_text
    assert "100.512345" not in result_text


def test_no_identifiers_appear():
    artifact = _loaded_artifact(model_version="synthetic-test-model")
    inference_input = parse_inference_input(_valid_raw_input())
    explanation = explain_fire_prediction(artifact, inference_input)
    result_text = repr(explanation)
    for forbidden in ("verification_id", "alert_id", "risk_evaluation_id", "hotspot_id"):
        assert forbidden not in result_text


# ---- 8/9. finite floats, valid directions -----------------------------------


def test_all_numeric_outputs_are_finite_python_floats():
    artifact = _loaded_artifact()
    inference_input = parse_inference_input(_valid_raw_input())
    explanation = explain_fire_prediction(artifact, inference_input)

    for value in (
        explanation.positive_probability,
        explanation.threshold,
        explanation.positive_log_odds,
        explanation.base_log_odds,
        explanation.omitted_contribution_total,
    ):
        assert isinstance(value, float)
        assert math.isfinite(value)

    for contribution in explanation.top_contributions:
        assert isinstance(contribution.contribution, float)
        assert math.isfinite(contribution.contribution)


def test_every_contribution_has_a_valid_direction():
    artifact = _loaded_artifact()
    inference_input = parse_inference_input(_valid_raw_input())
    explanation = explain_fire_prediction(artifact, inference_input, top_k=len(FEATURE_COLUMNS))
    for contribution in explanation.top_contributions:
        assert contribution.direction in {DIRECTION_INCREASES, DIRECTION_DECREASES, DIRECTION_NEUTRAL}


# ---- 10-14. top_k behavior --------------------------------------------------


def test_top_k_one_returns_exactly_one_contribution():
    artifact = _loaded_artifact()
    inference_input = parse_inference_input(_valid_raw_input())
    explanation = explain_fire_prediction(artifact, inference_input, top_k=1)
    assert len(explanation.top_contributions) == 1


def test_top_k_max_returns_every_original_feature():
    artifact = _loaded_artifact()
    inference_input = parse_inference_input(_valid_raw_input())
    explanation = explain_fire_prediction(artifact, inference_input, top_k=len(FEATURE_COLUMNS))
    assert len(explanation.top_contributions) == len(FEATURE_COLUMNS)
    assert {c.feature_name for c in explanation.top_contributions} == set(FEATURE_COLUMNS)
    assert explanation.omitted_contribution_total == 0.0


def test_top_k_zero_is_rejected():
    artifact = _loaded_artifact()
    inference_input = parse_inference_input(_valid_raw_input())
    with pytest.raises(ExplanationValidationError):
        explain_fire_prediction(artifact, inference_input, top_k=0)


def test_top_k_above_maximum_is_rejected():
    artifact = _loaded_artifact()
    inference_input = parse_inference_input(_valid_raw_input())
    with pytest.raises(ExplanationValidationError):
        explain_fire_prediction(artifact, inference_input, top_k=len(FEATURE_COLUMNS) + 1)


def test_bool_top_k_is_rejected():
    artifact = _loaded_artifact()
    inference_input = parse_inference_input(_valid_raw_input())
    with pytest.raises(ExplanationValidationError):
        explain_fire_prediction(artifact, inference_input, top_k=True)


# ---- 15/16. deterministic ordering + tie-break ------------------------------


def test_deterministic_ordering_across_repeated_calls():
    pipeline = _fitted_pipeline()
    artifact = _loaded_artifact(pipeline)
    inference_input = parse_inference_input(_valid_raw_input())

    explanation_a = explain_fire_prediction(artifact, inference_input, top_k=len(FEATURE_COLUMNS))
    explanation_b = explain_fire_prediction(artifact, inference_input, top_k=len(FEATURE_COLUMNS))

    order_a = [c.feature_name for c in explanation_a.top_contributions]
    order_b = [c.feature_name for c in explanation_b.top_contributions]
    assert order_a == order_b


def test_feature_columns_order_used_as_tie_breaker():
    # Zero out coefficients/intercept so every contribution ties at
    # exactly 0.0 -- the only remaining sort criterion is FEATURE_COLUMNS
    # order.
    pipeline = _fitted_pipeline()
    classifier = pipeline.named_steps["classifier"]
    classifier.coef_ = np.zeros_like(classifier.coef_)
    classifier.intercept_ = np.zeros_like(classifier.intercept_)

    artifact = _loaded_artifact(pipeline)
    inference_input = parse_inference_input(_valid_raw_input())
    explanation = explain_fire_prediction(artifact, inference_input, top_k=len(FEATURE_COLUMNS))

    assert [c.feature_name for c in explanation.top_contributions] == list(FEATURE_COLUMNS)
    assert all(c.contribution == 0.0 for c in explanation.top_contributions)
    assert all(c.direction == DIRECTION_NEUTRAL for c in explanation.top_contributions)


# ---- 17. input object remains unchanged -------------------------------------


def test_input_object_remains_unchanged():
    artifact = _loaded_artifact()
    inference_input = parse_inference_input(_valid_raw_input())
    features_before = dict(inference_input.features)

    explain_fire_prediction(artifact, inference_input)

    assert inference_input.features == features_before


# ---- 18-22. model/pipeline shape validation ---------------------------------


def test_non_logistic_regression_classifier_is_rejected():
    pipeline, _X, _y = _sklearn_pipeline(classifier=DecisionTreeClassifier())
    artifact = _loaded_artifact(pipeline)
    inference_input = parse_inference_input(_valid_raw_input())
    with pytest.raises(UnsupportedModelError):
        explain_fire_prediction(artifact, inference_input)


def test_unfitted_classifier_is_rejected():
    fitted_pipeline = _fitted_pipeline()
    unfitted_composite = Pipeline(
        steps=[
            ("preprocessing", fitted_pipeline.named_steps["preprocessing"]),
            ("classifier", LogisticRegression()),
        ]
    )
    # Built directly (not via _loaded_artifact()) because that helper
    # itself reads pipeline.classes_ to build the manifest, which raises
    # AttributeError for an unfitted classifier before explain_fire_prediction
    # is even reached.
    manifest = {
        "artifact_schema_version": ARTIFACT_SCHEMA_VERSION,
        "model_version": "v1",
        "dataset_schema_version": DATASET_SCHEMA_VERSION,
        "classifier_class_order": [LABEL_NEGATIVE, LABEL_POSITIVE],
        "model_feature_columns": list(FEATURE_COLUMNS),
        "positive_class": LABEL_POSITIVE,
    }
    artifact = LoadedModelArtifact(
        model_version="v1", pipeline=unfitted_composite, manifest=manifest, metrics={}, artifact_dir=Path("x")
    )
    inference_input = parse_inference_input(_valid_raw_input())
    with pytest.raises(UnsupportedModelError):
        explain_fire_prediction(artifact, inference_input)


def test_multiclass_classifier_is_rejected():
    X, _y = _synthetic_training_matrix()
    three_class_labels = ["a", "b", "c"] * (len(X) // 3) + ["a"] * (len(X) % 3)
    preprocessing = build_model_pipeline().named_steps["preprocessing"]
    pipeline = Pipeline(steps=[("preprocessing", preprocessing), ("classifier", LogisticRegression())])
    pipeline.fit(X, three_class_labels)

    artifact = _loaded_artifact(pipeline)
    inference_input = parse_inference_input(_valid_raw_input())
    with pytest.raises(UnsupportedModelError):
        explain_fire_prediction(artifact, inference_input)


def test_missing_preprocessing_step_is_rejected():
    pipeline = Pipeline(steps=[("classifier", LogisticRegression())])
    manifest = {
        "artifact_schema_version": ARTIFACT_SCHEMA_VERSION,
        "model_version": "v1",
        "dataset_schema_version": DATASET_SCHEMA_VERSION,
        "classifier_class_order": [LABEL_NEGATIVE, LABEL_POSITIVE],
        "model_feature_columns": list(FEATURE_COLUMNS),
        "positive_class": LABEL_POSITIVE,
    }
    artifact = LoadedModelArtifact(
        model_version="v1", pipeline=pipeline, manifest=manifest, metrics={}, artifact_dir=Path("x")
    )
    inference_input = parse_inference_input(_valid_raw_input())
    with pytest.raises(UnsupportedModelError):
        explain_fire_prediction(artifact, inference_input)


def test_missing_classifier_step_is_rejected():
    preprocessing = build_model_pipeline().named_steps["preprocessing"]
    pipeline = Pipeline(steps=[("preprocessing", preprocessing)])
    manifest = {
        "artifact_schema_version": ARTIFACT_SCHEMA_VERSION,
        "model_version": "v1",
        "dataset_schema_version": DATASET_SCHEMA_VERSION,
        "classifier_class_order": [LABEL_NEGATIVE, LABEL_POSITIVE],
        "model_feature_columns": list(FEATURE_COLUMNS),
        "positive_class": LABEL_POSITIVE,
    }
    artifact = LoadedModelArtifact(
        model_version="v1", pipeline=pipeline, manifest=manifest, metrics={}, artifact_dir=Path("x")
    )
    inference_input = parse_inference_input(_valid_raw_input())
    with pytest.raises(UnsupportedModelError):
        explain_fire_prediction(artifact, inference_input)


# ---- 23. transformed-width/coefficient-width mismatch rejected -------------


def test_transformed_width_coefficient_width_mismatch_is_rejected():
    pipeline = _fitted_pipeline()
    classifier = pipeline.named_steps["classifier"]
    classifier.coef_ = classifier.coef_[:, :-1]

    artifact = _loaded_artifact(pipeline)
    inference_input = parse_inference_input(_valid_raw_input())
    with pytest.raises(UnsupportedModelError):
        explain_fire_prediction(artifact, inference_input)


# ---- 24. incompatible categorical encoder drop behavior rejected -----------


def test_dropped_category_encoder_is_rejected():
    preprocessing = ColumnTransformer(
        transformers=[
            (
                "categorical",
                Pipeline(
                    steps=[
                        ("imputer", SimpleImputer(strategy="constant", fill_value="__missing__")),
                        ("encoder", OneHotEncoder(handle_unknown="ignore", drop="first")),
                    ]
                ),
                list(CATEGORICAL_INDICES),
            ),
            (
                "numeric",
                Pipeline(steps=[("imputer", SimpleImputer(strategy="median")), ("scaler", StandardScaler())]),
                list(NUMERIC_INDICES),
            ),
            ("boolean", "passthrough", list(BOOLEAN_INDICES)),
        ]
    )
    pipeline, _X, _y = _sklearn_pipeline(preprocessing=preprocessing)

    artifact = _loaded_artifact(pipeline)
    inference_input = parse_inference_input(_valid_raw_input())
    with pytest.raises(UnsupportedModelError):
        explain_fire_prediction(artifact, inference_input)


# ---- 25. missing fitted encoder categories rejected -------------------------


def test_missing_fitted_encoder_categories_is_rejected():
    pipeline = _fitted_pipeline()
    encoder = pipeline.named_steps["preprocessing"].named_transformers_["categorical"].named_steps["encoder"]
    del encoder.categories_

    artifact = _loaded_artifact(pipeline)
    inference_input = parse_inference_input(_valid_raw_input())
    with pytest.raises(UnsupportedModelError):
        explain_fire_prediction(artifact, inference_input)


# ---- 26/27. sparse and dense transformed output both supported ------------


def test_sparse_transformed_output_is_supported():
    preprocessing = build_model_pipeline().named_steps["preprocessing"]
    preprocessing.sparse_threshold = 1.0
    pipeline, _X, _y = _sklearn_pipeline(preprocessing=preprocessing)

    import scipy.sparse as sp

    assert sp.issparse(pipeline.named_steps["preprocessing"].transform(_valid_feature_matrix()))

    artifact = _loaded_artifact(pipeline)
    inference_input = parse_inference_input(_valid_raw_input())
    explanation = explain_fire_prediction(artifact, inference_input)
    assert isinstance(explanation, PredictionExplanation)


def test_dense_transformed_output_is_supported():
    preprocessing = build_model_pipeline().named_steps["preprocessing"]
    preprocessing.sparse_threshold = 0.0
    pipeline, _X, _y = _sklearn_pipeline(preprocessing=preprocessing)

    import scipy.sparse as sp

    assert not sp.issparse(pipeline.named_steps["preprocessing"].transform(_valid_feature_matrix()))

    artifact = _loaded_artifact(pipeline)
    inference_input = parse_inference_input(_valid_raw_input())
    explanation = explain_fire_prediction(artifact, inference_input)
    assert isinstance(explanation, PredictionExplanation)


def _valid_feature_matrix():
    inference_input = parse_inference_input(_valid_raw_input())
    return build_feature_matrix(inference_input)


# ---- 28/29/34/35/36. contribution correctness -------------------------------


def test_contribution_values_match_manual_reconstruction():
    pipeline = _fitted_pipeline()
    artifact = _loaded_artifact(pipeline)
    inference_input = parse_inference_input(_valid_raw_input())

    explanation = explain_fire_prediction(artifact, inference_input, top_k=len(FEATURE_COLUMNS))

    preprocessing = pipeline.named_steps["preprocessing"]
    classifier = pipeline.named_steps["classifier"]
    feature_matrix = build_feature_matrix(inference_input)
    transformed = preprocessing.transform(feature_matrix)
    transformed_row = (
        np.asarray(transformed.todense())[0] if hasattr(transformed, "todense") else np.asarray(transformed)[0]
    )

    classes = [str(c) for c in classifier.classes_]
    positive_index = classes.index(LABEL_POSITIVE)
    orientation = 1.0 if positive_index == 1 else -1.0
    coef = classifier.coef_[0] * orientation
    intercept = float(classifier.intercept_[0]) * orientation

    output_indices = preprocessing.output_indices_
    encoder = preprocessing.named_transformers_["categorical"].named_steps["encoder"]
    category_widths = [len(c) for c in encoder.categories_]

    expected = {}
    cursor = output_indices["categorical"].start
    for name, width in zip(CATEGORICAL_FEATURES, category_widths):
        expected[name] = float(np.sum(transformed_row[cursor : cursor + width] * coef[cursor : cursor + width]))
        cursor += width
    numeric_start = output_indices["numeric"].start
    for offset, name in enumerate(NUMERIC_FEATURES):
        idx = numeric_start + offset
        expected[name] = float(transformed_row[idx] * coef[idx])
    boolean_start = output_indices["boolean"].start
    for offset, name in enumerate(BOOLEAN_FEATURES):
        idx = boolean_start + offset
        expected[name] = float(transformed_row[idx] * coef[idx])

    actual = {c.feature_name: c.contribution for c in explanation.top_contributions}
    for name in FEATURE_COLUMNS:
        assert math.isclose(actual[name], expected[name], rel_tol=1e-9, abs_tol=1e-9)

    assert math.isclose(explanation.base_log_odds, intercept, rel_tol=1e-9, abs_tol=1e-9)


# ---- 30/31. positive-class orientation --------------------------------------


def test_positive_class_at_index_one_uses_normal_orientation():
    pipeline = _fitted_pipeline()
    classifier = pipeline.named_steps["classifier"]
    assert list(classifier.classes_) == [LABEL_NEGATIVE, LABEL_POSITIVE]

    artifact = _loaded_artifact(pipeline)
    inference_input = parse_inference_input(_valid_raw_input())
    explanation = explain_fire_prediction(artifact, inference_input)

    assert math.isclose(explanation.base_log_odds, float(classifier.intercept_[0]), rel_tol=1e-9, abs_tol=1e-9)


def test_positive_class_at_index_zero_uses_reversed_orientation():
    pipeline = _fitted_pipeline()
    classifier = pipeline.named_steps["classifier"]
    original_intercept = float(classifier.intercept_[0])
    classifier.classes_ = np.array([LABEL_POSITIVE, LABEL_NEGATIVE])

    artifact = _loaded_artifact(pipeline)
    inference_input = parse_inference_input(_valid_raw_input())
    explanation = explain_fire_prediction(artifact, inference_input)

    assert math.isclose(explanation.base_log_odds, -original_intercept, rel_tol=1e-9, abs_tol=1e-9)


# ---- 32/33. reconstruction validated against decision_function/probability -


def test_reconstructed_log_odds_match_decision_function():
    pipeline = _fitted_pipeline()
    classifier = pipeline.named_steps["classifier"]
    artifact = _loaded_artifact(pipeline)
    inference_input = parse_inference_input(_valid_raw_input())

    explanation = explain_fire_prediction(artifact, inference_input)

    feature_matrix = build_feature_matrix(inference_input)
    transformed = pipeline.named_steps["preprocessing"].transform(feature_matrix)
    transformed_row = (
        np.asarray(transformed.todense())[0] if hasattr(transformed, "todense") else np.asarray(transformed)[0]
    )
    raw_decision = float(np.ravel(classifier.decision_function(transformed_row.reshape(1, -1)))[0])
    classes = [str(c) for c in classifier.classes_]
    orientation = 1.0 if classes.index(LABEL_POSITIVE) == 1 else -1.0

    assert math.isclose(explanation.positive_log_odds, raw_decision * orientation, rel_tol=1e-9, abs_tol=1e-9)


def test_reconstructed_probability_matches_committed_prediction():
    pipeline = _fitted_pipeline()
    artifact = _loaded_artifact(pipeline)
    inference_input = parse_inference_input(_valid_raw_input())

    prediction_result = predict_fire_probability(artifact, inference_input)
    explanation = explain_fire_prediction(artifact, inference_input)

    from scipy.special import expit

    reconstructed = float(expit(explanation.positive_log_odds))
    assert math.isclose(reconstructed, prediction_result.positive_probability, rel_tol=1e-9, abs_tol=1e-9)
    assert math.isclose(reconstructed, explanation.positive_probability, rel_tol=1e-9, abs_tol=1e-9)


def test_reconstruction_mismatch_raises_instead_of_misleading_explanation(monkeypatch):
    import app.ai.explainability as explainability_module

    pipeline = _fitted_pipeline()
    artifact = _loaded_artifact(pipeline)
    inference_input = parse_inference_input(_valid_raw_input())

    original_isclose = explainability_module.math.isclose
    monkeypatch.setattr(explainability_module.math, "isclose", lambda *a, **k: False)

    with pytest.raises(ExplanationReconstructionError):
        explain_fire_prediction(artifact, inference_input)

    monkeypatch.setattr(explainability_module.math, "isclose", original_isclose)


# ---- 37. no encoded category name is returned -------------------------------


def test_no_encoded_category_name_is_returned():
    # Every feature_name is structurally guaranteed to be exactly one
    # FEATURE_COLUMNS entry (see _build_feature_aggregation_map, which
    # only ever emits FEATURE_COLUMNS keys) -- a generated one-hot
    # column name (e.g. from OneHotEncoder.get_feature_names_out(), like
    # "provider_a") is never a member of FEATURE_COLUMNS and so can
    # never appear here.
    artifact = _loaded_artifact()
    inference_input = parse_inference_input(_valid_raw_input(provider="UNIQUE_CATEGORY_XYZ"))
    explanation = explain_fire_prediction(artifact, inference_input, top_k=len(FEATURE_COLUMNS))
    feature_names = {c.feature_name for c in explanation.top_contributions}
    assert feature_names == set(FEATURE_COLUMNS)
    for name in feature_names:
        assert "UNIQUE_CATEGORY_XYZ" not in name


# ---- 38/39. omitted total and full reconstruction ---------------------------


def test_omitted_contribution_total_is_correct():
    pipeline = _fitted_pipeline()
    artifact = _loaded_artifact(pipeline)
    inference_input = parse_inference_input(_valid_raw_input())

    full = explain_fire_prediction(artifact, inference_input, top_k=len(FEATURE_COLUMNS))
    partial = explain_fire_prediction(artifact, inference_input, top_k=3)

    full_by_name = {c.feature_name: c.contribution for c in full.top_contributions}
    top_three_names = {c.feature_name for c in partial.top_contributions}
    expected_omitted = sum(value for name, value in full_by_name.items() if name not in top_three_names)

    assert math.isclose(partial.omitted_contribution_total, expected_omitted, rel_tol=1e-9, abs_tol=1e-9)


def test_contribution_sum_plus_intercept_reconstructs_positive_log_odds():
    pipeline = _fitted_pipeline()
    artifact = _loaded_artifact(pipeline)
    inference_input = parse_inference_input(_valid_raw_input())

    explanation = explain_fire_prediction(artifact, inference_input, top_k=3)
    top_sum = sum(c.contribution for c in explanation.top_contributions)

    reconstructed = explanation.base_log_odds + top_sum + explanation.omitted_contribution_total
    assert math.isclose(reconstructed, explanation.positive_log_odds, rel_tol=1e-9, abs_tol=1e-9)
