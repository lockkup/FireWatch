"""Dataset contract validation and model-feature contract for the offline
binary AI training pipeline (Phase 5.2A -- Offline Binary AI Training and
Evaluation Pipeline Foundation).

Consumes only a CSV conforming to firewatch_verified_hotspot_v1 (Phase
5.1 -- see app/ai/feature_builder.py for CSV_COLUMNS/DATASET_SCHEMA_VERSION,
the single source of truth this module validates against, never
redefines). Contains no database access, no model training, and no risk
calculation of any kind -- this module only parses/validates a CSV file
already sitting on disk and builds the plain numpy arrays
training_pipeline.py consumes.

Never logs or prints a dataset row -- every error raised here carries
only a safe, generic description (a column name at most), never a raw
cell value or a row's identifiers.
"""

import csv
import hashlib
import math
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np

from app.ai.feature_builder import CSV_COLUMNS, DATASET_SCHEMA_VERSION
from app.core.constants import (
    FIRE_ALERT_VERIFICATION_TRAINING_LABEL_NEGATIVE,
    FIRE_ALERT_VERIFICATION_TRAINING_LABEL_POSITIVE,
)

LABEL_POSITIVE = FIRE_ALERT_VERIFICATION_TRAINING_LABEL_POSITIVE
LABEL_NEGATIVE = FIRE_ALERT_VERIFICATION_TRAINING_LABEL_NEGATIVE
LABEL_VALUES: tuple[str, ...] = (LABEL_POSITIVE, LABEL_NEGATIVE)

# ---- model feature contract (Phase 5.2A section G) -------------------------
#
# Never used as a model input -- metadata, an identifier, or the target.
EXCLUDED_DATASET_COLUMNS: tuple[str, ...] = (
    "dataset_schema_version",
    "verification_id",
    "alert_id",
    "risk_evaluation_id",
    "hotspot_id",
    "training_label",
    "detected_at_utc",
)

# monitoring_area_id/zone_id are deliberately here, not in
# NUMERIC_FEATURES -- treated as categorical identifiers, never a
# continuous quantity (Phase 5.2A section G).
CATEGORICAL_FEATURES: tuple[str, ...] = (
    "provider",
    "source_dataset",
    "satellite",
    "instrument",
    "day_night",
    "monitoring_area_id",
    "zone_id",
)

NUMERIC_FEATURES: tuple[str, ...] = (
    "latitude",
    "longitude",
    "detected_hour_utc",
    "detected_month",
    "confidence_normalized",
    "frp",
    "brightness_primary",
    "brightness_secondary",
    "scan",
    "track",
)

BOOLEAN_FEATURES: tuple[str, ...] = (
    "has_valid_burn_permission",
    "has_confirmed_normal_source",
)

# Fixed column order the feature matrix is built in -- training_pipeline.py's
# ColumnTransformer selects sub-ranges of this exact order by integer
# index, never by name (no pandas DataFrame is used anywhere in this
# pipeline).
FEATURE_COLUMNS: tuple[str, ...] = CATEGORICAL_FEATURES + NUMERIC_FEATURES + BOOLEAN_FEATURES

CATEGORICAL_INDICES: tuple[int, ...] = tuple(range(0, len(CATEGORICAL_FEATURES)))
NUMERIC_INDICES: tuple[int, ...] = tuple(
    range(len(CATEGORICAL_FEATURES), len(CATEGORICAL_FEATURES) + len(NUMERIC_FEATURES))
)
BOOLEAN_INDICES: tuple[int, ...] = tuple(
    range(
        len(CATEGORICAL_FEATURES) + len(NUMERIC_FEATURES),
        len(FEATURE_COLUMNS),
    )
)

# Columns whose CSV cell may legitimately be blank (Phase 5.1's own
# nullable-source-value convention) -- every other column is a required
# value and a blank cell there is a contract violation.
_NULLABLE_COLUMNS: frozenset[str] = frozenset(
    {
        "satellite",
        "instrument",
        "confidence_normalized",
        "frp",
        "brightness_primary",
        "brightness_secondary",
        "day_night",
        "scan",
        "track",
    }
)

