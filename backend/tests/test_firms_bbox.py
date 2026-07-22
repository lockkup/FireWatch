import pytest

from app.utils.firms_bbox import BoundingBoxDerivationError, derive_bounding_box

# ---- Synthetic, fictional boundary fixtures only -- arbitrary
# round-number rectangles, not real administrative boundary data.
# No monitoring-zone geometry is used or referenced anywhere here --
# this module only ever consumes monitoring_area.boundary_geojson.

_SQUARE_POLYGON = {
    "type": "Polygon",
    "coordinates": [[[100.0, 19.0], [100.2, 19.0], [100.2, 19.2], [100.0, 19.2], [100.0, 19.0]]],
}


def test_polygon_derives_exact_bounds():
    bbox = derive_bounding_box(_SQUARE_POLYGON)

    assert bbox.west == 100.0
    assert bbox.south == 19.0
    assert bbox.east == 100.2
    assert bbox.north == 19.2


def test_multipolygon_derives_overall_bounds():
    multi = {
        "type": "MultiPolygon",
        "coordinates": [
            [[[100.0, 19.0], [100.1, 19.0], [100.1, 19.1], [100.0, 19.1], [100.0, 19.0]]],
            [[[101.0, 20.0], [101.2, 20.0], [101.2, 20.2], [101.0, 20.2], [101.0, 20.0]]],
        ],
    }

    bbox = derive_bounding_box(multi)

    assert bbox.west == 100.0
    assert bbox.south == 19.0
    assert bbox.east == 101.2
    assert bbox.north == 20.2


def test_longitude_latitude_order_is_preserved():
    # west/east must be longitude (x), south/north must be latitude (y)
    # -- never swapped, regardless of the coordinate values' relative
    # magnitudes.
    asymmetric = {
        "type": "Polygon",
        "coordinates": [[[10.0, 50.0], [12.0, 50.0], [12.0, 51.0], [10.0, 51.0], [10.0, 50.0]]],
    }

    bbox = derive_bounding_box(asymmetric)

    assert bbox.west == 10.0  # longitude values
    assert bbox.east == 12.0
    assert bbox.south == 50.0  # latitude values
    assert bbox.north == 51.0


def test_zero_padding_bounds_match_geometry_exactly():
    bbox = derive_bounding_box(_SQUARE_POLYGON)

    # No buffer/padding applied -- the box's extent equals the
    # geometry's own extent exactly, to the same float precision.
    assert (bbox.east - bbox.west) == pytest.approx(0.2)
    assert (bbox.north - bbox.south) == pytest.approx(0.2)


def test_empty_geometry_rejected():
    with pytest.raises(BoundingBoxDerivationError):
        derive_bounding_box({"type": "Polygon", "coordinates": []})


def test_invalid_self_intersecting_geometry_rejected():
    bowtie = {
        "type": "Polygon",
        "coordinates": [[[0.0, 0.0], [10.0, 10.0], [10.0, 0.0], [0.0, 10.0], [0.0, 0.0]]],
    }
    with pytest.raises(BoundingBoxDerivationError):
        derive_bounding_box(bowtie)


def test_out_of_range_longitude_rejected():
    bad = {
        "type": "Polygon",
        "coordinates": [[[190.0, 19.0], [190.2, 19.0], [190.2, 19.2], [190.0, 19.2], [190.0, 19.0]]],
    }
    with pytest.raises(BoundingBoxDerivationError):
        derive_bounding_box(bad)


def test_out_of_range_latitude_rejected():
    bad = {
        "type": "Polygon",
        "coordinates": [[[100.0, 95.0], [100.2, 95.0], [100.2, 95.2], [100.0, 95.2], [100.0, 95.0]]],
    }
    with pytest.raises(BoundingBoxDerivationError):
        derive_bounding_box(bad)


def test_nan_coordinate_rejected():
    bad = {
        "type": "Polygon",
        "coordinates": [[[float("nan"), 19.0], [100.2, 19.0], [100.2, 19.2], [100.0, 19.0]]],
    }
    with pytest.raises(BoundingBoxDerivationError):
        derive_bounding_box(bad)


def test_unsupported_geometry_type_rejected():
    with pytest.raises(BoundingBoxDerivationError):
        derive_bounding_box({"type": "Point", "coordinates": [100.0, 19.0]})


def test_antimeridian_spanning_geometry_is_rejected_not_wrapped():
    # A polygon authored with raw, unwrapped coordinates straddling
    # +/-180 degrees -- Shapely's .bounds has no notion of antimeridian
    # wraparound, so this produces an implausibly wide box that must be
    # rejected outright, never reordered or wrapped into two boxes.
    wide = {
        "type": "Polygon",
        "coordinates": [[[-179.0, 10.0], [179.0, 10.0], [179.0, 11.0], [-179.0, 11.0], [-179.0, 10.0]]],
    }
    with pytest.raises(BoundingBoxDerivationError):
        derive_bounding_box(wide)


def test_wide_but_legitimate_geometry_under_threshold_is_accepted():
    # A genuinely wide (but not antimeridian-crossing) district-scale
    # box must still be accepted -- only spans exceeding 180 degrees are
    # rejected.
    wide_but_valid = {
        "type": "Polygon",
        "coordinates": [[[-90.0, 10.0], [90.0, 10.0], [90.0, 11.0], [-90.0, 11.0], [-90.0, 10.0]]],
    }
    bbox = derive_bounding_box(wide_but_valid)
    assert bbox.west == -90.0
    assert bbox.east == 90.0


def test_no_monitoring_zone_dependency():
    # This module must never import anything from monitoring_zone
    # concepts (Phase 2.7) -- it only ever consumes monitoring_area
    # boundary GeoJSON. Checks for actual imports/usage, not the
    # module docstring's explanation of why monitoring_zone is
    # deliberately unrelated, which legitimately contains the word.
    from pathlib import Path

    source = (
        Path(__file__).resolve().parent.parent / "app" / "utils" / "firms_bbox.py"
    ).read_text(encoding="utf-8")
    assert "import" not in "\n".join(
        line for line in source.splitlines() if "monitoring_zone" in line.lower()
    )
    assert "MonitoringZone" not in source
