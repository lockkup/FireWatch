from datetime import date, datetime

import pytest
from pydantic import ValidationError
from sqlalchemy import (
    Boolean,
    CHAR,
    CheckConstraint,
    Date,
    DateTime,
    JSON,
    Numeric,
    UniqueConstraint,
)

from app.core.constants import (
    ACQUISITION_TIME_RAW_MAX_LENGTH,
    CONFIDENCE_RAW_MAX_LENGTH,
    DAY_NIGHT_MAX_LENGTH,
    DEDUP_FINGERPRINT_LENGTH,
    INSTRUMENT_MAX_LENGTH,
    PROVIDER_DETECTION_ID_MAX_LENGTH,
    PROVIDER_NAME_MAX_LENGTH,
    PROVIDER_VERSION_MAX_LENGTH,
    SATELLITE_MAX_LENGTH,
    SOURCE_DATASET_MAX_LENGTH,
)
from app.models.satellite_hotspot import SatelliteHotspot
from app.schemas.satellite_hotspot import SatelliteHotspotResponse

# ---- Model metadata tests: SQLAlchemy metadata inspection only.
# No engine is created, no database connection is made, and no hotspot
# rows (sample, mock, or otherwise) are inserted anywhere in these tests.


def test_satellite_hotspot_table_name():
    assert SatelliteHotspot.__tablename__ == "satellite_hotspot"


def test_satellite_hotspot_has_documented_columns():
    columns = {c.name for c in SatelliteHotspot.__table__.columns}
    assert columns == {
        "hotspot_id",
        "provider",
        "source_dataset",
        "provider_detection_id",
        "satellite",
        "instrument",
        "latitude",
        "longitude",
        "acquisition_date",
        "acquisition_time_raw",
        "detected_at_utc",
        "confidence_raw",
        "confidence_normalized",
        "frp",
        "brightness_primary",
        "brightness_secondary",
        "day_night",
        "scan",
        "track",
        "provider_version",
        "raw_payload",
        "monitoring_area_id",
        "is_within_monitoring_scope",
        "ingestion_run_id",
        "dedup_fingerprint",
        "created_at",
        "updated_at",
    }


def test_satellite_hotspot_does_not_have_local_timestamp_or_ai_columns():
    # detected_at_local, ai_score, and ai_confidence are explicitly out of
    # scope for Phase 2.1 per the timestamp and AI rules in the Phase 2 plan.
    columns = {c.name for c in SatelliteHotspot.__table__.columns}
    assert "detected_at_local" not in columns
    assert "ai_score" not in columns
    assert "ai_confidence" not in columns


def test_satellite_hotspot_has_no_soft_delete_column():
    # Raw detections are immutable scientific source records -- see the
    # model docstring for why no is_active/mark_flag column is added here,
    # unlike area_type/monitoring_area.
    columns = {c.name for c in SatelliteHotspot.__table__.columns}
    assert "is_active" not in columns
    assert "mark_flag" not in columns


def test_satellite_hotspot_primary_key():
    pk_columns = [c.name for c in SatelliteHotspot.__table__.primary_key.columns]
    assert pk_columns == ["hotspot_id"]
    assert SatelliteHotspot.__table__.c.hotspot_id.autoincrement in (True, "auto")


def test_satellite_hotspot_required_fields_are_not_nullable():
    table = SatelliteHotspot.__table__
    for column_name in (
        "provider",
        "source_dataset",
        "latitude",
        "longitude",
        "acquisition_date",
        "detected_at_utc",
        "raw_payload",
        "is_within_monitoring_scope",
        "ingestion_run_id",
        "dedup_fingerprint",
        "created_at",
        "updated_at",
    ):
        assert table.c[column_name].nullable is False, column_name


def test_satellite_hotspot_optional_fields_are_nullable():
    table = SatelliteHotspot.__table__
    for column_name in (
        "provider_detection_id",
        "satellite",
        "instrument",
        "acquisition_time_raw",
        "confidence_raw",
        "confidence_normalized",
        "frp",
        "brightness_primary",
        "brightness_secondary",
        "day_night",
        "scan",
        "track",
        "provider_version",
        "monitoring_area_id",
    ):
        assert table.c[column_name].nullable is True, column_name