_INTEGER_COLUMNS: frozenset[str] = frozenset(
    {
        "verification_id",
        "alert_id",
        "risk_evaluation_id",
        "hotspot_id",
        "detected_hour_utc",
        "detected_month",
        "confidence_normalized",
        "monitoring_area_id",
        "zone_id",
    }
)

_FLOAT_COLUMNS: frozenset[str] = frozenset(
    {"latitude", "longitude", "frp", "brightness_primary", "brightness_secondary", "scan", "track"}
)

_BOOLEAN_COLUMNS: frozenset[str] = frozenset(BOOLEAN_FEATURES)

assert set(EXCLUDED_DATASET_COLUMNS) | set(FEATURE_COLUMNS) == set(CSV_COLUMNS)


class DatasetValidationError(Exception):
    """Raised for any dataset-contract violation. Carries only a safe,
    generic description -- never a raw cell value, a row number, or an
    identifier (Phase 5.2A section F)."""


class DatasetPathError(Exception):
    """Raised for any --dataset path this pipeline refuses to read.
    Never includes a raw filesystem error or any other unsafe detail."""


class DataQualityError(Exception):
    """Raised when a dataset fails a training-readiness gate (Phase
    5.2A section J). Carries only safe aggregate counts, never a row
    identifier."""


_REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent
_FORBIDDEN_DATASET_PATHS = (
    (_REPO_ROOT / "backend" / ".env").resolve(),
    (_REPO_ROOT / "frontend" / ".env").resolve(),
)


def resolve_dataset_path(raw_path: str) -> Path:
    """Resolves and validates --dataset against every Phase 5.2A section
    F path rule: must already exist, must resolve inside this
    repository (no `..` escape, no symbolic-link escape -- Path.resolve()
    follows every symlink/reparse point to its real target before the
    containment check below runs), must use a .csv extension, and must
    never target an environment file."""
    candidate = Path(raw_path)
    if not candidate.is_absolute():
        candidate = _REPO_ROOT / candidate

    try:
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise DatasetPathError("dataset path could not be resolved or does not exist") from exc

    try:
        resolved.relative_to(_REPO_ROOT)
    except ValueError as exc:
        raise DatasetPathError("dataset path must resolve inside the FireWatch repository") from exc

    if resolved.suffix.lower() != ".csv":
        raise DatasetPathError("dataset path must use a .csv extension")

    if resolved.name == ".env" or resolved in _FORBIDDEN_DATASET_PATHS:
        raise DatasetPathError("dataset path must not target an environment file")

    if not resolved.is_file():
        raise DatasetPathError("dataset path must be a regular file")

    return resolved


@dataclass(frozen=True)
class ValidatedDataset:
    """The fully validated, already-parsed contents of one
    firewatch_verified_hotspot_v1 CSV -- never holds a reference back to
    the source file, and is never printed or logged in full."""

    dataset_sha256: str
    total_rows: int
    positive_rows: int
    negative_rows: int
    distinct_hotspot_groups: int
    feature_matrix: np.ndarray  # shape (n_rows, len(FEATURE_COLUMNS)), dtype=object
    labels: np.ndarray  # shape (n_rows,), dtype=object (str)
    hotspot_ids: np.ndarray  # shape (n_rows,), dtype=int64


def _require_nonblank(value: str, column: str) -> str:
    if value == "":
        raise DatasetValidationError(f"blank required value in column '{column}'")
    return value


def _parse_int(value: str, column: str) -> int:
    try:
        return int(value)
    except ValueError as exc:
        raise DatasetValidationError(f"malformed numeric value in column '{column}'") from exc


def _parse_float(value: str, column: str) -> float:
    try:
        parsed = float(value)
    except ValueError as exc:
        raise DatasetValidationError(f"malformed numeric value in column '{column}'") from exc
    if not math.isfinite(parsed):
        raise DatasetValidationError(f"non-finite numeric value in column '{column}'")
    return parsed


