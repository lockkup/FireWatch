import pytest
from shapely.geometry import Point

from app.models.monitoring_zone import MonitoringZone
from app.services.geometry_service import PreparedGeometryCache
from app.services.zone_classification_service import (
    AmbiguousMonitoringZoneError,
    UnsupportedZoneTypeError,
    ZoneGeometryError,
    classify_point,
    compute_zone_geometry_version,
    get_prepared_zone_geometry,
    validate_and_canonicalize_zone_geometry,
)

# ---- Synthetic, fictional fixtures only -- arbitrary round-number
# shapes, not real administrative/zone data.

_SQUARE_WITH_HOLE = {
    "type": "Polygon",
    "coordinates": [
        [[0.0, 0.0], [10.0, 0.0], [10.0, 10.0], [0.0, 10.0], [0.0, 0.0]],
        [[4.0, 4.0], [6.0, 4.0], [6.0, 6.0], [4.0, 6.0], [4.0, 4.0]],
    ],
}
_LINE_GEOJSON = {"type": "LineString", "coordinates": [[100.0, 19.0], [100.1, 19.0]]}


def _make_zone(**overrides) -> MonitoringZone:
    # radius_meter/buffer_meter are read (not popped) -- they are real
    # MonitoringZone columns, so they must remain in `overrides` to be
    # applied to the constructed zone below, in addition to being fed
    # into validation here.
    validated = validate_and_canonicalize_zone_geometry(
        geometry_type=overrides.pop("geometry_type", "polygon"),
        geojson=overrides.pop("geojson", _SQUARE_WITH_HOLE),
        center_latitude=overrides.pop("center_latitude", None),
        center_longitude=overrides.pop("center_longitude", None),
        radius_meter=overrides.get("radius_meter"),
        buffer_meter=overrides.get("buffer_meter"),
    )
    defaults = dict(
        zone_id=1,
        monitoring_area_id=1,
        area_type_id=1,
        zone_name="Zone",
        geometry_type=validated.geometry_type,
        geometry_geojson=validated.canonical_geojson,
        geometry_version=validated.geometry_version,
        center_latitude=validated.center_latitude,
        center_longitude=validated.center_longitude,
        radius_meter=None,
        buffer_meter=None,
        risk_score_adjustment=0,
        priority=0,
        is_active=True,
    )
    defaults.update(overrides)
    return MonitoringZone(**defaults)


# ---- geometry validation / geometry_type dispatch --------------------------


def test_polygon_geometry_validated_and_canonicalized():
    validated = validate_and_canonicalize_zone_geometry(geometry_type="polygon", geojson=_SQUARE_WITH_HOLE)
    assert validated.geometry_type == "polygon"
    assert len(validated.geometry_version) == 64


def test_circle_geometry_validated():
    validated = validate_and_canonicalize_zone_geometry(
        geometry_type="circle", center_latitude=19.0, center_longitude=100.0, radius_meter=500
    )
    assert validated.canonical_geojson["type"] == "Point"
    assert validated.center_latitude == 19.0
    assert validated.center_longitude == 100.0


def test_line_geometry_validated():
    validated = validate_and_canonicalize_zone_geometry(
        geometry_type="line", geojson=_LINE_GEOJSON, buffer_meter=200
    )
    assert validated.canonical_geojson["type"] == "LineString"


def test_point_zone_type_rejected():
    with pytest.raises(UnsupportedZoneTypeError):
        validate_and_canonicalize_zone_geometry(
            geometry_type="point", center_latitude=19.0, center_longitude=100.0
        )


def test_circle_without_radius_rejected():
    with pytest.raises(ZoneGeometryError):
        validate_and_canonicalize_zone_geometry(
            geometry_type="circle", center_latitude=19.0, center_longitude=100.0
        )


def test_line_without_buffer_rejected():
    with pytest.raises(ZoneGeometryError):
        validate_and_canonicalize_zone_geometry(geometry_type="line", geojson=_LINE_GEOJSON)


def test_invalid_polygon_geometry_rejected_via_zone_geometry_error():
    self_intersecting = {
        "type": "Polygon",
        "coordinates": [[[0.0, 0.0], [10.0, 10.0], [10.0, 0.0], [0.0, 10.0], [0.0, 0.0]]],
    }
    with pytest.raises(ZoneGeometryError):
        validate_and_canonicalize_zone_geometry(geometry_type="polygon", geojson=self_intersecting)


