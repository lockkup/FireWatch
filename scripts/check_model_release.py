"""Read-only AI model release-review CLI (Phase 5.3B2B1 -- Explicit AI
Model Release Review Contract).

Reviews one already-existing release record against its trusted model
artifact -- read-only, offline, and safe to run at any time. Reuses
app.ai.model_release.load_released_model() exactly as committed; this
script never creates, approves, or overwrites a release record, never
activates a model, never touches Settings/AI_INFERENCE_ENABLED, and
never opens a database connection.

Usage (from the repository root):

    python scripts/check_model_release.py --model-version synthetic-v1

Exit codes:
    0 -- a valid, approved release record matches its trusted artifact
    2 -- no release record exists for the requested model version
    3 -- the release record or the model artifact is invalid or mismatched
    1 -- an invalid --model-version or an unexpected safe internal failure

Safe console output only: model version, release status, usage scope,
artifact/dataset schema version, and the released-at timestamp. Never a
complete SHA-256 value, a filesystem path, raw manifest/metrics JSON, a
metric, a coefficient, an environment value, a credential, or a raw
exception.
"""

import argparse
import sys
from pathlib import Path

# This script lives at the repository root (matching
# scripts/train_fire_model.py's own convention), not inside backend/ --
# so backend/ is added to sys.path here to make `app.*` importable
# regardless of the caller's working directory or PYTHONPATH.
_REPO_ROOT = Path(__file__).resolve().parent.parent
_BACKEND_DIR = _REPO_ROOT / "backend"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.ai.model_artifact import InvalidModelVersionError  # noqa: E402
from app.ai.model_loader import (  # noqa: E402
    ArtifactIntegrityError,
    ArtifactMissingError,
    ArtifactPathError,
)
from app.ai.model_release import (  # noqa: E402
    ModelReleaseMismatchError,
    ModelReleaseMissingError,
    ModelReleasePathError,
    ModelReleaseValidationError,
    load_released_model,
)

_INVALID_RELEASE_OR_ARTIFACT_ERRORS = (
    ModelReleasePathError,
    ModelReleaseValidationError,
    ModelReleaseMismatchError,
    ArtifactPathError,
    ArtifactMissingError,
    ArtifactIntegrityError,
)


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Review one AI model release record against its trusted model "
            "artifact (read-only, offline). Never activates a model."
        )
    )
    parser.add_argument(
        "--model-version",
        required=True,
        help="The model version whose release record should be reviewed.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)

    try:
        released_model = load_released_model(args.model_version)
    except InvalidModelVersionError:
        print("Invalid --model-version.", file=sys.stderr)
        return 1
    except ModelReleaseMissingError:
        print("No release record exists for the requested model version.", file=sys.stderr)
        return 2
    except _INVALID_RELEASE_OR_ARTIFACT_ERRORS:
        print("The release record or the model artifact is invalid or mismatched.", file=sys.stderr)
        return 3
    except Exception:
        # Never print the raw exception here -- mirrors this project's
        # existing "safe description only" convention (see
        # scripts/check_training_readiness.py).
        print("Release review failed due to an unexpected internal error.", file=sys.stderr)
        return 1

    record = released_model.release_record
    print(f"Model version: {released_model.model_version}")
    print(f"Release status: {record.release_status}")
    print(f"Usage scope: {record.usage_scope}")
    print(f"Artifact schema version: {record.artifact_schema_version}")
    print(f"Dataset schema version: {record.dataset_schema_version}")
    print(f"Released at (UTC): {record.released_at_utc}")
    print("Result: RELEASE VALID")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
