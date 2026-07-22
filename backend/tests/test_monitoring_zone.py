from datetime import datetime

import pytest
import sqlalchemy as sa
from pydantic import ValidationError
from sqlalchemy import CHAR, JSON, Boolean, DateTime, Integer, Numeric, String

from app.core.constants import (
    MONITORING_ZONE_ALERT_ACTION_MAX_LENGTH,
    MONITORING_ZONE_GEOMETRY_TYPE_MAX_LENGTH,
    MONITORING_ZONE_GEOMETRY_VERSION_LENGTH,
    MONITORING_ZONE_NAME_MAX_LENGTH,
)
from app.models.monitoring_zone import MonitoringZone
from app.schemas.monitoring_zone import (
    MonitoringZoneCreate,
    MonitoringZoneResponse,
    MonitoringZoneUpdate,
)

# ---- Model metadata tests: SQLAlchemy metadata inspection only.
# No engine is created and no database connection is made anywhere here.

_SAMPLE_POLYGON_GEOJSON = {
    "type": "Polygon",
    "coordinates": [[[100.0, 19.0], [100.2, 19.0], [100.2, 19.2], [100.0, 19.2], [100.0, 19.0]]],
}
_SAMPLE_LINE_GEOJSON = {
    "type": "LineString",
    "coordinates": [[100.0, 19.0], [100.1, 19.05]],
}


def test_monitoring_zone_table_name():
    assert MonitoringZone.__tablename__ == "monitoring_zone"


def test_monitoring_zone_has_documented_columns():
    columns = {c.name for c in MonitoringZone.__table__.columns}
    assert columns == {
        "zone_id",
        "monitoring_area_id",
        "area_type_id",
        "zone_name",
        "geometry_type",
        "geometry_geojson",
        "geometry_version",
        "center_latitude",
        "center_longitude",
        "radius_meter",
        "buffer_meter",
        "risk_score_adjustment",
        "priority",
        "alert_action",
        "is_active",
        "created_at",
        "updated_at",
    }


def test_monitoring_zone_primary_key():
    pk_columns = [c.name for c in MonitoringZone.__table__.primary_key.columns]
    assert pk_columns == ["zone_id"]
    assert MonitoringZone.__table__.c.zone_id.autoincrement in (True, "auto")


def test_monitoring_zone_has_both_foreign_keys():
    # Unlike monitoring_area (no FKs documented at its phase),
    # monitoring_zone has exactly two: monitoring_area_id and
    # area_type_id (README.md section 15).
    foreign_keys = {fk.target_fullname for fk in MonitoringZone.__table__.foreign_keys}
    assert foreign_keys == {
        "monitoring_area.monitoring_area_id",
        "area_type.area_type_id",
    }


def test_monitoring_zone_foreign_keys_have_no_explicit_ondelete():
    for fk in MonitoringZone.__table__.foreign_keys:
        assert fk.ondelete is None


