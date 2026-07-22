import copy

import pytest

from app.services.geometry_service import (
    BoundaryCrsError,
    BoundaryGeoJsonError,
    BoundaryGeometryError,
    compute_boundary_version,
    parse_geojson_text,
    validate_and_canonicalize_boundary,
)

# ---- Synthetic, fictional boundary fixtures only. None of these
# represent a real, verified administrative boundary -- they are
# arbitrary round-number rectangles used purely to exercise validation
# and canonicalization logic.


def _square_polygon() -> dict:
    return {
        "type": "Polygon",
        "coordinates": [
            [[100.0, 19.0], [100.2, 19.0], [100.2, 19.2], [100.0, 19.2], [100.0, 19.0]]
        ],
    }


def _square_polygon_reversed_ring() -> dict:
    # Same square, opposite ring winding order and a different starting
    # vertex -- geometrically identical.
    return {
        "type": "Polygon",
        "coordinates": [
            [[100.0, 19.2], [100.2, 19.2], [100.2, 19.0], [100.0, 19.0], [100.0, 19.2]]
        ],
    }


def _square_polygon_with_hole() -> dict:
    return {
        "type": "Polygon",
        "coordinates": [
            [[100.0, 19.0], [100.2, 19.0], [100.2, 19.2], [100.0, 19.2], [100.0, 19.0]],
            [[100.08, 19.08], [100.12, 19.08], [100.12, 19.12], [100.08, 19.12], [100.08, 19.08]],
        ],
    }


def _multipolygon() -> dict:
    return {
        "type": "MultiPolygon",
        "coordinates": [
            [[[100.0, 19.0], [100.1, 19.0], [100.1, 19.1], [100.0, 19.1], [100.0, 19.0]]],
            [[[101.0, 20.0], [101.1, 20.0], [101.1, 20.1], [101.0, 20.1], [101.0, 20.0]]],
        ],
    }


def _multipolygon_reordered_components() -> dict:
    original = _multipolygon()
    return {"type": "MultiPolygon", "coordinates": list(reversed(original["coordinates"]))}


def _self_intersecting_polygon() -> dict:
    # A bowtie -- the ring crosses itself, which GEOS reports as invalid.
    return {
        "type": "Polygon",
        "coordinates": [[[100.0, 19.0], [100.2, 19.2], [100.2, 19.0], [100.0, 19.2], [100.0, 19.0]]],
    }


# ---- accepted shapes ------------------------------------------------------


def test_polygon_is_valid():
    result = validate_and_canonicalize_boundary(_square_polygon())
    assert result.canonical_geojson["type"] == "Polygon"


def test_multipolygon_is_valid():
    result = validate_and_canonicalize_boundary(_multipolygon())
    assert result.canonical_geojson["type"] == "MultiPolygon"


def test_feature_wrapping_polygon_is_valid():
    feature = {"type": "Feature", "properties": {"name": "ignored"}, "geometry": _square_polygon()}
    result = validate_and_canonicalize_boundary(feature)
    assert result.canonical_geojson["type"] == "Polygon"


def test_feature_collection_with_single_usable_feature_is_valid():
    collection = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "properties": {}, "geometry": _square_polygon()},
        ],
    }
    result = validate_and_canonicalize_boundary(collection)
    assert result.canonical_geojson["type"] == "Polygon"


# ---- rejected shapes -------------------------------------------------------


@pytest.mark.parametrize(
    "geometry_type,coordinates",
    [
        ("Point", [100.0, 19.0]),
        ("MultiPoint", [[100.0, 19.0], [100.1, 19.1]]),
        ("LineString", [[100.0, 19.0], [100.1, 19.1]]),
        ("MultiLineString", [[[100.0, 19.0], [100.1, 19.1]]]),
    ],
)
def test_unsupported_geometry_type_rejected(geometry_type, coordinates):
    with pytest.raises(BoundaryGeoJsonError):
        validate_and_canonicalize_boundary({"type": geometry_type, "coordinates": coordinates})


def test_geometry_collection_rejected():
    with pytest.raises(BoundaryGeoJsonError):
        validate_and_canonicalize_boundary(
            {"type": "GeometryCollection", "geometries": [_square_polygon()]}
        )


def test_empty_feature_collection_rejected():
    with pytest.raises(BoundaryGeoJsonError):
        validate_and_canonicalize_boundary({"type": "FeatureCollection", "features": []})


def test_feature_collection_with_multiple_boundary_features_rejected():
    collection = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "properties": {}, "geometry": _square_polygon()},
            {"type": "Feature", "properties": {}, "geometry": _multipolygon()},
        ],
    }
    with pytest.raises(BoundaryGeoJsonError):
        validate_and_canonicalize_boundary(collection)


def test_feature_with_null_geometry_rejected():
    with pytest.raises(BoundaryGeoJsonError):
        validate_and_canonicalize_boundary({"type": "Feature", "properties": {}, "geometry": None})


def test_empty_polygon_geometry_rejected():
    with pytest.raises(BoundaryGeometryError):
        validate_and_canonicalize_boundary({"type": "Polygon", "coordinates": []})


def test_self_intersecting_polygon_rejected():
    with pytest.raises(BoundaryGeometryError):
        validate_and_canonicalize_boundary(_self_intersecting_polygon())


def test_nan_coordinate_rejected():
    polygon = _square_polygon()
    polygon["coordinates"][0][0] = [float("nan"), 19.0]
    with pytest.raises(BoundaryGeometryError):
        validate_and_canonicalize_boundary(polygon)