def _parse_boolean(value: str, column: str) -> float:
    if value == "true":
        return 1.0
    if value == "false":
        return 0.0
    raise DatasetValidationError(f"malformed boolean value in column '{column}'")


def _parse_datetime(value: str, column: str) -> datetime:
    try:
        return datetime.fromisoformat(value)
    except ValueError as exc:
        raise DatasetValidationError(f"malformed datetime value in column '{column}'") from exc


def _parse_required_or_nullable_numeric(value: str, column: str, *, is_int: bool) -> float:
    if value == "":
        if column not in _NULLABLE_COLUMNS:
            raise DatasetValidationError(f"blank required value in column '{column}'")
        return math.nan
    return float(_parse_int(value, column)) if is_int else _parse_float(value, column)


def load_validated_dataset(csv_path: Path) -> ValidatedDataset:
    """Reads, validates, and parses one firewatch_verified_hotspot_v1
    CSV file into a ValidatedDataset. Rejects: a missing/extra/reordered
    column, any schema version other than DATASET_SCHEMA_VERSION (mixed
    or wrong), an unknown training_label, a duplicated verification_id,
    a malformed numeric/boolean/datetime value, and a non-finite/NaN/
    infinite numeric value. Never logs or prints a row."""
    raw_bytes = csv_path.read_bytes()
    dataset_sha256 = hashlib.sha256(raw_bytes).hexdigest()

    text = raw_bytes.decode("utf-8")
    reader = csv.reader(text.splitlines())
    try:
        header = tuple(next(reader))
    except StopIteration as exc:
        raise DatasetValidationError("dataset is empty -- no header row found") from exc

    if header != CSV_COLUMNS:
        raise DatasetValidationError("dataset header does not match the firewatch_verified_hotspot_v1 contract")

    seen_verification_ids: set[int] = set()
    hotspot_ids: list[int] = []
    labels: list[str] = []
    feature_rows: list[list] = []
    positive_rows = 0
    negative_rows = 0

    for raw_row in reader:
        if not raw_row:
            continue
        if len(raw_row) != len(CSV_COLUMNS):
            raise DatasetValidationError("dataset row does not match the expected column count")
        row = dict(zip(CSV_COLUMNS, raw_row))

        if row["dataset_schema_version"] != DATASET_SCHEMA_VERSION:
            raise DatasetValidationError("dataset contains an unexpected or mixed dataset_schema_version")

        if row["training_label"] not in LABEL_VALUES:
            raise DatasetValidationError("dataset contains an unknown training_label value")

        verification_id = _parse_int(_require_nonblank(row["verification_id"], "verification_id"), "verification_id")
        if verification_id in seen_verification_ids:
            raise DatasetValidationError("dataset contains a duplicated verification_id")
        seen_verification_ids.add(verification_id)

        for column in ("alert_id", "risk_evaluation_id"):
            _parse_int(_require_nonblank(row[column], column), column)
        hotspot_id = _parse_int(_require_nonblank(row["hotspot_id"], "hotspot_id"), "hotspot_id")

        _parse_datetime(_require_nonblank(row["detected_at_utc"], "detected_at_utc"), "detected_at_utc")

        feature_values: list = []
        for column in CATEGORICAL_FEATURES:
            value = row[column]
            if value == "":
                if column not in _NULLABLE_COLUMNS:
                    raise DatasetValidationError(f"blank required value in column '{column}'")
                feature_values.append(math.nan)
            else:
                if column in _INTEGER_COLUMNS:
                    _parse_int(value, column)
                feature_values.append(value)
        for column in NUMERIC_FEATURES:
            feature_values.append(
                _parse_required_or_nullable_numeric(
                    row[column], column, is_int=column in _INTEGER_COLUMNS
                )
            )
        for column in BOOLEAN_FEATURES:
            feature_values.append(_parse_boolean(_require_nonblank(row[column], column), column))

        label = row["training_label"]
        if label == LABEL_POSITIVE:
            positive_rows += 1
        else:
            negative_rows += 1

        labels.append(label)
        hotspot_ids.append(hotspot_id)
        feature_rows.append(feature_values)

    total_rows = len(feature_rows)
    feature_matrix = np.empty((total_rows, len(FEATURE_COLUMNS)), dtype=object)
    for row_index, values in enumerate(feature_rows):
        feature_matrix[row_index, :] = values

    return ValidatedDataset(
        dataset_sha256=dataset_sha256,
        total_rows=total_rows,
        positive_rows=positive_rows,
        negative_rows=negative_rows,
        distinct_hotspot_groups=len(set(hotspot_ids)),
        feature_matrix=feature_matrix,
        labels=np.array(labels, dtype=object),
        hotspot_ids=np.array(hotspot_ids, dtype=np.int64),
    )