def test_satellite_hotspot_string_column_lengths():
    table = SatelliteHotspot.__table__
    assert table.c.provider.type.length == PROVIDER_NAME_MAX_LENGTH
    assert table.c.source_dataset.type.length == SOURCE_DATASET_MAX_LENGTH
    assert table.c.provider_detection_id.type.length == PROVIDER_DETECTION_ID_MAX_LENGTH
    assert table.c.satellite.type.length == SATELLITE_MAX_LENGTH
    assert table.c.instrument.type.length == INSTRUMENT_MAX_LENGTH
    assert table.c.acquisition_time_raw.type.length == ACQUISITION_TIME_RAW_MAX_LENGTH
    assert table.c.confidence_raw.type.length == CONFIDENCE_RAW_MAX_LENGTH
    assert table.c.day_night.type.length == DAY_NIGHT_MAX_LENGTH
    assert table.c.provider_version.type.length == PROVIDER_VERSION_MAX_LENGTH
    assert table.c.dedup_fingerprint.type.length == DEDUP_FINGERPRINT_LENGTH


def test_satellite_hotspot_dedup_fingerprint_is_fixed_length_char():
    # Phase 2.1 correction: a SHA-256 hex digest is always exactly 64
    # characters, so this must be a fixed-length CHAR, not a VARCHAR/String.
    # CHAR is itself a String subclass in SQLAlchemy, so isinstance(..., CHAR)
    # is the specific check -- isinstance(..., String) alone would also pass
    # for a plain VARCHAR and would not catch a regression back to String().
    column_type = SatelliteHotspot.__table__.c.dedup_fingerprint.type
    assert isinstance(column_type, CHAR)
    assert column_type.length == DEDUP_FINGERPRINT_LENGTH


def test_satellite_hotspot_numeric_precision():
    table = SatelliteHotspot.__table__
    assert isinstance(table.c.latitude.type, Numeric)
    assert (table.c.latitude.type.precision, table.c.latitude.type.scale) == (9, 6)
    assert isinstance(table.c.longitude.type, Numeric)
    assert (table.c.longitude.type.precision, table.c.longitude.type.scale) == (9, 6)
    assert isinstance(table.c.frp.type, Numeric)
    assert (table.c.frp.type.precision, table.c.frp.type.scale) == (8, 2)
    assert isinstance(table.c.brightness_primary.type, Numeric)
    assert (table.c.brightness_primary.type.precision, table.c.brightness_primary.type.scale) == (8, 2)
    assert isinstance(table.c.brightness_secondary.type, Numeric)
    assert isinstance(table.c.scan.type, Numeric)
    assert (table.c.scan.type.precision, table.c.scan.type.scale) == (6, 3)
    assert isinstance(table.c.track.type, Numeric)
    assert (table.c.track.type.precision, table.c.track.type.scale) == (6, 3)


def test_satellite_hotspot_date_and_datetime_types():
    table = SatelliteHotspot.__table__
    assert isinstance(table.c.acquisition_date.type, Date)
    assert isinstance(table.c.detected_at_utc.type, DateTime)
    assert isinstance(table.c.created_at.type, DateTime)
    assert isinstance(table.c.updated_at.type, DateTime)


def test_satellite_hotspot_raw_payload_is_json():
    assert isinstance(SatelliteHotspot.__table__.c.raw_payload.type, JSON)


def test_satellite_hotspot_is_within_monitoring_scope_is_boolean_not_null():
    column = SatelliteHotspot.__table__.c.is_within_monitoring_scope
    assert isinstance(column.type, Boolean)
    assert column.nullable is False


def test_satellite_hotspot_dedup_fingerprint_has_unique_constraint():
    unique_constraints = [
        constraint
        for constraint in SatelliteHotspot.__table__.constraints
        if isinstance(constraint, UniqueConstraint)
    ]
    assert any(c.name == "uq_satellite_hotspot_dedup_fingerprint" for c in unique_constraints)

    fingerprint_constraint = next(
        c for c in unique_constraints if c.name == "uq_satellite_hotspot_dedup_fingerprint"
    )
    assert {c.name for c in fingerprint_constraint.columns} == {"dedup_fingerprint"}


