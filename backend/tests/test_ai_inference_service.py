"""Tests for app.services.ai_inference_service (Phase 5.3B1).

Every model here is a synthetic, in-memory sklearn Pipeline fitted on
synthetic data -- never a real trained FireWatch model, never a
database connection, never a real dataset.
"""

from pathlib import Path

import numpy as np
import pytest

from app.ai.feature_builder import DATASET_SCHEMA_VERSION
from app.ai.inference import INFERENCE_SCHEMA_VERSION, InferenceValidationError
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
from app.ai.training_pipeline import build_model_pipeline
from app.schemas.ai_inference import (
    AIExplanationRequest,
    AIExplanationResponse,
    AIFeatureContributionResponse,
    AIPredictionRequest,
    AIPredictionResponse,
)
from app.services.ai_inference_service import run_ai_explanation, run_ai_prediction


def _valid_features() -> dict:
    features = {}
    for column in CATEGORICAL_FEATURES:
        features[column] = "a"
    for column in NUMERIC_FEATURES:
        features[column] = 1.0
    for column in BOOLEAN_FEATURES:
        features[column] = False
    return features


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


def _loaded_artifact(*, model_version: str = "synthetic-test-model") -> LoadedModelArtifact:
    X, y = _synthetic_training_matrix()
    pipeline = build_model_pipeline()
    pipeline.fit(X, y)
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


# ---- 1/2. valid requests succeed --------------------------------------------


def test_valid_prediction_request_succeeds():
    artifact = _loaded_artifact()
    request = AIPredictionRequest(inference_schema_version=INFERENCE_SCHEMA_VERSION, features=_valid_features())
    response = run_ai_prediction(artifact, request)
    assert isinstance(response, AIPredictionResponse)
    assert response.model_version == "synthetic-test-model"


def test_valid_explanation_request_succeeds():
    artifact = _loaded_artifact()
    request = AIExplanationRequest(
        inference_schema_version=INFERENCE_SCHEMA_VERSION, features=_valid_features(), top_k=3
    )
    response = run_ai_explanation(artifact, request)
    assert isinstance(response, AIExplanationResponse)
    assert len(response.top_contributions) == 3


# ---- 3/4. uses the committed domain functions, not a reimplementation ------


def test_prediction_result_matches_direct_domain_call():
    from app.ai.inference import parse_inference_input, predict_fire_probability

    artifact = _loaded_artifact()
    request = AIPredictionRequest(inference_schema_version=INFERENCE_SCHEMA_VERSION, features=_valid_features())

    response = run_ai_prediction(artifact, request)

    direct_input = parse_inference_input(
        {"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    direct_result = predict_fire_probability(artifact, direct_input, threshold=0.5)

    assert response.positive_probability == direct_result.positive_probability
    assert response.predicted_label == direct_result.predicted_label


def test_explanation_result_matches_direct_domain_call():
    from app.ai.explainability import explain_fire_prediction
    from app.ai.inference import parse_inference_input

    artifact = _loaded_artifact()
    request = AIExplanationRequest(
        inference_schema_version=INFERENCE_SCHEMA_VERSION, features=_valid_features(), top_k=3
    )

    response = run_ai_explanation(artifact, request)

    direct_input = parse_inference_input(
        {"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    direct_explanation = explain_fire_prediction(artifact, direct_input, threshold=0.5, top_k=3)

    assert response.positive_log_odds == direct_explanation.positive_log_odds
    assert [c.feature_name for c in response.top_contributions] == [
        c.feature_name for c in direct_explanation.top_contributions
    ]


# ---- 5. request is not mutated ----------------------------------------------


def test_prediction_request_is_not_mutated():
    artifact = _loaded_artifact()
    features = _valid_features()
    request = AIPredictionRequest(inference_schema_version=INFERENCE_SCHEMA_VERSION, features=features)
    features_before = dict(request.features)

    run_ai_prediction(artifact, request)

    assert request.features == features_before


def test_explanation_request_is_not_mutated():
    artifact = _loaded_artifact()
    features = _valid_features()
    request = AIExplanationRequest(inference_schema_version=INFERENCE_SCHEMA_VERSION, features=features)
    features_before = dict(request.features)

    run_ai_explanation(artifact, request)

    assert request.features == features_before


# ---- 6/7. no input leakage into responses -----------------------------------


def test_no_input_fields_leak_into_prediction_response():
    artifact = _loaded_artifact()
    request = AIPredictionRequest(
        inference_schema_version=INFERENCE_SCHEMA_VERSION,
        features=_valid_features(),
    )
    response = run_ai_prediction(artifact, request)

    assert set(response.model_dump().keys()) == {
        "inference_schema_version",
        "artifact_schema_version",
        "model_version",
        "predicted_label",
        "positive_probability",
        "threshold",
    }


def test_no_input_values_leak_into_explanation_response():
    artifact = _loaded_artifact()
    request = AIExplanationRequest(
        inference_schema_version=INFERENCE_SCHEMA_VERSION,
        features={**_valid_features(), "provider": "UNIQUE_SENTINEL_PROVIDER", "latitude": 18.512345},
        top_k=3,
    )
    response = run_ai_explanation(artifact, request)

    response_text = response.model_dump_json()
    assert "UNIQUE_SENTINEL_PROVIDER" not in response_text
    assert "18.512345" not in response_text
    assert set(response.model_dump().keys()) == {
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
    for contribution in response.top_contributions:
        assert set(contribution.model_dump().keys()) == {"feature_name", "contribution", "direction"}
        assert isinstance(contribution, AIFeatureContributionResponse)


def test_invalid_feature_contract_propagates_unsuppressed():
    artifact = _loaded_artifact()
    bad_features = _valid_features()
    del bad_features[NUMERIC_FEATURES[0]]
    request = AIPredictionRequest(inference_schema_version=INFERENCE_SCHEMA_VERSION, features=bad_features)

    with pytest.raises(InferenceValidationError):
        run_ai_prediction(artifact, request)


# ---- 8. no database/config/environment import exists ------------------------


def test_service_module_imports_no_database_config_or_environment():
    import app.services.ai_inference_service as service_module

    source = Path(service_module.__file__).read_text(encoding="utf-8")
    for forbidden in (
        "sqlalchemy",
        "Session",
        "get_db",
        "app.core.config",
        "os.environ",
        "get_settings",
    ):
        assert forbidden not in source


# ---- 9. service never calls fit or fit_transform ----------------------------


def test_service_module_never_calls_fit_or_fit_transform():
    import app.services.ai_inference_service as service_module

    source = Path(service_module.__file__).read_text(encoding="utf-8")
    assert ".fit(" not in source
    assert ".fit_transform(" not in source


def test_service_never_loads_a_model_itself():
    import app.services.ai_inference_service as service_module

    source = Path(service_module.__file__).read_text(encoding="utf-8")
    assert "load_model_artifact" not in source
    assert "save_model_artifact" not in source
