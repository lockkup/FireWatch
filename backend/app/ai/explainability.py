"""Safe offline prediction explainability for trusted binary
logistic-regression artifacts (Phase 5.3A2 -- Safe Offline Prediction
Explainability).

Pure, in-memory, read-only arithmetic on one already-loaded, already-
trusted model artifact (see app/ai/model_loader.py) and one already-
validated inference input (see app/ai/inference.py). Never calls
.fit()/.fit_transform()/.partial_fit() on anything, never retrains or
rebuilds preprocessing, never approximates coefficients with another
model, never falls back to permutation importance, and never uses SHAP,
LIME, or any external explainability dependency -- only the already-
fitted sklearn ColumnTransformer + LogisticRegression this repository's
own training pipeline produced.

Explainability is supported only for the committed Phase 5.2A model
shape: a Pipeline with named steps "preprocessing" (a fitted
ColumnTransformer with "categorical"/"numeric"/"boolean" sub-
transformers over exactly training_contract.CATEGORICAL_INDICES/
NUMERIC_INDICES/BOOLEAN_INDICES) and "classifier" (a fitted, strictly
binary LogisticRegression). Any other shape is rejected with a stable,
safe exception rather than guessed at.
"""

import math
from dataclasses import dataclass

import numpy as np
import scipy.sparse as sp
from scipy.special import expit
from sklearn.compose import ColumnTransformer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline

from app.ai.inference import (
    InferenceInput,
    build_feature_matrix,
    predict_fire_probability,
)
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

EXPLANATION_SCHEMA_VERSION = "firewatch_hotspot_explanation_v1"

DIRECTION_INCREASES = "increases_positive_probability"
DIRECTION_DECREASES = "decreases_positive_probability"
DIRECTION_NEUTRAL = "neutral"

# A small tolerance around zero for direction classification only --
# never used to alter a contribution's actual numeric value.
_NEUTRAL_DIRECTION_TOLERANCE = 1e-9

# Reconstruction tolerance for comparing this module's independently
# recomputed log-odds/probability against the classifier's own
# decision_function()/predict_fire_probability() results.
_RECONSTRUCTION_ABS_TOLERANCE = 1e-6
_RECONSTRUCTION_REL_TOLERANCE = 1e-6

_FEATURE_COLUMN_INDEX = {name: index for index, name in enumerate(FEATURE_COLUMNS)}


class UnsupportedModelError(Exception):
    """Raised when the loaded artifact's pipeline is not the committed
    Phase 5.2A shape (Pipeline -> ColumnTransformer(preprocessing) ->
    LogisticRegression(classifier), strictly binary, no dropped
    one-hot category). Carries only a safe, generic description --
    never a coefficient, a category name, or a filesystem path."""


class ExplanationReconstructionError(Exception):
    """Raised when this module's independently recomputed log-odds or
    probability does not match the classifier's own decision_function()
    or app.ai.inference.predict_fire_probability() result within
    tolerance. A mismatched reconstruction is never silently accepted or
    returned as a misleading explanation."""


class ExplanationValidationError(Exception):
    """Raised for an invalid top_k value. Carries only a safe, generic
    description."""


@dataclass(frozen=True)
class FeatureContribution:
    """One original FEATURE_COLUMNS entry's aggregate contribution --
    never a one-hot encoded category name, never a raw input value."""

    feature_name: str
    contribution: float
    direction: str


@dataclass(frozen=True)
class PredictionExplanation:
    """Safe explanation output only -- never an input feature, a raw
    transformed vector, a complete coefficient array, a coordinate, a
    category value, an identifier, or a filesystem/database detail
    (Phase 5.3A2 section E)."""

    explanation_schema_version: str
    inference_schema_version: str
    artifact_schema_version: str
    model_version: str
    predicted_label: str
    positive_probability: float
    threshold: float
    positive_log_odds: float
    base_log_odds: float
    top_contributions: tuple
    omitted_contribution_total: float


def _validate_top_k(top_k: object) -> int:
    if isinstance(top_k, bool) or not isinstance(top_k, int):
        raise ExplanationValidationError("top_k must be an integer")
    if top_k < 1:
        raise ExplanationValidationError("top_k must be at least 1")
    if top_k > len(FEATURE_COLUMNS):
        raise ExplanationValidationError(
            f"top_k must be at most {len(FEATURE_COLUMNS)}"
        )
    return top_k


