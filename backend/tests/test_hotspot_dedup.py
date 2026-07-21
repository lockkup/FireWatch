from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.integrations.firms.models import NormalizedSatelliteDetection
from app.services.hotspot_dedup import (
    compute_dedup_fingerprint,
    quantize_coordinate,
    quantize_measurement_2dp,
    quantize_measurement_3dp,
)

# ---- Pure-function tests only: no I/O, no database, no network access
# anywhere in this file.


def _valid_kwargs(**overrides) -> dict:
    defaults = dict(
        provider="NASA_FIRMS",
        source_dataset="VIIRS_NOAA20_NRT",
        latitude=Decimal("19.539"),
        longitude=Decimal("101.101"),
        detected_at_utc=datetime(2026, 1, 5, 0, 5, 30, tzinfo=timezone.utc),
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


def _detection(**overrides) -> NormalizedSatelliteDetection:
    return NormalizedSatelliteDetection(**_valid_kwargs(**overrides))


def test_fingerprint_is_a_64_character_lowercase_hex_digest():
    fingerprint = compute_dedup_fingerprint(_detection())

    assert len(fingerprint) == 64
    assert fingerprint == fingerprint.lower()
    assert all(c in "0123456789abcdef" for c in fingerprint)


def test_fingerprint_is_deterministic_across_repeated_calls():
    detection = _detection()

    first = compute_dedup_fingerprint(detection)
    second = compute_dedup_fingerprint(detection)
    third = compute_dedup_fingerprint(detection)

    assert first == second == third


def test_fingerprint_ignores_surrounding_whitespace_in_text_fields():
    plain = compute_dedup_fingerprint(_detection(satellite="N20", instrument="VIIRS"))
    padded = compute_dedup_fingerprint(_detection(satellite="  N20  ", instrument="  VIIRS  "))

    assert plain == padded


def test_fingerprint_ignores_case_in_text_fields():
    lower = compute_dedup_fingerprint(
        _detection(provider="nasa_firms", source_dataset="viirs_noaa20_nrt", satellite="n20", instrument="viirs")
    )
    upper = compute_dedup_fingerprint(
        _detection(provider="NASA_FIRMS", source_dataset="VIIRS_NOAA20_NRT", satellite="N20", instrument="VIIRS")
    )

    assert lower == upper


def test_fingerprint_same_for_coordinates_quantizing_to_the_same_db_value():
    base = compute_dedup_fingerprint(_detection(latitude=Decimal("19.5390001")))
    rounds_up = compute_dedup_fingerprint(_detection(latitude=Decimal("19.5390004")))

    assert base == rounds_up


def test_fingerprint_differs_for_coordinates_beyond_six_decimal_precision():
    low = compute_dedup_fingerprint(_detection(latitude=Decimal("19.539000")))
    high = compute_dedup_fingerprint(_detection(latitude=Decimal("19.539010")))

    assert low != high


@pytest.mark.parametrize(
    "field,value",
    [
        ("provider", "OTHER_PROVIDER"),
        ("source_dataset", "VIIRS_NOAA21_NRT"),
        ("satellite", "N21"),
        ("instrument", "OTHER"),
        ("latitude", Decimal("20.000000")),
        ("longitude", Decimal("100.000000")),
    ],
)
def test_fingerprint_changes_when_an_identity_field_changes(field, value):
    baseline = compute_dedup_fingerprint(_detection())
    changed = compute_dedup_fingerprint(_detection(**{field: value}))

    assert baseline != changed


def test_fingerprint_changes_when_detected_at_utc_changes():
    baseline = compute_dedup_fingerprint(_detection())
    changed = compute_dedup_fingerprint(
        _detection(detected_at_utc=datetime(2026, 1, 5, 0, 6, 30, tzinfo=timezone.utc))
    )

    assert baseline != changed


def test_fingerprint_does_not_depend_on_mutable_measurement_fields():
    baseline = compute_dedup_fingerprint(_detection())
    changed = compute_dedup_fingerprint(
        _detection(
            confidence_raw="h",
            confidence_normalized=90,
            brightness_ti4=Decimal("999.99"),
            brightness_ti5=Decimal("999.99"),
            frp=Decimal("999.99"),
            scan=Decimal("9.999"),
            track=Decimal("9.999"),
            day_night="N",
            provider_version="9.9XYZ",
        )
    )

    assert baseline == changed


def test_fingerprint_is_deterministic_for_none_satellite_and_instrument():
    first = compute_dedup_fingerprint(_detection(satellite=None, instrument=None))
    second = compute_dedup_fingerprint(_detection(satellite=None, instrument=None))

    assert first == second


def test_fingerprint_none_satellite_differs_from_a_real_value():
    with_value = compute_dedup_fingerprint(_detection(satellite="N20"))
    without_value = compute_dedup_fingerprint(_detection(satellite=None))

    assert with_value != without_value


def test_fingerprint_retains_seconds():
    with_zero_seconds = compute_dedup_fingerprint(
        _detection(detected_at_utc=datetime(2026, 1, 5, 0, 5, 0, tzinfo=timezone.utc))
    )
    with_thirty_seconds = compute_dedup_fingerprint(
        _detection(detected_at_utc=datetime(2026, 1, 5, 0, 5, 30, tzinfo=timezone.utc))
    )

    assert with_zero_seconds != with_thirty_seconds


def test_fingerprint_ignores_microseconds():
    no_micros = compute_dedup_fingerprint(
        _detection(detected_at_utc=datetime(2026, 1, 5, 0, 5, 30, 0, tzinfo=timezone.utc))
    )
    with_micros = compute_dedup_fingerprint(
        _detection(detected_at_utc=datetime(2026, 1, 5, 0, 5, 30, 999999, tzinfo=timezone.utc))
    )

    assert no_micros == with_micros


def test_naive_datetime_is_rejected():
    # NormalizedSatelliteDetection's own validator would normally reject a
    # naive datetime first; model_construct() bypasses that validation so
    # compute_dedup_fingerprint's own defensive check can be exercised
    # directly, proving it does not blindly trust its caller.
    naive_detection = NormalizedSatelliteDetection.model_construct(
        **_valid_kwargs(detected_at_utc=datetime(2026, 1, 5, 0, 5, 30))
    )

    with pytest.raises(ValueError):
        compute_dedup_fingerprint(naive_detection)


def test_non_utc_aware_datetime_is_converted_to_utc_not_rejected():
    # NormalizedSatelliteDetection's own validator only ever allows UTC
    # through in normal use, so a non-UTC tz-aware value can only reach
    # compute_dedup_fingerprint via model_construct() -- but when it does,
    # the function must convert it rather than reject it (unlike a naive
    # datetime, which is rejected outright).
    bangkok = timezone(timedelta(hours=7))
    bangkok_detection = NormalizedSatelliteDetection.model_construct(
        **_valid_kwargs(detected_at_utc=datetime(2026, 1, 5, 7, 5, 30, tzinfo=bangkok))
    )

    fingerprint = compute_dedup_fingerprint(bangkok_detection)

    utc_equivalent = _detection(detected_at_utc=datetime(2026, 1, 5, 0, 5, 30, tzinfo=timezone.utc))
    assert fingerprint == compute_dedup_fingerprint(utc_equivalent)


# ---- quantization helpers (also used directly by the import service to
# ensure the exact same rounded value is both hashed and persisted).


def test_quantize_coordinate_rounds_half_up_to_six_decimal_places():
    assert quantize_coordinate(Decimal("19.5390005")) == Decimal("19.539001")
    assert quantize_coordinate(Decimal("19.5390004")) == Decimal("19.539000")


def test_quantize_coordinate_preserves_negative_sign():
    assert quantize_coordinate(Decimal("-100.1234565")) == Decimal("-100.123457")


def test_quantize_measurement_2dp_rounds_half_up():
    assert quantize_measurement_2dp(Decimal("12.345")) == Decimal("12.35")
    assert quantize_measurement_2dp(None) is None


def test_quantize_measurement_3dp_rounds_half_up():
    assert quantize_measurement_3dp(Decimal("0.3955")) == Decimal("0.396")
    assert quantize_measurement_3dp(None) is None
