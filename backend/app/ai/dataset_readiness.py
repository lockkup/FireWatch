"""Read-only readiness assessment for a Phase 5.1 verified training CSV
(Phase 5.2B1 -- Real Dataset Readiness Gate).

Answers only "is this dataset ready for a controlled real model-training
release?" -- pure aggregate-readiness logic that reuses
app.ai.training_contract.load_validated_dataset/MINIMUM_*/LABEL_* and
app.ai.training_pipeline.grouped_train_test_split exactly as committed
by Phase 5.2A, duplicating no dataset-parsing or split logic of its own.

Never accesses a database, never reads an environment file, never fits
a model, never serializes joblib, and never exposes an individual row --
every ReadinessReport field is a safe aggregate count, a stable reason
code, or a boolean (Phase 5.2B1 section E).
"""

import hashlib
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path

from app.ai.feature_builder import DATASET_SCHEMA_VERSION
from app.ai.training_contract import (
    CATEGORICAL_FEATURES,
    CATEGORICAL_INDICES,
    DatasetValidationError,
    FEATURE_COLUMNS,
    LABEL_NEGATIVE,
    LABEL_POSITIVE,
    MINIMUM_HOTSPOT_GROUPS,
    MINIMUM_HOTSPOT_GROUPS_PER_CLASS,
    MINIMUM_NEGATIVE_ROWS,
    MINIMUM_POSITIVE_ROWS,
    MINIMUM_TOTAL_ROWS,
    ValidatedDataset,
    load_validated_dataset,
)
from app.ai.training_pipeline import RANDOM_STATE, UnsafeSplitError, grouped_train_test_split

# ---- stable, safe failure/warning reason codes (Phase 5.2B1 section E) -----

FAILURE_INSUFFICIENT_TOTAL_ROWS = "insufficient_total_rows"
FAILURE_INSUFFICIENT_POSITIVE_ROWS = "insufficient_positive_rows"
FAILURE_INSUFFICIENT_NEGATIVE_ROWS = "insufficient_negative_rows"
FAILURE_INSUFFICIENT_HOTSPOT_GROUPS = "insufficient_hotspot_groups"
FAILURE_INSUFFICIENT_POSITIVE_HOTSPOT_GROUPS = "insufficient_positive_hotspot_groups"
FAILURE_INSUFFICIENT_NEGATIVE_HOTSPOT_GROUPS = "insufficient_negative_hotspot_groups"
FAILURE_CONFLICTING_HOTSPOT_LABELS = "conflicting_hotspot_labels"
FAILURE_GROUPED_SPLIT_NOT_FEASIBLE = "grouped_split_not_feasible"
FAILURE_INVALID_DATASET_CONTRACT = "invalid_dataset_contract"

WARNING_HIGH_MISSING_RATE = "high_missing_rate"
WARNING_HIGH_CLASS_IMBALANCE = "high_class_imbalance"
WARNING_LOW_CATEGORICAL_DIVERSITY = "low_categorical_diversity"
WARNING_HIGH_CATEGORICAL_CARDINALITY = "high_categorical_cardinality"

# Warning-only heuristics -- these never cause `ready` to become False;
# only the committed Phase 5.2A gates and the Phase 5.2B1 rules above
# (conflicting labels, grouped-split feasibility) do that.
_HIGH_MISSING_RATE_THRESHOLD = 0.20
_HIGH_CLASS_IMBALANCE_MINORITY_THRESHOLD = 0.20
_HIGH_CATEGORICAL_CARDINALITY_ABSOLUTE = 50
_HIGH_CATEGORICAL_CARDINALITY_ROW_RATIO = 0.5

READINESS_SPLIT_TEST_SIZE = 0.20


