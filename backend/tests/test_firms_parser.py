from datetime import timezone
from decimal import Decimal
from pathlib import Path

import pytest

from app.integrations.firms.exceptions import FirmsCsvFormatError
from app.integrations.firms.parser import parse_area_csv

# ---- Parser tests only: reads fixture files and in-memory strings, never
# opens a network connection or a database connection anywhere in this
# file. See tests/fixtures/firms/README.md -- fixture CSVs are fictional.
#
# Column order matches the official NASA FIRMS VIIRS Area API CSV output
# exactly: latitude,longitude,bright_ti4,scan,track,acq_date,acq_time,
# satellite,instrument,confidence,version,bright_ti5,frp,daynight.
# instrument is a required column, always present in real responses.

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "firms"

_HEADER = (
    "latitude,longitude,bright_ti4,scan,track,acq_date,acq_time,satellite,"
    "instrument,confidence,version,bright_ti5,frp,daynight"
)

_OFFICIAL_COLUMN_COUNT = 14


def _read_fixture(name: str) -> str:
    return (FIXTURES_DIR / name).read_text(encoding="utf-8")


def test_parses_valid_noaa20_csv():
    result = parse_area_csv(
        _read_fixture("viirs_noaa20_sample.csv"),
        provider="NASA_FIRMS",
        source_dataset="VIIRS_NOAA20_NRT",
    )

    assert result.errors == []
    assert len(result.detections) == 4
    first = result.detections[0]
    assert first.provider == "NASA_FIRMS"
    assert first.source_dataset == "VIIRS_NOAA20_NRT"
    assert first.satellite == "N20"
    assert first.instrument == "VIIRS"
    assert first.latitude == Decimal("19.539")
    assert first.longitude == Decimal("101.101")


def test_parses_valid_noaa21_csv():
    result = parse_area_csv(
        _read_fixture("viirs_noaa21_sample.csv"),
        provider="NASA_FIRMS",
        source_dataset="VIIRS_NOAA21_NRT",
    )

    assert result.errors == []
    assert len(result.detections) == 3
    assert all(detection.satellite == "N21" for detection in result.detections)
    assert all(detection.source_dataset == "VIIRS_NOAA21_NRT" for detection in result.detections)


def test_header_only_csv_returns_empty_result():
    header_text = _read_fixture("header_only.csv")
    header_columns = header_text.strip().split(",")
    assert len(header_columns) == _OFFICIAL_COLUMN_COUNT
    assert "instrument" in header_columns

    result = parse_area_csv(
        header_text,
        provider="NASA_FIRMS",
        source_dataset="VIIRS_NOAA20_NRT",
    )

    assert result.detections == []
    assert result.errors == []


@pytest.mark.parametrize(
    "acq_time,expected_hour,expected_minute",
    [
        ("5", 0, 5),
        ("45", 0, 45),
        ("630", 6, 30),
        ("1425", 14, 25),
    ],
)
def test_acq_time_is_zero_padded_correctly(acq_time, expected_hour, expected_minute):
    csv_text = (
        f"{_HEADER}\n"
        f"19.5,101.1,330.0,0.4,0.4,2026-01-01,{acq_time},N20,VIIRS,n,2.0NRT,290.0,10.0,D\n"
    )

    result = parse_area_csv(csv_text, provider="NASA_FIRMS", source_dataset="VIIRS_NOAA20_NRT")

    assert result.errors == []
    detection = result.detections[0]
    assert detection.detected_at_utc.hour == expected_hour
    assert detection.detected_at_utc.minute == expected_minute


def test_detected_at_utc_is_timezone_aware_utc():
    result = parse_area_csv(
        _read_fixture("viirs_noaa20_sample.csv"),
        provider="NASA_FIRMS",
        source_dataset="VIIRS_NOAA20_NRT",
    )

    for detection in result.detections:
        assert detection.detected_at_utc.tzinfo is not None
        assert detection.detected_at_utc.tzinfo == timezone.utc


@pytest.mark.parametrize("confidence", ["l", "n", "h"])
def test_categorical_confidence_values_preserved_as_confidence_raw(confidence):
    csv_text = (
        f"{_HEADER}\n"
        f"19.5,101.1,330.0,0.4,0.4,2026-01-01,530,N20,VIIRS,{confidence},2.0NRT,290.0,10.0,D\n"
    )

    result = parse_area_csv(csv_text, provider="NASA_FIRMS", source_dataset="VIIRS_NOAA20_NRT")

    assert result.errors == []
    assert result.detections[0].confidence_raw == confidence
    assert result.detections[0].confidence_normalized is None


