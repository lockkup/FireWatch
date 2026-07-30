"""Explicit AI model release-review contract (Phase 5.3B2B1 -- Explicit
AI Model Release Review Contract).

Defines how an already-trained model artifact (see app/ai/model_artifact.py
and app/ai/model_loader.py, both Phase 5.2A/5.3A1) can be explicitly
marked as approved for read-only inference in a future, separately
controlled release process. This module only reviews a release record
that already exists -- it never creates, approves, overwrites, or
repairs one, and it never releases, activates, or trains a model.

A release record is a small, fixed-shape JSON document. The public
loader accepts only a bare model_version string -- never an arbitrary
path, a URL, uploaded JSON, stdin, or a directory -- and resolves it
only to backend/app/ai/model_releases/<model_version>.json. The model
artifact itself is loaded only through app.ai.model_loader.
load_model_artifact(); this module never calls joblib.load() directly,
never scans app.ai.model_artifact.MODEL_VERSIONS_ROOT, and never selects
a newest or fallback model version.

Every error raised here carries only a safe, generic description --
never raw JSON content, a filesystem path, a hash, or a credential.
"""

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from app.ai.model_artifact import (
    MANIFEST_FILENAME,
    METRICS_FILENAME,
    compute_sha256,
    validate_model_version,
)
from app.ai.model_loader import LoadedModelArtifact, load_model_artifact

MODEL_RELEASE_SCHEMA_VERSION = "firewatch_model_release_v1"

RELEASE_STATUS_APPROVED = "approved"
USAGE_SCOPE_READ_ONLY_INFERENCE = "read_only_inference"

MODEL_RELEASES_ROOT = Path(__file__).resolve().parent / "model_releases"

_RELEASE_RECORD_SUFFIX = ".json"

_REQUIRED_RELEASE_FIELDS = frozenset(
    {
        "release_schema_version",
        "release_status",
        "usage_scope",
        "model_version",
        "artifact_schema_version",
        "dataset_schema_version",
        "model_sha256",
        "dataset_sha256",
        "manifest_sha256",
        "metrics_sha256",
        "released_at_utc",
    }
)

_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")


class ModelReleasePathError(Exception):
    """Raised when a release record cannot be safely resolved directly
    inside backend/app/ai/model_releases (a symbolic-link release root,
    a symbolic-link release file, or any path that would not resolve
    directly inside the fixed release root)."""


class ModelReleaseMissingError(Exception):
    """Raised when no release record exists for the requested model
    version. Never includes a filesystem path."""


class ModelReleaseValidationError(Exception):
    """Raised for any release-record contract violation: malformed
    JSON, a non-object document, a missing or extra field, a wrong
    schema/status/scope value, an invalid SHA-256 value, or an invalid
    released_at_utc timestamp. Never includes raw JSON content or a
    rejected raw value."""


class ModelReleaseMismatchError(Exception):
    """Raised when a release record does not match the trusted model
    artifact it claims to describe. Never includes a hash, a path, or
    raw manifest/metrics content."""


@dataclass(frozen=True)
class ModelReleaseRecord:
    """One already-validated release record -- exactly the fields
    approved by Phase 5.3B2B1 section F. Never holds a reviewer name,
    a free-text note, a credential, or a filesystem path."""

    release_schema_version: str
    release_status: str
    usage_scope: str
    model_version: str
    artifact_schema_version: str
    dataset_schema_version: str
    model_sha256: str
    dataset_sha256: str
    manifest_sha256: str
    metrics_sha256: str
    released_at_utc: str


@dataclass(frozen=True)
class ReleasedModel:
    """The result of a successful release review -- a trusted, already-
    loaded model artifact plus the release record that approved it for
    read-only inference. Never serialized with a raw path."""

    model_version: str
    loaded_artifact: LoadedModelArtifact
    release_record: ModelReleaseRecord


def _resolve_release_record_path(model_version: str) -> Path:
    validate_model_version(model_version)

    root = MODEL_RELEASES_ROOT
    if root.is_symlink():
        raise ModelReleasePathError("release root must not be a symbolic link")

    if not root.exists():
        raise ModelReleaseMissingError("no release record exists for the requested model version")

    try:
        resolved_root = root.resolve(strict=True)
    except OSError as exc:
        raise ModelReleasePathError("release root could not be resolved") from exc
    if not resolved_root.is_dir():
        raise ModelReleasePathError("release root must be a directory")

    candidate = root / f"{model_version}{_RELEASE_RECORD_SUFFIX}"
    if candidate.is_symlink():
        raise ModelReleasePathError("release record must not be a symbolic link")

    if not candidate.exists():
        raise ModelReleaseMissingError("no release record exists for the requested model version")

    try:
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise ModelReleaseMissingError("no release record exists for the requested model version") from exc

    if resolved.parent != resolved_root:
        raise ModelReleasePathError("release record must resolve directly inside the release root")

    if not resolved.is_file():
        raise ModelReleaseMissingError("no release record exists for the requested model version")

    return resolved


def _read_release_json(path: Path) -> dict:
    try:
        raw_text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ModelReleaseValidationError("release record could not be read as valid UTF-8") from exc

    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ModelReleaseValidationError("release record could not be parsed as valid JSON") from exc

    if not isinstance(parsed, dict):
        raise ModelReleaseValidationError("release record must contain a JSON object")

    return parsed


def _require_nonblank_str(value: object) -> str:
    if not isinstance(value, str) or value == "":
        raise ModelReleaseValidationError("release record contains an invalid field value")
    return value