@dataclass(frozen=True)
class ReadinessReport:
    """Safe aggregate-only readiness result -- never a CSV row, an
    identifier, a coordinate, a provider value, a note, or user
    information (Phase 5.2B1 section E)."""

    dataset_schema_version: str
    dataset_sha256: str
    ready: bool
    total_rows: int
    positive_rows: int
    negative_rows: int
    distinct_hotspot_groups: int
    positive_hotspot_groups: int
    negative_hotspot_groups: int
    conflicting_hotspot_groups: int
    duplicate_verification_count: int
    grouped_split_feasible: bool
    missing_value_counts: dict = field(default_factory=dict)
    categorical_cardinality: dict = field(default_factory=dict)
    readiness_failures: list = field(default_factory=list)
    readiness_warnings: list = field(default_factory=list)


def readiness_report_to_dict(report: ReadinessReport) -> dict:
    """Deterministic, JSON-serializable dict -- every value is already a
    safe aggregate (str/bool/int/dict[str,int]/list[str])."""
    return asdict(report)


def _is_missing(value: object) -> bool:
    return isinstance(value, float) and math.isnan(value)


def _compute_missing_value_counts(dataset: ValidatedDataset) -> dict:
    counts: dict = {}
    for index, column in enumerate(FEATURE_COLUMNS):
        column_values = dataset.feature_matrix[:, index]
        counts[column] = int(sum(1 for value in column_values if _is_missing(value)))
    return counts


def _compute_categorical_cardinality(dataset: ValidatedDataset) -> dict:
    cardinality: dict = {}
    for index, column in zip(CATEGORICAL_INDICES, CATEGORICAL_FEATURES):
        column_values = dataset.feature_matrix[:, index]
        distinct_values = {value for value in column_values if not _is_missing(value)}
        cardinality[column] = len(distinct_values)
    return cardinality


def _grouped_split_is_feasible(dataset: ValidatedDataset) -> bool:
    """Reuses app.ai.training_pipeline.grouped_train_test_split exactly
    -- never a second, competing split algorithm. Any infeasibility
    (too few groups, or a split that cannot preserve both classes) is
    reported as a plain False, never a row-level random fallback."""
    if dataset.distinct_hotspot_groups < 2:
        return False
    try:
        grouped_train_test_split(dataset, test_size=READINESS_SPLIT_TEST_SIZE, random_state=RANDOM_STATE)
        return True
    except (UnsafeSplitError, ValueError):
        return False


def _compute_warnings(
    dataset: ValidatedDataset, missing_value_counts: dict, categorical_cardinality: dict
) -> list:
    warnings: list = []
    if dataset.total_rows == 0:
        return warnings

    if any(count / dataset.total_rows > _HIGH_MISSING_RATE_THRESHOLD for count in missing_value_counts.values()):
        warnings.append(WARNING_HIGH_MISSING_RATE)

    minority_rows = min(dataset.positive_rows, dataset.negative_rows)
    if minority_rows / dataset.total_rows < _HIGH_CLASS_IMBALANCE_MINORITY_THRESHOLD:
        warnings.append(WARNING_HIGH_CLASS_IMBALANCE)

    if any(cardinality <= 1 for cardinality in categorical_cardinality.values()):
        warnings.append(WARNING_LOW_CATEGORICAL_DIVERSITY)

    if any(
        cardinality > _HIGH_CATEGORICAL_CARDINALITY_ABSOLUTE
        or cardinality / dataset.total_rows > _HIGH_CATEGORICAL_CARDINALITY_ROW_RATIO
        for cardinality in categorical_cardinality.values()
    ):
        warnings.append(WARNING_HIGH_CATEGORICAL_CARDINALITY)

    return warnings