def test_satellite_hotspot_foreign_keys_target_correct_tables():
    monitoring_area_fks = list(SatelliteHotspot.__table__.c.monitoring_area_id.foreign_keys)
    assert len(monitoring_area_fks) == 1
    assert monitoring_area_fks[0].target_fullname == "monitoring_area.monitoring_area_id"

    ingestion_run_fks = list(SatelliteHotspot.__table__.c.ingestion_run_id.foreign_keys)
    assert len(ingestion_run_fks) == 1
    assert ingestion_run_fks[0].target_fullname == "hotspot_ingestion_run.run_id"


def test_satellite_hotspot_foreign_key_names_match_migration():
    # Must match the explicit names in
    # migrations/versions/0002_hotspot_foundation.py exactly -- see the
    # Phase 2.1 correction report.
    monitoring_area_fks = list(SatelliteHotspot.__table__.c.monitoring_area_id.foreign_keys)
    assert monitoring_area_fks[0].constraint.name == "fk_satellite_hotspot_monitoring_area_id"

    ingestion_run_fks = list(SatelliteHotspot.__table__.c.ingestion_run_id.foreign_keys)
    assert ingestion_run_fks[0].constraint.name == "fk_satellite_hotspot_ingestion_run_id"


def test_satellite_hotspot_has_day_night_check_constraint():
    check_constraints = {
        constraint.name: constraint
        for constraint in SatelliteHotspot.__table__.constraints
        if isinstance(constraint, CheckConstraint)
    }
    name = "ck_satellite_hotspot_day_night_values"
    assert name in check_constraints
    sqltext = str(check_constraints[name].sqltext)
    assert "day_night IS NULL" in sqltext
    assert "'D'" in sqltext and "'N'" in sqltext


def test_satellite_hotspot_has_latitude_range_check_constraint():
    check_constraints = {
        constraint.name: constraint
        for constraint in SatelliteHotspot.__table__.constraints
        if isinstance(constraint, CheckConstraint)
    }
    name = "ck_satellite_hotspot_latitude_range"
    assert name in check_constraints
    sqltext = str(check_constraints[name].sqltext)
    assert "latitude >= -90" in sqltext
    assert "latitude <= 90" in sqltext


def test_satellite_hotspot_has_longitude_range_check_constraint():
    check_constraints = {
        constraint.name: constraint
        for constraint in SatelliteHotspot.__table__.constraints
        if isinstance(constraint, CheckConstraint)
    }
    name = "ck_satellite_hotspot_longitude_range"
    assert name in check_constraints
    sqltext = str(check_constraints[name].sqltext)
    assert "longitude >= -180" in sqltext
    assert "longitude <= 180" in sqltext


def test_satellite_hotspot_has_confidence_normalized_range_check_constraint():
    check_constraints = {
        constraint.name: constraint
        for constraint in SatelliteHotspot.__table__.constraints
        if isinstance(constraint, CheckConstraint)
    }
    name = "ck_satellite_hotspot_confidence_normalized_range"
    assert name in check_constraints
    sqltext = str(check_constraints[name].sqltext)
    assert "confidence_normalized IS NULL" in sqltext
    assert "confidence_normalized BETWEEN 0 AND 100" in sqltext


def test_satellite_hotspot_server_default_values_unchanged():
    import sqlalchemy as sa

    table = SatelliteHotspot.__table__

    assert isinstance(table.c.is_within_monitoring_scope.server_default.arg, sa.False_)
    assert table.c.created_at.server_default.arg.name == "now"
    assert table.c.updated_at.server_default.arg.name == "now"


def test_satellite_hotspot_has_required_indexes():
    index_column_tuples = {
        tuple(column.name for column in index.columns) for index in SatelliteHotspot.__table__.indexes
    }
    assert ("detected_at_utc",) in index_column_tuples
    assert ("provider", "source_dataset") in index_column_tuples
    assert ("monitoring_area_id",) in index_column_tuples
    assert ("ingestion_run_id",) in index_column_tuples
    assert ("is_within_monitoring_scope", "detected_at_utc") in index_column_tuples


# ---- Schema tests: pure Pydantic validation, no I/O.


