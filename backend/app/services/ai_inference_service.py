"""Pure orchestration for the read-only AI inference API (Phase 5.3B1 --
Read-Only Backend AI Inference API Contract).

Converts an already-validated API request into the committed domain
call (app.ai.inference.parse_inference_input() +
app.ai.inference.predict_fire_probability() /
app.ai.explainability.explain_fire_prediction()) and converts the
domain result into the approved API response model -- no prediction or
explanation calculation is duplicated here.

Never loads a model itself (the caller supplies an already-loaded
LoadedModelArtifact), never opens a database, never reads configuration
or an environment variable, never persists a result, and never catches
or suppresses a domain validation failure -- every
InferenceValidationError/ExplanationValidationError/UnsupportedModelError/
ExplanationReconstructionError propagates unchanged to the caller (the
API endpoint layer, which maps it to a safe HTTP response).
"""

from app.ai.explainability import explain_fire_prediction
from app.ai.inference import parse_inference_input, predict_fire_probability
from app.ai.model_loader import LoadedModelArtifact
from app.schemas.ai_inference import (
    AIExplanationRequest,
    AIExplanationResponse,
    AIFeatureContributionResponse,
    AIPredictionRequest,
    AIPredictionResponse,
)


def _raw_inference_input(request: AIPredictionRequest | AIExplanationRequest) -> dict:
    """A fresh dict built from the request's own fields -- never a
    reference to a mutable structure the caller might change later, and
    request.features itself is never mutated (only read)."""
    return {
        "inference_schema_version": request.inference_schema_version,
        "features": dict(request.features),
    }


def run_ai_prediction(
    loaded_artifact: LoadedModelArtifact, request: AIPredictionRequest
) -> AIPredictionResponse:
    """Validates request via parse_inference_input(), then reuses
    predict_fire_probability() unchanged. Any InferenceValidationError
    it raises is never caught here."""
    inference_input = parse_inference_input(_raw_inference_input(request))
    result = predict_fire_probability(loaded_artifact, inference_input, threshold=request.threshold)

    return AIPredictionResponse(
        inference_schema_version=result.inference_schema_version,
        artifact_schema_version=result.artifact_schema_version,
        model_version=result.model_version,
        predicted_label=result.predicted_label,
        positive_probability=result.positive_probability,
        threshold=result.threshold,
    )


def run_ai_explanation(
    loaded_artifact: LoadedModelArtifact, request: AIExplanationRequest
) -> AIExplanationResponse:
    """Validates request via parse_inference_input(), then reuses
    explain_fire_prediction() unchanged. Any
    InferenceValidationError/ExplanationValidationError/
    UnsupportedModelError/ExplanationReconstructionError it raises is
    never caught here."""
    inference_input = parse_inference_input(_raw_inference_input(request))
    explanation = explain_fire_prediction(
        loaded_artifact, inference_input, threshold=request.threshold, top_k=request.top_k
    )

    return AIExplanationResponse(
        explanation_schema_version=explanation.explanation_schema_version,
        inference_schema_version=explanation.inference_schema_version,
        artifact_schema_version=explanation.artifact_schema_version,
        model_version=explanation.model_version,
        predicted_label=explanation.predicted_label,
        positive_probability=explanation.positive_probability,
        threshold=explanation.threshold,
        positive_log_odds=explanation.positive_log_odds,
        base_log_odds=explanation.base_log_odds,
        top_contributions=[
            AIFeatureContributionResponse(
                feature_name=contribution.feature_name,
                contribution=contribution.contribution,
                direction=contribution.direction,
            )
            for contribution in explanation.top_contributions
        ],
        omitted_contribution_total=explanation.omitted_contribution_total,
    )