# ---- data-quality gates (Phase 5.2A section J) ------------------------------
#
# Training-readiness gates, not a claim that these minimums are
# sufficient for production-grade AI. The training CLI never exposes a
# flag to lower these -- see scripts/train_fire_model.py.
MINIMUM_TOTAL_ROWS = 100
MINIMUM_POSITIVE_ROWS = 20
MINIMUM_NEGATIVE_ROWS = 20
MINIMUM_HOTSPOT_GROUPS = 20
MINIMUM_HOTSPOT_GROUPS_PER_CLASS = 5


def check_quality_gates(
    dataset: ValidatedDataset,
    *,
    minimum_total_rows: int = MINIMUM_TOTAL_ROWS,
    minimum_positive_rows: int = MINIMUM_POSITIVE_ROWS,
    minimum_negative_rows: int = MINIMUM_NEGATIVE_ROWS,
    minimum_hotspot_groups: int = MINIMUM_HOTSPOT_GROUPS,
    minimum_hotspot_groups_per_class: int = MINIMUM_HOTSPOT_GROUPS_PER_CLASS,
) -> None:
    """Raises DataQualityError with a safe aggregate-only message the
    first time a training-readiness gate fails. Callers (only
    scripts/train_fire_model.py in production) must never lower these
    defaults -- tests may inject stricter or looser values explicitly to
    exercise this function in isolation, but no CLI flag exists to do
    the same in production (Phase 5.2A section J)."""
    if dataset.total_rows < minimum_total_rows:
        raise DataQualityError(
            f"insufficient total rows: {dataset.total_rows} < required minimum {minimum_total_rows}"
        )
    if dataset.positive_rows < minimum_positive_rows:
        raise DataQualityError(
            f"insufficient positive rows: {dataset.positive_rows} < required minimum {minimum_positive_rows}"
        )
    if dataset.negative_rows < minimum_negative_rows:
        raise DataQualityError(
            f"insufficient negative rows: {dataset.negative_rows} < required minimum {minimum_negative_rows}"
        )
    if dataset.distinct_hotspot_groups < minimum_hotspot_groups:
        raise DataQualityError(
            "insufficient distinct hotspot groups: "
            f"{dataset.distinct_hotspot_groups} < required minimum {minimum_hotspot_groups}"
        )

    positive_groups = len(set(dataset.hotspot_ids[dataset.labels == LABEL_POSITIVE].tolist()))
    negative_groups = len(set(dataset.hotspot_ids[dataset.labels == LABEL_NEGATIVE].tolist()))
    if positive_groups < minimum_hotspot_groups_per_class:
        raise DataQualityError(
            "insufficient positive-class hotspot groups: "
            f"{positive_groups} < required minimum {minimum_hotspot_groups_per_class}"
        )
    if negative_groups < minimum_hotspot_groups_per_class:
        raise DataQualityError(
            "insufficient negative-class hotspot groups: "
            f"{negative_groups} < required minimum {minimum_hotspot_groups_per_class}"
        )