def test_confidence_normalized_stays_none_for_categorical_confidence():
    result = parse_area_csv(
        _read_fixture("viirs_noaa20_sample.csv"),
        provider="NASA_FIRMS",
        source_dataset="VIIRS_NOAA20_NRT",
    )

    assert all(detection.confidence_normalized is None for detection in result.detections)


def test_confidence_normalized_set_for_defensible_numeric_confidence():
    csv_text = (
        f"{_HEADER}\n"
        f"19.5,101.1,330.0,0.4,0.4,2026-01-01,530,N20,VIIRS,78,2.0NRT,290.0,10.0,D\n"
    )

    result = parse_area_csv(csv_text, provider="NASA_FIRMS", source_dataset="VIIRS_NOAA20_NRT")

    assert result.errors == []
    assert result.detections[0].confidence_raw == "78"
    assert result.detections[0].confidence_normalized == 78


@pytest.mark.parametrize("day_night", ["D", "N"])
def test_valid_day_night_values_accepted(day_night):
    csv_text = (
        f"{_HEADER}\n"
        f"19.5,101.1,330.0,0.4,0.4,2026-01-01,530,N20,VIIRS,n,2.0NRT,290.0,10.0,{day_night}\n"
    )

    result = parse_area_csv(csv_text, provider="NASA_FIRMS", source_dataset="VIIRS_NOAA20_NRT")

    assert result.errors == []
    assert result.detections[0].day_night == day_night


def test_invalid_day_night_row_is_rejected_not_raised():
    csv_text = (
        f"{_HEADER}\n"
        f"19.5,101.1,330.0,0.4,0.4,2026-01-01,530,N20,VIIRS,n,2.0NRT,290.0,10.0,X\n"
    )

    result = parse_area_csv(csv_text, provider="NASA_FIRMS", source_dataset="VIIRS_NOAA20_NRT")

    assert result.detections == []
    assert len(result.errors) == 1
    assert result.errors[0].row_number == 2


@pytest.mark.parametrize("latitude", ["-90.5", "90.5"])
def test_latitude_out_of_range_row_is_rejected(latitude):
    csv_text = (
        f"{_HEADER}\n"
        f"{latitude},101.1,330.0,0.4,0.4,2026-01-01,530,N20,VIIRS,n,2.0NRT,290.0,10.0,D\n"
    )

    result = parse_area_csv(csv_text, provider="NASA_FIRMS", source_dataset="VIIRS_NOAA20_NRT")

    assert result.detections == []
    assert len(result.errors) == 1


@pytest.mark.parametrize("longitude", ["-180.5", "180.5"])
def test_longitude_out_of_range_row_is_rejected(longitude):
    csv_text = (
        f"{_HEADER}\n"
        f"19.5,{longitude},330.0,0.4,0.4,2026-01-01,530,N20,VIIRS,n,2.0NRT,290.0,10.0,D\n"
    )

    result = parse_area_csv(csv_text, provider="NASA_FIRMS", source_dataset="VIIRS_NOAA20_NRT")

    assert result.detections == []
    assert len(result.errors) == 1


@pytest.mark.parametrize("acq_time", ["2400", "2561", "9999", "abcd"])
def test_invalid_acquisition_hour_or_minute_is_rejected(acq_time):
    csv_text = (
        f"{_HEADER}\n"
        f"19.5,101.1,330.0,0.4,0.4,2026-01-01,{acq_time},N20,VIIRS,n,2.0NRT,290.0,10.0,D\n"
    )

    result = parse_area_csv(csv_text, provider="NASA_FIRMS", source_dataset="VIIRS_NOAA20_NRT")

    assert result.detections == []
    assert len(result.errors) == 1


def test_missing_required_columns_raises_format_error():
    csv_text = "latitude,longitude,acq_date\n19.5,101.1,2026-01-01\n"

    with pytest.raises(FirmsCsvFormatError) as excinfo:
        parse_area_csv(csv_text, provider="NASA_FIRMS", source_dataset="VIIRS_NOAA20_NRT")

    assert "acq_time" in str(excinfo.value)


