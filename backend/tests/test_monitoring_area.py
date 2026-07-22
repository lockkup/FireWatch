from datetime import datetime

import pytest
from pydantic import ValidationError
from sqlalchemy import JSON, Boolean, DateTime, Numeric, String

from app.core.constants import (
    MONITORING_AREA_BOUNDARY_SOURCE_MAX_LENGTH,
    MONITORING_AREA_BOUNDARY_VERSION_MAX_LENGTH,
    MONITORING_AREA_CODE_MAX_LENGTH,
    MONITORING_AREA_DISTRICT_NAME_MAX_LENGTH,
    MONITORING_AREA_NAME_MAX_LENGTH,
    MONITORING_AREA_PROVINCE_NAME_MAX_LENGTH,
)
from app.models.monitoring_area import MonitoringArea
from app.schemas.monitoring_area import (
    MonitoringAreaCreate,
    MonitoringAreaResponse,
    MonitoringAreaUpdate,
)

# ---- Model metadata tests: SQLAlchemy metadata inspection only.
# No engine is created and no database connection is made anywhere here.


def test_monitoring_area_table_name():
    assert MonitoringArea.__tablename__ == "monitoring_area"


def test_monitoring_area_has_documented_columns():
    columns = {c.name for c in MonitoringArea.__table__.columns}
    assert columns == {
        "monitoring_area_id",
        "area_code",
        "area_name",
        "province_name",
        "district_name",
        "boundary_geojson",
        "boundary_source",
        "boundary_version",
        "buffer_meter",
        "is_active",
        "created_at",
        "updated_at",
    }


def test_monitoring_area_primary_key():
    pk_columns = [c.name for c in MonitoringArea.__table__.primary_key.columns]
    assert pk_columns == ["monitoring_area_id"]
    assert MonitoringArea.__table__.c.monitoring_area_id.autoincrement in (True, "auto")


def test_monitoring_area_column_types_and_constraints():
    table = MonitoringArea.__table__

    assert isinstance(table.c.area_code.type, String)
    assert table.c.area_code.type.length == MONITORING_AREA_CODE_MAX_LENGTH
    assert table.c.area_code.nullable is False
    assert table.c.area_code.unique is True

    assert isinstance(table.c.area_name.type, String)
    assert table.c.area_name.type.length == MONITORING_AREA_NAME_MAX_LENGTH
    assert table.c.area_name.nullable is False

    assert isinstance(table.c.province_name.type, String)
    assert table.c.province_name.type.length == MONITORING_AREA_PROVINCE_NAME_MAX_LENGTH
    assert table.c.province_name.nullable is False

    assert isinstance(table.c.district_name.type, String)
    assert table.c.district_name.type.length == MONITORING_AREA_DISTRICT_NAME_MAX_LENGTH
    assert table.c.district_name.nullable is False

    assert isinstance(table.c.boundary_geojson.type, JSON)
    assert table.c.boundary_geojson.nullable is True

    assert isinstance(table.c.boundary_source.type, String)
    assert table.c.boundary_source.type.length == MONITORING_AREA_BOUNDARY_SOURCE_MAX_LENGTH
    assert table.c.boundary_source.nullable is True

    assert isinstance(table.c.boundary_version.type, String)
    assert table.c.boundary_version.type.length == MONITORING_AREA_BOUNDARY_VERSION_MAX_LENGTH
    assert table.c.boundary_version.nullable is True

    assert isinstance(table.c.buffer_meter.type, Numeric)
    assert table.c.buffer_meter.nullable is False

    assert isinstance(table.c.is_active.type, Boolean)
    assert table.c.is_active.nullable is False

    assert isinstance(table.c.created_at.type, DateTime)
    assert table.c.created_at.nullable is False
    assert isinstance(table.c.updated_at.type, DateTime)
    assert table.c.updated_at.nullable is False


def test_monitoring_area_server_default_values_unchanged():
    import sqlalchemy as sa

    table = MonitoringArea.__table__

    assert table.c.buffer_meter.server_default.arg == "0"
    assert isinstance(table.c.is_active.server_default.arg, sa.True_)
    assert table.c.created_at.server_default.arg.name == "now"
    assert table.c.updated_at.server_default.arg.name == "now"


def test_monitoring_area_has_no_foreign_keys():
    # No foreign key is documented for monitoring_area at this phase
    # (README.md section 15). The area_type_id / monitoring_area_id FKs
    # only appear later on monitoring_zone, which is out of scope here.
    assert list(MonitoringArea.__table__.foreign_keys) == []


# ---- Schema tests: pure Pydantic validation, no I/O.
# buffer_meter is the documented distance/radius-style field for this
# entity (monitoring_area has no latitude/longitude or effective-date
# fields in README.md section 15), so it is what gets range-validated.