def test_nan_coordinate_rejected():
    polygon = {
        "type": "Polygon",
        "coordinates": [[[float("nan"), 0.0], [10.0, 0.0], [10.0, 10.0], [0.0, 0.0]]],
    }
    with pytest.raises(ZoneGeometryError):
        validate_and_canonicalize_zone_geometry(geometry_type="polygon", geojson=polygon)


# ---- geometry_version determinism/change-sensitivity -----------------------


def test_geometry_version_is_deterministic():
    first = validate_and_canonicalize_zone_geometry(
        geometry_type="circle", center_latitude=19.0, center_longitude=100.0, radius_meter=500
    )
    second = validate_and_canonicalize_zone_geometry(
        geometry_type="circle", center_latitude=19.0, center_longitude=100.0, radius_meter=500
    )
    assert first.geometry_version == second.geometry_version


def test_geometry_version_changes_with_radius():
    first = validate_and_canonicalize_zone_geometry(
        geometry_type="circle", center_latitude=19.0, center_longitude=100.0, radius_meter=500
    )
    second = validate_and_canonicalize_zone_geometry(
        geometry_type="circle", center_latitude=19.0, center_longitude=100.0, radius_meter=600
    )
    assert first.geometry_version != second.geometry_version


def test_geometry_version_changes_with_buffer():
    first = validate_and_canonicalize_zone_geometry(
        geometry_type="line", geojson=_LINE_GEOJSON, buffer_meter=200
    )
    second = validate_and_canonicalize_zone_geometry(
        geometry_type="line", geojson=_LINE_GEOJSON, buffer_meter=300
    )
    assert first.geometry_version != second.geometry_version


def test_geometry_version_changes_with_geometry():
    first = validate_and_canonicalize_zone_geometry(geometry_type="polygon", geojson=_SQUARE_WITH_HOLE)
    changed = {
        "type": "Polygon",
        "coordinates": [[[0.0, 0.0], [11.0, 0.0], [11.0, 11.0], [0.0, 11.0], [0.0, 0.0]]],
    }
    second = validate_and_canonicalize_zone_geometry(geometry_type="polygon", geojson=changed)
    assert first.geometry_version != second.geometry_version


def test_compute_zone_geometry_version_stable_across_numeric_types():
    canonical = {"type": "Point", "coordinates": [100.0, 19.0]}
    version_float = compute_zone_geometry_version(
        geometry_type="circle", canonical_geojson=canonical, radius_meter=500.0, buffer_meter=None
    )
    version_int = compute_zone_geometry_version(
        geometry_type="circle", canonical_geojson=canonical, radius_meter=500, buffer_meter=None
    )
    assert version_float == version_int


# ---- polygon containment (reused Phase 2.6 semantics, unweakened) ----------


def test_polygon_interior_is_matched():
    zone = _make_zone(zone_id=1)
    cache = PreparedGeometryCache()
    result = classify_point(longitude=1.0, latitude=1.0, monitoring_area_id=1, zones=[zone], cache=cache)
    assert result.matched is True
    assert result.zone_id == 1


def test_polygon_outer_boundary_is_matched():
    zone = _make_zone(zone_id=1)
    cache = PreparedGeometryCache()
    result = classify_point(longitude=0.0, latitude=5.0, monitoring_area_id=1, zones=[zone], cache=cache)
    assert result.matched is True


def test_polygon_hole_interior_is_not_matched():
    zone = _make_zone(zone_id=1)
    cache = PreparedGeometryCache()
    result = classify_point(longitude=5.0, latitude=5.0, monitoring_area_id=1, zones=[zone], cache=cache)
    assert result.matched is False


def test_polygon_hole_boundary_is_matched_per_covers_semantics():
    zone = _make_zone(zone_id=1)
    cache = PreparedGeometryCache()
    result = classify_point(longitude=4.0, latitude=5.0, monitoring_area_id=1, zones=[zone], cache=cache)
    assert result.matched is True


def test_polygon_outside_is_not_matched():
    zone = _make_zone(zone_id=1)
    cache = PreparedGeometryCache()
    result = classify_point(longitude=80.0, latitude=80.0, monitoring_area_id=1, zones=[zone], cache=cache)
    assert result.matched is False


# ---- circle containment ------------------------------------------------