def test_blank_optional_numeric_values_become_none():
    result = parse_area_csv(
        _read_fixture("viirs_noaa20_sample.csv"),
        provider="NASA_FIRMS",
        source_dataset="VIIRS_NOAA20_NRT",
    )

    assert result.errors == []
    third = result.detections[2]  # acq_time=630 row, blank bright_ti5
    assert third.brightness_ti5 is None
    fourth = result.detections[3]  # acq_time=1425 row, blank bright_ti4 and frp
    assert fourth.brightness_ti4 is None
    assert fourth.frp is None


def test_html_response_content_is_rejected():
    html_body = "<!DOCTYPE html><html><body>502 Bad Gateway</body></html>"

    with pytest.raises(FirmsCsvFormatError):
        parse_area_csv(html_body, provider="NASA_FIRMS", source_dataset="VIIRS_NOAA20_NRT")


def test_json_error_body_is_rejected():
    json_body = '{"error": "invalid MAP_KEY"}'

    with pytest.raises(FirmsCsvFormatError):
        parse_area_csv(json_body, provider="NASA_FIRMS", source_dataset="VIIRS_NOAA20_NRT")


def test_empty_response_body_is_rejected():
    with pytest.raises(FirmsCsvFormatError):
        parse_area_csv("", provider="NASA_FIRMS", source_dataset="VIIRS_NOAA20_NRT")


def test_utf8_bom_is_handled():
    bom = chr(0xFEFF)
    csv_text = (
        bom + _HEADER + "\n"
        "19.5,101.1,330.0,0.4,0.4,2026-01-01,530,N20,VIIRS,n,2.0NRT,290.0,10.0,D\n"
    )

    result = parse_area_csv(csv_text, provider="NASA_FIRMS", source_dataset="VIIRS_NOAA20_NRT")

    assert result.errors == []
    assert len(result.detections) == 1


def test_crlf_line_endings_are_handled():
    csv_text = (
        _HEADER + "\r\n"
        "19.5,101.1,330.0,0.4,0.4,2026-01-01,530,N20,VIIRS,n,2.0NRT,290.0,10.0,D\r\n"
        "18.7,100.9,331.0,0.4,0.4,2026-01-01,545,N20,VIIRS,h,2.0NRT,291.0,11.0,N\r\n"
    )

    result = parse_area_csv(csv_text, provider="NASA_FIRMS", source_dataset="VIIRS_NOAA20_NRT")

    assert result.errors == []
    assert len(result.detections) == 2


def test_row_error_messages_never_contain_map_key():
    dummy_map_key = "dummy-test-map-key-not-real"
    csv_text = (
        f"{_HEADER}\n"
        f"999,101.1,330.0,0.4,0.4,2026-01-01,530,N20,VIIRS,n,2.0NRT,290.0,10.0,D\n"
    )

    result = parse_area_csv(csv_text, provider="NASA_FIRMS", source_dataset="VIIRS_NOAA20_NRT")

    assert len(result.errors) == 1
    assert dummy_map_key not in result.errors[0].message


# ---- instrument-column contract tests (official NASA FIRMS VIIRS Area
# API CSV format: instrument is a required column, always present).


def test_instrument_is_parsed_from_the_csv_row():
    csv_text = (
        f"{_HEADER}\n"
        f"19.5,101.1,330.0,0.4,0.4,2026-01-01,530,N20,VIIRS,n,2.0NRT,290.0,10.0,D\n"
    )

    result = parse_area_csv(csv_text, provider="NASA_FIRMS", source_dataset="VIIRS_NOAA20_NRT")

    assert result.errors == []
    assert result.detections[0].instrument == "VIIRS"


def test_instrument_is_preserved_exactly_as_supplied():
    # Preserved verbatim, not normalized/uppercased/mapped -- even an
    # unusual value must survive unchanged, the same way confidence_raw is
    # preserved verbatim.
    csv_text = (
        f"{_HEADER}\n"
        f"19.5,101.1,330.0,0.4,0.4,2026-01-01,530,N20,ViIrS-test,n,2.0NRT,290.0,10.0,D\n"
    )

    result = parse_area_csv(csv_text, provider="NASA_FIRMS", source_dataset="VIIRS_NOAA20_NRT")

    assert result.errors == []
    assert result.detections[0].instrument == "ViIrS-test"


