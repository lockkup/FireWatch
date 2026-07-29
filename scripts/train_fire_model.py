"""Offline binary FireWatch AI training CLI (Phase 5.2A -- Offline Binary
AI Training and Evaluation Pipeline Foundation).

Trains a deterministic binary logistic-regression pipeline (positive =
approved confirmed_fire, negative = approved no_fire) from a
firewatch_verified_hotspot_v1 CSV (see
scripts/export_training_dataset.py, Phase 5.1) and writes exactly one
new, immutable versioned artifact under
backend/app/ai/model_versions/<model-version>/.

Usage (from the repository root):

    python scripts/train_fire_model.py --dataset data/training/firewatch_verified_hotspot_v1.csv --model-version 2026-07-29-v1

This script never opens a database connection, never reads an
environment file, never calls the Phase 5.1 exporter, and never performs
live inference -- it only reads the CSV named by --dataset and writes a
new model-version directory. Safe console output only: model version,
aggregate row/class counts, aggregate metrics, and the resolved artifact
path. Never prints a dataset row, an identifier, a credential, an
environment value, a raw exception, or a model coefficient tied to a
feature name.
"""

import argparse
import platform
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

import joblib  # noqa: E402
import sklearn  # noqa: E402

from app.ai.feature_builder import DATASET_SCHEMA_VERSION  # noqa: E402
from app.ai.model_artifact import (  # noqa: E402
    ARTIFACT_SCHEMA_VERSION,
    ArtifactAlreadyExistsError,
    InvalidModelVersionError,
    save_model_artifact,
)
from app.ai.training_contract import (  # noqa: E402
    BOOLEAN_FEATURES,
    CATEGORICAL_FEATURES,
    DataQualityError,
    DatasetPathError,
    DatasetValidationError,
    EXCLUDED_DATASET_COLUMNS,
    FEATURE_COLUMNS,
    LABEL_VALUES,
    NUMERIC_FEATURES,
    ValidatedDataset,
    check_quality_gates,
    load_validated_dataset,
    resolve_dataset_path,
)
from app.ai.training_pipeline import (  # noqa: E402
    RANDOM_STATE,
    SPLIT_STRATEGY,
    TrainingResult,
    UnsafeSplitError,
    train_model,
)
from app.core.security import now_naive_utc  # noqa: E402

_MIN_TEST_SIZE = 0.10
_MAX_TEST_SIZE = 0.40
_DEFAULT_TEST_SIZE = 0.20


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Train the offline binary FireWatch AI model (Phase 5.2A) from a "
            "firewatch_verified_hotspot_v1 CSV."
        )
    )
    parser.add_argument(
        "--dataset",
        required=True,
        help="Path to a firewatch_verified_hotspot_v1 CSV (must resolve inside the repository).",
    )
    parser.add_argument(
        "--model-version",
        required=True,
        help="A new, not-yet-used model version (pattern ^[a-z0-9][a-z0-9._-]{0,63}$).",
    )
    parser.add_argument(
        "--test-size",
        type=float,
        default=_DEFAULT_TEST_SIZE,
        help=f"Held-out test fraction ({_MIN_TEST_SIZE}-{_MAX_TEST_SIZE}, default {_DEFAULT_TEST_SIZE}).",
    )
    args = parser.parse_args(argv)

    if not (_MIN_TEST_SIZE <= args.test_size <= _MAX_TEST_SIZE):
        parser.error(f"--test-size must be between {_MIN_TEST_SIZE} and {_MAX_TEST_SIZE}")

    return args


