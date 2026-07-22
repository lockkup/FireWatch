"""Boundary GeoJSON validation, canonicalization, and point-in-polygon
containment (Phase 2.6 -- District Boundary Import and Polygon
Containment).

Uses Shapely/GEOS for all geometry work. Coordinates are always
Point(longitude, latitude) -- never reversed. Input must already be
EPSG:4326 (WGS84 longitude/latitude); no coordinate transformation is
performed here or anywhere else in this phase.

No MySQL Spatial column or ST_* query is used -- canonical boundary
GeoJSON is stored as a plain JSON value on monitoring_area (see
app/models/monitoring_area.py) and all geometry work happens in this
process via Shapely. No STRtree is used either -- the pilot has one
district and a small number of monitoring areas, so a bounded
prepared-geometry cache (PreparedGeometryCache below) is sufficient.
"""

import hashlib
import json
import math
from collections import OrderedDict
from dataclasses import dataclass
from functools import lru_cache
from threading import Lock
from typing import Any, Callable

from shapely.geometry import Point, mapping, shape
from shapely.geometry.base import BaseGeometry
from shapely.prepared import PreparedGeometry, prep

from app.models.monitoring_area import MonitoringArea

# ---- errors -----------------------------------------------------------
#
# Every error below carries only a short, generic, developer-authored
# message -- never raw GeoJSON/file content, never a GEOS-internal
# validity/parse message, never coordinates.


class BoundaryGeoJsonError(ValueError):
    """The supplied value is not an accepted boundary GeoJSON shape:
    not Polygon/MultiPolygon, not a Feature wrapping one, and not a
    FeatureCollection containing exactly one usable boundary feature."""


class BoundaryCrsError(ValueError):
    """The GeoJSON's coordinate reference system is missing an
    unambiguous EPSG:4326 identification where a `crs` member is
    present, or the CRS is otherwise not EPSG:4326/WGS84."""


class BoundaryGeometryError(ValueError):
    """The geometry itself is unusable: empty, self-intersecting or
    otherwise invalid, contains a non-finite (NaN/Infinity) coordinate,
    or a longitude/latitude outside its valid range."""


class BoundaryNotConfiguredError(ValueError):
    """Raised when a monitoring area has no usable boundary_geojson /
    boundary_version configured, but its geometry was requested."""


class AmbiguousMonitoringAreaError(ValueError):
    """Raised when a point falls within more than one active monitoring
    area's boundary. Resolution never silently picks one of them."""

    def __init__(self, monitoring_area_ids: list[int]) -> None:
        self.monitoring_area_ids = monitoring_area_ids
        super().__init__(
            "point falls within multiple active monitoring areas: "
            f"{monitoring_area_ids}"
        )


# ---- accepted GeoJSON shapes -------------------------------------------

_USABLE_GEOMETRY_TYPES = ("Polygon", "MultiPolygon")
# Phase 2.7A -- monitoring_zone 'line' zones (see
# validate_and_canonicalize_line below). Not accepted by
# validate_and_canonicalize_boundary(), which keeps its Phase 2.6
# Polygon/MultiPolygon-only default.
_LINE_GEOMETRY_TYPES = ("LineString", "MultiLineString")

# Names that unambiguously identify EPSG:4326 / WGS84 longitude-latitude
# under the legacy (pre-RFC-7946) GeoJSON `crs` member. Compared
# case-insensitively. A modern GeoJSON document simply omits `crs`
# entirely (RFC 7946 fixes the CRS to this same WGS84 lon/lat system by
# default), which is accepted as-is.
_ACCEPTED_LEGACY_CRS_NAMES = frozenset(
    {
        "urn:ogc:def:crs:ogc:1.3:crs84",
        "urn:ogc:def:crs:ogc::crs84",
        "urn:ogc:def:crs:epsg::4326",
        "urn:ogc:def:crs:epsg:4326",
        "epsg:4326",
        "http://www.opengis.net/def/crs/ogc/1.3/crs84",
    }
)

_LONGITUDE_MIN, _LONGITUDE_MAX = -180.0, 180.0
_LATITUDE_MIN, _LATITUDE_MAX = -90.0, 90.0


def parse_geojson_text(text: str) -> dict[str, Any]:
    """Parses raw GeoJSON text into a plain dict. Never repairs or
    guesses at malformed JSON -- any parse failure is rejected."""
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise BoundaryGeoJsonError("boundary GeoJSON is not valid JSON") from exc

    if not isinstance(parsed, dict):
        raise BoundaryGeoJsonError("boundary GeoJSON must be a JSON object")

    return parsed


