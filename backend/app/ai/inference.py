"""Offline binary-model inference contract (Phase 5.3A1 -- Trusted
Offline Model Loading and Prediction Foundation).

Pure, in-memory prediction only -- no database access, no file I/O, no
model fitting. Reuses app.ai.training_contract.FEATURE_COLUMNS/
CATEGORICAL_FEATURES/NUMERIC_FEATURES/BOOLEAN_FEATURES/LABEL_POSITIVE/
LABEL_NEGATIVE and app.ai.training_pipeline.positive_class_probability()
exactly as committed by Phase 5.2A -- this module never redefines the
feature contract or re-derives which array column holds the positive
class's probability.

A prediction here is a single, isolated, offline inference against one
already-loaded, already-trusted model artifact (see
app/ai/model_loader.py). It never alters FireWatch operational risk or
alert state, never calls a database, and never trains or fits anything.
"""

import math
from dataclasses import dataclass, field

import numpy as np

from app.ai.training_contract import (
    BOOLEAN_FEATURES,
    CATEGORICAL_FEATURES,
    FEATURE_COLUMNS,
    LABEL_NEGATIVE,
    LABEL_POSITIVE,
    NUMERIC_FEATURES,
)
from app.ai.training_pipeline import positive_class_probability

INFERENCE_SCHEMA_VERSION = "firewatch_hotspot_inference_v1"

_REQUIRED_TOP_LEVEL_KEYS = frozenset({"inference_schema_version", "features"})


class InferenceValidationError(Exception):
    """Raised for any inference-input or threshold contract violation.
    Carries only a safe, generic description -- a column name at most,
    never the rejected raw value itself."""


@dataclass(frozen=True)
class InferenceInput:
    """One already-validated inference input -- features is a plain
    dict keyed by every FEATURE_COLUMNS entry, values already coerced to
    their expected Python type (str/None for categorical, float/None for
    numeric, bool for boolean). Never holds an identifier, a label, or a
    detected_at_utc value -- those are rejected during parsing."""

    inference_schema_version: str
    features: dict = field(default_factory=dict)


@dataclass(frozen=True)
class PredictionResult:
    """Safe prediction output only -- never an input feature, a
    coordinate, an identifier, a model coefficient, a raw transformed
    vector, or any database/user/note field (Phase 5.3A1 section F)."""

    inference_schema_version: str
    artifact_schema_version: str
    model_version: str
    predicted_label: str
    positive_probability: float
    threshold: float


def _validate_feature_value(column: str, value: object) -> object:
    if column in CATEGORICAL_FEATURES:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, str):
            raise InferenceValidationError(f"feature '{column}' must be a string or null")
        return value

    if column in NUMERIC_FEATURES:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise InferenceValidationError(f"feature '{column}' must be a finite number or null")
        numeric_value = float(value)
        if not math.isfinite(numeric_value):
            raise InferenceValidationError(f"feature '{column}' must be finite (no NaN or infinity)")
        return numeric_value

    if column in BOOLEAN_FEATURES:
        if not isinstance(value, bool):
            raise InferenceValidationError(f"feature '{column}' must be a JSON boolean")
        return value

    raise InferenceValidationError(f"unexpected feature column '{column}'")


def parse_inference_input(raw: dict) -> InferenceInput:
    """Validates a raw parsed-JSON dict against the
    firewatch_hotspot_inference_v1 contract: exactly
    {inference_schema_version, features}, the correct schema version,
    and features containing exactly FEATURE_COLUMNS -- no
    training_label, no verification_id/alert_id/risk_evaluation_id/
    hotspot_id, no detected_at_utc, and no other extra field. Never
    echoes a rejected raw value in its error messages."""
    if not isinstance(raw, dict):
        raise InferenceValidationError("inference input must be a JSON object")

    if set(raw.keys()) != _REQUIRED_TOP_LEVEL_KEYS:
        raise InferenceValidationError(
            "inference input must contain exactly inference_schema_version and features"
        )

    if raw.get("inference_schema_version") != INFERENCE_SCHEMA_VERSION:
        raise InferenceValidationError("inference_schema_version does not match the expected contract")

    features = raw.get("features")
    if not isinstance(features, dict):
        raise InferenceValidationError("features must be a JSON object")

    if set(features.keys()) != set(FEATURE_COLUMNS):
        raise InferenceValidationError("features must contain exactly the committed feature columns")

    validated_features = {
        column: _validate_feature_value(column, features[column]) for column in FEATURE_COLUMNS
    }

    return InferenceInput(inference_schema_version=INFERENCE_SCHEMA_VERSION, features=validated_features)


def build_feature_matrix(inference_input: InferenceInput) -> np.ndarray:
    """Builds a (1, len(FEATURE_COLUMNS)) object-dtype array in exact
    FEATURE_COLUMNS order -- a missing value (None) becomes math.nan,
    matching app.ai.training_contract's own missing-value convention so
    the trusted pipeline's SimpleImputer steps handle it identically to
    training. Never mutates inference_input."""
    matrix = np.empty((1, len(FEATURE_COLUMNS)), dtype=object)
    for index, column in enumerate(FEATURE_COLUMNS):
        value = inference_input.features[column]
        if column in BOOLEAN_FEATURES:
            matrix[0, index] = 1.0 if value else 0.0
        elif value is None:
            matrix[0, index] = math.nan
        else:
            matrix[0, index] = value
    return matrix


def _validate_threshold(threshold: float) -> float:
    if isinstance(threshold, bool) or not isinstance(threshold, (int, float)):
        raise InferenceValidationError("threshold must be a finite number")
    threshold_value = float(threshold)
    if not math.isfinite(threshold_value):
        raise InferenceValidationError("threshold must be finite (no NaN or infinity)")
    if not (0.0 <= threshold_value <= 1.0):
        raise InferenceValidationError("threshold must be between 0.0 and 1.0 inclusive")
    return threshold_value


def predict_fire_probability(loaded_artifact, inference_input: InferenceInput, threshold: float = 0.5) -> PredictionResult:
    """Runs exactly one offline prediction against loaded_artifact.pipeline.

    Reuses app.ai.training_pipeline.positive_class_probability() -- the
    positive class's array position is never assumed here. Never mutates
    inference_input, never calls .fit()/.partial_fit() on the pipeline
    (only .predict_proba() is ever called), and always returns exactly
    one prediction for the single-row feature matrix this module
    builds."""
    threshold_value = _validate_threshold(threshold)

    feature_matrix = build_feature_matrix(inference_input)
    probability_array = positive_class_probability(loaded_artifact.pipeline, feature_matrix)

    if len(probability_array) != 1:
        raise InferenceValidationError("expected exactly one prediction")

    positive_probability = float(probability_array[0])
    if not math.isfinite(positive_probability):
        raise InferenceValidationError("predicted probability is not finite")

    predicted_label = LABEL_POSITIVE if positive_probability >= threshold_value else LABEL_NEGATIVE

    return PredictionResult(
        inference_schema_version=INFERENCE_SCHEMA_VERSION,
        artifact_schema_version=loaded_artifact.manifest.get("artifact_schema_version"),
        model_version=loaded_artifact.model_version,
        predicted_label=predicted_label,
        positive_probability=positive_probability,
        threshold=threshold_value,
    )
