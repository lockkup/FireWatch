"""Request/response contracts for the read-only AI inference API (Phase
5.3B1 -- Read-Only Backend AI Inference API Contract).

`features` is deliberately typed `dict[str, Any]` -- Pydantic performs no
coercion or validation on its values (`Any` never converts a type); the
raw parsed-JSON dict is passed through untouched to
app.ai.inference.parse_inference_input(), the single committed source of
truth for exact feature keys, allowed value types, NaN/infinity
rejection, boolean validation, and forbidden-identifier rejection. This
schema never reproduces app.ai.training_contract.FEATURE_COLUMNS as
individual fields and never re-derives any of that validation itself.

`threshold`/`top_k` use Field(strict=True) so a JSON boolean is never
silently coerced into a float/int before
app.ai.inference.predict_fire_probability()/
app.ai.explainability.explain_fire_prediction()'s own bool-rejection
checks run -- matching this project's own bool-is-not-a-number
convention exactly instead of letting Pydantic's default lax coercion
mask it.
"""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

_DEFAULT_THRESHOLD = 0.5
_DEFAULT_TOP_K = 5

# Must match app.services.ai_runtime_service.RUNTIME_STATUS_DISABLED/
# RUNTIME_STATUS_READY/RUNTIME_STATUS_UNAVAILABLE exactly (Phase 5.3B2A
# section I) -- kept as a literal tuple here rather than importing the
# service module, matching this project's existing schemas-never-import-
# services layering.
_RUNTIME_STATUSES = ("disabled", "ready", "unavailable")


class AIPredictionRequest(BaseModel):
    """POST /ai/inference/predict request body. Never accepts
    model_version (or any identifier/note/user field) -- the server
    alone controls the active model version (Phase 5.3B1 section E)."""

    model_config = ConfigDict(extra="forbid")

    inference_schema_version: str
    features: dict[str, Any] = Field(default_factory=dict)
    threshold: float = Field(default=_DEFAULT_THRESHOLD, strict=True)


class AIExplanationRequest(BaseModel):
    """POST /ai/inference/explain request body. Never accepts
    model_version (or any identifier/note/user field) -- the server
    alone controls the active model version (Phase 5.3B1 section E)."""

    model_config = ConfigDict(extra="forbid")

    inference_schema_version: str
    features: dict[str, Any] = Field(default_factory=dict)
    threshold: float = Field(default=_DEFAULT_THRESHOLD, strict=True)
    top_k: int = Field(default=_DEFAULT_TOP_K, strict=True)


class AIPredictionResponse(BaseModel):
    """Safe prediction output only -- never an input feature, a
    coordinate, an identifier, a model coefficient, or a filesystem/
    database detail (Phase 5.3B1 section H)."""

    model_config = ConfigDict(extra="forbid")

    inference_schema_version: str
    artifact_schema_version: str
    model_version: str
    predicted_label: str
    positive_probability: float
    threshold: float


class AIFeatureContributionResponse(BaseModel):
    """One original feature's aggregate contribution -- never a one-hot
    encoded category name, never a raw input value."""

    model_config = ConfigDict(extra="forbid")

    feature_name: str
    contribution: float
    direction: str


class AIExplanationResponse(BaseModel):
    """Safe explanation output only -- never an input feature, a raw
    transformed vector, a complete coefficient array, a coordinate, a
    category value, an identifier, or a filesystem/database detail
    (Phase 5.3B1 section H)."""

    model_config = ConfigDict(extra="forbid")

    explanation_schema_version: str
    inference_schema_version: str
    artifact_schema_version: str
    model_version: str
    predicted_label: str
    positive_probability: float
    threshold: float
    positive_log_odds: float
    base_log_odds: float
    top_contributions: list[AIFeatureContributionResponse]
    omitted_contribution_total: float


class AIRuntimeHealthResponse(BaseModel):
    """Safe runtime-health output only (Phase 5.3B2A section I) -- never
    an exception message, a filesystem path, an artifact hash, a
    metric, a model coefficient, an environment value, a credential, or
    database information. Accepts no client input; this is a response-
    only schema."""

    model_config = ConfigDict(extra="forbid")

    runtime_status: Literal[_RUNTIME_STATUSES]
    enabled: bool
    active_model_version: str | None
    model_loaded: bool
    artifact_schema_version: str | None
    dataset_schema_version: str | None
