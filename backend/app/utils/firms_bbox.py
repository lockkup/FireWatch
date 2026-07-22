"""Boundary GeoJSON -> FIRMS BoundingBox conversion (Phase 2.8A --
Automated FIRMS Ingestion Orchestration and Worker Runner).

Reuses Phase 2.6's geometry validation pipeline -- never trusts a
monitoring_area's stored boundary_geojson as already-safe JSON, even
though it was validated once at import time. This module independently
re-derives and re-validates a real Shapely geometry from it before ever
computing bounds.

Never touches monitoring_zone geometry (a Phase 2.7 concept, unrelated
to district-level FIRMS bounding boxes) and never assigns
monitoring_area_id or is_within_monitoring_scope to a satellite_hotspot
row -- both remain out of scope for this phase, unchanged since
Phase 2.3/2.6.
"""

from shapely.geometry import shape

from app.integrations.firms.models import BoundingBox
from app.services.geometry_service import (
    BoundaryCrsError,
    BoundaryGeoJsonError,
    BoundaryGeometryError,
    validate_and_canonicalize_boundary,
)

# A real single-district administrative boundary should span well under
# 180 degrees of longitude. Shapely's `.bounds` is a plain min/max over
# raw coordinate values -- it can never itself detect antimeridian
# wraparound (there is no "crossing" concept in unprojected lon/lat
# space), so a derived box this wide is treated as a strong, deliberate
# signal of an unsupported antimeridian-spanning (or otherwise malformed)
# geometry, rejected outright rather than wrapped or reordered.
_MAX_SUPPORTED_LONGITUDE_SPAN_DEGREES = 180.0


class BoundingBoxDerivationError(ValueError):
    """Raised when a monitoring_area's boundary_geojson cannot be turned
    into a valid FIRMS BoundingBox: invalid/empty/out-of-range geometry,
    or a derived box wide enough to indicate an unsupported
    antimeridian-crossing geometry. Never repaired or reordered -- only
    rejected, matching Phase 2.6's boundary-import policy."""


def derive_bounding_box(boundary_geojson: dict) -> BoundingBox:
    """Validates `boundary_geojson` through the existing Phase 2.6
    geometry pipeline (never trusts arbitrary JSON), then derives a
    BoundingBox from the resulting geometry's bounds
    (minx, miny, maxx, maxy) -- mapped exactly to
    (west, south, east, north). Longitude/latitude order is preserved
    throughout; zero padding is applied. Raises
    BoundingBoxDerivationError for any invalid, empty, out-of-range, or
    antimeridian-spanning geometry.
    """
    try:
        validated = validate_and_canonicalize_boundary(boundary_geojson)
    except (BoundaryCrsError, BoundaryGeoJsonError, BoundaryGeometryError) as exc:
        raise BoundingBoxDerivationError(str(exc)) from exc

    geometry = shape(validated.canonical_geojson)
    minx, miny, maxx, maxy = geometry.bounds

    if (maxx - minx) > _MAX_SUPPORTED_LONGITUDE_SPAN_DEGREES:
        raise BoundingBoxDerivationError(
            "boundary geometry spans more than "
            f"{_MAX_SUPPORTED_LONGITUDE_SPAN_DEGREES} degrees of longitude -- "
            "antimeridian-crossing geometry is not supported in this phase"
        )

    try:
        return BoundingBox(west=minx, south=miny, east=maxx, north=maxy)
    except ValueError as exc:
        # BoundingBox itself rejects out-of-range coordinates and a
        # degenerate west>=east/south>=north box -- never reordered or
        # wrapped, only rejected.
        raise BoundingBoxDerivationError(str(exc)) from exc
