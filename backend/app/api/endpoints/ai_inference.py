"""Read-only AI inference API endpoints (Phase 5.3B1 -- Read-Only
Backend AI Inference API Contract; extended by Phase 5.3B2A --
Controlled AI Activation Configuration and Runtime Health; release-
gated by Phase 5.3B2B2 -- Release-Gated AI Runtime Integration).

Disabled by default: get_active_ai_model_version() resolves the active
model version only from Settings.AI_INFERENCE_ENABLED/
AI_ACTIVE_MODEL_VERSION (both server configuration, never a client
input) through app.services.ai_runtime_service -- no model_versions or
model_releases directory scan, no newest-version fallback, and no
environment variable read anywhere in this module directly. The
production/default Settings object leaves AI_INFERENCE_ENABLED False,
so the production/default application remains unavailable (503) until a
future controlled activation phase explicitly sets both fields AND an
approved release record exists for the configured version.

Every route is read-only: no database persistence, no prediction
history, no automatic alert decision, and no risk-score/alert-status
mutation exists anywhere in this module. The server alone controls the
active model version -- no request body, query string, path parameter,
header, or cookie can ever select one, and there is no activation,
release, or cache-reset endpoint of any kind. This module never loads a
release record or a model artifact directly -- it depends only on the
app.services.ai_runtime_service boundary (load_active_ai_model()),
which is itself release-gated.
"""

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.ai.explainability import (
    ExplanationReconstructionError,
    ExplanationValidationError,
    UnsupportedModelError,
)
from app.ai.inference import InferenceValidationError
from app.ai.model_loader import LoadedModelArtifact
from app.api.deps import require_role
from app.core.config import Settings, get_settings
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
    AIRuntimeHealthResponse,
)
from app.services.ai_inference_service import run_ai_explanation, run_ai_prediction
from app.services.ai_runtime_service import (
    ACTIVE_MODEL_LOAD_ERRORS,
    RUNTIME_STATUS_UNAVAILABLE,
    AIActivationConfigurationError,
    build_ai_runtime_health,
    load_active_ai_model,
    resolve_active_ai_model_version,
)

router = APIRouter(prefix="/ai/inference", tags=["ai-inference"])

# Matches app/api/endpoints/operations.py's own read-only role set
# exactly -- every authenticated role may read this informational
# output; there is no mutation on this router for RBAC to narrow.
_READ_ROLES = ("admin", "operator", "field_officer", "viewer")


def get_active_ai_model_version(settings: Settings = Depends(get_settings)) -> str | None:
    """The single server-controlled source of the active model version
    -- delegates entirely to
    app.services.ai_runtime_service.resolve_active_ai_model_version(),
    never duplicating its disabled/blank/malformed-version logic here.
    A configuration error (enabled but blank/malformed
    AI_ACTIVE_MODEL_VERSION) becomes the same safe 503 as any other
    unavailable state -- never a raw configuration detail. Tests
    override this dependency directly (app.dependency_overrides) to
    exercise the active-model path with a synthetic version.
    """
    try:
        return resolve_active_ai_model_version(settings)
    except AIActivationConfigurationError as exc:
        raise _unavailable_error() from exc


def _unavailable_error() -> HTTPException:
    return HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=AI_MODEL_UNAVAILABLE_MESSAGE)


def get_active_ai_model(
    model_version: str | None = Depends(get_active_ai_model_version),
) -> LoadedModelArtifact:
    """Loads the server-selected model version only through the cached,
    release-gated loader (app.services.ai_runtime_service.
    load_active_ai_model(), itself backed only by load_released_model()
    -- never a direct load_released_model() or load_model_artifact()
    call from this module). Returns the same safe 503 (never a raw
    loader exception, a filesystem path, or which specific release/
    artifact check failed) whether no version is active, no release
    record exists, the release record is invalid or mismatched, or the
    artifact itself fails to load; never calls the loader at all when no
    version is active, and never falls back to another version."""
    if model_version is None:
        raise _unavailable_error()

    try:
        return load_active_ai_model(model_version)
    except ACTIVE_MODEL_LOAD_ERRORS as exc:
        raise _unavailable_error() from exc


# _user is deliberately declared before loaded_artifact (and, on the
# health route, before runtime-health construction) on every route
# below -- FastAPI resolves dependencies in parameter order, so
# authentication is always checked (401) before model availability or
# runtime state is ever revealed (503/200). An unauthenticated caller
# must never learn whether an AI model is currently active.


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


@router.get("/health", response_model=AIRuntimeHealthResponse)
def ai_runtime_health_endpoint(
    response: Response,
    _user: AppUser = Depends(require_role(*_READ_ROLES)),
    settings: Settings = Depends(get_settings),
) -> AIRuntimeHealthResponse:
    """Authenticated, read-only runtime-health snapshot. Accepts no
    request body, no model-version selector, and no query parameter of
    any kind. Never mutates state and never loads a model beyond what
    build_ai_runtime_health() itself does (which never loads anything
    while disabled). The unavailable state is returned as the same
    structured AIRuntimeHealthResponse body with response.status_code
    set to 503 -- never an HTTPException, which would discard the body
    and replace it with a bare {"detail": ...}."""
    health = build_ai_runtime_health(settings)

    if health.runtime_status == RUNTIME_STATUS_UNAVAILABLE:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return AIRuntimeHealthResponse(
        runtime_status=health.runtime_status,
        enabled=health.enabled,
        active_model_version=health.active_model_version,
        model_loaded=health.model_loaded,
        artifact_schema_version=health.artifact_schema_version,
        dataset_schema_version=health.dataset_schema_version,
    )
