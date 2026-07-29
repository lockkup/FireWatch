"""Offline binary FireWatch AI evaluation CLI (Phase 5.2A -- Offline
Binary AI Training and Evaluation Pipeline Foundation).

Evaluates one already-trained, trusted model-version artifact (see
scripts/train_fire_model.py) against an independently supplied
firewatch_verified_hotspot_v1 CSV. Loads the model only through
app/ai/model_loader.py's trusted loader, applies the exact saved fitted
Pipeline (predict/predict_proba only -- this script never calls .fit()
and never modifies the stored artifact), and prints only safe aggregate
metrics.

Usage (from the repository root):

    python scripts/evaluate_fire_model.py --model-version 2026-07-29-v1 --dataset data/training/some_other_verified_batch.csv

If the supplied --dataset has the same SHA-256 fingerprint as the
dataset the model was originally trained on, this script prints a clear
warning and reports the result as a same-dataset evaluation -- never as
independent validation.
"""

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

from app.ai.model_loader import (  # noqa: E402
    ArtifactIntegrityError,
    ArtifactMissingError,
    ArtifactPathError,
    load_model_artifact,
)
from app.ai.model_artifact import InvalidModelVersionError  # noqa: E402
from app.ai.training_contract import (  # noqa: E402
    DatasetPathError,
    DatasetValidationError,
    FEATURE_COLUMNS,
    load_validated_dataset,
    resolve_dataset_path,
)
from app.ai.training_pipeline import compute_metrics, positive_class_probability  # noqa: E402


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Evaluate a trusted, already-trained FireWatch AI model artifact "
            "against an independently supplied firewatch_verified_hotspot_v1 CSV."
        )
    )
    parser.add_argument("--model-version", required=True, help="The model version to load and evaluate.")
    parser.add_argument(
        "--dataset",
        required=True,
        help="Path to a compatible firewatch_verified_hotspot_v1 CSV (must resolve inside the repository).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)

    try:
        loaded = load_model_artifact(args.model_version)
    except (ArtifactPathError, ArtifactMissingError, ArtifactIntegrityError, InvalidModelVersionError) as exc:
        print(f"Failed to load model artifact: {exc}", file=sys.stderr)
        return 1

    try:
        dataset_path = resolve_dataset_path(args.dataset)
    except DatasetPathError as exc:
        print(f"Invalid --dataset path: {exc}", file=sys.stderr)
        return 1

    try:
        dataset = load_validated_dataset(dataset_path)
    except DatasetValidationError as exc:
        print(f"Dataset validation failed: {exc}", file=sys.stderr)
        return 1

    if loaded.manifest.get("model_feature_columns") != list(FEATURE_COLUMNS):
        print(
            "Feature-contract mismatch: this model artifact's feature columns do "
            "not match the current feature contract. Refusing to evaluate.",
            file=sys.stderr,
        )
        return 1

    predicted_labels = loaded.pipeline.predict(dataset.feature_matrix)
    positive_probability = positive_class_probability(loaded.pipeline, dataset.feature_matrix)
    metrics = compute_metrics(dataset.labels, predicted_labels, positive_probability)

    same_dataset = dataset.dataset_sha256 == loaded.manifest.get("dataset_sha256")

    print(f"Model version: {args.model_version}")
    print(
        f"Evaluation dataset rows: {dataset.total_rows} "
        f"(positive={dataset.positive_rows}, negative={dataset.negative_rows})"
    )
    if same_dataset:
        print(
            "WARNING: the supplied --dataset fingerprint matches the original "
            "training dataset exactly. These are SAME-DATASET evaluation "
            "metrics, not independent validation metrics.",
            file=sys.stderr,
        )
    else:
        print(
            "This dataset's fingerprint differs from the original training "
            "dataset -- reporting separate-dataset evaluation metrics."
        )
    print(f"Metrics: {metrics}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
