"""Zone geometry validation/canonicalization and deterministic
point-to-zone classification for monitoring_zone (Phase 2.7A --
Monitoring Zone Management and Classification).

Reuses Phase 2.6's geometry_service.py wherever the underlying math is
identical: validate_and_canonicalize_boundary() for 'polygon' zones
(generically Polygon/MultiPolygon validation despite its "boundary"
naming), validate_and_canonicalize_line() for 'line' zones, and
build_point() for coordinate validation. 'circle' zones have no native
GeoJSON representation to validate -- only a center point (via
build_point()) and a radius_meter > 0 check.

Circle/line zones are expanded to an actual polygon for containment
purposes using the approved local-equirectangular metric-distance
utility (app/utils/distance_utils.py), never Shapely's degree-space
buffer() called directly with a meter value.

Classification never calculates a final risk score -- classify_point()
only resolves which single highest-priority active zone (if any, among
those supplied for one monitoring_area_id) covers a point, and returns
its area_type_id/risk_score_adjustment unchanged for a later phase's
risk engine to combine. Domain exceptions here are never converted to
HTTPException -- that translation belongs to a future endpoint layer
(Phase 2.7B), not this service.
"""

import hashlib
import json
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from shapely.geometry import shape as shapely_shape
from shapely.prepared import PreparedGeometry, prep

from app.core.constants import MONITORING_ZONE_GEOMETRY_TYPES
from app.models.monitoring_zone import MonitoringZone
from app.services.geometry_service import (
    BoundaryCrsError,
    BoundaryGeoJsonError,
    BoundaryGeometryError,
    PreparedGeometryCache,
    build_point,
    validate_and_canonicalize_boundary,
    validate_and_canonicalize_line,
)
from app.utils.distance_utils import build_metric_circle_polygon, build_metric_line_buffer_polygon

# ---- errors -----------------------------------------------------------


class ZoneGeometryError(ValueError):
    """The zone's supplied geometry (polygon/line GeoJSON, or circle
    center/radius) is invalid -- the single error type zone-facing
    callers should catch, wrapping the same underlying problems as
    geometry_service's Boundary*Error family plus zone-specific ones
    (missing/invalid radius_meter or buffer_meter)."""


class UnsupportedZoneTypeError(ValueError):
    """Raised for any geometry_type other than 'polygon', 'circle', or
    'line' -- in particular 'point', which is deferred to Phase 2.9 (see
    MONITORING_ZONE_GEOMETRY_TYPES)."""


class AmbiguousMonitoringZoneError(ValueError):
    """Raised when a point matches multiple active zones (for the
    requested monitoring_area_id) that share the same highest priority.
    Classification never silently picks one and never stacks/sums their
    risk_score_adjustment values."""

    def __init__(self, zone_ids: list[int], priority: int) -> None:
        self.zone_ids = zone_ids
        self.priority = priority
        super().__init__(
            f"point matches multiple zones at the same highest priority "
            f"({priority}): {zone_ids}"
        )


# ---- geometry validation + geometry_version --------------------------------


@dataclass(frozen=True)
class ValidatedZoneGeometry:
    geometry_type: str
    canonical_geojson: dict[str, Any]
    geometry_version: str
    center_latitude: float
    center_longitude: float


def _metric_input_for_hash(value: float | None) -> str | None:
    """Deterministic 2-decimal-place string form of a metric input for
    hashing -- stable regardless of whether the caller passes a float,
    int, or Decimal (e.g. read back from a NUMERIC(10,2) column), so
    equal metric values always hash identically."""
    return None if value is None else f"{float(value):.2f}"


