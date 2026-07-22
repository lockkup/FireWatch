import pytest

from app.models.monitoring_area import MonitoringArea
from app.services.geometry_service import (
    AmbiguousMonitoringAreaError,
    BoundaryGeometryError,
    BoundaryNotConfiguredError,
    PreparedGeometryCache,
    build_point,
    resolve_monitoring_area_for_point,
    validate_and_canonicalize_boundary,
)

# ---- Synthetic, fictional boundary fixtures only -- arbitrary
# round-number rectangles, not a real administrative boundary.


def _square_with_hole() -> dict:
    return {
        "type": "Polygon",
        "coordinates": [
            [[0.0, 0.0], [10.0, 0.0], [10.0, 10.0], [0.0, 10.0], [0.0, 0.0]],
            [[4.0, 4.0], [6.0, 4.0], [6.0, 6.0], [4.0, 6.0], [4.0, 4.0]],
        ],
    }


def _far_away_square() -> dict:
    return {
        "type": "Polygon",
        "coordinates": [
            [[50.0, 50.0], [60.0, 50.0], [60.0, 60.0], [50.0, 60.0], [50.0, 50.0]]
        ],
    }


def _overlapping_square() -> dict:
    # Deliberately overlaps _square_with_hole()'s outer ring so a point
    # inside the overlap matches two monitoring areas at once.
    return {
        "type": "Polygon",
        "coordinates": [
            [[5.0, 5.0], [15.0, 5.0], [15.0, 15.0], [5.0, 15.0], [5.0, 5.0]]
        ],
    }


def _area(monitoring_area_id: int, geojson: dict, *, is_active: bool = True) -> MonitoringArea:
    validated = validate_and_canonicalize_boundary(geojson)
    return MonitoringArea(
        monitoring_area_id=monitoring_area_id,
        area_code=f"AREA-{monitoring_area_id}",
        area_name="Synthetic Area",
        province_name="Synthetic Province",
        district_name="Synthetic District",
        boundary_geojson=validated.canonical_geojson,
        boundary_source="synthetic-fixture",
        boundary_version=validated.boundary_version,
        buffer_meter=0,
        is_active=is_active,
    )


# ---- coordinate ordering ----------------------------------------------------


def test_build_point_never_reverses_longitude_and_latitude():
    point = build_point(100.25, 19.75)
    assert point.x == 100.25  # x is longitude
    assert point.y == 19.75  # y is latitude


def test_build_point_rejects_non_finite_values():
    with pytest.raises(BoundaryGeometryError):
        build_point(float("nan"), 19.0)
    with pytest.raises(BoundaryGeometryError):
        build_point(100.0, float("inf"))


def test_build_point_rejects_out_of_range_values():
    with pytest.raises(BoundaryGeometryError):
        build_point(200.0, 19.0)
    with pytest.raises(BoundaryGeometryError):
        build_point(100.0, 95.0)


# ---- containment semantics (covers, not contains) ---------------------------


def test_point_inside_polygon_is_within_scope():
    area = _area(1, _square_with_hole())
    cache = PreparedGeometryCache()
    result = resolve_monitoring_area_for_point(
        longitude=1.0, latitude=1.0, monitoring_areas=[area], cache=cache
    )
    assert result.is_within_monitoring_scope is True
    assert result.monitoring_area_id == 1
    assert result.boundary_version == area.boundary_version


def test_point_exactly_on_outer_boundary_is_within_scope():
    area = _area(1, _square_with_hole())
    cache = PreparedGeometryCache()
    result = resolve_monitoring_area_for_point(
        longitude=0.0, latitude=5.0, monitoring_areas=[area], cache=cache
    )
    assert result.is_within_monitoring_scope is True


def test_point_inside_hole_is_outside_scope():
    area = _area(1, _square_with_hole())
    cache = PreparedGeometryCache()
    result = resolve_monitoring_area_for_point(
        longitude=5.0, latitude=5.0, monitoring_areas=[area], cache=cache
    )
    assert result.is_within_monitoring_scope is False
    assert result.monitoring_area_id is None