def _validate_supported_model_shape(pipeline: object) -> tuple[ColumnTransformer, LogisticRegression]:
    if not isinstance(pipeline, Pipeline):
        raise UnsupportedModelError("loaded artifact is not a valid sklearn Pipeline")

    step_names = set(pipeline.named_steps.keys())
    if not {"preprocessing", "classifier"}.issubset(step_names):
        raise UnsupportedModelError("pipeline is missing the required preprocessing/classifier steps")

    preprocessing = pipeline.named_steps["preprocessing"]
    classifier = pipeline.named_steps["classifier"]

    if not isinstance(preprocessing, ColumnTransformer):
        raise UnsupportedModelError("preprocessing step is not a ColumnTransformer")
    if not hasattr(preprocessing, "transformers_"):
        raise UnsupportedModelError("preprocessing step is not fitted")

    if not isinstance(classifier, LogisticRegression):
        raise UnsupportedModelError("classifier step is not a LogisticRegression")
    if not hasattr(classifier, "classes_"):
        raise UnsupportedModelError("classifier step is not fitted")

    classes = [str(c) for c in classifier.classes_]
    if len(classes) != 2:
        raise UnsupportedModelError("classifier must be strictly binary")
    if set(classes) != {LABEL_POSITIVE, LABEL_NEGATIVE}:
        raise UnsupportedModelError("classifier classes do not match the required binary label set")

    if classifier.coef_.shape[0] != 1:
        raise UnsupportedModelError("classifier coefficients do not have the expected binary shape")

    return preprocessing, classifier


def _build_feature_aggregation_map(preprocessing: ColumnTransformer) -> list[tuple[str, slice]]:
    """Derives the original-feature -> transformed-output-column-range
    mapping directly from the fitted ColumnTransformer's own structure
    (transformer definitions, selected source-column indices, fitted
    OneHotEncoder category widths, and output_indices_ ranges) -- never
    by parsing a generated one-hot feature name. Every FEATURE_COLUMNS
    entry appears in the returned mapping exactly once, in
    FEATURE_COLUMNS order."""
    transformer_columns = {name: columns for name, _transformer, columns in preprocessing.transformers_}
    if transformer_columns.get("categorical") != list(CATEGORICAL_INDICES):
        raise UnsupportedModelError("categorical transformer source columns do not match the expected contract")
    if transformer_columns.get("numeric") != list(NUMERIC_INDICES):
        raise UnsupportedModelError("numeric transformer source columns do not match the expected contract")
    if transformer_columns.get("boolean") != list(BOOLEAN_INDICES):
        raise UnsupportedModelError("boolean transformer source columns do not match the expected contract")

    output_indices = getattr(preprocessing, "output_indices_", None)
    if not isinstance(output_indices, dict):
        raise UnsupportedModelError("preprocessing step does not expose fitted output_indices_")

    numeric_slice = output_indices.get("numeric")
    boolean_slice = output_indices.get("boolean")
    categorical_slice = output_indices.get("categorical")
    if not all(isinstance(s, slice) for s in (numeric_slice, boolean_slice, categorical_slice)):
        raise UnsupportedModelError("preprocessing step is missing an expected transformer output range")

    if (numeric_slice.stop - numeric_slice.start) != len(NUMERIC_FEATURES):
        raise UnsupportedModelError("numeric transformer output width does not match the expected feature count")
    if (boolean_slice.stop - boolean_slice.start) != len(BOOLEAN_FEATURES):
        raise UnsupportedModelError("boolean transformer output width does not match the expected feature count")

    named_transformers = dict(preprocessing.named_transformers_)
    categorical_transformer = named_transformers.get("categorical")
    encoder = getattr(categorical_transformer, "named_steps", {}).get("encoder")
    if encoder is None or not hasattr(encoder, "categories_"):
        raise UnsupportedModelError("categorical encoder is missing fitted categories")

    if getattr(encoder, "drop_idx_", None) is not None:
        raise UnsupportedModelError("categorical encoder must not drop any category")

    category_widths = [len(categories) for categories in encoder.categories_]
    if len(category_widths) != len(CATEGORICAL_FEATURES):
        raise UnsupportedModelError("categorical encoder column count does not match the expected feature count")
    if sum(category_widths) != (categorical_slice.stop - categorical_slice.start):
        raise UnsupportedModelError("categorical transformer output width does not match the fitted encoder categories")

    mapping: dict[str, slice] = {}
    cursor = categorical_slice.start
    for feature_name, width in zip(CATEGORICAL_FEATURES, category_widths):
        mapping[feature_name] = slice(cursor, cursor + width)
        cursor += width
    if cursor != categorical_slice.stop:
        raise UnsupportedModelError("categorical output width accounting mismatch")

    for offset, feature_name in enumerate(NUMERIC_FEATURES):
        start = numeric_slice.start + offset
        mapping[feature_name] = slice(start, start + 1)

    for offset, feature_name in enumerate(BOOLEAN_FEATURES):
        start = boolean_slice.start + offset
        mapping[feature_name] = slice(start, start + 1)

    return [(name, mapping[name]) for name in FEATURE_COLUMNS]


def _direction_for(value: float) -> str:
    if value > _NEUTRAL_DIRECTION_TOLERANCE:
        return DIRECTION_INCREASES
    if value < -_NEUTRAL_DIRECTION_TOLERANCE:
        return DIRECTION_DECREASES
    return DIRECTION_NEUTRAL


