"""Read-only CSV export of the verified AI training dataset (Phase 5.1 --
Verified AI Dataset Export Foundation).

Composes TrainingDatasetRepository (the one bounded read-only query) with
app.ai.feature_builder (pure transformation) and writes a deterministic
CSV file. Owns no database mutation of any kind, and never logs row data
-- only safe aggregate counts and the resolved output path are ever
reported (Phase 5.1 section H).
"""

import csv
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session

from app.ai.feature_builder import (
    CSV_COLUMNS,
    TrainingDatasetRecord,
    TrainingDatasetSourceRow,
    build_dataset_record,
)
from app.repositories.training_dataset_repository import TrainingDatasetRepository
from app.rules.risk_rule_engine import EVALUATION_STATUS_SCORED


class TrainingDatasetLineageError(Exception):
    """Raised when one or more eligible verification rows have
    inconsistent lineage: fire_alert.hotspot_id disagreeing with the
    linked hotspot_risk_evaluation.hotspot_id, or a linked evaluation
    whose evaluation_status is not 'scored' (Phase 5.1 section G).

    Raising this always aborts the entire export before any destination
    file is written or replaced (Phase 5.1 section K) -- a lineage
    inconsistency is never exported silently, and no partial output file
    is ever left behind. Carries only a bounded count, never a
    verification id, a raw database detail, or any other identifying
    fact.
    """

    def __init__(self, inconsistent_row_count: int) -> None:
        self.inconsistent_row_count = inconsistent_row_count
        super().__init__(
            f"{inconsistent_row_count} verification row(s) have inconsistent lineage; export aborted"
        )


@dataclass(frozen=True)
class TrainingDatasetExportResult:
    """Safe aggregate result of one export -- never row data."""

    exported_rows: int
    output_path: Path


def _validate_lineage(rows: list[TrainingDatasetSourceRow]) -> None:
    """Confirms every eligible row's fire_alert.hotspot_id agrees with
    its linked hotspot_risk_evaluation.hotspot_id and that the linked
    evaluation's evaluation_status is 'scored' (Phase 5.1 section G).
    Raises TrainingDatasetLineageError with a bounded count instead of
    exporting a mismatched row -- never raises per-row, and never
    partially exports the rows that did pass."""
    inconsistent_row_count = sum(
        1
        for row in rows
        if row.alert_hotspot_id != row.evaluation_hotspot_id
        or row.evaluation_status != EVALUATION_STATUS_SCORED
    )
    if inconsistent_row_count:
        raise TrainingDatasetLineageError(inconsistent_row_count)


def _format_field(value: object) -> str:
    """Deterministic CSV field serialization (Phase 5.1 section J):
    None -> empty field (nullable source values are preserved as empty,
    never a zero or invented value), bool -> lowercase "true"/"false",
    any datetime -> its own stable isoformat() (already UTC per this
    project's naive-UTC datetime convention), Decimal -> its own stable
    str() (preserves the source column's stored scale), everything else
    -> str()."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _write_csv(records: list[TrainingDatasetRecord], output_path: Path) -> None:
    """Writes the full CSV atomically: a temporary file in the same
    directory as output_path, then a single os.replace() into place.
    The temporary file is always removed if writing fails partway
    through -- output_path itself is never touched until the write is
    already complete (Phase 5.1 sections H/K)."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{output_path.name}.", suffix=".tmp", dir=str(output_path.parent)
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle, lineterminator="\n")
            writer.writerow(CSV_COLUMNS)
            for record in records:
                writer.writerow(_format_field(getattr(record, column)) for column in CSV_COLUMNS)
        os.replace(tmp_path, output_path)
    except BaseException:
        if tmp_path.exists():
            tmp_path.unlink()
        raise


def export_training_dataset(
    db: Session,
    *,
    output_path: Path,
    limit: int | None = None,
) -> TrainingDatasetExportResult:
    """Runs the full read-only export: query, lineage validation, feature
    build, deterministic CSV write. No database mutation of any kind --
    the given Session is never flushed, committed, or rolled back here.
    An empty eligible set still writes a valid header-only CSV and
    returns exported_rows=0 (Phase 5.1 section K)."""
    repository = TrainingDatasetRepository(db)
    source_rows = repository.list_eligible_source_rows(limit=limit)
    _validate_lineage(source_rows)
    records = [build_dataset_record(row) for row in source_rows]
    _write_csv(records, output_path)
    return TrainingDatasetExportResult(exported_rows=len(records), output_path=output_path)
