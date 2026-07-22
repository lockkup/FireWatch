import math

import pytest
from shapely.geometry import LineString, Point, Polygon

from app.utils.distance_utils import (
    DistanceUtilError,
    build_metric_circle_polygon,
    build_metric_line_buffer_polygon,
    meters_per_degree_longitude,
    meters_to_degrees_latitude,
    meters_to_degrees_longitude,
)

_METERS_PER_DEGREE_LATITUDE = 111_320.0


# ---- known synthetic distances --------------------------------------------


def test_meters_to_degrees_latitude_at_known_distance():
    assert meters_to_degrees_latitude(_METERS_PER_DEGREE_LATITUDE) == pytest.approx(1.0)
    assert meters_to_degrees_latitude(_METERS_PER_DEGREE_LATITUDE / 2) == pytest.approx(0.5)


def test_meters_to_degrees_longitude_at_equator_matches_latitude_conversion():
    # cos(0) == 1, so at the equator longitude and latitude degrees
    # represent the same real-world distance.
    assert meters_to_degrees_longitude(_METERS_PER_DEGREE_LATITUDE, 0.0) == pytest.approx(1.0)


def test_meters_to_degrees_longitude_shrinks_away_from_equator():
    degrees_at_equator = meters_to_degrees_longitude(1000.0, 0.0)
    degrees_at_60 = meters_to_degrees_longitude(1000.0, 60.0)
    # cos(60) == 0.5 -- the same meter distance spans twice as many
    # degrees of longitude at 60N as at the equator.
    assert degrees_at_60 == pytest.approx(degrees_at_equator * 2, rel=1e-6)


def test_meters_per_degree_longitude_known_values():
    assert meters_per_degree_longitude(0.0) == pytest.approx(_METERS_PER_DEGREE_LATITUDE)
    assert meters_per_degree_longitude(60.0) == pytest.approx(
        _METERS_PER_DEGREE_LATITUDE * 0.5, rel=1e-6
    )


def test_meters_to_degrees_rejects_non_positive_distance():
    with pytest.raises(DistanceUtilError):
        meters_to_degrees_latitude(0)
    with pytest.raises(DistanceUtilError):
        meters_to_degrees_latitude(-100)


def test_meters_per_degree_longitude_rejects_out_of_range_latitude():
    with pytest.raises(DistanceUtilError):
        meters_per_degree_longitude(91.0)
    with pytest.raises(DistanceUtilError):
        meters_per_degree_longitude(float("nan"))


# ---- circle polygon construction -------------------------------------------


def test_circle_polygon_is_valid_polygon():
    circle = build_metric_circle_polygon(longitude=100.5, latitude=19.0, radius_meter=1000)
    assert isinstance(circle, Polygon)
    assert circle.is_valid
    assert not circle.is_empty


def test_circle_polygon_bounds_match_expected_degree_radius():
    longitude, latitude, radius_meter = 100.5, 19.0, 1000.0
    circle = build_metric_circle_polygon(longitude=longitude, latitude=latitude, radius_meter=radius_meter)

    expected_degrees_lat = meters_to_degrees_latitude(radius_meter)
    expected_degrees_lon = meters_to_degrees_longitude(radius_meter, latitude)

    minx, miny, maxx, maxy = circle.bounds
    assert (maxy - miny) / 2 == pytest.approx(expected_degrees_lat, rel=1e-6)
    assert (maxx - minx) / 2 == pytest.approx(expected_degrees_lon, rel=1e-6)


def test_circle_polygon_center_is_inside():
    circle = build_metric_circle_polygon(longitude=100.5, latitude=19.0, radius_meter=1000)
    assert circle.covers(Point(100.5, 19.0))


def test_circle_polygon_far_point_is_outside():
    circle = build_metric_circle_polygon(longitude=100.5, latitude=19.0, radius_meter=1000)
    assert not circle.covers(Point(110.0, 30.0))


def test_circle_polygon_is_deterministic():
    first = build_metric_circle_polygon(longitude=100.5, latitude=19.0, radius_meter=1000)
    second = build_metric_circle_polygon(longitude=100.5, latitude=19.0, radius_meter=1000)
    assert list(first.exterior.coords) == list(second.exterior.coords)