def test_infinity_coordinate_rejected():
    polygon = _square_polygon()
    polygon["coordinates"][0][0] = [float("inf"), 19.0]
    with pytest.raises(BoundaryGeometryError):
        validate_and_canonicalize_boundary(polygon)


@pytest.mark.parametrize("longitude", [-180.1, 180.1, 361.0])
def test_longitude_out_of_range_rejected(longitude):
    polygon = _square_polygon()
    polygon["coordinates"][0][0] = [longitude, 19.0]
    with pytest.raises(BoundaryGeometryError):
        validate_and_canonicalize_boundary(polygon)


@pytest.mark.parametrize("latitude", [-90.1, 90.1, 181.0])
def test_latitude_out_of_range_rejected(latitude):
    polygon = _square_polygon()
    polygon["coordinates"][0][0] = [100.0, latitude]
    with pytest.raises(BoundaryGeometryError):
        validate_and_canonicalize_boundary(polygon)


def test_invalid_json_rejected():
    with pytest.raises(BoundaryGeoJsonError):
        parse_geojson_text("{not valid json")


def test_non_object_json_rejected():
    with pytest.raises(BoundaryGeoJsonError):
        parse_geojson_text("[1, 2, 3]")


# ---- CRS policy -------------------------------------------------------------


def test_missing_crs_member_is_accepted_as_implicit_wgs84():
    # RFC 7946 GeoJSON has no `crs` member and is always WGS84 lon/lat by
    # default -- this must not be rejected.
    result = validate_and_canonicalize_boundary(_square_polygon())
    assert result.boundary_version


@pytest.mark.parametrize(
    "crs_name",
    [
        "urn:ogc:def:crs:OGC:1.3:CRS84",
        "EPSG:4326",
        "urn:ogc:def:crs:EPSG::4326",
        "http://www.opengis.net/def/crs/OGC/1.3/CRS84",
    ],
)
def test_legacy_crs_member_identifying_epsg_4326_is_accepted(crs_name):
    polygon = _square_polygon()
    polygon["crs"] = {"type": "name", "properties": {"name": crs_name}}
    result = validate_and_canonicalize_boundary(polygon)
    assert result.boundary_version


def test_crs_other_than_epsg_4326_rejected():
    polygon = _square_polygon()
    polygon["crs"] = {"type": "name", "properties": {"name": "EPSG:3857"}}
    with pytest.raises(BoundaryCrsError):
        validate_and_canonicalize_boundary(polygon)


def test_ambiguous_legacy_crs_link_form_rejected():
    # The deprecated "link" CRS form never unambiguously identifies a
    # CRS by name -- must be rejected regardless of its href.
    polygon = _square_polygon()
    polygon["crs"] = {"type": "link", "properties": {"href": "http://example.com/crs.json"}}
    with pytest.raises(BoundaryCrsError):
        validate_and_canonicalize_boundary(polygon)


def test_crs_member_missing_name_rejected():
    polygon = _square_polygon()
    polygon["crs"] = {"type": "name", "properties": {}}
    with pytest.raises(BoundaryCrsError):
        validate_and_canonicalize_boundary(polygon)


# ---- canonicalization and boundary_version ---------------------------------


def test_canonicalization_is_deterministic_across_ring_orientation():
    result_a = validate_and_canonicalize_boundary(_square_polygon())
    result_b = validate_and_canonicalize_boundary(_square_polygon_reversed_ring())
    assert result_a.canonical_geojson == result_b.canonical_geojson
    assert result_a.boundary_version == result_b.boundary_version


def test_canonicalization_is_deterministic_across_multipolygon_component_order():
    result_a = validate_and_canonicalize_boundary(_multipolygon())
    result_b = validate_and_canonicalize_boundary(_multipolygon_reordered_components())
    assert result_a.boundary_version == result_b.boundary_version


def test_canonicalization_ignores_feature_properties_and_wrapper():
    bare_result = validate_and_canonicalize_boundary(_square_polygon())
    feature_result = validate_and_canonicalize_boundary(
        {
            "type": "Feature",
            "properties": {"name": "some district", "unrelated": 123},
            "geometry": _square_polygon(),
        }
    )
    assert bare_result.canonical_geojson == feature_result.canonical_geojson
    assert "properties" not in feature_result.canonical_geojson
    assert "type" in feature_result.canonical_geojson
    assert feature_result.canonical_geojson["type"] != "Feature"


def test_changed_geometry_changes_boundary_version():
    original = validate_and_canonicalize_boundary(_square_polygon())
    changed_polygon = _square_polygon()
    changed_polygon["coordinates"][0][2] = [100.3, 19.3]  # move one vertex
    changed = validate_and_canonicalize_boundary(changed_polygon)
    assert original.boundary_version != changed.boundary_version


def test_boundary_version_is_64_character_lowercase_hex():
    result = validate_and_canonicalize_boundary(_square_polygon())
    version = result.boundary_version
    assert len(version) == 64
    assert version == version.lower()
    assert all(char in "0123456789abcdef" for char in version)


def test_compute_boundary_version_ignores_whitespace_and_key_order():
    canonical_a = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}
    canonical_b = {"coordinates": copy.deepcopy(canonical_a["coordinates"]), "type": "Polygon"}
    assert compute_boundary_version(canonical_a) == compute_boundary_version(canonical_b)


def test_boundary_geojson_stored_as_object_not_double_encoded_string():
    result = validate_and_canonicalize_boundary(_square_polygon())
    assert isinstance(result.canonical_geojson, dict)
