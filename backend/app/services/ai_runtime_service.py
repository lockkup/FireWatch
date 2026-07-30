"""Server-controlled AI activation configuration and runtime health
(Phase 5.3B2A -- Controlled AI Activation Configuration and Runtime
Health; release-gated by Phase 5.3B2B2 -- Release-Gated AI Runtime
Integration).

Resolves the server's own active model version from Settings only --
never a client, never a model_versions directory scan, never the
newest version, never a fallback. A configured, enabled model version
becomes runtime-eligible only after it passes the full release-review
contract: load_active_ai_model() loads it only through
app.ai.model_release.load_released_model(), which itself validates a
trusted, approved, read-only-inference release record and cross-checks
it against the trusted model artifact (loaded only through
app.ai.model_loader.load_model_artifact() -- never called directly from
this module) before that artifact is ever considered runtime-eligible.
An artifact existing on disk with no matching approved release record
is never runtime-eligible. Builds a safe, aggregate-only runtime-health
snapshot for the authenticated health endpoint.

No database access, no environment-file access beyond the Settings
object the caller already resolved, no model fitting, and no model
release/activation of any kind -- activation itself remains manual
server configuration (Settings.AI_INFERENCE_ENABLED/
AI_ACTIVE_MODEL_VERSION) plus an already-existing, already-approved
release record; this module never creates, approves, or overwrites a
release record, and there is no API-driven release or activation
operation of any kind. There is no cache-reset endpoint anywhere in
this codebase; load_active_ai_model's cache is cleared only through the
normal load_active_ai_model.cache_clear() Python mechanism, used by
tests only.
"""

from dataclasses import dataclass
from functools import lru_cache

from app.ai.model_artifact import InvalidModelVersionError, validate_model_version
from app.ai.model_loader import ArtifactIntegrityError, ArtifactMissingError, ArtifactPathError, LoadedModelArtifact
from app.ai.model_release import (
    ModelReleaseMismatchError,
    ModelReleaseMissingError,
    ModelReleasePathError,
    ModelReleaseValidationError,
    load_released_model,
)
from app.core.config import Settings

RUNTIME_STATUS_DISABLED = "disabled"
RUNTIME_STATUS_READY = "ready"
RUNTIME_STATUS_UNAVAILABLE = "unavailable"

# Every expected failure mode of load_active_ai_model() -- an invalid
# configured version, a trusted-artifact failure, and every release-
# review failure (missing/malformed/mismatched release record). Callers
# (this module's own build_ai_runtime_health() and the API's
# get_active_ai_model()) must treat every one of these identically: the
# existing safe "unavailable"/503 outcome, never a distinguishable
# reason.
ACTIVE_MODEL_LOAD_ERRORS = (
    InvalidModelVersionError,
    ArtifactPathError,
    ArtifactMissingError,
    ArtifactIntegrityError,
    ModelReleasePathError,
    ModelReleaseMissingError,
    ModelReleaseValidationError,
    ModelReleaseMismatchError,
)


class AIActivationConfigurationError(Exception):
    """Raised when AI_INFERENCE_ENABLED is True but
    AI_ACTIVE_MODEL_VERSION is blank or fails validate_model_version().
    Never includes the rejected raw configured value."""


class AIModelRuntimeUnavailableError(Exception):
    """Raised when a validated, enabled model version fails release
    review or fails to load through load_released_model(). Never
    includes the raw loader exception or a filesystem path."""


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
    neither a release record nor an artifact is ever touched: this
    function never calls load_released_model() or load_model_artifact(),
    and never inspects model_releases or model_versions. When enabled,
    strips and validates the configured version through the existing
    validate_model_version() only -- never a directory scan, never the
    newest version, never a fallback to another version, and never a
    filesystem path or URL. Raises AIActivationConfigurationError (never
    the rejected raw value) for a blank or malformed configured version.
    Release-record validation happens only in load_active_ai_model(),
    never here -- Settings validation and release-record loading are
    deliberately kept separate.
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
    """Loads model_version only through
    app.ai.model_release.load_released_model() -- never
    app.ai.model_loader.load_model_artifact() directly -- so a model
    artifact existing on disk is never, by itself, runtime-eligible: it
    must also have a valid, approved, read-only-inference release record
    whose recorded hashes match the trusted artifact's own manifest.json/
    metrics.json exactly. load_released_model() is the only place that
    release-record validation, artifact loading, and their cross-
    validation happen; this function never repeats any of that logic.

    Cached by version -- safe because a released model-version artifact
    directory is immutable (Phase 5.2A section M: a model version is
    never overwritten) and a release record is never rewritten (Phase
    5.3B2B1 section K). Never creates or caches a fallback version.
    functools.lru_cache never caches a raised exception -- a failed
    release review or artifact load is retried, never "stuck", on the
    next call. Tests clear this cache only through the normal
    load_active_ai_model.cache_clear() mechanism; no API endpoint exists
    to do this."""
    return load_released_model(model_version).loaded_artifact


def build_ai_runtime_health(settings: Settings) -> AIRuntimeHealth:
    """Pure, read-only construction of the safe runtime-health snapshot
    (Phase 5.3B2A section G; release-gated by Phase 5.3B2B2 section H):

    - disabled: AI_INFERENCE_ENABLED is False.
    - ready: a validated, enabled version has a valid, approved,
      read-only-inference release record whose recorded hashes match
      the trusted artifact, and that artifact loaded successfully.
    - unavailable: AI_INFERENCE_ENABLED is True but either the
      configured version is blank/malformed (active_model_version is
      None), or a validated version failed release review or artifact
      loading through load_active_ai_model() (active_model_version is
      the validated version) -- the same safe "unavailable" outcome
      regardless of which specific release or artifact check failed.

    Never falls back to another version, never scans model_releases or
    model_versions, and never includes an exception message, a
    filesystem path, an artifact hash, a metric, a coefficient, or any
    environment/database detail.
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
    except ACTIVE_MODEL_LOAD_ERRORS:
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