def build_manifest(
    *,
    model_version: str,
    dataset: ValidatedDataset,
    training_result: TrainingResult,
    test_size: float,
) -> dict:
    """Safe metadata only (Phase 5.2A section N) -- no absolute path, no
    username, no machine name, no database detail, no dataset row, and
    no verification/alert/hotspot id."""
    return {
        "artifact_schema_version": ARTIFACT_SCHEMA_VERSION,
        "model_version": model_version,
        "dataset_schema_version": DATASET_SCHEMA_VERSION,
        "model_type": "sklearn.linear_model.LogisticRegression",
        "classifier_class_order": training_result.classifier_class_order,
        "positive_class": "positive",
        "model_feature_columns": list(FEATURE_COLUMNS),
        "excluded_dataset_columns": list(EXCLUDED_DATASET_COLUMNS),
        "categorical_features": list(CATEGORICAL_FEATURES),
        "numeric_features": list(NUMERIC_FEATURES),
        "boolean_features": list(BOOLEAN_FEATURES),
        "label_values": list(LABEL_VALUES),
        "random_state": RANDOM_STATE,
        "split_strategy": SPLIT_STRATEGY,
        "test_size": test_size,
        "sklearn_version": sklearn.__version__,
        "joblib_version": joblib.__version__,
        "python_version": platform.python_version(),
        "dataset_sha256": dataset.dataset_sha256,
        "total_rows": dataset.total_rows,
        "positive_rows": dataset.positive_rows,
        "negative_rows": dataset.negative_rows,
        "distinct_hotspot_groups": dataset.distinct_hotspot_groups,
        "training_rows": int(len(training_result.split.train_indices)),
        "test_rows": int(len(training_result.split.test_indices)),
        "training_class_counts": training_result.training_class_counts,
        "test_class_counts": training_result.test_class_counts,
        "training_group_count": training_result.training_group_count,
        "test_group_count": training_result.test_group_count,
        "trained_at": now_naive_utc().isoformat(),
    }


def build_metrics_report(*, model_version: str, dataset: ValidatedDataset, training_result: TrainingResult) -> dict:
    """metrics.json content (Phase 5.2A section O) -- held-out test
    metrics only, computed on the grouped test split. Never stores a raw
    prediction or a row identifier."""
    metrics = dict(training_result.held_out_test_metrics)
    confusion_matrix = metrics.pop("confusion_matrix")
    return {
        "artifact_schema_version": ARTIFACT_SCHEMA_VERSION,
        "model_version": model_version,
        "dataset_schema_version": DATASET_SCHEMA_VERSION,
        "held_out_test_metrics": metrics,
        "confusion_matrix": confusion_matrix,
        "class_counts": {
            "training": training_result.training_class_counts,
            "test": training_result.test_class_counts,
        },
        "split_counts": {
            "training_rows": int(len(training_result.split.train_indices)),
            "test_rows": int(len(training_result.split.test_indices)),
            "training_group_count": training_result.training_group_count,
            "test_group_count": training_result.test_group_count,
        },
        "metrics_description": (
            "These metrics are computed on a held-out grouped test split: the "
            "same hotspot_id never appears in both the training and test sets. "
            "They describe pipeline behavior on this dataset only and are not "
            "a claim of real-world operational accuracy."
        ),
    }


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)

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

    try:
        check_quality_gates(dataset)
    except DataQualityError as exc:
        print(f"Dataset does not meet training-readiness gates: {exc}", file=sys.stderr)
        return 1

    try:
        training_result = train_model(dataset, test_size=args.test_size, random_state=RANDOM_STATE)
    except UnsafeSplitError as exc:
        print(f"Training aborted: {exc}", file=sys.stderr)
        return 1

    manifest = build_manifest(
        model_version=args.model_version,
        dataset=dataset,
        training_result=training_result,
        test_size=args.test_size,
    )
    metrics_report = build_metrics_report(
        model_version=args.model_version, dataset=dataset, training_result=training_result
    )

    try:
        artifact_dir = save_model_artifact(
            model_version=args.model_version,
            pipeline=training_result.pipeline,
            manifest_without_hash=manifest,
            metrics=metrics_report,
        )
    except InvalidModelVersionError as exc:
        print(f"Invalid --model-version: {exc}", file=sys.stderr)
        return 1
    except ArtifactAlreadyExistsError as exc:
        print(f"Cannot save model artifact: {exc}", file=sys.stderr)
        return 1

    try:
        relative_artifact_dir = artifact_dir.relative_to(_REPO_ROOT)
    except ValueError:
        relative_artifact_dir = artifact_dir

    print(f"Model version: {args.model_version}")
    print(f"Total rows: {dataset.total_rows} (positive={dataset.positive_rows}, negative={dataset.negative_rows})")
    print(
        f"Training rows: {training_result.training_class_counts} "
        f"| Test rows: {training_result.test_class_counts}"
    )
    print(f"Held-out test metrics: {training_result.held_out_test_metrics}")
    print(f"Artifact written to: {relative_artifact_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