def compute_zone_geometry_version(
    *,
    geometry_type: str,
    canonical_geojson: dict[str, Any],
    radius_meter: float | None,
    buffer_meter: float | None,
) -> str:
    """64-character lowercase SHA-256 hex digest over the canonical
    geometry PLUS shape-specific metric inputs -- so a radius_meter or
    buffer_meter change alone (e.g. a circle's center point staying
    identical) still changes geometry_version, per the approved Phase
    2.7A cache/versioning decision."""
    payload = {
        "geometry_type": geometry_type,
        "canonical_geojson": canonical_geojson,
        "radius_meter": _metric_input_for_hash(radius_meter),
        "buffer_meter": _metric_input_for_hash(buffer_meter),
    }
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def validate_and_canonicalize_zone_geometry(
    *,
    geometry_type: str,
    geojson: dict[str, Any] | None = None,
    center_latitude: float | None = None,
    center_longitude: float | None = None,
    radius_meter: float | None = None,
    buffer_meter: float | None = None,
) -> ValidatedZoneGeometry:
    """Full validation pipeline for one zone's geometry input, dispatched
    by geometry_type. Raises UnsupportedZoneTypeError for anything
    outside MONITORING_ZONE_GEOMETRY_TYPES (in particular 'point'), or
    ZoneGeometryError for any geometry/coordinate problem. Never repairs
    invalid input (no make_valid()/buffer(0))."""
    if geometry_type not in MONITORING_ZONE_GEOMETRY_TYPES:
        raise UnsupportedZoneTypeError(
            f"unsupported monitoring zone geometry_type: {geometry_type!r}"
        )

    if geometry_type == "polygon":
        return _validate_polygon_zone(geojson)
    if geometry_type == "circle":
        return _validate_circle_zone(center_latitude, center_longitude, radius_meter)
    return _validate_line_zone(geojson, buffer_meter)


def _validate_polygon_zone(geojson: dict[str, Any] | None) -> ValidatedZoneGeometry:
    if geojson is None:
        raise ZoneGeometryError("polygon zones require geojson")
    try:
        validated = validate_and_canonicalize_boundary(geojson)
    except (BoundaryCrsError, BoundaryGeoJsonError, BoundaryGeometryError) as exc:
        raise ZoneGeometryError(str(exc)) from exc

    # Representative point for map display/UI only -- a concave
    # polygon's centroid is not guaranteed to fall inside it, and this
    # value is never used for containment math.
    centroid = shapely_shape(validated.canonical_geojson).centroid
    geometry_version = compute_zone_geometry_version(
        geometry_type="polygon",
        canonical_geojson=validated.canonical_geojson,
        radius_meter=None,
        buffer_meter=None,
    )
    return ValidatedZoneGeometry(
        geometry_type="polygon",
        canonical_geojson=validated.canonical_geojson,
        geometry_version=geometry_version,
        center_latitude=centroid.y,
        center_longitude=centroid.x,
    )


def _validate_circle_zone(
    center_latitude: float | None, center_longitude: float | None, radius_meter: float | None
) -> ValidatedZoneGeometry:
    if center_latitude is None or center_longitude is None:
        raise ZoneGeometryError("circle zones require center_latitude and center_longitude")
    if radius_meter is None or radius_meter <= 0:
        raise ZoneGeometryError("circle zones require radius_meter greater than zero")

    try:
        point = build_point(center_longitude, center_latitude)
    except BoundaryGeometryError as exc:
        raise ZoneGeometryError(str(exc)) from exc

    canonical_geojson = {"type": "Point", "coordinates": [point.x, point.y]}
    geometry_version = compute_zone_geometry_version(
        geometry_type="circle",
        canonical_geojson=canonical_geojson,
        radius_meter=radius_meter,
        buffer_meter=None,
    )
    return ValidatedZoneGeometry(
        geometry_type="circle",
        canonical_geojson=canonical_geojson,
        geometry_version=geometry_version,
        center_latitude=point.y,
        center_longitude=point.x,
    )


def _validate_line_zone(
    geojson: dict[str, Any] | None, buffer_meter: float | None
) -> ValidatedZoneGeometry:
    if geojson is None:
        raise ZoneGeometryError("line zones require geojson")
    if buffer_meter is None or buffer_meter <= 0:
        raise ZoneGeometryError("line zones require buffer_meter greater than zero")

    try:
        validated = validate_and_canonicalize_line(geojson)
    except (BoundaryCrsError, BoundaryGeoJsonError, BoundaryGeometryError) as exc:
        raise ZoneGeometryError(str(exc)) from exc

    centroid = shapely_shape(validated.canonical_geojson).centroid
    geometry_version = compute_zone_geometry_version(
        geometry_type="line",
        canonical_geojson=validated.canonical_geojson,
        radius_meter=None,
        buffer_meter=buffer_meter,
    )
    return ValidatedZoneGeometry(
        geometry_type="line",
        canonical_geojson=validated.canonical_geojson,
        geometry_version=geometry_version,
        center_latitude=centroid.y,
        center_longitude=centroid.x,
    )


# ---- bounded, thread-safe zone prepared-geometry cache ---------------------