def explain_fire_prediction(
    loaded_artifact,
    inference_input: InferenceInput,
    threshold: float = 0.5,
    top_k: int = 5,
) -> PredictionExplanation:
    """Explains one offline prediction against loaded_artifact.pipeline.

    Validates the pipeline's shape first -- before ever calling
    predict_fire_probability()/predict_proba() on it -- so a malformed
    or unsupported artifact always fails with a safe UnsupportedModelError
    instead of a raw sklearn AttributeError/NotFittedError/ValueError.
    Then reuses predict_fire_probability() for the predicted label,
    positive probability, threshold validation, and result metadata, and
    build_feature_matrix() for the single inference row. Transforms that
    row with preprocessing.transform() only (never fit/fit_transform),
    computes transformed_value * coefficient contributions oriented
    toward LABEL_POSITIVE, verifies the reconstructed log-odds against
    the classifier's own decision_function() and the reconstructed
    probability against predict_fire_probability()'s own result (raising
    ExplanationReconstructionError on any mismatch beyond a strict
    floating-point tolerance rather than returning a misleading
    explanation), aggregates every transformed column back to its
    original FEATURE_COLUMNS entry, and returns only the top_k largest-
    magnitude contributions plus the summed remainder.
    """
    top_k_value = _validate_top_k(top_k)

    preprocessing, classifier = _validate_supported_model_shape(loaded_artifact.pipeline)
    aggregation_map = _build_feature_aggregation_map(preprocessing)

    # Validated here, before predict_fire_probability() ever calls
    # predict_proba() on the pipeline -- a width mismatch would
    # otherwise surface as a raw matmul ValueError deep inside sklearn
    # instead of a safe UnsupportedModelError.
    total_transformed_width = max(output_slice.stop for _name, output_slice in aggregation_map)
    if total_transformed_width != classifier.coef_.shape[1]:
        raise UnsupportedModelError(
            "transformed feature count does not match the classifier coefficient count"
        )

    prediction_result = predict_fire_probability(loaded_artifact, inference_input, threshold=threshold)

    feature_matrix = build_feature_matrix(inference_input)
    transformed = preprocessing.transform(feature_matrix)
    transformed_row = (
        np.asarray(transformed.todense())[0] if sp.issparse(transformed) else np.asarray(transformed)[0]
    )
    transformed_row = transformed_row.astype(float)

    classes = [str(c) for c in classifier.classes_]
    positive_index = classes.index(LABEL_POSITIVE)
    orientation = 1.0 if positive_index == 1 else -1.0

    oriented_coefficients = classifier.coef_[0] * orientation
    base_log_odds = float(classifier.intercept_[0]) * orientation

    transformed_contributions = transformed_row * oriented_coefficients
    positive_log_odds = base_log_odds + float(np.sum(transformed_contributions))

    raw_decision = float(np.ravel(classifier.decision_function(transformed_row.reshape(1, -1)))[0])
    oriented_decision = raw_decision * orientation
    if not math.isclose(
        positive_log_odds,
        oriented_decision,
        rel_tol=_RECONSTRUCTION_REL_TOLERANCE,
        abs_tol=_RECONSTRUCTION_ABS_TOLERANCE,
    ):
        raise ExplanationReconstructionError(
            "reconstructed log odds do not match the classifier decision function"
        )

    reconstructed_probability = float(expit(positive_log_odds))
    if not math.isclose(
        reconstructed_probability,
        prediction_result.positive_probability,
        rel_tol=_RECONSTRUCTION_REL_TOLERANCE,
        abs_tol=_RECONSTRUCTION_ABS_TOLERANCE,
    ):
        raise ExplanationReconstructionError(
            "reconstructed probability does not match the committed prediction result"
        )

    aggregated_contributions = {
        feature_name: float(np.sum(transformed_contributions[output_slice]))
        for feature_name, output_slice in aggregation_map
    }

    ordered_contributions = [(name, aggregated_contributions[name]) for name in FEATURE_COLUMNS]
    sorted_contributions = sorted(
        ordered_contributions,
        key=lambda item: (-abs(item[1]), _FEATURE_COLUMN_INDEX[item[0]]),
    )

    top_items = sorted_contributions[:top_k_value]
    omitted_items = sorted_contributions[top_k_value:]
    omitted_contribution_total = float(sum(value for _, value in omitted_items))

    top_contributions = tuple(
        FeatureContribution(feature_name=name, contribution=value, direction=_direction_for(value))
        for name, value in top_items
    )

    return PredictionExplanation(
        explanation_schema_version=EXPLANATION_SCHEMA_VERSION,
        inference_schema_version=prediction_result.inference_schema_version,
        artifact_schema_version=prediction_result.artifact_schema_version,
        model_version=prediction_result.model_version,
        predicted_label=prediction_result.predicted_label,
        positive_probability=prediction_result.positive_probability,
        threshold=prediction_result.threshold,
        positive_log_odds=positive_log_odds,
        base_log_odds=base_log_odds,
        top_contributions=top_contributions,
        omitted_contribution_total=omitted_contribution_total,
    )