def test_monitoring_zone_column_types_and_constraints():
    table = MonitoringZone.__table__

    assert isinstance(table.c.monitoring_area_id.type, Integer)
    assert table.c.monitoring_area_id.nullable is False

    assert isinstance(table.c.area_type_id.type, Integer)
    assert table.c.area_type_id.nullable is False

    assert isinstance(table.c.zone_name.type, String)
    assert table.c.zone_name.type.length == MONITORING_ZONE_NAME_MAX_LENGTH
    assert table.c.zone_name.nullable is False
    assert table.c.zone_name.unique is not True  # no uniqueness -- display label only

    assert isinstance(table.c.geometry_type.type, String)
    assert table.c.geometry_type.type.length == MONITORING_ZONE_GEOMETRY_TYPE_MAX_LENGTH
    assert table.c.geometry_type.nullable is False

    assert isinstance(table.c.geometry_geojson.type, JSON)
    assert table.c.geometry_geojson.nullable is False

    assert isinstance(table.c.geometry_version.type, CHAR)
    assert table.c.geometry_version.type.length == MONITORING_ZONE_GEOMETRY_VERSION_LENGTH
    assert table.c.geometry_version.nullable is False

    assert isinstance(table.c.center_latitude.type, Numeric)
    assert table.c.center_latitude.nullable is False
    assert isinstance(table.c.center_longitude.type, Numeric)
    assert table.c.center_longitude.nullable is False

    assert isinstance(table.c.radius_meter.type, Numeric)
    assert table.c.radius_meter.nullable is True
    assert isinstance(table.c.buffer_meter.type, Numeric)
    assert table.c.buffer_meter.nullable is True

    assert isinstance(table.c.risk_score_adjustment.type, Integer)
    assert table.c.risk_score_adjustment.nullable is False

    assert isinstance(table.c.priority.type, Integer)
    assert table.c.priority.nullable is False

    assert isinstance(table.c.alert_action.type, String)
    assert table.c.alert_action.type.length == MONITORING_ZONE_ALERT_ACTION_MAX_LENGTH
    assert table.c.alert_action.nullable is True

    assert isinstance(table.c.is_active.type, Boolean)
    assert table.c.is_active.nullable is False

    assert isinstance(table.c.created_at.type, DateTime)
    assert table.c.created_at.nullable is False
    assert isinstance(table.c.updated_at.type, DateTime)
    assert table.c.updated_at.nullable is False


def test_monitoring_zone_server_default_values():
    table = MonitoringZone.__table__

    assert table.c.priority.server_default.arg == "0"
    assert table.c.risk_score_adjustment.server_default.arg == "0"
    assert isinstance(table.c.is_active.server_default.arg, sa.True_)
    assert table.c.created_at.server_default.arg.name == "now"
    assert table.c.updated_at.server_default.arg.name == "now"


def test_monitoring_zone_check_constraints_declared():
    check_constraint_names = {
        constraint.name
        for constraint in MonitoringZone.__table__.constraints
        if isinstance(constraint, sa.CheckConstraint)
    }
    assert check_constraint_names == {
        "ck_monitoring_zone_geometry_type",
        "ck_monitoring_zone_center_latitude_range",
        "ck_monitoring_zone_center_longitude_range",
        "ck_monitoring_zone_risk_score_adjustment_range",
        "ck_monitoring_zone_shape_specific_fields",
    }


def test_monitoring_zone_shape_specific_check_requires_explicit_not_null():
    # Mirrors migration 0006's corrected CHECK expression -- MySQL's
    # CHECK constraints treat `radius_meter > 0` as UNKNOWN (not a
    # violation) when radius_meter IS NULL, so an explicit IS NOT NULL
    # guard is required, not redundant, for circle/line zones.
    shape_check = next(
        constraint
        for constraint in MonitoringZone.__table__.constraints
        if isinstance(constraint, sa.CheckConstraint)
        and constraint.name == "ck_monitoring_zone_shape_specific_fields"
    )
    check_text = str(shape_check.sqltext)
    assert "radius_meter IS NOT NULL AND radius_meter > 0" in check_text
    assert "buffer_meter IS NOT NULL AND buffer_meter > 0" in check_text


def test_monitoring_zone_indexes_declared():
    index_names = {index.name for index in MonitoringZone.__table__.indexes}
    assert index_names == {
        "ix_monitoring_zone_monitoring_area_id",
        "ix_monitoring_zone_area_type_id",
        "ix_monitoring_zone_area_active_lookup",
    }


def test_monitoring_zone_no_unique_constraint_on_zone_name():
    unique_constraints = [
        constraint
        for constraint in MonitoringZone.__table__.constraints
        if isinstance(constraint, sa.UniqueConstraint)
    ]
    assert unique_constraints == []


# ---- Schema tests: pure Pydantic validation, no I/O. ------------------------