def _validate_crs(geojson: dict[str, Any]) -> None:
    crs = geojson.get("crs")
    if crs is None:
        return

    if not isinstance(crs, dict) or crs.get("type") != "name":
        raise BoundaryCrsError(
            "boundary GeoJSON crs member does not unambiguously identify EPSG:4326"
        )

    properties = crs.get("properties")
    name = properties.get("name") if isinstance(properties, dict) else None
    if not isinstance(name, str) or name.strip().lower() not in _ACCEPTED_LEGACY_CRS_NAMES:
        raise BoundaryCrsError(
            "boundary GeoJSON crs member does not unambiguously identify EPSG:4326"
        )


def _extract_geometry_dict(
    geojson: dict[str, Any], *, allowed_types: tuple[str, ...] = _USABLE_GEOMETRY_TYPES
) -> dict[str, Any]:
    """`allowed_types` defaults to Polygon/MultiPolygon (Phase 2.6
    boundaries) -- every existing caller keeps identical behavior.
    Phase 2.7A's validate_and_canonicalize_line() passes
    `_LINE_GEOMETRY_TYPES` instead, reusing this same wrapper/CRS/
    coordinate-finiteness logic for zone lines."""
    geojson_type = geojson.get("type")
    allowed_types_label = " or ".join(allowed_types)

    if geojson_type in allowed_types:
        return geojson

    if geojson_type == "Feature":
        geometry = geojson.get("geometry")
        if not isinstance(geometry, dict) or geometry.get("type") not in allowed_types:
            raise BoundaryGeoJsonError(f"Feature must contain a {allowed_types_label} geometry")
        return geometry

    if geojson_type == "FeatureCollection":
        features = geojson.get("features")
        if not isinstance(features, list):
            raise BoundaryGeoJsonError("FeatureCollection must contain a features array")

        usable_geometries = [
            feature["geometry"]
            for feature in features
            if isinstance(feature, dict)
            and isinstance(feature.get("geometry"), dict)
            and feature["geometry"].get("type") in allowed_types
        ]

        if not usable_geometries:
            raise BoundaryGeoJsonError(
                f"FeatureCollection contains no usable {allowed_types_label} feature"
            )
        if len(usable_geometries) > 1:
            raise BoundaryGeoJsonError(
                "FeatureCollection contains more than one usable boundary feature"
            )
        return usable_geometries[0]

    raise BoundaryGeoJsonError(
        f"unsupported or missing GeoJSON type -- expected {', '.join(allowed_types)}, "
        "Feature, or FeatureCollection"
    )


def _iter_coordinate_pairs(coordinates: Any):
    if not isinstance(coordinates, (list, tuple)) or not coordinates:
        return
    if isinstance(coordinates[0], (int, float)):
        yield coordinates
        return
    for item in coordinates:
        yield from _iter_coordinate_pairs(item)


def _validate_finite_coordinates(geometry_dict: dict[str, Any]) -> None:
    coordinates = geometry_dict.get("coordinates")
    if not isinstance(coordinates, list):
        raise BoundaryGeometryError("boundary geometry has no coordinates")

    found_any = False
    for pair in _iter_coordinate_pairs(coordinates):
        found_any = True
        if len(pair) < 2:
            raise BoundaryGeometryError(
                "boundary geometry contains an incomplete coordinate pair"
            )
        for value in pair[:2]:
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                raise BoundaryGeometryError(
                    "boundary geometry contains a non-numeric coordinate"
                )
            if not math.isfinite(value):
                raise BoundaryGeometryError(
                    "boundary geometry contains a NaN or Infinite coordinate"
                )
        longitude, latitude = pair[0], pair[1]
        if not (_LONGITUDE_MIN <= longitude <= _LONGITUDE_MAX):
            raise BoundaryGeometryError(
                "boundary geometry contains a longitude outside -180..180"
            )
        if not (_LATITUDE_MIN <= latitude <= _LATITUDE_MAX):
            raise BoundaryGeometryError(
                "boundary geometry contains a latitude outside -90..90"
            )

    if not found_any:
        raise BoundaryGeometryError("boundary geometry has no usable coordinates")


def _validate_geometry(
    geometry: BaseGeometry, *, allowed_types: tuple[str, ...] = _USABLE_GEOMETRY_TYPES
) -> None:
    if geometry.geom_type not in allowed_types:
        raise BoundaryGeometryError(f"geometry must be {' or '.join(allowed_types)}")
    if geometry.is_empty:
        raise BoundaryGeometryError("geometry is empty")
    if not geometry.is_valid:
        # Deliberately not repaired with make_valid()/buffer(0) -- invalid
        # authoritative input must be corrected at the source.
        raise BoundaryGeometryError(
            "geometry is invalid (e.g. self-intersecting) and "
            "must be corrected at the source"
        )


