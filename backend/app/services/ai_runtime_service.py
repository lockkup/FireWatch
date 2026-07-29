"""Server-controlled AI activation configuration and runtime health
(Phase 5.3B2A -- Controlled AI Activation Configuration and Runtime
Health).

Resolves the server's own active model version from Settings only --
never a client, never a model_versions directory scan, never the
newest version, never a fallback -- and loads it only through the
trusted app.ai.model_loader.load_model_artifact(). Builds a safe,
aggregate-only runtime-health snapshot for the authenticated health
endpoint.

No database access, no environment-file access beyond the Settings
object the caller already resolved, no model fitting, and no model
release/activation of any kind -- activation itself remains manual
server configuration (Settings.AI_INFERENCE_ENABLED/
AI_ACTIVE_MODEL_VERSION), never an API-driven operation. There is no
cache-reset endpoint anywhere in this codebase; load_active_ai_model's
cache is cleared only through the normal
load_active_ai_model.cache_clear() Python mechanism, used by tests only.
"""

from dataclasses import dataclass
from functools import lru_cache

from app.ai.model_artifact import InvalidModelVersionError, validate_model_version
from app.ai.model_loader import (
    ArtifactIntegrityError,
    ArtifactMissingError,
    ArtifactPathError,
    LoadedModelArtifact,
    load_model_artifact,
)
from app.core.config import Settings

RUNTIME_STATUS_DISABLED = "disabled"
RUNTIME_STATUS_READY = "ready"
RUNTIME_STATUS_UNAVAILABLE = "unavailable"

ARTIFACT_LOAD_ERRORS = (
    InvalidModelVersionError,
    ArtifactPathError,
    ArtifactMissingError,
    ArtifactIntegrityError,
)


class AIActivationConfigurationError(Exception):
    """Raised when AI_INFERENCE_ENABLED is True but
    AI_ACTIVE_MODEL_VERSION is blank or fails validate_model_version().
    Never includes the rejected raw configured value."""


class AIModelRuntimeUnavailableError(Exception):
    """Raised when a validated, enabled model version fails to load
    through load_model_artifact(). Never includes the raw loader
    exception or a filesystem path."""


@dataclass(frozen=True)
class AIRuntimeHealth:
    """Safe, aggregate-only runtime-health snapshot -- never an
    exception message, a filesystem path, an artifact hash, a metric, a
    coefficient, an environment value, a credential, or database
    information (Phase 5.3B2A section G)."""

    runtime_status: str
    enabled: bool
    active_model_version: str | None
    model_loaded: bool
    artifact_schema_version: str | None
    dataset_schema_version: str | None


def resolve_active_ai_model_version(settings: Settings) -> str | None:
    """The single server-controlled source of the active model version.

    Returns None immediately when AI_INFERENCE_ENABLED is False --
    AI_ACTIVE_MODEL_VERSION is never even inspected in that case, and
    neither load_model_artifact() nor the model_versions directory is
    ever touched. When enabled, strips and validates the configured
    version through the existing validate_model_version() only -- never
    a directory scan, never the newest version, never a fallback to
    another version, and never a filesystem path or URL. Raises
    AIActivationConfigurationError (never the rejected raw value) for a
    blank or malformed configured version.
    """
    if not settings.AI_INFERENCE_ENABLED:
        return None

    configured_version = settings.AI_ACTIVE_MODEL_VERSION.strip()
    if not configured_version:
        raise AIActivationConfigurationError(
            "AI_INFERENCE_ENABLED is true but no AI_ACTIVE_MODEL_VERSION is configured"
        )

    try:
        validate_model_version(configured_version)
    except InvalidModelVersionError as exc:
        raise AIActivationConfigurationError(
            "the configured AI_ACTIVE_MODEL_VERSION does not match the required format"
        ) from exc

    return configured_version


@lru_cache(maxsize=8)
def load_active_ai_model(model_version: str) -> LoadedModelArtifact:
    """Loads model_version only through load_model_artifact(), cached
    by version -- safe because a released model-version artifact
    directory is immutable (Phase 5.2A section M: a model version is
    never overwritten). Never creates or caches a fallback version.
    functools.lru_cache never caches a raised exception -- a failed load
    is retried, never "stuck", on the next call. Tests clear this cache
    only through the normal load_active_ai_model.cache_clear()
    mechanism; no API endpoint exists to do this."""
    return load_model_artifact(model_version)


def build_ai_runtime_health(settings: Settings) -> AIRuntimeHealth:
    """Pure, read-only construction of the safe runtime-health snapshot
    (Phase 5.3B2A section G):

    - disabled: AI_INFERENCE_ENABLED is False.
    - ready: a validated, enabled version loaded successfully.
    - unavailable: AI_INFERENCE_ENABLED is True but either the
      configured version is blank/malformed (active_model_version is
      None) or a validated version failed to load through
      load_model_artifact() (active_model_version is the validated
      version).

    Never falls back to another version, never scans model_versions,
    and never includes an exception message, a filesystem path, an
    artifact hash, a metric, a coefficient, or any environment/database
    detail.
    """
    try:
        model_version = resolve_active_ai_model_version(settings)
    except AIActivationConfigurationError:
        return AIRuntimeHealth(
            runtime_status=RUNTIME_STATUS_UNAVAILABLE,
            enabled=True,
            active_model_version=None,
            model_loaded=False,
            artifact_schema_version=None,
            dataset_schema_version=None,
        )

    if model_version is None:
        return AIRuntimeHealth(
            runtime_status=RUNTIME_STATUS_DISABLED,
            enabled=False,
            active_model_version=None,
            model_loaded=False,
            artifact_schema_version=None,
            dataset_schema_version=None,
        )

    try:
        loaded_artifact = load_active_ai_model(model_version)
    except ARTIFACT_LOAD_ERRORS:
        return AIRuntimeHealth(
            runtime_status=RUNTIME_STATUS_UNAVAILABLE,
            enabled=True,
            active_model_version=model_version,
            model_loaded=False,
            artifact_schema_version=None,
            dataset_schema_version=None,
        )

    return AIRuntimeHealth(
        runtime_status=RUNTIME_STATUS_READY,
        enabled=True,
        active_model_version=model_version,
        model_loaded=True,
        artifact_schema_version=loaded_artifact.manifest.get("artifact_schema_version"),
        dataset_schema_version=loaded_artifact.manifest.get("dataset_schema_version"),
    )
