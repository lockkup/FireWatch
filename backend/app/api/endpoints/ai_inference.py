"""Read-only AI inference API endpoints (Phase 5.3B1 -- Read-Only
Backend AI Inference API Contract).

Disabled by default: get_active_ai_model_version() returns None until a
future controlled activation phase (Phase 5.3B2) explicitly selects a
released, real model version -- no environment variable, configuration
file, or model_versions directory scan ever influences this in Phase
5.3B1. The only way get_active_ai_model_version() ever returns a
version at all is a test dependency override
(app.dependency_overrides); the production/default application remains
unavailable (503) until that future phase.

Both routes are read-only: no database persistence, no prediction
history, no automatic alert decision, and no risk-score/alert-status
mutation exists anywhere in this module. The server alone controls the
active model version -- no request body, query string, path parameter,
header, or cookie can ever select one.
"""

from fastapi import APIRouter, Depends, HTTPException, status

from app.ai.explainability import (
    ExplanationReconstructionError,
    ExplanationValidationError,
    UnsupportedModelError,
)
from app.ai.inference import InferenceValidationError
from app.ai.model_artifact import InvalidModelVersionError
from app.ai.model_loader import (
    ArtifactIntegrityError,
    ArtifactMissingError,
    ArtifactPathError,
    LoadedModelArtifact,
    load_model_artifact,
)
from app.api.deps import require_role
from app.core.error_messages import (
    AI_INFERENCE_INTERNAL_ERROR_MESSAGE,
    AI_MODEL_UNAVAILABLE_MESSAGE,
)
from app.models.user import AppUser
from app.schemas.ai_inference import (
    AIExplanationRequest,
    AIExplanationResponse,
    AIPredictionRequest,
    AIPredictionResponse,
)
from app.services.ai_inference_service import run_ai_explanation, run_ai_prediction

router = APIRouter(prefix="/ai/inference", tags=["ai-inference"])

# Matches app/api/endpoints/operations.py's own read-only role set
# exactly -- every authenticated role may read this informational
# output; there is no mutation on this router for RBAC to narrow.
_READ_ROLES = ("admin", "operator", "field_officer", "viewer")

_ARTIFACT_LOAD_ERRORS = (
    InvalidModelVersionError,
    ArtifactPathError,
    ArtifactMissingError,
    ArtifactIntegrityError,
)


def get_active_ai_model_version() -> str | None:
    """The single server-controlled source of the active model version.

    Always None in Phase 5.3B1 -- there is no real released model yet.
    Never reads an environment variable, a configuration file, or the
    model_versions directory; never falls back to another version or
    picks the newest directory automatically. Tests override this
    dependency directly (app.dependency_overrides) to exercise the
    active-model path with a synthetic version.
    """
    return None


def _unavailable_error() -> HTTPException:
    return HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=AI_MODEL_UNAVAILABLE_MESSAGE)


def get_active_ai_model(
    model_version: str | None = Depends(get_active_ai_model_version),
) -> LoadedModelArtifact:
    """Loads the server-selected model version only through
    load_model_artifact() -- the trusted loader is the only path ever
    used here. Returns a safe 503 (never a raw loader exception or a
    filesystem path) both when no version is active and when the active
    version fails to load; never calls load_model_artifact() at all
    when no version is active."""
    if model_version is None:
        raise _unavailable_error()

    try:
        return load_model_artifact(model_version)
    except _ARTIFACT_LOAD_ERRORS as exc:
        raise _unavailable_error() from exc


# _user is deliberately declared before loaded_artifact on both routes
# below -- FastAPI resolves dependencies in parameter order, so
# authentication is always checked (401) before model availability
# (503). An unauthenticated caller must never learn whether an AI model
# is currently active.


@router.post("/predict", response_model=AIPredictionResponse)
def predict_fire_probability_endpoint(
    request: AIPredictionRequest,
    _user: AppUser = Depends(require_role(*_READ_ROLES)),
    loaded_artifact: LoadedModelArtifact = Depends(get_active_ai_model),
) -> AIPredictionResponse:
    try:
        return run_ai_prediction(loaded_artifact, request)
    except InferenceValidationError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=AI_INFERENCE_INTERNAL_ERROR_MESSAGE
        ) from exc


@router.post("/explain", response_model=AIExplanationResponse)
def explain_fire_prediction_endpoint(
    request: AIExplanationRequest,
    _user: AppUser = Depends(require_role(*_READ_ROLES)),
    loaded_artifact: LoadedModelArtifact = Depends(get_active_ai_model),
) -> AIExplanationResponse:
    try:
        return run_ai_explanation(loaded_artifact, request)
    except (InferenceValidationError, ExplanationValidationError) as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    except (UnsupportedModelError, ExplanationReconstructionError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=AI_MODEL_UNAVAILABLE_MESSAGE
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=AI_INFERENCE_INTERNAL_ERROR_MESSAGE
        ) from exc
