"""Trusted local model-artifact loader (Phase 5.2A -- Offline Binary AI
Training and Evaluation Pipeline Foundation).

joblib artifacts are trusted local application artifacts, produced only
by app/ai/model_artifact.py from this repository's own training run --
this loader must NEVER be pointed at a user upload or any other
untrusted external source. joblib.load() executes arbitrary pickle
bytecode; that is only safe here because every path this loader accepts
is resolved and contained within backend/app/ai/model_versions and its
SHA-256 is verified against the artifact's own manifest before
joblib.load() is ever called.
"""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

import joblib
from sklearn.pipeline import Pipeline

from app.ai.feature_builder import DATASET_SCHEMA_VERSION
from app.ai.model_artifact import (
    ARTIFACT_SCHEMA_VERSION,
    MANIFEST_FILENAME,
    MODEL_FILENAME,
    MODEL_VERSIONS_ROOT,
    validate_model_version,
)


class ArtifactPathError(Exception):
    """Raised when a model-version directory cannot be safely resolved
    inside backend/app/ai/model_versions (missing, path traversal, or a
    symbolic link resolving outside the repository)."""


class ArtifactMissingError(Exception):
    """Raised when manifest.json or model.joblib is missing from an
    otherwise resolvable model-version directory."""


class ArtifactIntegrityError(Exception):
    """Raised when the artifact fails schema, hash, or classifier-class
    validation. joblib.load() is never called until the SHA-256 check
    below has already passed."""


@dataclass(frozen=True)
class LoadedArtifact:
    """A trusted, already-validated, already-loaded model artifact."""

    pipeline: Pipeline
    manifest: dict
    model_version: str


def _resolve_model_version_dir(model_version: str) -> Path:
    validate_model_version(model_version)

    root = MODEL_VERSIONS_ROOT.resolve(strict=True)
    candidate = MODEL_VERSIONS_ROOT / model_version
    try:
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise ArtifactPathError(f"model version {model_version!r} does not exist") from exc

    if resolved.parent != root:
        raise ArtifactPathError(
            "model version path must resolve directly inside backend/app/ai/model_versions"
        )
    if not resolved.is_dir():
        raise ArtifactPathError("model version path must be a directory")

    return resolved


def load_model_artifact(model_version: str) -> LoadedArtifact:
    """Loads and validates one model-version artifact end to end:

    1. Resolves model_version strictly inside MODEL_VERSIONS_ROOT,
       rejecting any path traversal or symbolic-link escape.
    2. Requires manifest.json and model.joblib to both exist.
    3. Validates artifact_schema_version and dataset_schema_version
       against this codebase's own current constants.
    4. Validates manifest["model_version"] matches the requested version.
    5. Computes model.joblib's SHA-256 and compares it against
       manifest["model_sha256"] BEFORE calling joblib.load().
    6. Only after every check above passes, deserializes model.joblib
       and confirms the loaded classifier's classes_ match
       manifest["classifier_class_order"] exactly.
    """
    version_dir = _resolve_model_version_dir(model_version)

    manifest_path = version_dir / MANIFEST_FILENAME
    if not manifest_path.is_file():
        raise ArtifactMissingError(f"{MANIFEST_FILENAME} not found for model version {model_version!r}")

    model_path = version_dir / MODEL_FILENAME
    if not model_path.is_file():
        raise ArtifactMissingError(f"{MODEL_FILENAME} not found for model version {model_version!r}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    if manifest.get("artifact_schema_version") != ARTIFACT_SCHEMA_VERSION:
        raise ArtifactIntegrityError("artifact_schema_version does not match the expected contract")
    if manifest.get("dataset_schema_version") != DATASET_SCHEMA_VERSION:
        raise ArtifactIntegrityError("dataset_schema_version does not match the expected contract")
    if manifest.get("model_version") != model_version:
        raise ArtifactIntegrityError("manifest model_version does not match the requested model version")

    expected_sha256 = manifest.get("model_sha256")
    actual_sha256 = hashlib.sha256(model_path.read_bytes()).hexdigest()
    if not expected_sha256 or actual_sha256 != expected_sha256:
        raise ArtifactIntegrityError("model.joblib SHA-256 does not match the manifest -- refusing to load")

    pipeline = joblib.load(model_path)

    expected_classes = manifest.get("classifier_class_order")
    actual_classes = [str(c) for c in getattr(pipeline, "classes_", [])]
    if actual_classes != expected_classes:
        raise ArtifactIntegrityError("loaded classifier classes do not match the manifest")

    return LoadedArtifact(pipeline=pipeline, manifest=manifest, model_version=model_version)