def _require_sha256(value: object) -> str:
    text = _require_nonblank_str(value)
    if not _SHA256_PATTERN.fullmatch(text):
        raise ModelReleaseValidationError("release record contains an invalid SHA-256 value")
    return text


def _validate_released_at_utc(value: str) -> None:
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise ModelReleaseValidationError("released_at_utc is not a valid ISO-8601 timestamp") from exc

    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ModelReleaseValidationError("released_at_utc must be timezone-aware")

    if parsed.utcoffset() != timedelta(0):
        raise ModelReleaseValidationError("released_at_utc must be UTC")


def _parse_release_record(payload: dict, *, model_version: str) -> ModelReleaseRecord:
    if set(payload.keys()) != _REQUIRED_RELEASE_FIELDS:
        raise ModelReleaseValidationError("release record does not contain exactly the required fields")

    release_schema_version = _require_nonblank_str(payload["release_schema_version"])
    if release_schema_version != MODEL_RELEASE_SCHEMA_VERSION:
        raise ModelReleaseValidationError("release_schema_version does not match the expected contract")

    release_status = _require_nonblank_str(payload["release_status"])
    if release_status != RELEASE_STATUS_APPROVED:
        raise ModelReleaseValidationError("release_status is not an approved release")

    usage_scope = _require_nonblank_str(payload["usage_scope"])
    if usage_scope != USAGE_SCOPE_READ_ONLY_INFERENCE:
        raise ModelReleaseValidationError("usage_scope does not match the expected contract")

    record_model_version = _require_nonblank_str(payload["model_version"])
    if record_model_version != model_version:
        raise ModelReleaseMismatchError(
            "release record model_version does not match the requested model version"
        )

    artifact_schema_version = _require_nonblank_str(payload["artifact_schema_version"])
    dataset_schema_version = _require_nonblank_str(payload["dataset_schema_version"])
    model_sha256 = _require_sha256(payload["model_sha256"])
    dataset_sha256 = _require_sha256(payload["dataset_sha256"])
    manifest_sha256 = _require_sha256(payload["manifest_sha256"])
    metrics_sha256 = _require_sha256(payload["metrics_sha256"])

    released_at_utc = _require_nonblank_str(payload["released_at_utc"])
    _validate_released_at_utc(released_at_utc)

    return ModelReleaseRecord(
        release_schema_version=release_schema_version,
        release_status=release_status,
        usage_scope=usage_scope,
        model_version=record_model_version,
        artifact_schema_version=artifact_schema_version,
        dataset_schema_version=dataset_schema_version,
        model_sha256=model_sha256,
        dataset_sha256=dataset_sha256,
        manifest_sha256=manifest_sha256,
        metrics_sha256=metrics_sha256,
        released_at_utc=released_at_utc,
    )


def load_model_release(model_version: str) -> ModelReleaseRecord:
    """Loads and strictly validates the release record for model_version.

    Accepts only a bare model_version string, resolving it only to
    backend/app/ai/model_releases/<model_version>.json (Phase 5.3B2B1
    section E/G). Never repairs, rewrites, or overwrites a release
    record."""
    release_path = _resolve_release_record_path(model_version)
    payload = _read_release_json(release_path)
    return _parse_release_record(payload, model_version=model_version)


def _cross_validate(release_record: ModelReleaseRecord, loaded_artifact: LoadedModelArtifact) -> None:
    if loaded_artifact.model_version != release_record.model_version:
        raise ModelReleaseMismatchError("artifact model_version does not match the release record")

    manifest = loaded_artifact.manifest
    if manifest.get("artifact_schema_version") != release_record.artifact_schema_version:
        raise ModelReleaseMismatchError("artifact_schema_version does not match the release record")
    if manifest.get("dataset_schema_version") != release_record.dataset_schema_version:
        raise ModelReleaseMismatchError("dataset_schema_version does not match the release record")
    if manifest.get("model_sha256") != release_record.model_sha256:
        raise ModelReleaseMismatchError("model_sha256 does not match the release record")
    if manifest.get("dataset_sha256") != release_record.dataset_sha256:
        raise ModelReleaseMismatchError("dataset_sha256 does not match the release record")

    manifest_path = loaded_artifact.artifact_dir / MANIFEST_FILENAME
    metrics_path = loaded_artifact.artifact_dir / METRICS_FILENAME

    if compute_sha256(manifest_path) != release_record.manifest_sha256:
        raise ModelReleaseMismatchError("manifest_sha256 does not match the release record")
    if compute_sha256(metrics_path) != release_record.metrics_sha256:
        raise ModelReleaseMismatchError("metrics_sha256 does not match the release record")


def load_released_model(model_version: str) -> ReleasedModel:
    """Loads and validates one release record, loads the model artifact
    it describes only through app.ai.model_loader.load_model_artifact(),
    cross-validates the release record against the trusted artifact's
    own manifest.json/metrics.json, and returns both together.

    Never calls joblib.load() directly, never scans
    app.ai.model_artifact.MODEL_VERSIONS_ROOT, never selects a newest or
    fallback model version, and never trains, repairs, or mutates an
    artifact or release record (Phase 5.3B2B1 section H)."""
    release_record = load_model_release(model_version)
    loaded_artifact = load_model_artifact(model_version)
    _cross_validate(release_record, loaded_artifact)

    return ReleasedModel(
        model_version=model_version,
        loaded_artifact=loaded_artifact,
        release_record=release_record,
    )