def test_monitoring_zone_create_valid_polygon():
    schema = MonitoringZoneCreate(
        monitoring_area_id=1,
        area_type_id=1,
        zone_name="Khun Nan Forest",
        geometry_type="polygon",
        geojson=_SAMPLE_POLYGON_GEOJSON,
    )
    assert schema.geometry_type == "polygon"
    assert schema.risk_score_adjustment == 0
    assert schema.priority == 0
    assert schema.is_active is True


def test_monitoring_zone_create_valid_circle():
    schema = MonitoringZoneCreate(
        monitoring_area_id=1,
        area_type_id=1,
        zone_name="Heat source buffer",
        geometry_type="circle",
        center_latitude=19.1,
        center_longitude=100.1,
        radius_meter=500,
    )
    assert schema.radius_meter == 500


def test_monitoring_zone_create_valid_line():
    schema = MonitoringZoneCreate(
        monitoring_area_id=1,
        area_type_id=1,
        zone_name="Ridge trail",
        geometry_type="line",
        geojson=_SAMPLE_LINE_GEOJSON,
        buffer_meter=200,
    )
    assert schema.buffer_meter == 200


def test_monitoring_zone_create_rejects_point_geometry_type():
    with pytest.raises(ValidationError):
        MonitoringZoneCreate(
            monitoring_area_id=1,
            area_type_id=1,
            zone_name="Some point",
            geometry_type="point",
            center_latitude=19.0,
            center_longitude=100.0,
        )


def test_monitoring_zone_create_rejects_polygon_with_radius_meter():
    with pytest.raises(ValidationError):
        MonitoringZoneCreate(
            monitoring_area_id=1,
            area_type_id=1,
            zone_name="Bad polygon",
            geometry_type="polygon",
            geojson=_SAMPLE_POLYGON_GEOJSON,
            radius_meter=500,
        )


def test_monitoring_zone_create_rejects_circle_missing_radius():
    with pytest.raises(ValidationError):
        MonitoringZoneCreate(
            monitoring_area_id=1,
            area_type_id=1,
            zone_name="Bad circle",
            geometry_type="circle",
            center_latitude=19.0,
            center_longitude=100.0,
        )


def test_monitoring_zone_create_rejects_circle_with_geojson():
    with pytest.raises(ValidationError):
        MonitoringZoneCreate(
            monitoring_area_id=1,
            area_type_id=1,
            zone_name="Bad circle",
            geometry_type="circle",
            center_latitude=19.0,
            center_longitude=100.0,
            radius_meter=500,
            geojson=_SAMPLE_POLYGON_GEOJSON,
        )


def test_monitoring_zone_create_rejects_circle_with_buffer_meter():
    with pytest.raises(ValidationError):
        MonitoringZoneCreate(
            monitoring_area_id=1,
            area_type_id=1,
            zone_name="Bad circle",
            geometry_type="circle",
            center_latitude=19.0,
            center_longitude=100.0,
            radius_meter=500,
            buffer_meter=200,
        )


def test_monitoring_zone_create_rejects_line_missing_buffer():
    with pytest.raises(ValidationError):
        MonitoringZoneCreate(
            monitoring_area_id=1,
            area_type_id=1,
            zone_name="Bad line",
            geometry_type="line",
            geojson=_SAMPLE_LINE_GEOJSON,
        )


def test_monitoring_zone_create_rejects_line_with_radius_meter():
    with pytest.raises(ValidationError):
        MonitoringZoneCreate(
            monitoring_area_id=1,
            area_type_id=1,
            zone_name="Bad line",
            geometry_type="line",
            geojson=_SAMPLE_LINE_GEOJSON,
            buffer_meter=200,
            radius_meter=500,
        )


def test_monitoring_zone_create_rejects_zero_buffer_meter():
    with pytest.raises(ValidationError):
        MonitoringZoneCreate(
            monitoring_area_id=1,
            area_type_id=1,
            zone_name="Bad line",
            geometry_type="line",
            geojson=_SAMPLE_LINE_GEOJSON,
            buffer_meter=0,
        )