def test_circle_interior_is_matched():
    zone = _make_zone(
        zone_id=2, geometry_type="circle", center_latitude=19.0, center_longitude=100.0, radius_meter=1000
    )
    cache = PreparedGeometryCache()
    result = classify_point(
        longitude=100.0, latitude=19.0, monitoring_area_id=1, zones=[zone], cache=cache
    )
    assert result.matched is True
    assert result.zone_id == 2


def test_circle_boundary_vertex_is_matched():
    zone = _make_zone(
        zone_id=2, geometry_type="circle", center_latitude=19.0, center_longitude=100.0, radius_meter=1000
    )
    cache = PreparedGeometryCache()
    prepared = get_prepared_zone_geometry(zone, cache)
    boundary_vertex = list(prepared.context.exterior.coords)[0]
    result = classify_point(
        longitude=boundary_vertex[0],
        latitude=boundary_vertex[1],
        monitoring_area_id=1,
        zones=[zone],
        cache=cache,
    )
    assert result.matched is True


def test_circle_far_point_is_not_matched():
    zone = _make_zone(
        zone_id=2, geometry_type="circle", center_latitude=19.0, center_longitude=100.0, radius_meter=1000
    )
    cache = PreparedGeometryCache()
    result = classify_point(
        longitude=110.0, latitude=30.0, monitoring_area_id=1, zones=[zone], cache=cache
    )
    assert result.matched is False


# ---- line-buffer containment ------------------------------------------------


def test_line_buffer_interior_is_matched():
    zone = _make_zone(
        zone_id=3, geometry_type="line", geojson=_LINE_GEOJSON, buffer_meter=500
    )
    cache = PreparedGeometryCache()
    result = classify_point(
        longitude=100.05, latitude=19.0, monitoring_area_id=1, zones=[zone], cache=cache
    )
    assert result.matched is True
    assert result.zone_id == 3


def test_line_buffer_boundary_vertex_is_matched():
    zone = _make_zone(
        zone_id=3, geometry_type="line", geojson=_LINE_GEOJSON, buffer_meter=500
    )
    cache = PreparedGeometryCache()
    prepared = get_prepared_zone_geometry(zone, cache)
    boundary_vertex = list(prepared.context.exterior.coords)[0]
    result = classify_point(
        longitude=boundary_vertex[0],
        latitude=boundary_vertex[1],
        monitoring_area_id=1,
        zones=[zone],
        cache=cache,
    )
    assert result.matched is True


def test_line_buffer_far_point_is_not_matched():
    zone = _make_zone(
        zone_id=3, geometry_type="line", geojson=_LINE_GEOJSON, buffer_meter=500
    )
    cache = PreparedGeometryCache()
    result = classify_point(
        longitude=100.05, latitude=25.0, monitoring_area_id=1, zones=[zone], cache=cache
    )
    assert result.matched is False


# ---- resolution rules: inactive, wrong-area, priority, ambiguity -----------


def test_inactive_zone_ignored():
    zone = _make_zone(zone_id=1, is_active=False)
    cache = PreparedGeometryCache()
    result = classify_point(longitude=1.0, latitude=1.0, monitoring_area_id=1, zones=[zone], cache=cache)
    assert result.matched is False


def test_zone_belonging_to_different_monitoring_area_ignored():
    zone = _make_zone(zone_id=1, monitoring_area_id=2)
    cache = PreparedGeometryCache()
    result = classify_point(longitude=1.0, latitude=1.0, monitoring_area_id=1, zones=[zone], cache=cache)
    assert result.matched is False


def test_highest_priority_wins():
    low = _make_zone(zone_id=1, priority=0, risk_score_adjustment=10)
    high = _make_zone(
        zone_id=2,
        geometry_type="circle",
        center_latitude=1.0,
        center_longitude=1.0,
        radius_meter=100_000,
        priority=5,
        risk_score_adjustment=90,
    )
    cache = PreparedGeometryCache()
    result = classify_point(
        longitude=1.0, latitude=1.0, monitoring_area_id=1, zones=[low, high], cache=cache
    )
    assert result.matched is True
    assert result.zone_id == 2
    assert result.risk_score_adjustment == 90


def test_equal_highest_priority_raises_ambiguous_error():
    first = _make_zone(zone_id=1, priority=5)
    second = _make_zone(zone_id=2, priority=5)
    cache = PreparedGeometryCache()
    with pytest.raises(AmbiguousMonitoringZoneError) as exc_info:
        classify_point(longitude=1.0, latitude=1.0, monitoring_area_id=1, zones=[first, second], cache=cache)
    assert set(exc_info.value.zone_ids) == {1, 2}
    assert exc_info.value.priority == 5


