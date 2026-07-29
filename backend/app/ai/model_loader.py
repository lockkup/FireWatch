"""Trusted local model-artifact loader (Phase 5.2A -- Offline Binary AI
Training and Evaluation Pipeline Foundation; hardened by Phase 5.3A1 --
Trusted Offline Model Loading and Prediction Foundation).

joblib artifacts are trusted local application artifacts, produced only
by app/ai/model_artifact.py from this repository's own training run --
this loader must NEVER be pointed at a user upload, a URL, a remote
model registry, or any other untrusted external source, and it never
accepts an arbitrary filesystem path -- only a bare model_version string
validated by validate_model_version()'s slash-free pattern. joblib.load()
executes arbitrary pickle bytecode; that is only safe here because every
path this loader accepts is resolved and contained directly inside
backend/app/ai/model_versions (no path traversal, no symbolic-link
escape, no symbolic-link model-version directory or artifact file), and
because model.joblib's SHA-256 is verified against the artifact's own
manifest.json -- and every other manifest/metrics contract field is
validated -- before joblib.load() is ever called. This loader never
downloads, rebuilds, repairs, overwrites, or retrains an artifact.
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
    METRICS_FILENAME,
    MODEL_FILENAME,
    MODEL_VERSIONS_ROOT,
    validate_model_version,
)
from app.ai.training_contract import FEATURE_COLUMNS, LABEL_NEGATIVE, LABEL_POSITIVE


class ArtifactPathError(Exception):
    """Raised when a model-version directory or artifact file cannot be
    safely resolved inside backend/app/ai/model_versions (missing, path
    traversal, or any symbolic link -- a model-version directory or
    artifact file that is itself a symbolic link is always rejected,
    regardless of where it points)."""


class ArtifactMissingError(Exception):
    """Raised when model.joblib, manifest.json, or metrics.json is
    missing from an otherwise resolvable model-version directory."""


class ArtifactIntegrityError(Exception):
    """Raised when the artifact fails JSON parsing, manifest-contract,
    hash, or pipeline-shape validation. joblib.load() is never called
    until every check above has already passed."""


@dataclass(frozen=True)
class LoadedModelArtifact:
    """A trusted, already-validated, already-loaded model artifact --
    only the objects and safe metadata needed for prediction."""

    model_version: str
    pipeline: Pipeline
    manifest: dict
    metrics: dict
    artifact_dir: Path


def _resolve_model_version_dir(model_version: str) -> Path:
    validate_model_version(model_version)

    candidate = MODEL_VERSIONS_ROOT / model_version
    if candidate.is_symlink():
        raise ArtifactPathError("model version path must not be a symbolic link")

    try:
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise ArtifactPathError("model version does not exist") from exc

    root = MODEL_VERSIONS_ROOT.resolve(strict=True)
    if resolved.parent != root:
        raise ArtifactPathError(
            "model version path must resolve directly inside backend/app/ai/model_versions"
        )
    if not resolved.is_dir():
        raise ArtifactPathError("model version path must be a directory")

    return resolved


def _require_regular_file(path: Path, *, missing_message: str) -> None:
    if path.is_symlink():
        raise ArtifactPathError("artifact file must not be a symbolic link")
    if not path.is_file():
        raise ArtifactMissingError(missing_message)


def _read_json_object(path: Path, *, label: str) -> dict:
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ArtifactIntegrityError(f"{label} could not be parsed as valid JSON") from exc
    if not isinstance(parsed, dict):
        raise ArtifactIntegrityError(f"{label} must contain a JSON object")
    return parsed


def _validate_manifest_contract(manifest: dict, *, model_version: str) -> None:
    if manifest.get("artifact_schema_version") != ARTIFACT_SCHEMA_VERSION:
        raise ArtifactIntegrityError("artifact_schema_version does not match the expected contract")
    if manifest.get("dataset_schema_version") != DATASET_SCHEMA_VERSION:
        raise ArtifactIntegrityError("dataset_schema_version does not match the expected contract")
    if manifest.get("model_version") != model_version:
        raise ArtifactIntegrityError("manifest model_version does not match the requested model version")
    if manifest.get("model_filename") != MODEL_FILENAME:
        raise ArtifactIntegrityError("manifest model_filename does not match the expected contract")
    if manifest.get("metrics_filename") != METRICS_FILENAME:
        raise ArtifactIntegrityError("manifest metrics_filename does not match the expected contract")
    if manifest.get("model_feature_columns") != list(FEATURE_COLUMNS):
        raise ArtifactIntegrityError("manifest model_feature_columns does not match the expected feature contract")
    if manifest.get("positive_class") != LABEL_POSITIVE:
        raise ArtifactIntegrityError("manifest positive_class does not match the expected contract")
    if not isinstance(manifest.get("classifier_class_order"), list):
        raise ArtifactIntegrityError("manifest classifier_class_order must be a list")


def _validate_pipeline_contract(pipeline: object, manifest: dict) -> None:
    if not isinstance(pipeline, Pipeline):
        raise ArtifactIntegrityError("loaded artifact is not a valid sklearn Pipeline")

    step_names = set(pipeline.named_steps.keys())
    if not {"preprocessing", "classifier"}.issubset(step_names):
        raise ArtifactIntegrityError("loaded pipeline is missing the required preprocessing/classifier steps")

    if not hasattr(pipeline, "predict") or not hasattr(pipeline, "predict_proba"):
        raise ArtifactIntegrityError("loaded pipeline does not support predict/predict_proba")

    classes = getattr(pipeline, "classes_", None)
    if classes is None:
        raise ArtifactIntegrityError("loaded pipeline is not a fitted classifier")
    actual_classes = [str(c) for c in classes]

    if not {LABEL_POSITIVE, LABEL_NEGATIVE}.issubset(set(actual_classes)):
        raise ArtifactIntegrityError("loaded pipeline classes do not include both required labels")

    if actual_classes != manifest.get("classifier_class_order"):
        raise ArtifactIntegrityError("loaded pipeline classes do not match the manifest classifier_class_order")


def load_model_artifact(model_version: str) -> LoadedModelArtifact:
    """Loads and validates one model-version artifact end to end (Phase
    5.3A1 section E):

    1. Resolves model_version strictly inside MODEL_VERSIONS_ROOT,
       rejecting path traversal, a symbolic-link model-version
       directory, or a symbolic-link escape.
    2. Requires model.joblib, manifest.json, and metrics.json to all
       exist as regular files (rejecting a symbolic-link artifact
       file).
    3. Parses manifest.json/metrics.json safely, rejecting malformed
       JSON with a safe generic error.
    4. Validates every manifest contract field (schema versions,
       model_version, model_filename, metrics_filename,
       model_feature_columns, positive_class, classifier_class_order
       shape).
    5. Computes model.joblib's SHA-256 and compares it against
       manifest.model_sha256 BEFORE calling joblib.load().
    6. Only after every check above passes, deserializes model.joblib
       and confirms it is a fitted sklearn Pipeline containing
       preprocessing/classifier steps whose classes_ include both
       labels and match the manifest's own recorded class order.
    """
    version_dir = _resolve_model_version_dir(model_version)

    model_path = version_dir / MODEL_FILENAME
    manifest_path = version_dir / MANIFEST_FILENAME
    metrics_path = version_dir / METRICS_FILENAME

    _require_regular_file(model_path, missing_message=f"{MODEL_FILENAME} not found for the requested model version")
    _require_regular_file(
        manifest_path, missing_message=f"{MANIFEST_FILENAME} not found for the requested model version"
    )
    _require_regular_file(
        metrics_path, missing_message=f"{METRICS_FILENAME} not found for the requested model version"
    )

    manifest = _read_json_object(manifest_path, label="manifest")
    metrics = _read_json_object(metrics_path, label="metrics")

    _validate_manifest_contract(manifest, model_version=model_version)

    expected_sha256 = manifest.get("model_sha256")
    actual_sha256 = hashlib.sha256(model_path.read_bytes()).hexdigest()
    if not isinstance(expected_sha256, str) or actual_sha256 != expected_sha256:
        raise ArtifactIntegrityError("model.joblib SHA-256 does not match the manifest -- refusing to load")

    pipeline = joblib.load(model_path)

    _validate_pipeline_contract(pipeline, manifest)

    return LoadedModelArtifact(
        model_version=model_version,
        pipeline=pipeline,
        manifest=manifest,
        metrics=metrics,
        artifact_dir=version_dir,
    )