def test_monitoring_area_create_valid_input():
    schema = MonitoringAreaCreate(
        area_code="AREA-001",
        area_name="Khun Nan",
        province_name="Nan",
        district_name="Chaloem Phra Kiat",
        buffer_meter=500,
    )

    assert schema.area_code == "AREA-001"
    assert schema.buffer_meter == 500
    assert schema.is_active is True


def test_monitoring_area_create_rejects_extra_fields():
    with pytest.raises(ValidationError):
        MonitoringAreaCreate(
            area_code="AREA-001",
            area_name="Khun Nan",
            province_name="Nan",
            district_name="Chaloem Phra Kiat",
            unexpected_field="x",
        )


def test_monitoring_area_create_rejects_negative_buffer_meter():
    with pytest.raises(ValidationError):
        MonitoringAreaCreate(
            area_code="AREA-001",
            area_name="Khun Nan",
            province_name="Nan",
            district_name="Chaloem Phra Kiat",
            buffer_meter=-1,
        )


def test_monitoring_area_create_rejects_area_code_too_long():
    with pytest.raises(ValidationError):
        MonitoringAreaCreate(
            area_code="x" * (MONITORING_AREA_CODE_MAX_LENGTH + 1),
            area_name="Khun Nan",
            province_name="Nan",
            district_name="Chaloem Phra Kiat",
        )


def test_monitoring_area_create_rejects_empty_area_name():
    with pytest.raises(ValidationError):
        MonitoringAreaCreate(
            area_code="AREA-001",
            area_name="",
            province_name="Nan",
            district_name="Chaloem Phra Kiat",
        )


def test_monitoring_area_create_rejects_boundary_geojson():
    # Phase 2.5 (Monitoring Area and Area Type Management API) must not
    # accept polygon-boundary data -- that belongs to Phase 2.6's
    # boundary-import feature. boundary_geojson remains readable on
    # MonitoringAreaResponse (see
    # test_monitoring_area_response_exposes_boundary_geojson below) but
    # is no longer part of MonitoringAreaCreate.
    with pytest.raises(ValidationError):
        MonitoringAreaCreate(
            area_code="AREA-001",
            area_name="Khun Nan",
            province_name="Nan",
            district_name="Chaloem Phra Kiat",
            boundary_geojson={"type": "Polygon", "coordinates": [[[100.0, 19.0], [100.1, 19.0], [100.1, 19.1]]]},
        )


def test_monitoring_area_update_rejects_boundary_geojson():
    with pytest.raises(ValidationError):
        MonitoringAreaUpdate(
            boundary_geojson={"type": "Polygon", "coordinates": [[[100.0, 19.0], [100.1, 19.0], [100.1, 19.1]]]},
        )


def test_monitoring_area_update_rejects_empty_request():
    with pytest.raises(ValidationError):
        MonitoringAreaUpdate()


def test_monitoring_area_update_accepts_single_field():
    schema = MonitoringAreaUpdate(buffer_meter=750)

    assert schema.buffer_meter == 750
    assert schema.model_fields_set == {"buffer_meter"}


def test_monitoring_area_update_rejects_extra_fields():
    with pytest.raises(ValidationError):
        MonitoringAreaUpdate(unexpected_field="x")


def test_monitoring_area_response_reads_from_orm_instance():
    # Constructs a plain in-memory model instance -- no session, no engine,
    # no database connection.
    instance = MonitoringArea(
        monitoring_area_id=1,
        area_code="AREA-001",
        area_name="Khun Nan",
        province_name="Nan",
        district_name="Chaloem Phra Kiat",
        boundary_geojson=None,
        boundary_source=None,
        boundary_version=None,
        buffer_meter=500,
        is_active=True,
        created_at=datetime(2026, 1, 1),
        updated_at=datetime(2026, 1, 1),
    )

    response = MonitoringAreaResponse.model_validate(instance)

    assert response.monitoring_area_id == 1
    assert response.area_code == "AREA-001"


def test_monitoring_area_response_exposes_boundary_geojson():
    # boundary_geojson is a pre-existing, already-documented part of the
    # response contract -- Phase 2.5 only removes it from Create/Update,
    # never from the response.
    instance = MonitoringArea(
        monitoring_area_id=1,
        area_code="AREA-001",
        area_name="Khun Nan",
        province_name="Nan",
        district_name="Chaloem Phra Kiat",
        boundary_geojson={"type": "Polygon", "coordinates": [[[100.0, 19.0], [100.1, 19.0], [100.1, 19.1]]]},
        boundary_source=None,
        boundary_version=None,
        buffer_meter=500,
        is_active=True,
        created_at=datetime(2026, 1, 1),
        updated_at=datetime(2026, 1, 1),
    )

    response = MonitoringAreaResponse.model_validate(instance)

    assert response.boundary_geojson["type"] == "Polygon"