def test_ambiguity_never_stacks_risk_adjustment():
    # The exception itself is the proof that adjustments are never
    # summed -- classify_point() never returns a combined value.
    first = _make_zone(zone_id=1, priority=5, risk_score_adjustment=10)
    second = _make_zone(zone_id=2, priority=5, risk_score_adjustment=20)
    cache = PreparedGeometryCache()
    with pytest.raises(AmbiguousMonitoringZoneError):
        classify_point(longitude=1.0, latitude=1.0, monitoring_area_id=1, zones=[first, second], cache=cache)


def test_never_selects_by_zone_id_when_priorities_differ():
    # zone_id=2 has the lower id but higher priority -- it must win,
    # proving selection is by priority, not database order or id.
    lower_id_lower_priority = _make_zone(zone_id=1, priority=0)
    higher_id_higher_priority = _make_zone(
        zone_id=2,
        geometry_type="circle",
        center_latitude=1.0,
        center_longitude=1.0,
        radius_meter=100_000,
        priority=1,
    )
    cache = PreparedGeometryCache()
    result = classify_point(
        longitude=1.0,
        latitude=1.0,
        monitoring_area_id=1,
        zones=[higher_id_higher_priority, lower_id_lower_priority],
        cache=cache,
    )
    assert result.zone_id == 2


def test_risk_score_adjustment_returned_unchanged():
    zone = _make_zone(zone_id=1, risk_score_adjustment=-42)
    cache = PreparedGeometryCache()
    result = classify_point(longitude=1.0, latitude=1.0, monitoring_area_id=1, zones=[zone], cache=cache)
    assert result.risk_score_adjustment == -42


def test_no_match_returns_typed_result_not_exception():
    zone = _make_zone(zone_id=1)
    cache = PreparedGeometryCache()
    result = classify_point(longitude=80.0, latitude=80.0, monitoring_area_id=1, zones=[zone], cache=cache)
    assert result.matched is False
    assert result.zone_id is None
    assert result.area_type_id is None
    assert result.risk_score_adjustment is None
    assert result.priority is None


# ---- no STRtree, no direct degree-space buffering --------------------------


def test_no_strtree_usage_in_zone_classification_service():
    # Checks for actual code usage (import or instantiation) -- not the
    # module's explanation of why a separate cache is used instead of
    # STRtree, which legitimately contains the word.
    from pathlib import Path

    source = (
        Path(__file__).resolve().parent.parent
        / "app"
        / "services"
        / "zone_classification_service.py"
    ).read_text(encoding="utf-8")
    assert "import STRtree" not in source
    assert "shapely.strtree" not in source
    assert "STRtree(" not in source


def test_zone_classification_service_never_calls_shapely_buffer_directly():
    # .buffer( must never appear directly in this module -- all buffer
    # construction is delegated to app/utils/distance_utils.py's
    # build_metric_circle_polygon/build_metric_line_buffer_polygon,
    # which convert meters to degrees first.
    from pathlib import Path

    source = (
        Path(__file__).resolve().parent.parent
        / "app"
        / "services"
        / "zone_classification_service.py"
    ).read_text(encoding="utf-8")
    assert ".buffer(" not in source


def test_zone_classification_uses_separate_cache_from_monitoring_area():
    from app.services.geometry_service import get_prepared_geometry_cache
    from app.services.zone_classification_service import get_zone_prepared_geometry_cache

    assert get_zone_prepared_geometry_cache() is not get_prepared_geometry_cache()


def test_zone_cache_key_does_not_collide_with_monitoring_area_style_ids():
    # A zone_id and an unrelated monitoring_area_id can share the same
    # integer value -- using a separate cache instance (not just a
    # different key shape) makes collision structurally impossible.
    zone_one = _make_zone(zone_id=1, geometry_version="a" * 64)
    zone_one_changed = _make_zone(zone_id=1, geometry_version="b" * 64)
    cache = PreparedGeometryCache()

    prepared_one = get_prepared_zone_geometry(zone_one, cache)
    prepared_two = get_prepared_zone_geometry(zone_one_changed, cache)

    assert prepared_one is not prepared_two
    assert len(cache) == 2