def test_circle_polygon_rejects_non_positive_radius():
    with pytest.raises(DistanceUtilError):
        build_metric_circle_polygon(longitude=100.0, latitude=19.0, radius_meter=0)
    with pytest.raises(DistanceUtilError):
        build_metric_circle_polygon(longitude=100.0, latitude=19.0, radius_meter=-5)


def test_circle_polygon_rejects_non_finite_radius():
    with pytest.raises(DistanceUtilError):
        build_metric_circle_polygon(longitude=100.0, latitude=19.0, radius_meter=float("nan"))
    with pytest.raises(DistanceUtilError):
        build_metric_circle_polygon(longitude=100.0, latitude=19.0, radius_meter=float("inf"))


def test_circle_polygon_rejects_too_few_points():
    with pytest.raises(DistanceUtilError):
        build_metric_circle_polygon(longitude=100.0, latitude=19.0, radius_meter=1000, num_points=4)


# ---- line buffer polygon construction --------------------------------------


def test_line_buffer_is_valid_polygon():
    line = LineString([(100.0, 19.0), (100.1, 19.0)])
    buffered = build_metric_line_buffer_polygon(line, buffer_meter=500, latitude=19.0)
    assert buffered.is_valid
    assert not buffered.is_empty


def test_line_buffer_covers_the_original_line():
    line = LineString([(100.0, 19.0), (100.1, 19.0)])
    buffered = build_metric_line_buffer_polygon(line, buffer_meter=500, latitude=19.0)
    assert buffered.covers(line)


def test_line_buffer_covers_a_point_near_the_line():
    line = LineString([(100.0, 19.0), (100.1, 19.0)])
    buffered = build_metric_line_buffer_polygon(line, buffer_meter=500, latitude=19.0)
    # A small offset north of the line's midpoint, well inside 500m.
    near_point = Point(100.05, 19.0 + meters_to_degrees_latitude(100))
    assert buffered.covers(near_point)


def test_line_buffer_excludes_a_far_point():
    line = LineString([(100.0, 19.0), (100.1, 19.0)])
    buffered = build_metric_line_buffer_polygon(line, buffer_meter=500, latitude=19.0)
    far_point = Point(100.05, 19.0 + meters_to_degrees_latitude(50_000))
    assert not buffered.covers(far_point)


def test_line_buffer_rejects_non_line_geometry():
    with pytest.raises(DistanceUtilError):
        build_metric_line_buffer_polygon(Point(100.0, 19.0), buffer_meter=500, latitude=19.0)


def test_line_buffer_rejects_non_positive_buffer():
    line = LineString([(100.0, 19.0), (100.1, 19.0)])
    with pytest.raises(DistanceUtilError):
        build_metric_line_buffer_polygon(line, buffer_meter=0, latitude=19.0)
    with pytest.raises(DistanceUtilError):
        build_metric_line_buffer_polygon(line, buffer_meter=-10, latitude=19.0)


def test_line_buffer_never_calls_shapely_buffer_with_a_raw_meter_value():
    # The buffer distance passed to Shapely's .buffer() must already be
    # in degrees -- verified by confirming the resulting polygon's
    # extent is on the order of degrees (a few hundredths), not meters
    # (which would be many orders of magnitude larger/degenerate if
    # buffer_meter=500 were passed to .buffer() directly as degrees).
    line = LineString([(100.0, 19.0), (100.1, 19.0)])
    buffered = build_metric_line_buffer_polygon(line, buffer_meter=500, latitude=19.0)
    minx, miny, maxx, maxy = buffered.bounds
    assert (maxy - miny) < 1.0  # a 500m buffer must span well under 1 degree
    assert (maxx - minx) < 1.0


def test_no_strtree_usage_in_distance_utils():
    from pathlib import Path

    source = (
        Path(__file__).resolve().parent.parent / "app" / "utils" / "distance_utils.py"
    ).read_text(encoding="utf-8")
    assert "STRtree" not in source
