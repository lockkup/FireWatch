"""Safe offline prediction explainability CLI (Phase 5.3A2 -- Safe
Offline Prediction Explainability).

Runs exactly one offline prediction plus its safe, aggregate
explanation against one trusted, already-trained model-version artifact
(see app/ai/model_loader.py) and one local JSON inference-input file
conforming to firewatch_hotspot_inference_v1 (see app/ai/inference.py).
Explanations are informational only -- this script never alters
FireWatch operational risk or alert state, never trains or fits
anything, and never uses SHAP, LIME, or any external explainability
dependency.

Usage (from the repository root):

    python scripts/explain_fire_prediction.py \\
      --model-version synthetic-test-model \\
      --input data/inference/example.json \\
      --threshold 0.5 \\
      --top-k 5

This script never opens a database connection, never reads an
environment file, never accepts an arbitrary model path/URL/upload, and
never fits anything. Safe console output only: model version, predicted
label, positive probability, threshold, positive/base log odds, top
contribution feature names/numbers/directions, and the omitted
contribution total. Never a dataset row, a coordinate, a category
value, an encoded category name, an identifier, an artifact absolute
path, a raw exception, an environment value, a credential, or a full
model coefficient array.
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

from app.ai.explainability import (  # noqa: E402
    ExplanationReconstructionError,
    ExplanationValidationError,
    UnsupportedModelError,
    explain_fire_prediction,
)
from app.ai.inference import InferenceValidationError, parse_inference_input  # noqa: E402
from app.ai.model_artifact import InvalidModelVersionError  # noqa: E402
from app.ai.model_loader import (  # noqa: E402
    ArtifactIntegrityError,
    ArtifactMissingError,
    ArtifactPathError,
    load_model_artifact,
)

# Mirrors scripts/predict_fire_model.py's own input-path safety rules
# exactly (Phase 5.3A1) -- duplicated here rather than imported, since
# scripts/ is not a package and every CLI in this project owns its own
# small path-safety function (see also scripts/export_training_dataset.py,
# scripts/check_training_readiness.py).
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
            "Run exactly one offline prediction and safe aggregate explanation "
            "against a trusted FireWatch AI model artifact and a local "
            "firewatch_hotspot_inference_v1 JSON input."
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
    parser.add_argument(
        "--top-k",
        type=int,
        default=5,
        help="Number of top feature contributions to report (default 5).",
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
        explanation = explain_fire_prediction(
            loaded_artifact, inference_input, threshold=args.threshold, top_k=args.top_k
        )
    except (InferenceValidationError, ExplanationValidationError) as exc:
        print(f"Invalid explanation request: {exc}", file=sys.stderr)
        return 1
    except UnsupportedModelError as exc:
        print(f"Unsupported model artifact: {exc}", file=sys.stderr)
        return 1
    except ExplanationReconstructionError as exc:
        print(f"Explanation integrity check failed: {exc}", file=sys.stderr)
        return 1
    except Exception:
        # Never print the raw exception here -- mirrors this project's
        # existing "safe description only" convention (see
        # app/services/fire_alert_verification_service.py).
        print("Explanation failed due to an unexpected internal error.", file=sys.stderr)
        return 1

    print(f"Model version: {explanation.model_version}")
    print(f"Predicted label: {explanation.predicted_label}")
    print(f"Positive probability: {explanation.positive_probability:.6f}")
    print(f"Threshold: {explanation.threshold}")
    print(f"Positive log odds: {explanation.positive_log_odds:.6f}")
    print(f"Base log odds: {explanation.base_log_odds:.6f}")
    print("Top contributions:")
    for contribution in explanation.top_contributions:
        print(f"  {contribution.feature_name}: {contribution.contribution:.6f} ({contribution.direction})")
    print(f"Omitted contribution total: {explanation.omitted_contribution_total:.6f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
