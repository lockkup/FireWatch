"""Verified AI training-dataset export CLI (Phase 5.1 -- Verified AI
Dataset Export Foundation).

Exports every eligible approved fire_alert_verification row (review_status
'approved', outcome 'confirmed_fire' or 'no_fire') to a deterministic CSV
file, following the exact fire_alert_verification -> fire_alert ->
hotspot_risk_evaluation -> satellite_hotspot lineage -- see
app/services/training_dataset_export_service.py for the read-only export
itself and app/ai/feature_builder.py for the exported column contract.

Usage (from the repository root):

    python scripts/export_training_dataset.py --output data/training/firewatch_verified_hotspot_v1.csv

--output is required and must resolve inside this repository, use a
.csv extension, and never target an environment file. An existing file
at that path is left untouched unless --overwrite is also supplied.
--limit optionally caps the exported row count (1-1,000,000).

This script never mutates fire_alert_verification, fire_alert,
hotspot_risk_evaluation, or satellite_hotspot -- the underlying export is
read-only. It prints only a safe row count and the resolved output path;
it never prints row data, notes, identifiers, credentials, or database
connection details. Not executed as part of any automated test or CI
step, matching scripts/create_admin.py's own convention.
"""

import argparse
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

from app.core.database import assert_firewatch_database, get_session_factory  # noqa: E402
from app.services.training_dataset_export_service import (  # noqa: E402
    TrainingDatasetLineageError,
    export_training_dataset,
)

# A safe positive upper bound on --limit -- large enough for any
# realistic Phase 5.1 dataset, small enough to refuse an accidental
# unbounded/typo'd value (Phase 5.1 section H).
_MAX_LIMIT = 1_000_000

_FORBIDDEN_OUTPUT_PATHS = (
    (_REPO_ROOT / "backend" / ".env").resolve(),
    (_REPO_ROOT / "frontend" / ".env").resolve(),
)


class OutputPathError(Exception):
    """Raised for any --output value this CLI refuses to write to.
    Never includes a raw filesystem error or any other unsafe detail --
    only a fixed, safe description."""


def resolve_output_path(raw_output: str) -> Path:
    """Resolves and validates --output against every Phase 5.1 section I
    rule: must resolve inside this repository (no `..` escape, no
    absolute path elsewhere), must use a .csv extension, and must never
    target backend/.env, frontend/.env, or any other file literally
    named .env."""
    candidate = Path(raw_output)
    if not candidate.is_absolute():
        candidate = _REPO_ROOT / candidate

    try:
        resolved = candidate.resolve(strict=False)
    except OSError as exc:
        raise OutputPathError("output path could not be resolved") from exc

    try:
        resolved.relative_to(_REPO_ROOT)
    except ValueError as exc:
        raise OutputPathError(
            "output path must resolve inside the FireWatch repository"
        ) from exc

    if resolved.suffix.lower() != ".csv":
        raise OutputPathError("output path must use a .csv extension")

    if resolved.name == ".env" or resolved in _FORBIDDEN_OUTPUT_PATHS:
        raise OutputPathError("output path must not target an environment file")

    return resolved


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Export the approved-verification training dataset "
            "(firewatch_verified_hotspot_v1) to a deterministic CSV file."
        )
    )
    parser.add_argument(
        "--output",
        required=True,
        help="Destination .csv path (must resolve inside the repository).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help=f"Optional maximum exported row count (1-{_MAX_LIMIT}).",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Allow overwriting an existing file at --output. Refused by default.",
    )
    args = parser.parse_args(argv)

    if args.limit is not None and not (1 <= args.limit <= _MAX_LIMIT):
        parser.error(f"--limit must be between 1 and {_MAX_LIMIT}")

    return args


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)

    try:
        output_path = resolve_output_path(args.output)
    except OutputPathError as exc:
        print(f"Invalid --output path: {exc}", file=sys.stderr)
        return 1

    if output_path.exists() and not args.overwrite:
        print(
            f"Output file already exists: {output_path}. Pass --overwrite to replace it.",
            file=sys.stderr,
        )
        return 1

    assert_firewatch_database()

    session_factory = get_session_factory()
    db = session_factory()
    try:
        result = export_training_dataset(db, output_path=output_path, limit=args.limit)
    except TrainingDatasetLineageError as exc:
        print(f"Export aborted: {exc}", file=sys.stderr)
        return 1
    except Exception:
        # Never print the raw exception here -- it may embed a query
        # fragment or a driver-level connection detail. Mirrors
        # FireAlertVerificationPersistenceError's own "safe description
        # only" convention (see
        # app/services/fire_alert_verification_service.py).
        print("Export failed due to an unexpected error.", file=sys.stderr)
        return 1
    finally:
        db.close()

    print(f"Exported {result.exported_rows} row(s) to {result.output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
