"""Versioned local model-artifact writer (Phase 5.2A -- Offline Binary AI
Training and Evaluation Pipeline Foundation).

Writes exactly one immutable backend/app/ai/model_versions/<model_version>/
directory per successful training run: model.joblib (the complete fitted
sklearn Pipeline), manifest.json, and metrics.json. A model version is
never overwritten -- there is no --overwrite anywhere in this codebase.
The directory is built in a temporary sibling location and only made
visible by a single atomic rename; any failure removes that temporary
location and leaves no partial artifact behind and no existing version
touched.
"""

import hashlib
import json
import os
import re
import shutil
import tempfile
from pathlib import Path

import joblib
from sklearn.pipeline import Pipeline

ARTIFACT_SCHEMA_VERSION = "firewatch_binary_model_artifact_v1"

MODEL_VERSIONS_ROOT = Path(__file__).resolve().parent / "model_versions"

MODEL_FILENAME = "model.joblib"
MANIFEST_FILENAME = "manifest.json"
METRICS_FILENAME = "metrics.json"

_MODEL_VERSION_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")


class InvalidModelVersionError(Exception):
    """Raised when a model-version string does not match the safe
    bounded pattern ^[a-z0-9][a-z0-9._-]{0,63}$."""


class ArtifactAlreadyExistsError(Exception):
    """Raised when a model-version directory already exists. A released
    model version is immutable (Phase 5.2A section M)."""


def validate_model_version(model_version: str) -> None:
    if not _MODEL_VERSION_PATTERN.fullmatch(model_version):
        raise InvalidModelVersionError("model version must match ^[a-z0-9][a-z0-9._-]{0,63}$")


def compute_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_json(path: Path, payload: dict) -> None:
    """UTF-8, deterministic key ordering (sort_keys), stable 2-space
    indentation, single trailing newline (Phase 5.2A section O)."""
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, sort_keys=True, indent=2, ensure_ascii=True)
        handle.write("\n")


def save_model_artifact(
    *,
    model_version: str,
    pipeline: Pipeline,
    manifest_without_hash: dict,
    metrics: dict,
) -> Path:
    """Validates model_version, refuses to overwrite an existing
    version, then writes model.joblib/manifest.json/metrics.json into a
    temporary sibling directory under MODEL_VERSIONS_ROOT and makes it
    visible with exactly one os.replace() rename. manifest_without_hash
    must contain every manifest field except model_sha256/model_filename/
    metrics_filename -- this function computes model_sha256 from the
    just-written model.joblib and fills in all three. On any failure the
    temporary directory is removed and target_dir is never touched."""
    validate_model_version(model_version)

    MODEL_VERSIONS_ROOT.mkdir(parents=True, exist_ok=True)
    target_dir = MODEL_VERSIONS_ROOT / model_version
    if target_dir.exists():
        raise ArtifactAlreadyExistsError(f"model version {model_version!r} already exists")

    temp_dir = Path(
        tempfile.mkdtemp(prefix=f".{model_version}.tmp-", dir=str(MODEL_VERSIONS_ROOT))
    )
    try:
        model_path = temp_dir / MODEL_FILENAME
        joblib.dump(pipeline, model_path)
        model_sha256 = compute_sha256(model_path)

        manifest = dict(manifest_without_hash)
        manifest["model_sha256"] = model_sha256
        manifest["model_filename"] = MODEL_FILENAME
        manifest["metrics_filename"] = METRICS_FILENAME

        _write_json(temp_dir / MANIFEST_FILENAME, manifest)
        _write_json(temp_dir / METRICS_FILENAME, metrics)

        os.replace(temp_dir, target_dir)
    except BaseException:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise

    return target_dir