def _tuples_to_lists(value: Any) -> Any:
    if isinstance(value, (tuple, list)):
        return [_tuples_to_lists(item) for item in value]
    return value


def _to_canonical_geojson(geometry: BaseGeometry) -> dict[str, Any]:
    mapped = mapping(geometry)
    return {
        "type": mapped["type"],
        "coordinates": _tuples_to_lists(mapped["coordinates"]),
    }


def compute_boundary_version(canonical_geojson: dict[str, Any]) -> str:
    """64-character lowercase SHA-256 hex digest of the canonical
    geometry, serialized deterministically (sorted keys, compact
    separators) so whitespace/key-order differences in the input never
    change the digest."""
    serialized = json.dumps(canonical_geojson, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ValidatedBoundary:
    """Result of validating and canonicalizing a boundary GeoJSON
    submission -- exactly the two values monitoring_area's boundary
    fields need (boundary_source is supplied separately by the
    caller, not derived here)."""

    canonical_geojson: dict[str, Any]
    boundary_version: str


def validate_and_canonicalize_boundary(geojson: dict[str, Any]) -> ValidatedBoundary:
    """Full validation pipeline for a boundary GeoJSON submission:
    CRS check, shape/type check, finite-coordinate and range check,
    Shapely construction, validity check, deterministic normalization,
    canonical GeoJSON, and boundary_version. Raises BoundaryCrsError,
    BoundaryGeoJsonError, or BoundaryGeometryError; never repairs
    invalid input."""
    if not isinstance(geojson, dict):
        raise BoundaryGeoJsonError("boundary GeoJSON must be a JSON object")

    _validate_crs(geojson)
    geometry_dict = _extract_geometry_dict(geojson)
    _validate_finite_coordinates(geometry_dict)

    try:
        geometry = shape(geometry_dict)
    except (ValueError, TypeError, AttributeError) as exc:
        raise BoundaryGeometryError(
            "boundary geometry could not be constructed from the supplied coordinates"
        ) from exc

    _validate_geometry(geometry)

    normalized = geometry.normalize()
    canonical_geojson = _to_canonical_geojson(normalized)
    boundary_version = compute_boundary_version(canonical_geojson)

    return ValidatedBoundary(canonical_geojson=canonical_geojson, boundary_version=boundary_version)


@dataclass(frozen=True)
class ValidatedGeometry:
    """Generic validate+canonicalize result (Phase 2.7A) -- canonical
    GeoJSON plus a SHA-256 hash of that canonical form alone. Used for
    monitoring_zone 'line' geometry; zone-level geometry_version
    additionally folds in shape-specific metric inputs (radius_meter /
    buffer_meter) on top of this hash -- see
    zone_classification_service.compute_zone_geometry_version()."""

    canonical_geojson: dict[str, Any]
    geometry_hash: str


def validate_and_canonicalize_line(geojson: dict[str, Any]) -> ValidatedGeometry:
    """Validates and canonicalizes a LineString/MultiLineString GeoJSON
    submission (Phase 2.7A monitoring_zone 'line' zones). Identical
    pipeline to validate_and_canonicalize_boundary() -- CRS check,
    finite-coordinate and range check, Shapely construction, validity
    check (never repaired), deterministic normalization, canonical
    GeoJSON, SHA-256 hash -- restricted to LineString/MultiLineString
    instead of Polygon/MultiPolygon. Raises BoundaryCrsError,
    BoundaryGeoJsonError, or BoundaryGeometryError."""
    if not isinstance(geojson, dict):
        raise BoundaryGeoJsonError("boundary GeoJSON must be a JSON object")

    _validate_crs(geojson)
    geometry_dict = _extract_geometry_dict(geojson, allowed_types=_LINE_GEOMETRY_TYPES)
    _validate_finite_coordinates(geometry_dict)

    try:
        geometry = shape(geometry_dict)
    except (ValueError, TypeError, AttributeError) as exc:
        raise BoundaryGeometryError(
            "geometry could not be constructed from the supplied coordinates"
        ) from exc

    _validate_geometry(geometry, allowed_types=_LINE_GEOMETRY_TYPES)

    normalized = geometry.normalize()
    canonical_geojson = _to_canonical_geojson(normalized)
    geometry_hash = compute_boundary_version(canonical_geojson)

    return ValidatedGeometry(canonical_geojson=canonical_geojson, geometry_hash=geometry_hash)


# ---- point containment --------------------------------------------------


@dataclass(frozen=True)
class ContainmentResult:
    is_within_monitoring_scope: bool
    monitoring_area_id: int | None
    boundary_version: str | None


def build_point(longitude: float, latitude: float):
    """Constructs Point(longitude, latitude) -- never reversed. Validates
    both values are finite numbers within their valid ranges first."""
    for value, label, low, high in (
        (longitude, "longitude", _LONGITUDE_MIN, _LONGITUDE_MAX),
        (latitude, "latitude", _LATITUDE_MIN, _LATITUDE_MAX),
    ):
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise BoundaryGeometryError(f"{label} must be a numeric value")
        if not math.isfinite(value):
            raise BoundaryGeometryError(f"{label} must be a finite number")
        if not (low <= value <= high):
            raise BoundaryGeometryError(f"{label} is outside its valid range")

    return Point(longitude, latitude)


# ---- bounded prepared-geometry cache -------------------------------------


class PreparedGeometryCache:
    """Bounded cache of prepared Shapely geometries keyed by
    (monitoring_area_id, boundary_version) -- never by
    monitoring_area_id alone, so a changed boundary_version always
    misses and a new prepared geometry is built. Bounded to a modest
    maximum (default 128) with least-recently-used eviction; never an
    unbounded global dict. No STRtree is used here (Phase 2.6 explicitly
    defers that to a later phase, once the pilot has more than one
    district). Safe for normal FastAPI/threaded use via a single lock.
    """

    def __init__(self, max_size: int = 128) -> None:
        if max_size < 1:
            raise ValueError("max_size must be at least 1")
        self._max_size = max_size
        self._lock = Lock()
        self._entries: "OrderedDict[tuple[int, str], PreparedGeometry]" = OrderedDict()

    def get_or_create(
        self,
        monitoring_area_id: int,
        boundary_version: str,
        geometry_factory: Callable[[], PreparedGeometry],
    ) -> PreparedGeometry:
        key = (monitoring_area_id, boundary_version)

        with self._lock:
            cached = self._entries.get(key)
            if cached is not None:
                self._entries.move_to_end(key)
                return cached

        # Built outside the lock: geometry construction can be
        # comparatively expensive and must not block other readers.
        built = geometry_factory()

        with self._lock:
            self._entries[key] = built
            self._entries.move_to_end(key)
            while len(self._entries) > self._max_size:
                self._entries.popitem(last=False)

        return built

    def invalidate(self, monitoring_area_id: int) -> None:
        """Drops every cached entry for a monitoring_area_id, regardless
        of boundary_version -- used after a boundary import so a stale
        prepared geometry can never be served again under any key."""
        with self._lock:
            stale_keys = [key for key in self._entries if key[0] == monitoring_area_id]
            for key in stale_keys:
                del self._entries[key]

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)


