from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.integrations.firms.models import NormalizedSatelliteDetection

# ---- Model tests only: no I/O, no database, no network access anywhere
# in this file.


def _valid_kwargs(**overrides) -> dict:
    defaults = dict(
        provider="NASA_FIRMS",
        source_dataset="VIIRS_NOAA20_NRT",
        latitude=Decimal("19.539"),
        longitude=Decimal("101.101"),
        detected_at_utc=datetime(2026, 1, 5, 0, 5, tzinfo=timezone.utc),
        satellite="N20",
        instrument="VIIRS",
        confidence_raw="n",
        confidence_normalized=None,
        brightness_ti4=Decimal("335.20"),
        brightness_ti5=Decimal("295.10"),
        frp=Decimal("12.40"),
        scan=Decimal("0.39"),
        track=Decimal("0.36"),
        day_night="D",
        provider_version="2.0NRT",
    )
    defaults.update(overrides)
    return defaults


def test_normalized_detection_accepts_valid_data():
    detection = NormalizedSatelliteDetection(**_valid_kwargs())

    assert detection.provider == "NASA_FIRMS"
    assert detection.latitude == Decimal("19.539")
    assert detection.confidence_raw == "n"
    assert detection.confidence_normalized is None


def test_normalized_detection_has_no_database_id_field():
    detection = NormalizedSatelliteDetection(**_valid_kwargs())

    assert not hasattr(detection, "hotspot_id")
    assert not hasattr(detection, "id")


def test_normalized_detection_has_no_dedup_fingerprint_field():
    detection = NormalizedSatelliteDetection(**_valid_kwargs())

    assert not hasattr(detection, "dedup_fingerprint")


def test_normalized_detection_has_no_risk_score_field():
    detection = NormalizedSatelliteDetection(**_valid_kwargs())

    assert not hasattr(detection, "risk_score")


def test_normalized_detection_requires_timezone_aware_utc():
    naive_datetime = datetime(2026, 1, 5, 0, 5)

    with pytest.raises(ValidationError):
        NormalizedSatelliteDetection(**_valid_kwargs(detected_at_utc=naive_datetime))


def test_normalized_detection_rejects_non_utc_timezone():
    non_utc = datetime(2026, 1, 5, 7, 5, tzinfo=timezone(timedelta(hours=7)))

    with pytest.raises(ValidationError):
        NormalizedSatelliteDetection(**_valid_kwargs(detected_at_utc=non_utc))


def test_normalized_detection_accepts_utc_aware_datetime():
    detection = NormalizedSatelliteDetection(
        **_valid_kwargs(detected_at_utc=datetime(2026, 1, 5, 0, 5, tzinfo=timezone.utc))
    )

    assert detection.detected_at_utc.tzinfo is not None
    assert detection.detected_at_utc.utcoffset() == timedelta(0)


@pytest.mark.parametrize("latitude", [Decimal("-90.0001"), Decimal("90.0001")])
def test_normalized_detection_rejects_latitude_out_of_range(latitude):
    with pytest.raises(ValidationError):
        NormalizedSatelliteDetection(**_valid_kwargs(latitude=latitude))


@pytest.mark.parametrize("longitude", [Decimal("-180.0001"), Decimal("180.0001")])
def test_normalized_detection_rejects_longitude_out_of_range(longitude):
    with pytest.raises(ValidationError):
        NormalizedSatelliteDetection(**_valid_kwargs(longitude=longitude))


@pytest.mark.parametrize("day_night", ["D", "N"])
def test_normalized_detection_accepts_valid_day_night(day_night):
    detection = NormalizedSatelliteDetection(**_valid_kwargs(day_night=day_night))

    assert detection.day_night == day_night


def test_normalized_detection_accepts_null_day_night():
    detection = NormalizedSatelliteDetection(**_valid_kwargs(day_night=None))

    assert detection.day_night is None


@pytest.mark.parametrize("day_night", ["d", "n", "X", "DN", ""])
def test_normalized_detection_rejects_invalid_day_night(day_night):
    with pytest.raises(ValidationError):
        NormalizedSatelliteDetection(**_valid_kwargs(day_night=day_night))


@pytest.mark.parametrize("confidence_raw", ["l", "n", "h"])
def test_normalized_detection_preserves_categorical_viirs_confidence(confidence_raw):
    detection = NormalizedSatelliteDetection(
        **_valid_kwargs(confidence_raw=confidence_raw, confidence_normalized=None)
    )

    assert detection.confidence_raw == confidence_raw
    assert detection.confidence_normalized is None


def test_normalized_detection_confidence_normalized_defaults_to_none():
    detection = NormalizedSatelliteDetection(**_valid_kwargs(confidence_normalized=None))

    assert detection.confidence_normalized is None


@pytest.mark.parametrize("confidence_normalized", [-1, 101])
def test_normalized_detection_rejects_confidence_normalized_out_of_range(confidence_normalized):
    with pytest.raises(ValidationError):
        NormalizedSatelliteDetection(**_valid_kwargs(confidence_normalized=confidence_normalized))


def test_normalized_detection_accepts_confidence_normalized_boundaries():
    low = NormalizedSatelliteDetection(**_valid_kwargs(confidence_normalized=0))
    high = NormalizedSatelliteDetection(**_valid_kwargs(confidence_normalized=100))

    assert low.confidence_normalized == 0
    assert high.confidence_normalized == 100


def test_normalized_detection_nullable_numeric_fields_accept_none():
    detection = NormalizedSatelliteDetection(
        **_valid_kwargs(
            brightness_ti4=None,
            brightness_ti5=None,
            frp=None,
            scan=None,
            track=None,
        )
    )

    assert detection.brightness_ti4 is None
    assert detection.brightness_ti5 is None
    assert detection.frp is None
    assert detection.scan is None
    assert detection.track is None


def test_normalized_detection_numeric_fields_are_decimal():
    detection = NormalizedSatelliteDetection(**_valid_kwargs())

    assert isinstance(detection.latitude, Decimal)
    assert isinstance(detection.longitude, Decimal)
    assert isinstance(detection.brightness_ti4, Decimal)
    assert isinstance(detection.brightness_ti5, Decimal)
    assert isinstance(detection.frp, Decimal)
    assert isinstance(detection.scan, Decimal)
    assert isinstance(detection.track, Decimal)


def test_normalized_detection_is_frozen():
    detection = NormalizedSatelliteDetection(**_valid_kwargs())

    with pytest.raises(ValidationError):
        detection.latitude = Decimal("0")


def test_normalized_detection_rejects_extra_fields():
    with pytest.raises(ValidationError):
        NormalizedSatelliteDetection(**_valid_kwargs(unexpected_field="x"))