@lru_cache
def get_zone_prepared_geometry_cache() -> PreparedGeometryCache:
    """Separate singleton from geometry_service.get_prepared_geometry_cache()
    -- zone_id and monitoring_area_id are independent integer
    sequences, so sharing one cache dict could let a zone_id collide
    with an unrelated monitoring_area_id under the same version string.
    A distinct PreparedGeometryCache instance (still bounded, still
    thread-safe, still no STRtree -- reusing the exact same class from
    Phase 2.6) makes that structurally impossible regardless of ID
    values. Tests should either construct their own
    PreparedGeometryCache() and inject it, or call
    get_zone_prepared_geometry_cache.cache_clear() to reset this
    singleton."""
    return PreparedGeometryCache()


def _build_zone_prepared_geometry(zone: MonitoringZone) -> PreparedGeometry:
    if zone.geometry_type == "polygon":
        return prep(shapely_shape(zone.geometry_geojson))

    if zone.geometry_type == "circle":
        circle_polygon = build_metric_circle_polygon(
            longitude=float(zone.center_longitude),
            latitude=float(zone.center_latitude),
            radius_meter=float(zone.radius_meter),
        )
        return prep(circle_polygon)

    if zone.geometry_type == "line":
        line_geometry = shapely_shape(zone.geometry_geojson)
        buffered = build_metric_line_buffer_polygon(
            line_geometry,
            buffer_meter=float(zone.buffer_meter),
            latitude=float(zone.center_latitude),
        )
        return prep(buffered)

    raise UnsupportedZoneTypeError(
        f"unsupported monitoring zone geometry_type: {zone.geometry_type!r}"
    )


def get_prepared_zone_geometry(
    zone: MonitoringZone, cache: PreparedGeometryCache
) -> PreparedGeometry:
    return cache.get_or_create(
        zone.zone_id, zone.geometry_version, lambda: _build_zone_prepared_geometry(zone)
    )


# ---- classification ------------------------------------------------------


@dataclass(frozen=True)
class ZoneClassificationResult:
    matched: bool
    zone_id: int | None
    area_type_id: int | None
    risk_score_adjustment: int | None
    priority: int | None


def classify_point(
    *,
    longitude: float,
    latitude: float,
    monitoring_area_id: int,
    zones: list[MonitoringZone],
    cache: PreparedGeometryCache,
) -> ZoneClassificationResult:
    """Resolves which single active zone (if any), among `zones`,
    belongs to `monitoring_area_id` and covers the point.

    Highest priority wins. If multiple matching zones tie at the
    highest priority, AmbiguousMonitoringZoneError is raised rather than
    silently picking one (never by database order or zone_id) or
    stacking their risk_score_adjustment values. Inactive zones and
    zones belonging to a different monitoring_area_id are ignored (this
    function re-checks both defensively -- it never trusts the caller's
    `zones` list silently, even though
    MonitoringZoneRepository.list_active_for_monitoring_area() already
    filters both).

    Polygon zones use covers() (outer boundary inside, hole interior
    outside, hole boundary per covers() semantics) -- the exact Phase
    2.6 semantics, unweakened. Circle/line zones are expanded to an
    actual polygon via the equirectangular metric-distance utility
    first, then also use covers(), so their boundary counts as inside
    too, consistently with polygon zones.
    """
    point = build_point(longitude, latitude)

    matches: list[MonitoringZone] = []
    for zone in zones:
        if not zone.is_active:
            continue
        if zone.monitoring_area_id != monitoring_area_id:
            continue
        prepared = get_prepared_zone_geometry(zone, cache)
        if prepared.covers(point):
            matches.append(zone)

    if not matches:
        return ZoneClassificationResult(
            matched=False,
            zone_id=None,
            area_type_id=None,
            risk_score_adjustment=None,
            priority=None,
        )

    highest_priority = max(zone.priority for zone in matches)
    top_matches = [zone for zone in matches if zone.priority == highest_priority]

    if len(top_matches) > 1:
        raise AmbiguousMonitoringZoneError(
            sorted(zone.zone_id for zone in top_matches), highest_priority
        )

    winner = top_matches[0]
    return ZoneClassificationResult(
        matched=True,
        zone_id=winner.zone_id,
        area_type_id=winner.area_type_id,
        risk_score_adjustment=winner.risk_score_adjustment,
        priority=winner.priority,
    )