@lru_cache
def get_prepared_geometry_cache() -> PreparedGeometryCache:
    """Process-wide default cache instance. Tests should either
    construct their own PreparedGeometryCache() and inject it, or call
    get_prepared_geometry_cache.cache_clear() to reset this singleton."""
    return PreparedGeometryCache()


def build_prepared_geometry_for_area(
    monitoring_area: MonitoringArea, cache: PreparedGeometryCache
) -> PreparedGeometry:
    if monitoring_area.boundary_geojson is None or monitoring_area.boundary_version is None:
        raise BoundaryNotConfiguredError(
            f"monitoring_area {monitoring_area.monitoring_area_id} has no configured boundary"
        )

    return cache.get_or_create(
        monitoring_area.monitoring_area_id,
        monitoring_area.boundary_version,
        lambda: prep(shape(monitoring_area.boundary_geojson)),
    )


def resolve_monitoring_area_for_point(
    *,
    longitude: float,
    latitude: float,
    monitoring_areas: list[MonitoringArea],
    cache: PreparedGeometryCache,
) -> ContainmentResult:
    """Resolves which (if any) of the given monitoring areas covers the
    point. The caller must supply only active monitoring areas with a
    configured boundary, in deterministic primary-key order (see
    MonitoringAreaRepository.list_active_with_boundary) -- this function
    does not filter by is_active or boundary presence itself. A point
    covered by more than one area raises AmbiguousMonitoringAreaError
    rather than silently picking one."""
    point = build_point(longitude, latitude)

    matched_ids: list[int] = []
    matched_boundary_version: str | None = None

    for monitoring_area in monitoring_areas:
        prepared = build_prepared_geometry_for_area(monitoring_area, cache)
        if prepared.covers(point):
            matched_ids.append(monitoring_area.monitoring_area_id)
            matched_boundary_version = monitoring_area.boundary_version

    if not matched_ids:
        return ContainmentResult(
            is_within_monitoring_scope=False, monitoring_area_id=None, boundary_version=None
        )

    if len(matched_ids) > 1:
        raise AmbiguousMonitoringAreaError(matched_ids)

    return ContainmentResult(
        is_within_monitoring_scope=True,
        monitoring_area_id=matched_ids[0],
        boundary_version=matched_boundary_version,
    )
