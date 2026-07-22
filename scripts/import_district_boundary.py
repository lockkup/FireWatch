"""District boundary import script for FireWatch (Phase 2.6 -- District
Boundary Import and Polygon Containment).

Validates a GeoJSON district-boundary file and stores its canonical
form on an existing `monitoring_area` row (boundary_geojson,
boundary_source, boundary_version), together with one immutable
monitoring_area.boundary.imported audit row, in a single transaction.

Usage (from the repository root):

    python scripts/import_district_boundary.py \\
        --monitoring-area-id 1 \\
        --geojson data/boundaries/chaloem_phra_kiat_nan.geojson \\
        --source chaloem_phra_kiat_nan_district_boundary_v1 \\
        --source-crs EPSG:4326

Safety:
- --source-crs must be exactly "EPSG:4326" -- coordinate transformation
  is out of scope for this phase, so any other value is refused.
- --geojson must resolve (after following any symlink) inside
  D:\\FireWatch\\data\\boundaries -- no path traversal or symlink escape
  outside that directory is accepted.
- Only a plain `.geojson` or `.json` file under a reasonable maximum
  size is read, as UTF-8 text.
- Refuses to run against any database that does not pass FireWatch's
  existing assert_firewatch_database() safety check, before any write.
- Never accepts a database URL or password as a CLI argument.
- Never prints the raw GeoJSON, only a safe success summary
  (monitoring_area_id, boundary_source, boundary_version).
- Does not run anything on import -- only when executed directly.

Not executed as part of any automated test or CI step.
"""

import argparse
import sys
from pathlib import Path

# This script lives at the repository root (README.md section 22), not
# inside backend/ -- so backend/ is added to sys.path here to make
# `app.*` importable regardless of the caller's working directory or
# PYTHONPATH (matches scripts/create_admin.py's convention).
_BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.core.database import assert_firewatch_database, get_session_factory  # noqa: E402
from app.services.audit_service import (  # noqa: E402
    CLI_HTTP_METHOD,
    CLI_ROUTE_BOUNDARY_IMPORT,
    build_audit_context,
)
from app.services.boundary_import_service import (  # noqa: E402
    BoundaryImportService,
    MonitoringAreaNotFoundError,
    MonitoringAreaPersistenceError,
)
from app.services.geometry_service import (  # noqa: E402
    BoundaryCrsError,
    BoundaryGeoJsonError,
    BoundaryGeometryError,
    parse_geojson_text,
)

_ALLOWED_BOUNDARIES_DIR = (
    Path(__file__).resolve().parent.parent / "data" / "boundaries"
).resolve()
_ALLOWED_EXTENSIONS = frozenset({".geojson", ".json"})
# A single district polygon fits comfortably within this -- generous
# enough for a real, detailed district boundary, small enough to refuse
# an accidentally (or maliciously) huge file before ever reading it.
_MAX_FILE_SIZE_BYTES = 5 * 1024 * 1024
_REQUIRED_SOURCE_CRS = "EPSG:4326"


class BoundaryImportScriptError(Exception):
    """A pre-flight safety violation (path, extension, size). The
    message is always safe to print -- it never includes file content,
    only a short description of the problem."""


def _resolve_safe_geojson_path(
    raw_path: str,
    *,
    allowed_dir: Path = _ALLOWED_BOUNDARIES_DIR,
    max_size_bytes: int = _MAX_FILE_SIZE_BYTES,
) -> Path:
    """Resolves --geojson to a real, on-disk file inside `allowed_dir`
    (data/boundaries in production) -- following (and thereby catching)
    any symlink that would otherwise escape that directory.

    allowed_dir/max_size_bytes are keyword-only with production
    defaults so tests can exercise this logic against a temporary
    directory instead of ever touching the real data/boundaries
    directory or creating an oversized fixture file -- the CLI entry
    point below never overrides either.
    """
    candidate = Path(raw_path)
    if not candidate.is_absolute():
        candidate = allowed_dir / candidate

    try:
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise BoundaryImportScriptError("GeoJSON path does not exist") from exc

    try:
        resolved.relative_to(allowed_dir)
    except ValueError as exc:
        raise BoundaryImportScriptError(
            "GeoJSON path must resolve inside data/boundaries"
        ) from exc

    if not resolved.is_file():
        raise BoundaryImportScriptError("GeoJSON path is not a regular file")

    if resolved.suffix.lower() not in _ALLOWED_EXTENSIONS:
        raise BoundaryImportScriptError(
            "GeoJSON file must have a .geojson or .json extension"
        )

    if resolved.stat().st_size > max_size_bytes:
        raise BoundaryImportScriptError("GeoJSON file exceeds the maximum allowed size")

    return resolved


def _read_geojson_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise BoundaryImportScriptError("GeoJSON file could not be read as UTF-8 text") from exc


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Import a validated district boundary GeoJSON file into an "
            "existing monitoring_area row."
        )
    )
    parser.add_argument("--monitoring-area-id", type=int, required=True)
    parser.add_argument("--geojson", type=str, required=True)
    parser.add_argument("--source", type=str, required=True)
    parser.add_argument("--source-crs", type=str, required=True)
    return parser.parse_args(argv)


def _require_source_crs(source_crs: str) -> None:
    if source_crs != _REQUIRED_SOURCE_CRS:
        print(
            f"--source-crs must be exactly {_REQUIRED_SOURCE_CRS!r}. Aborting.",
            file=sys.stderr,
        )
        raise SystemExit(1)


def import_district_boundary(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)

    _require_source_crs(args.source_crs)

    try:
        geojson_path = _resolve_safe_geojson_path(args.geojson)
        geojson_text = _read_geojson_text(geojson_path)
        geojson = parse_geojson_text(geojson_text)
    except (BoundaryImportScriptError, BoundaryGeoJsonError) as exc:
        print(f"Refusing to import boundary: {exc}. Aborting.", file=sys.stderr)
        raise SystemExit(1) from exc

    # Refuse to run at all unless the configured target is unambiguously
    # firewatch_db -- the same guard every other database-touching entry
    # point in this project (get_engine(), migrations/env.py,
    # scripts/create_admin.py) already relies on. Runs before any write.
    assert_firewatch_database()

    session_factory = get_session_factory()
    db = session_factory()
    try:
        service = BoundaryImportService(db)
        audit_context = build_audit_context(
            request_id=None,
            http_method=CLI_HTTP_METHOD,
            route=CLI_ROUTE_BOUNDARY_IMPORT,
            source_ip=None,
            user_agent=None,
        )
        result = service.import_boundary(
            args.monitoring_area_id,
            geojson=geojson,
            source=args.source,
            audit_context=audit_context,
        )
    except MonitoringAreaNotFoundError as exc:
        print(
            f"No monitoring_area found with id {args.monitoring_area_id}. Aborting.",
            file=sys.stderr,
        )
        raise SystemExit(1) from exc
    except (BoundaryCrsError, BoundaryGeoJsonError, BoundaryGeometryError) as exc:
        print(f"Boundary rejected: {exc}. Aborting.", file=sys.stderr)
        raise SystemExit(1) from exc
    except MonitoringAreaPersistenceError as exc:
        print("Boundary import failed unexpectedly during persistence. Aborting.", file=sys.stderr)
        raise SystemExit(1) from exc
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()

    print(
        "Boundary imported: "
        f"monitoring_area_id={result.monitoring_area_id} "
        f"boundary_source={result.boundary_source!r} "
        f"boundary_version={result.boundary_version}"
    )


if __name__ == "__main__":
    import_district_boundary()