def test_whitespace_only_instrument_cell_is_rejected_as_a_row_error():
    csv_text = (
        f"{_HEADER}\n"
        f"19.5,101.1,330.0,0.4,0.4,2026-01-01,530,N20,   ,n,2.0NRT,290.0,10.0,D\n"
    )

    result = parse_area_csv(csv_text, provider="NASA_FIRMS", source_dataset="VIIRS_NOAA20_NRT")

    assert result.detections == []
    assert len(result.errors) == 1
    assert result.errors[0].row_number == 2
    assert "instrument" in result.errors[0].message


def test_instrument_surrounding_whitespace_is_trimmed():
    csv_text = (
        f"{_HEADER}\n"
        f"19.5,101.1,330.0,0.4,0.4,2026-01-01,530,N20,  VIIRS  ,n,2.0NRT,290.0,10.0,D\n"
    )

    result = parse_area_csv(csv_text, provider="NASA_FIRMS", source_dataset="VIIRS_NOAA20_NRT")

    assert result.errors == []
    assert result.detections[0].instrument == "VIIRS"


def test_missing_instrument_header_raises_format_error():
    csv_text = (
        "latitude,longitude,bright_ti4,scan,track,acq_date,acq_time,satellite,"
        "confidence,version,bright_ti5,frp,daynight\n"
        "19.5,101.1,330.0,0.4,0.4,2026-01-01,530,N20,n,2.0NRT,290.0,10.0,D\n"
    )

    with pytest.raises(FirmsCsvFormatError) as excinfo:
        parse_area_csv(csv_text, provider="NASA_FIRMS", source_dataset="VIIRS_NOAA20_NRT")

    assert "instrument" in str(excinfo.value)


def test_blank_instrument_cell_is_rejected_as_a_row_error():
    csv_text = (
        f"{_HEADER}\n"
        f"19.5,101.1,330.0,0.4,0.4,2026-01-01,530,N20,,n,2.0NRT,290.0,10.0,D\n"
    )

    result = parse_area_csv(csv_text, provider="NASA_FIRMS", source_dataset="VIIRS_NOAA20_NRT")

    assert result.detections == []
    assert len(result.errors) == 1
    assert result.errors[0].row_number == 2
    assert "instrument" in result.errors[0].message


def test_instrument_is_not_inferred_from_source_dataset():
    # Even when source_dataset strongly implies VIIRS, a row whose
    # instrument cell is blank must still be rejected -- instrument is
    # never silently invented from source_dataset.
    csv_text = (
        f"{_HEADER}\n"
        f"19.5,101.1,330.0,0.4,0.4,2026-01-01,530,N20,,n,2.0NRT,290.0,10.0,D\n"
    )

    result = parse_area_csv(csv_text, provider="NASA_FIRMS", source_dataset="VIIRS_NOAA20_NRT")

    assert result.detections == []
    assert len(result.errors) == 1

    # And when instrument is present but deliberately does not match the
    # source_dataset's provider family, the parser preserves the CSV's own
    # value rather than overwriting it with something derived from
    # source_dataset.
    mismatched_csv = (
        f"{_HEADER}\n"
        f"19.5,101.1,330.0,0.4,0.4,2026-01-01,530,N20,NOT-VIIRS,n,2.0NRT,290.0,10.0,D\n"
    )
    mismatched_result = parse_area_csv(
        mismatched_csv, provider="NASA_FIRMS", source_dataset="VIIRS_NOAA20_NRT"
    )
    assert mismatched_result.errors == []
    assert mismatched_result.detections[0].instrument == "NOT-VIIRS"


def test_noaa20_and_noaa21_fixtures_both_parse_instrument_viirs():
    noaa20 = parse_area_csv(
        _read_fixture("viirs_noaa20_sample.csv"),
        provider="NASA_FIRMS",
        source_dataset="VIIRS_NOAA20_NRT",
    )
    noaa21 = parse_area_csv(
        _read_fixture("viirs_noaa21_sample.csv"),
        provider="NASA_FIRMS",
        source_dataset="VIIRS_NOAA21_NRT",
    )

    assert noaa20.errors == []
    assert noaa21.errors == []
    assert all(detection.instrument == "VIIRS" for detection in noaa20.detections)
    assert all(detection.instrument == "VIIRS" for detection in noaa21.detections)


