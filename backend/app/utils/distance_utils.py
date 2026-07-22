"""Deterministic local equirectangular distance approximation for
FireWatch's district-scale monitoring zones (Phase 2.7A -- Monitoring
Zone Management and Classification).

Intended for a single Thai district (tens of kilometers across, ~19N
latitude) -- this is NOT a general-purpose geodesic library. At this
scale the approximation error versus a true geodesic/haversine
calculation is on the order of a few percent (see
build_metric_line_buffer_polygon's docstring for the exact
characteristic), which is acceptable for a risk-zone circle/buffer but
must never be reused for legal/cadastral-grade distance measurement or
for an area spanning many degrees of latitude.

No PyProj/GeoPandas/GDAL/Rasterio/Fiona dependency is used or required
here -- pure Python math only. Shapely is used only to construct/buffer
the resulting geometry in degree-space *after* a meter distance has
already been converted to an equivalent degree distance below --
Shapely's own `.buffer()` is never called directly on a raw meter
value (that would silently treat meters as degrees, over four orders
of magnitude too large).
"""

import math

from shapely.geometry import Polygon
from shapely.geometry.base import BaseGeometry

# Meters per degree of latitude is very nearly constant everywhere on
# Earth's surface (WGS84's small flattening makes it vary by under
# 1% pole-to-equator) -- this single constant is used for every
# latitude-direction conversion below.
_METERS_PER_DEGREE_LATITUDE = 111_320.0


class DistanceUtilError(ValueError):
    """Raised for invalid input to this module's conversion/construction
    functions -- never raised for a valid district-scale input."""


def meters_per_degree_longitude(latitude: float) -> float:
    """Approximate meters-per-degree-longitude at `latitude`, via the
    standard equirectangular cos(latitude) scaling of
    _METERS_PER_DEGREE_LATITUDE. Degenerates to 0 at the poles (not a
    realistic FireWatch input)."""
    if not math.isfinite(latitude):
        raise DistanceUtilError("latitude must be a finite number")
    if not (-90.0 <= latitude <= 90.0):
        raise DistanceUtilError("latitude is outside its valid range")
    return _METERS_PER_DEGREE_LATITUDE * math.cos(math.radians(latitude))


def meters_to_degrees_latitude(distance_meter: float) -> float:
    """Converts a meter distance to an equivalent north-south degree
    span -- exact under this approximation (meters-per-degree-latitude
    is treated as a constant)."""
    if not math.isfinite(distance_meter) or distance_meter <= 0:
        raise DistanceUtilError("distance_meter must be a finite number greater than zero")
    return distance_meter / _METERS_PER_DEGREE_LATITUDE


def meters_to_degrees_longitude(distance_meter: float, latitude: float) -> float:
    """Converts a meter distance to an equivalent east-west degree span
    at `latitude`."""
    if not math.isfinite(distance_meter) or distance_meter <= 0:
        raise DistanceUtilError("distance_meter must be a finite number greater than zero")
    meters_per_degree_lon = meters_per_degree_longitude(latitude)
    if meters_per_degree_lon <= 0:
        raise DistanceUtilError("cannot convert a meter distance to degrees at this latitude")
    return distance_meter / meters_per_degree_lon


def build_metric_circle_polygon(
    *, longitude: float, latitude: float, radius_meter: float, num_points: int = 64
) -> BaseGeometry:
    """Builds an approximate circular polygon around (longitude,
    latitude) with `radius_meter` (meters), via this module's local
    equirectangular approximation -- never Shapely's degree-space
    buffer() called directly on a meter value.

    Uses independent north-south (`meters_to_degrees_latitude`) and
    east-west (`meters_to_degrees_longitude`, latitude-adjusted) degree
    radii, so the result is an ellipse in degree-space that approximates
    a true circle in meters -- unlike a single isotropic Shapely
    buffer() radius, which could only be circular in one coordinate
    space at a time.

    Deterministic: identical inputs always produce identical output
    (fixed `num_points`, fixed angular step starting at angle 0).
    """
    if not math.isfinite(radius_meter) or radius_meter <= 0:
        raise DistanceUtilError("radius_meter must be a finite number greater than zero")
    if num_points < 8:
        raise DistanceUtilError("num_points must be at least 8 for a usable circle approximation")

    degrees_lat = meters_to_degrees_latitude(radius_meter)
    degrees_lon = meters_to_degrees_longitude(radius_meter, latitude)

    ring = [
        (
            longitude + degrees_lon * math.cos((2 * math.pi * i) / num_points),
            latitude + degrees_lat * math.sin((2 * math.pi * i) / num_points),
        )
        for i in range(num_points)
    ]
    ring.append(ring[0])  # close the ring

    return Polygon(ring)


def build_metric_line_buffer_polygon(
    line: BaseGeometry, *, buffer_meter: float, latitude: float
) -> BaseGeometry:
    """Buffers a LineString/MultiLineString by `buffer_meter` (meters),
    converted to an equivalent degree distance at `latitude` via this
    module's local equirectangular approximation, then passed to
    Shapely's `.buffer()` -- never a raw meter value passed to
    `.buffer()` directly.

    Accuracy note: Shapely's buffer() is isotropic (one radius applies
    equally in every direction in degree-space), but a degree of
    longitude and a degree of latitude are not equal distances in
    meters away from the equator. This function uses the
    latitude-direction conversion (`meters_to_degrees_latitude`, exact
    under this approximation) for the buffer radius, which means the
    resulting buffer is exact north-south but under-buffers east-west
    by a factor of cos(latitude) -- about 5% at Nan province's ~19N
    latitude. This is an accepted, documented trade-off for
    district-scale FireWatch zones; do not reuse this approximation for
    a much larger area or a much higher latitude.
    """
    if not math.isfinite(buffer_meter) or buffer_meter <= 0:
        raise DistanceUtilError("buffer_meter must be a finite number greater than zero")
    if line.geom_type not in ("LineString", "MultiLineString"):
        raise DistanceUtilError("line must be a LineString or MultiLineString")

    degrees_buffer = meters_to_degrees_latitude(buffer_meter)
    return line.buffer(degrees_buffer)