def test_monitoring_zone_create_rejects_negative_buffer_meter():
    with pytest.raises(ValidationError):
        MonitoringZoneCreate(
            monitoring_area_id=1,
            area_type_id=1,
            zone_name="Bad line",
            geometry_type="line",
            geojson=_SAMPLE_LINE_GEOJSON,
            buffer_meter=-1,
        )


def test_monitoring_zone_create_rejects_polygon_with_buffer_meter():
    with pytest.raises(ValidationError):
        MonitoringZoneCreate(
            monitoring_area_id=1,
            area_type_id=1,
            zone_name="Bad polygon",
            geometry_type="polygon",
            geojson=_SAMPLE_POLYGON_GEOJSON,
            buffer_meter=200,
        )


def test_monitoring_zone_create_rejects_negative_radius():
    with pytest.raises(ValidationError):
        MonitoringZoneCreate(
            monitoring_area_id=1,
            area_type_id=1,
            zone_name="Bad circle",
            geometry_type="circle",
            center_latitude=19.0,
            center_longitude=100.0,
            radius_meter=-1,
        )


def test_monitoring_zone_create_rejects_zero_radius():
    with pytest.raises(ValidationError):
        MonitoringZoneCreate(
            monitoring_area_id=1,
            area_type_id=1,
            zone_name="Bad circle",
            geometry_type="circle",
            center_latitude=19.0,
            center_longitude=100.0,
            radius_meter=0,
        )


def test_monitoring_zone_create_rejects_risk_score_adjustment_out_of_range():
    with pytest.raises(ValidationError):
        MonitoringZoneCreate(
            monitoring_area_id=1,
            area_type_id=1,
            zone_name="Too extreme",
            geometry_type="polygon",
            geojson=_SAMPLE_POLYGON_GEOJSON,
            risk_score_adjustment=101,
        )


def test_monitoring_zone_create_accepts_negative_risk_score_adjustment():
    schema = MonitoringZoneCreate(
        monitoring_area_id=1,
        area_type_id=1,
        zone_name="Firebreak",
        geometry_type="polygon",
        geojson=_SAMPLE_POLYGON_GEOJSON,
        risk_score_adjustment=-50,
    )
    assert schema.risk_score_adjustment == -50


def test_monitoring_zone_create_rejects_extra_fields():
    with pytest.raises(ValidationError):
        MonitoringZoneCreate(
            monitoring_area_id=1,
            area_type_id=1,
            zone_name="Extra",
            geometry_type="polygon",
            geojson=_SAMPLE_POLYGON_GEOJSON,
            unexpected_field="x",
        )


def test_monitoring_zone_update_rejects_empty_request():
    with pytest.raises(ValidationError):
        MonitoringZoneUpdate()


def test_monitoring_zone_update_accepts_single_field():
    schema = MonitoringZoneUpdate(priority=5)
    assert schema.priority == 5
    assert schema.model_fields_set == {"priority"}


def test_monitoring_zone_update_rejects_extra_fields():
    with pytest.raises(ValidationError):
        MonitoringZoneUpdate(unexpected_field="x")


def test_monitoring_zone_response_reads_from_orm_instance():
    instance = MonitoringZone(
        zone_id=1,
        monitoring_area_id=1,
        area_type_id=1,
        zone_name="Khun Nan Forest",
        geometry_type="polygon",
        geometry_geojson=_SAMPLE_POLYGON_GEOJSON,
        geometry_version="a" * 64,
        center_latitude=19.1,
        center_longitude=100.1,
        radius_meter=None,
        buffer_meter=None,
        risk_score_adjustment=30,
        priority=0,
        alert_action=None,
        is_active=True,
        created_at=datetime(2026, 1, 1),
        updated_at=datetime(2026, 1, 1),
    )

    response = MonitoringZoneResponse.model_validate(instance)

    assert response.zone_id == 1
    assert response.geometry_version == "a" * 64
    assert response.risk_score_adjustment == 30