def _assess_parsed_dataset(dataset: ValidatedDataset, *, dataset_sha256: str) -> ReadinessReport:
    failures: list = []

    if dataset.total_rows < MINIMUM_TOTAL_ROWS:
        failures.append(FAILURE_INSUFFICIENT_TOTAL_ROWS)
    if dataset.positive_rows < MINIMUM_POSITIVE_ROWS:
        failures.append(FAILURE_INSUFFICIENT_POSITIVE_ROWS)
    if dataset.negative_rows < MINIMUM_NEGATIVE_ROWS:
        failures.append(FAILURE_INSUFFICIENT_NEGATIVE_ROWS)
    if dataset.distinct_hotspot_groups < MINIMUM_HOTSPOT_GROUPS:
        failures.append(FAILURE_INSUFFICIENT_HOTSPOT_GROUPS)

    positive_hotspot_ids = set(dataset.hotspot_ids[dataset.labels == LABEL_POSITIVE].tolist())
    negative_hotspot_ids = set(dataset.hotspot_ids[dataset.labels == LABEL_NEGATIVE].tolist())
    positive_hotspot_groups = len(positive_hotspot_ids)
    negative_hotspot_groups = len(negative_hotspot_ids)

    if positive_hotspot_groups < MINIMUM_HOTSPOT_GROUPS_PER_CLASS:
        failures.append(FAILURE_INSUFFICIENT_POSITIVE_HOTSPOT_GROUPS)
    if negative_hotspot_groups < MINIMUM_HOTSPOT_GROUPS_PER_CLASS:
        failures.append(FAILURE_INSUFFICIENT_NEGATIVE_HOTSPOT_GROUPS)

    conflicting_hotspot_groups = len(positive_hotspot_ids & negative_hotspot_ids)
    if conflicting_hotspot_groups > 0:
        failures.append(FAILURE_CONFLICTING_HOTSPOT_LABELS)

    grouped_split_feasible = _grouped_split_is_feasible(dataset)
    if not grouped_split_feasible:
        failures.append(FAILURE_GROUPED_SPLIT_NOT_FEASIBLE)

    missing_value_counts = _compute_missing_value_counts(dataset)
    categorical_cardinality = _compute_categorical_cardinality(dataset)
    warnings = _compute_warnings(dataset, missing_value_counts, categorical_cardinality)

    return ReadinessReport(
        dataset_schema_version=DATASET_SCHEMA_VERSION,
        dataset_sha256=dataset_sha256,
        ready=len(failures) == 0,
        total_rows=dataset.total_rows,
        positive_rows=dataset.positive_rows,
        negative_rows=dataset.negative_rows,
        distinct_hotspot_groups=dataset.distinct_hotspot_groups,
        positive_hotspot_groups=positive_hotspot_groups,
        negative_hotspot_groups=negative_hotspot_groups,
        conflicting_hotspot_groups=conflicting_hotspot_groups,
        duplicate_verification_count=0,
        grouped_split_feasible=grouped_split_feasible,
        missing_value_counts=missing_value_counts,
        categorical_cardinality=categorical_cardinality,
        readiness_failures=failures,
        readiness_warnings=warnings,
    )


def assess_dataset_readiness(csv_path: Path) -> ReadinessReport:
    """The single public entry point: reads csv_path once, hashes it,
    and either returns a full ReadinessReport (contract-valid dataset,
    `ready` reflecting every Phase 5.2B1 rule) or a minimal
    not-ready ReadinessReport carrying only
    FAILURE_INVALID_DATASET_CONTRACT (contract-invalid dataset). Never
    raises DatasetValidationError itself -- the caller (
    scripts/check_training_readiness.py) distinguishes "invalid
    contract" from "valid but not ready" by checking whether
    FAILURE_INVALID_DATASET_CONTRACT is present, never by catching an
    exception. Performs no database access, no environment-file access,
    and no model fitting -- reading and hashing csv_path is this
    function's only I/O."""
    dataset_sha256 = hashlib.sha256(csv_path.read_bytes()).hexdigest()

    try:
        dataset = load_validated_dataset(csv_path)
    except DatasetValidationError:
        return ReadinessReport(
            dataset_schema_version=DATASET_SCHEMA_VERSION,
            dataset_sha256=dataset_sha256,
            ready=False,
            total_rows=0,
            positive_rows=0,
            negative_rows=0,
            distinct_hotspot_groups=0,
            positive_hotspot_groups=0,
            negative_hotspot_groups=0,
            conflicting_hotspot_groups=0,
            duplicate_verification_count=0,
            grouped_split_feasible=False,
            missing_value_counts={},
            categorical_cardinality={},
            readiness_failures=[FAILURE_INVALID_DATASET_CONTRACT],
            readiness_warnings=[],
        )

    return _assess_parsed_dataset(dataset, dataset_sha256=dataset_sha256)
