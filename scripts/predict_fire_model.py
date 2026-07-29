"""Trusted offline FireWatch AI prediction CLI (Phase 5.3A1 -- Trusted
Offline Model Loading and Prediction Foundation).

Runs exactly one offline prediction against one trusted, already-trained
model-version artifact (see app/ai/model_loader.py) and one local JSON
inference-input file conforming to firewatch_hotspot_inference_v1 (see
app/ai/inference.py). This is not live production inference and this
script never alters FireWatch operational risk or alert state -- it
only prints a predicted label and a probability for one offline input.

Usage (from the repository root):

    python scripts/predict_fire_model.py \\
      --model-version synthetic-test-model \\
      --input data/inference/example.json

This script never opens a database connection, never reads an
environment file, never accepts an arbitrary model path/URL/upload, and
never fits or trains anything. Safe console output only: model version,
predicted label, positive probability, and threshold. Never a dataset
row, an identifier, a coordinate, an artifact absolute path, a raw
exception, an environment value, a credential, or a model coefficient.
"""

import json
import sys
from pathlib import Path

# This script lives at the repository root (matching
# scripts/create_admin.py's own convention), not inside backend/ -- so
# backend/ is added to sys.path here to make `app.*` importable
# regardless of the caller's working directory or PYTHONPATH.
_REPO_ROOT = Path(__file__).resolve().parent.parent
_BACKEND_DIR = _REPO_ROOT / "backend"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

import argparse  # noqa: E402

from app.ai.inference import (  # noqa: E402
    InferenceValidationError,
    parse_inference_input,
    predict_fire_probability,
)
from app.ai.model_artifact import InvalidModelVersionError  # noqa: E402
from app.ai.model_loader import (  # noqa: E402
    ArtifactIntegrityError,
    ArtifactMissingError,
    ArtifactPathError,
    load_model_artifact,
)

_FORBIDDEN_INPUT_PATHS = (
    (_REPO_ROOT / "backend" / ".env").resolve(),
    (_REPO_ROOT / "frontend" / ".env").resolve(),
)


class InputPathError(Exception):
    """Raised for any --input path this CLI refuses to read. Never
    includes a raw filesystem error or any other unsafe detail."""


def resolve_input_path(raw_path: str) -> Path:
    """Resolves and validates --input: must already exist, must resolve
    inside this repository (no `..` escape, no symbolic-link escape --
    Path.resolve() follows every symlink to its real target before the
    containment check below runs), must use a .json extension, and must
    never target an environment file."""
    candidate = Path(raw_path)
    if not candidate.is_absolute():
        candidate = _REPO_ROOT / candidate

    try:
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise InputPathError("input path could not be resolved or does not exist") from exc

    try:
        resolved.relative_to(_REPO_ROOT)
    except ValueError as exc:
        raise InputPathError("input path must resolve inside the FireWatch repository") from exc

    if resolved.suffix.lower() != ".json":
        raise InputPathError("input path must use a .json extension")

    if resolved.name == ".env" or resolved in _FORBIDDEN_INPUT_PATHS:
        raise InputPathError("input path must not target an environment file")

    if not resolved.is_file():
        raise InputPathError("input path must be a regular file")

    return resolved


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Run exactly one offline prediction against a trusted FireWatch AI "
            "model artifact and a local firewatch_hotspot_inference_v1 JSON input."
        )
    )
    parser.add_argument("--model-version", required=True, help="The trusted model version to load.")
    parser.add_argument(
        "--input",
        required=True,
        help="Path to a firewatch_hotspot_inference_v1 JSON file (must resolve inside the repository).",
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=0.5,
        help="Positive-class decision threshold, 0.0-1.0 inclusive (default 0.5).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)

    try:
        input_path = resolve_input_path(args.input)
    except InputPathError as exc:
        print(f"Invalid --input path: {exc}", file=sys.stderr)
        return 1

    try:
        raw_json = json.loads(input_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        print("Input file could not be parsed as valid JSON.", file=sys.stderr)
        return 1

    try:
        inference_input = parse_inference_input(raw_json)
    except InferenceValidationError as exc:
        print(f"Invalid inference input: {exc}", file=sys.stderr)
        return 1

    try:
        loaded_artifact = load_model_artifact(args.model_version)
    except (InvalidModelVersionError, ArtifactPathError, ArtifactMissingError, ArtifactIntegrityError) as exc:
        print(f"Failed to load model artifact: {exc}", file=sys.stderr)
        return 1

    try:
        result = predict_fire_probability(loaded_artifact, inference_input, threshold=args.threshold)
    except InferenceValidationError as exc:
        print(f"Invalid prediction request: {exc}", file=sys.stderr)
        return 1
    except Exception:
        # Never print the raw exception here -- mirrors this project's
        # existing "safe description only" convention (see
        # app/services/fire_alert_verification_service.py).
        print("Prediction failed due to an unexpected internal error.", file=sys.stderr)
        return 1

    print(f"Model version: {result.model_version}")
    print(f"Predicted label: {result.predicted_label}")
    print(f"Positive probability: {result.positive_probability:.6f}")
    print(f"Threshold: {result.threshold}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