def _valid_hotspot_kwargs() -> dict:
    return dict(
        hotspot_id=1,
        provider="NASA_FIRMS",
        source_dataset="VIIRS_SNPP_NRT",
        provider_detection_id=None,
        satellite="Suomi NPP",
        instrument="VIIRS",
        latitude=19.54,
        longitude=101.10,
        acquisition_date=date(2026, 1, 1),
        acquisition_time_raw="0630",
        detected_at_utc=datetime(2026, 1, 1, 6, 30),
        confidence_raw="nominal",
        confidence_normalized=80,
        frp=31.4,
        brightness_primary=330.5,
        brightness_secondary=290.1,
        day_night="D",
        scan=0.4,
        track=0.4,
        provider_version="2.0NRT",
        raw_payload={"latitude": 19.54, "longitude": 101.10},
        monitoring_area_id=1,
        is_within_monitoring_scope=True,
        ingestion_run_id=1,
        dedup_fingerprint="a" * 64,
        created_at=datetime(2026, 1, 1, 6, 35),
        updated_at=datetime(2026, 1, 1, 6, 35),
    )


def test_satellite_hotspot_response_accepts_valid_data():
    response = SatelliteHotspotResponse(**_valid_hotspot_kwargs())

    assert response.hotspot_id == 1
    assert response.confidence_normalized == 80


def test_satellite_hotspot_response_reads_from_orm_instance():
    # Constructs a plain in-memory model instance -- no session, no engine,
    # no database connection, no inserted rows.
    instance = SatelliteHotspot(**_valid_hotspot_kwargs())

    response = SatelliteHotspotResponse.model_validate(instance)

    assert response.dedup_fingerprint == "a" * 64


def test_satellite_hotspot_response_rejects_extra_fields():
    kwargs = _valid_hotspot_kwargs()
    kwargs["unexpected_field"] = "x"

    with pytest.raises(ValidationError):
        SatelliteHotspotResponse(**kwargs)


@pytest.mark.parametrize("latitude", [-90.0001, 90.0001])
def test_satellite_hotspot_response_rejects_latitude_out_of_range(latitude):
    kwargs = _valid_hotspot_kwargs()
    kwargs["latitude"] = latitude

    with pytest.raises(ValidationError):
        SatelliteHotspotResponse(**kwargs)


@pytest.mark.parametrize("longitude", [-180.0001, 180.0001])
def test_satellite_hotspot_response_rejects_longitude_out_of_range(longitude):
    kwargs = _valid_hotspot_kwargs()
    kwargs["longitude"] = longitude

    with pytest.raises(ValidationError):
        SatelliteHotspotResponse(**kwargs)


@pytest.mark.parametrize("confidence_normalized", [-1, 101])
def test_satellite_hotspot_response_rejects_confidence_out_of_range(confidence_normalized):
    kwargs = _valid_hotspot_kwargs()
    kwargs["confidence_normalized"] = confidence_normalized

    with pytest.raises(ValidationError):
        SatelliteHotspotResponse(**kwargs)


def test_satellite_hotspot_response_accepts_null_confidence_normalized():
    kwargs = _valid_hotspot_kwargs()
    kwargs["confidence_normalized"] = None

    response = SatelliteHotspotResponse(**kwargs)

    assert response.confidence_normalized is None


def test_satellite_hotspot_response_dedup_fingerprint_length_enforced():
    kwargs = _valid_hotspot_kwargs()
    kwargs["dedup_fingerprint"] = "too-short"

    with pytest.raises(ValidationError):
        SatelliteHotspotResponse(**kwargs)


@pytest.mark.parametrize("day_night", ["D", "N"])
def test_satellite_hotspot_response_accepts_valid_day_night(day_night):
    kwargs = _valid_hotspot_kwargs()
    kwargs["day_night"] = day_night

    response = SatelliteHotspotResponse(**kwargs)

    assert response.day_night == day_night


def test_satellite_hotspot_response_accepts_null_day_night():
    kwargs = _valid_hotspot_kwargs()
    kwargs["day_night"] = None

    response = SatelliteHotspotResponse(**kwargs)

    assert response.day_night is None


@pytest.mark.parametrize("day_night", ["d", "n", "X", "DN", ""])
def test_satellite_hotspot_response_rejects_invalid_day_night(day_night):
    kwargs = _valid_hotspot_kwargs()
    kwargs["day_night"] = day_night

    with pytest.raises(ValidationError):
        SatelliteHotspotResponse(**kwargs)