def test_point_exactly_on_hole_boundary_is_within_scope_per_covers_semantics():
    area = _area(1, _square_with_hole())
    cache = PreparedGeometryCache()
    result = resolve_monitoring_area_for_point(
        longitude=4.0, latitude=5.0, monitoring_areas=[area], cache=cache
    )
    assert result.is_within_monitoring_scope is True


def test_point_outside_polygon_is_outside_scope():
    area = _area(1, _square_with_hole())
    cache = PreparedGeometryCache()
    result = resolve_monitoring_area_for_point(
        longitude=80.0, latitude=80.0, monitoring_areas=[area], cache=cache
    )
    assert result.is_within_monitoring_scope is False
    assert result.monitoring_area_id is None
    assert result.boundary_version is None


# ---- monitoring-area resolution ---------------------------------------------


def test_resolution_with_zero_matching_areas():
    area = _area(1, _far_away_square())
    cache = PreparedGeometryCache()
    result = resolve_monitoring_area_for_point(
        longitude=1.0, latitude=1.0, monitoring_areas=[area], cache=cache
    )
    assert result.is_within_monitoring_scope is False
    assert result.monitoring_area_id is None


def test_resolution_with_exactly_one_matching_area():
    matching = _area(1, _square_with_hole())
    non_matching = _area(2, _far_away_square())
    cache = PreparedGeometryCache()
    result = resolve_monitoring_area_for_point(
        longitude=1.0, latitude=1.0, monitoring_areas=[non_matching, matching], cache=cache
    )
    assert result.is_within_monitoring_scope is True
    assert result.monitoring_area_id == 1


def test_resolution_raises_on_multiple_matching_areas():
    first = _area(1, _square_with_hole())
    second = _area(2, _overlapping_square())
    cache = PreparedGeometryCache()

    with pytest.raises(AmbiguousMonitoringAreaError) as exc_info:
        resolve_monitoring_area_for_point(
            longitude=7.0, latitude=7.0, monitoring_areas=[first, second], cache=cache
        )
    assert set(exc_info.value.monitoring_area_ids) == {1, 2}


def test_resolution_never_silently_picks_the_first_match():
    # Guards the AmbiguousMonitoringAreaError contract itself: even
    # though `first` is listed before `second`, an ambiguous point must
    # raise rather than quietly resolving to monitoring_area_id 1.
    first = _area(1, _square_with_hole())
    second = _area(2, _overlapping_square())
    cache = PreparedGeometryCache()

    with pytest.raises(AmbiguousMonitoringAreaError):
        resolve_monitoring_area_for_point(
            longitude=7.0, latitude=7.0, monitoring_areas=[first, second], cache=cache
        )


def test_resolution_uses_whatever_order_the_caller_supplies():
    # resolve_monitoring_area_for_point trusts the caller for ordering
    # (MonitoringAreaRepository.list_active_with_boundary is the
    # deterministic, primary-key-ordered source in production) -- given
    # a single match, the result is independent of list position.
    matching = _area(1, _square_with_hole())
    non_matching = _area(2, _far_away_square())
    cache = PreparedGeometryCache()

    result_a = resolve_monitoring_area_for_point(
        longitude=1.0, latitude=1.0, monitoring_areas=[matching, non_matching], cache=cache
    )
    result_b = resolve_monitoring_area_for_point(
        longitude=1.0, latitude=1.0, monitoring_areas=[non_matching, matching], cache=cache
    )
    assert result_a == result_b


def test_build_prepared_geometry_raises_when_boundary_not_configured():
    from app.services.geometry_service import build_prepared_geometry_for_area

    area = MonitoringArea(
        monitoring_area_id=1,
        area_code="AREA-1",
        area_name="Synthetic Area",
        province_name="Synthetic Province",
        district_name="Synthetic District",
        boundary_geojson=None,
        boundary_source=None,
        boundary_version=None,
        buffer_meter=0,
        is_active=True,
    )
    cache = PreparedGeometryCache()
    with pytest.raises(BoundaryNotConfiguredError):
        build_prepared_geometry_for_area(area, cache)