def test_fixture_headers_match_the_official_fourteen_column_format():
    for fixture_name in ("viirs_noaa20_sample.csv", "viirs_noaa21_sample.csv", "header_only.csv"):
        header_line = _read_fixture(fixture_name).splitlines()[0]
        columns = header_line.split(",")
        assert columns == _HEADER.split(","), fixture_name
        assert len(columns) == _OFFICIAL_COLUMN_COUNT


# ---- raw_payload / ParsedFirmsDetection contract tests (Phase 2.3
# integration extension: satellite_hotspot.raw_payload is NOT NULL and
# must hold the true source CSV row, not a reconstruction of the
# normalized detection).


def test_raw_payload_preserves_exact_csv_values_including_whitespace():
    csv_text = (
        f"{_HEADER}\n"
        " 19.5 , 101.1 ,330.0,0.4,0.4,2026-01-01, 530 , N20 , VIIRS ,  n  ,2.0NRT,290.0,10.0, D \n"
    )

    result = parse_area_csv(csv_text, provider="NASA_FIRMS", source_dataset="VIIRS_NOAA20_NRT")

    assert result.errors == []
    record = result.records[0]

    # Raw payload: untouched, exact csv.DictReader values.
    assert record.raw_payload["latitude"] == " 19.5 "
    assert record.raw_payload["longitude"] == " 101.1 "
    assert record.raw_payload["acq_time"] == " 530 "
    assert record.raw_payload["satellite"] == " N20 "
    assert record.raw_payload["instrument"] == " VIIRS "
    assert record.raw_payload["confidence"] == "  n  "
    assert record.raw_payload["daynight"] == " D "

    # Normalized detection: trimmed and type-converted.
    assert record.detection.latitude == Decimal("19.5")
    assert record.detection.longitude == Decimal("101.1")
    assert record.detection.satellite == "N20"
    assert record.detection.instrument == "VIIRS"
    assert record.detection.confidence_raw == "n"
    assert record.detection.day_night == "D"


def test_raw_payload_preserves_blank_cells_as_empty_strings():
    csv_text = (
        f"{_HEADER}\n"
        "19.5,101.1,330.0,0.4,0.4,2026-01-01,530,N20,VIIRS,n,2.0NRT,,10.0,D\n"
    )

    result = parse_area_csv(csv_text, provider="NASA_FIRMS", source_dataset="VIIRS_NOAA20_NRT")

    assert result.errors == []
    record = result.records[0]

    # Raw payload keeps the literal blank string from the CSV cell.
    assert record.raw_payload["bright_ti5"] == ""
    # Normalized detection turns the same blank cell into None.
    assert record.detection.brightness_ti5 is None


def test_raw_payload_dict_is_independent_per_row():
    csv_text = (
        f"{_HEADER}\n"
        "19.5,101.1,330.0,0.4,0.4,2026-01-01,530,N20,VIIRS,n,2.0NRT,290.0,10.0,D\n"
        "18.7,100.9,331.0,0.4,0.4,2026-01-01,545,N20,VIIRS,h,2.0NRT,291.0,11.0,N\n"
    )

    result = parse_area_csv(csv_text, provider="NASA_FIRMS", source_dataset="VIIRS_NOAA20_NRT")

    assert result.errors == []
    assert isinstance(result.records[0].raw_payload, dict)
    result.records[0].raw_payload["latitude"] = "MUTATED"

    assert result.records[1].raw_payload["latitude"] == "18.7"


def test_invalid_rows_do_not_create_parsed_firms_detection_records():
    csv_text = (
        f"{_HEADER}\n"
        "19.5,101.1,330.0,0.4,0.4,2026-01-01,530,N20,VIIRS,n,2.0NRT,290.0,10.0,D\n"
        "19.5,101.1,330.0,0.4,0.4,2026-01-01,530,N20,VIIRS,n,2.0NRT,290.0,10.0,INVALID\n"
    )

    result = parse_area_csv(csv_text, provider="NASA_FIRMS", source_dataset="VIIRS_NOAA20_NRT")

    assert len(result.records) == 1
    assert len(result.errors) == 1
    assert result.errors[0].row_number == 3


def test_detections_property_matches_records_order():
    result = parse_area_csv(
        _read_fixture("viirs_noaa20_sample.csv"),
        provider="NASA_FIRMS",
        source_dataset="VIIRS_NOAA20_NRT",
    )

    assert result.errors == []
    assert result.detections == [record.detection for record in result.records]
    assert [d.latitude for d in result.detections] == [r.detection.latitude for r in result.records]
