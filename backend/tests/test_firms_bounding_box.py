import pytest
from pydantic import ValidationError

from app.integrations.firms.models import BoundingBox

# ---- Model tests only: no I/O, no database, no network access anywhere
# in this file.


def test_bounding_box_accepts_valid_coordinates():
    bbox = BoundingBox(west=100.0, south=18.0, east=101.0, north=19.0)

    assert bbox.west == 100.0
    assert bbox.south == 18.0
    assert bbox.east == 101.0
    assert bbox.north == 19.0


def test_bounding_box_to_firms_param_is_west_south_east_north():
    bbox = BoundingBox(west=100.0, south=18.0, east=101.5, north=19.25)

    assert bbox.to_firms_param() == "100.0,18.0,101.5,19.25"


@pytest.mark.parametrize(
    "west,south,east,north",
    [
        (-181, 18, 101, 19),
        (181, 18, 182, 19),
        (100, 18, 181, 19),
        (100, 18, -181, 19),
    ],
)
def test_bounding_box_rejects_longitude_out_of_range(west, south, east, north):
    with pytest.raises(ValidationError):
        BoundingBox(west=west, south=south, east=east, north=north)


@pytest.mark.parametrize(
    "west,south,east,north",
    [
        (100, -91, 101, 19),
        (100, 91, 101, 92),
        (100, 18, 101, -91),
        (100, 18, 101, 91),
    ],
)
def test_bounding_box_rejects_latitude_out_of_range(west, south, east, north):
    with pytest.raises(ValidationError):
        BoundingBox(west=west, south=south, east=east, north=north)


def test_bounding_box_rejects_west_greater_than_east():
    with pytest.raises(ValidationError):
        BoundingBox(west=101.0, south=18.0, east=100.0, north=19.0)


def test_bounding_box_rejects_west_equal_to_east():
    with pytest.raises(ValidationError):
        BoundingBox(west=100.0, south=18.0, east=100.0, north=19.0)


def test_bounding_box_rejects_south_greater_than_north():
    with pytest.raises(ValidationError):
        BoundingBox(west=100.0, south=19.0, east=101.0, north=18.0)


def test_bounding_box_rejects_south_equal_to_north():
    with pytest.raises(ValidationError):
        BoundingBox(west=100.0, south=18.0, east=101.0, north=18.0)


def test_bounding_box_does_not_silently_reorder_invalid_coordinates():
    # west > east must raise, not be swapped into (east, west) order.
    with pytest.raises(ValidationError) as excinfo:
        BoundingBox(west=101.0, south=18.0, east=100.0, north=19.0)

    assert "not reordered" in str(excinfo.value) or "must be less than" in str(excinfo.value)


def test_bounding_box_is_frozen():
    bbox = BoundingBox(west=100.0, south=18.0, east=101.0, north=19.0)

    with pytest.raises(ValidationError):
        bbox.west = 50.0


def test_bounding_box_rejects_extra_fields():
    with pytest.raises(ValidationError):
        BoundingBox(west=100.0, south=18.0, east=101.0, north=19.0, unexpected_field="x")
