"""Real dataset readiness gate CLI (Phase 5.2B1 -- Real Dataset
Readiness Gate).

Answers only "is this verified FireWatch dataset ready for a controlled
real model-training release?" -- read-only. Never opens a database
connection, never reads an environment file, never fits a model, never
serializes a model artifact. Reuses app.ai.training_contract and
app.ai.training_pipeline exactly as committed by Phase 5.2A through
app.ai.dataset_readiness.assess_dataset_readiness().

Usage (from the repository root):

    python scripts/check_training_readiness.py --dataset data/training/firewatch_verified_hotspot_v1.csv

With a report:

    python scripts/check_training_readiness.py --dataset data/training/firewatch_verified_hotspot_v1.csv --report data/training/readiness-report.json

Exit codes:
    0 -- dataset is ready
    2 -- valid dataset but not ready
    3 -- invalid dataset or unsafe path
    1 -- unexpected safe internal failure

Safe console output only: READY/NOT READY, aggregate row/class/hotspot-
group counts, safe failure/warning codes, the dataset SHA-256, and a
safe repository-relative report path. Never a dataset row, an
identifier, a coordinate, a category value, a raw exception, an
environment value, a credential, or an absolute user-home path.
"""

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

# This script lives at the repository root (matching
# scripts/create_admin.py's own convention), not inside backend/ -- so
# backend/ is added to sys.path here to make `app.*` importable
# regardless of the caller's working directory or PYTHONPATH.
_REPO_ROOT = Path(__file__).resolve().parent.parent
_BACKEND_DIR = _REPO_ROOT / "backend"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.ai.dataset_readiness import (  # noqa: E402
    FAILURE_INVALID_DATASET_CONTRACT,
    assess_dataset_readiness,
    readiness_report_to_dict,
)
from app.ai.training_contract import DatasetPathError, resolve_dataset_path  # noqa: E402

_FORBIDDEN_REPORT_PATHS = (
    (_REPO_ROOT / "backend" / ".env").resolve(),
    (_REPO_ROOT / "frontend" / ".env").resolve(),
)


class ReportPathError(Exception):
    """Raised for any --report path this CLI refuses to write to. Never
    includes a raw filesystem error or any other unsafe detail."""


def resolve_report_path(raw_path: str) -> Path:
    """Resolves and validates --report against every Phase 5.2B1
    section F rule: must resolve inside this repository (no `..`
    escape, no symbolic-link escape), must use a .json extension, must
    never target an environment file, and must not already exist --
    there is no --overwrite option anywhere in this script."""
    candidate = Path(raw_path)
    if not candidate.is_absolute():
        candidate = _REPO_ROOT / candidate

    try:
        resolved = candidate.resolve(strict=False)
    except OSError as exc:
        raise ReportPathError("report path could not be resolved") from exc

    try:
        resolved.relative_to(_REPO_ROOT)
    except ValueError as exc:
        raise ReportPathError("report path must resolve inside the FireWatch repository") from exc

    if resolved.suffix.lower() != ".json":
        raise ReportPathError("report path must use a .json extension")

    if resolved.name == ".env" or resolved in _FORBIDDEN_REPORT_PATHS:
        raise ReportPathError("report path must not target an environment file")

    if resolved.exists():
        raise ReportPathError("report path already exists -- refusing to overwrite")

    return resolved


def _write_report_atomically(report_dict: dict, report_path: Path) -> None:
    """Writes the JSON report through a temporary sibling file followed
    by a single atomic os.replace(). The temporary file is always
    removed if writing fails partway through -- report_path itself is
    never touched until the write is already complete, and it is never
    overwritten (resolve_report_path already refused an existing path)."""
    report_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{report_path.name}.", suffix=".tmp", dir=str(report_path.parent)
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(report_dict, handle, sort_keys=True, indent=2, ensure_ascii=True)
            handle.write("\n")
        os.replace(tmp_path, report_path)
    except BaseException:
        if tmp_path.exists():
            tmp_path.unlink()
        raise


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Check whether a firewatch_verified_hotspot_v1 CSV is ready for a "
            "controlled real model-training release."
        )
    )
    parser.add_argument(
        "--dataset",
        required=True,
        help="Path to a firewatch_verified_hotspot_v1 CSV (must resolve inside the repository).",
    )
    parser.add_argument(
        "--report",
        default=None,
        help="Optional destination .json readiness-report path (must not already exist).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)

    try:
        dataset_path = resolve_dataset_path(args.dataset)
    except DatasetPathError as exc:
        print(f"Invalid --dataset path: {exc}", file=sys.stderr)
        return 3

    report_path = None
    if args.report is not None:
        try:
            report_path = resolve_report_path(args.report)
        except ReportPathError as exc:
            print(f"Invalid --report path: {exc}", file=sys.stderr)
            return 3

    try:
        report = assess_dataset_readiness(dataset_path)
    except Exception:
        # Never print the raw exception here -- mirrors this project's
        # existing "safe description only" convention (see
        # app/services/fire_alert_verification_service.py).
        print("Readiness check failed due to an unexpected internal error.", file=sys.stderr)
        return 1

    if report_path is not None:
        try:
            _write_report_atomically(readiness_report_to_dict(report), report_path)
        except Exception:
            print("Failed to write the readiness report due to an unexpected internal error.", file=sys.stderr)
            return 1

    print(f"Dataset schema version: {report.dataset_schema_version}")
    print(f"Dataset SHA-256: {report.dataset_sha256}")
    print(f"Total rows: {report.total_rows} (positive={report.positive_rows}, negative={report.negative_rows})")
    print(
        f"Hotspot groups: {report.distinct_hotspot_groups} "
        f"(positive={report.positive_hotspot_groups}, negative={report.negative_hotspot_groups}, "
        f"conflicting={report.conflicting_hotspot_groups})"
    )
    print(f"Grouped split feasible: {report.grouped_split_feasible}")
    if report.readiness_failures:
        print(f"Readiness failures: {report.readiness_failures}")
    if report.readiness_warnings:
        print(f"Readiness warnings: {report.readiness_warnings}")

    if report_path is not None:
        try:
            relative_report_path = report_path.relative_to(_REPO_ROOT)
        except ValueError:
            relative_report_path = report_path
        print(f"Report written to: {relative_report_path}")

    if FAILURE_INVALID_DATASET_CONTRACT in report.readiness_failures:
        print("NOT READY: invalid dataset contract", file=sys.stderr)
        return 3

    if report.ready:
        print("READY")
        return 0

    print("NOT READY")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
