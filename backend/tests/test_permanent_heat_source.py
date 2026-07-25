from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy import Boolean, CheckConstraint, DateTime, Integer, Numeric, String, Time

from app.core.constants import (
    PERMANENT_HEAT_SOURCE_NAME_MAX_LENGTH,
    PERMANENT_HEAT_SOURCE_TYPE_MAX_LENGTH,
    PERMANENT_HEAT_SOURCE_TYPES,
)
from app.models.permanent_heat_source import PermanentHeatSource

# ---- Model metadata tests: SQLAlchemy metadata inspection only. No
# engine is created, no database connection is made, and no row is
# inserted anywhere in these tests.


def test_permanent_heat_source_table_name():
    assert PermanentHeatSource.__tablename__ == "permanent_heat_source"


def test_permanent_heat_source_has_documented_columns_only():
    columns = {c.name for c in PermanentHeatSource.__table__.columns}
    assert columns == {
        "source_id",
        "zone_id",
        "source_name",
        "source_type",
        "latitude",
        "longitude",
        "radius_meter",
        "normal_start_time",
        "normal_end_time",
        "normal_frp_min",
        "normal_frp_max",
        "is_active",
        "created_at",
        "updated_at",
    }


def test_permanent_heat_source_primary_key():
    pk_columns = [c.name for c in PermanentHeatSource.__table__.primary_key.columns]
    assert pk_columns == ["source_id"]
    assert PermanentHeatSource.__table__.c.source_id.autoincrement in (True, "auto")


def test_permanent_heat_source_zone_id_foreign_key():
    fks = list(PermanentHeatSource.__table__.c.zone_id.foreign_keys)
    assert len(fks) == 1
    assert fks[0].target_fullname == "monitoring_zone.zone_id"
    assert PermanentHeatSource.__table__.c.zone_id.nullable is False


def test_permanent_heat_source_only_one_foreign_key():
    assert len(PermanentHeatSource.__table__.foreign_keys) == 1


def test_permanent_heat_source_name_and_type_columns():
    table = PermanentHeatSource.__table__
    assert isinstance(table.c.source_name.type, String)
    assert table.c.source_name.type.length == PERMANENT_HEAT_SOURCE_NAME_MAX_LENGTH
    assert table.c.source_name.nullable is False

    assert isinstance(table.c.source_type.type, String)
    assert table.c.source_type.type.length == PERMANENT_HEAT_SOURCE_TYPE_MAX_LENGTH
    assert table.c.source_type.nullable is False


def test_permanent_heat_source_coordinate_and_radius_types():
    # latitude/longitude reuse monitoring_zone's center_latitude/
    # center_longitude precision (Numeric(9, 6)); radius_meter reuses
    # monitoring_zone.radius_meter's precision (Numeric(10, 2)).
    table = PermanentHeatSource.__table__

    assert isinstance(table.c.latitude.type, Numeric)
    assert (table.c.latitude.type.precision, table.c.latitude.type.scale) == (9, 6)
    assert table.c.latitude.nullable is False

    assert isinstance(table.c.longitude.type, Numeric)
    assert (table.c.longitude.type.precision, table.c.longitude.type.scale) == (9, 6)
    assert table.c.longitude.nullable is False

    assert isinstance(table.c.radius_meter.type, Numeric)
    assert (table.c.radius_meter.type.precision, table.c.radius_meter.type.scale) == (10, 2)
    assert table.c.radius_meter.nullable is False


def test_permanent_heat_source_normal_time_columns_are_nullable_time():
    table = PermanentHeatSource.__table__
    assert isinstance(table.c.normal_start_time.type, Time)
    assert table.c.normal_start_time.nullable is True
    assert isinstance(table.c.normal_end_time.type, Time)
    assert table.c.normal_end_time.nullable is True


def test_permanent_heat_source_normal_frp_columns_match_satellite_hotspot_frp_precision():
    # SatelliteHotspot.frp is Numeric(8, 2) -- see app/models/satellite_hotspot.py.
    table = PermanentHeatSource.__table__
    assert isinstance(table.c.normal_frp_min.type, Numeric)
    assert (table.c.normal_frp_min.type.precision, table.c.normal_frp_min.type.scale) == (8, 2)
    assert table.c.normal_frp_min.nullable is True
    assert isinstance(table.c.normal_frp_max.type, Numeric)
    assert (table.c.normal_frp_max.type.precision, table.c.normal_frp_max.type.scale) == (8, 2)
    assert table.c.normal_frp_max.nullable is True


def test_permanent_heat_source_is_active_defaults_true():
    table = PermanentHeatSource.__table__
    assert isinstance(table.c.is_active.type, Boolean)
    assert table.c.is_active.nullable is False
    assert isinstance(table.c.is_active.server_default.arg, sa.True_)


def test_permanent_heat_source_timestamps():
    table = PermanentHeatSource.__table__
    assert isinstance(table.c.created_at.type, DateTime)
    assert table.c.created_at.nullable is False
    assert table.c.created_at.server_default is not None

    assert isinstance(table.c.updated_at.type, DateTime)
    assert table.c.updated_at.nullable is False
    assert table.c.updated_at.server_default is not None
    assert table.c.updated_at.onupdate is not None


def _check_constraints() -> dict[str, CheckConstraint]:
    return {
        constraint.name: constraint
        for constraint in PermanentHeatSource.__table__.constraints
        if isinstance(constraint, CheckConstraint)
    }


def test_permanent_heat_source_latitude_longitude_range_checks():
    checks = _check_constraints()
    assert "ck_permanent_heat_source_latitude_range" in checks
    assert "latitude >= -90 AND latitude <= 90" in str(
        checks["ck_permanent_heat_source_latitude_range"].sqltext
    )
    assert "ck_permanent_heat_source_longitude_range" in checks
    assert "longitude >= -180 AND longitude <= 180" in str(
        checks["ck_permanent_heat_source_longitude_range"].sqltext
    )


def test_permanent_heat_source_radius_meter_positive_check():
    checks = _check_constraints()
    assert "ck_permanent_heat_source_radius_meter_positive" in checks
    assert "radius_meter > 0" in str(
        checks["ck_permanent_heat_source_radius_meter_positive"].sqltext
    )


def test_permanent_heat_source_source_type_check_matches_constant():
    checks = _check_constraints()
    assert "ck_permanent_heat_source_source_type" in checks
    check_text = str(checks["ck_permanent_heat_source_source_type"].sqltext)
    for value in PERMANENT_HEAT_SOURCE_TYPES:
        assert repr(value) in check_text


def test_permanent_heat_source_types_constant_is_exactly_five_approved_values():
    assert PERMANENT_HEAT_SOURCE_TYPES == (
        "factory",
        "incinerator",
        "waste_site",
        "regular_burn_point",
        "other",
    )


def test_permanent_heat_source_normal_time_paired_check():
    checks = _check_constraints()
    assert "ck_permanent_heat_source_normal_time_paired" in checks
    check_text = str(checks["ck_permanent_heat_source_normal_time_paired"].sqltext)
    assert "normal_start_time IS NULL AND normal_end_time IS NULL" in check_text
    assert "normal_start_time IS NOT NULL AND normal_end_time IS NOT NULL" in check_text


def test_permanent_heat_source_normal_time_paired_check_does_not_require_ordering():
    # Approved decision: an overnight window can cross midnight, so there
    # is no start < end requirement.
    checks = _check_constraints()
    check_text = str(checks["ck_permanent_heat_source_normal_time_paired"].sqltext)
    assert "<" not in check_text


def test_permanent_heat_source_normal_frp_paired_check():
    checks = _check_constraints()
    assert "ck_permanent_heat_source_normal_frp_paired" in checks
    check_text = str(checks["ck_permanent_heat_source_normal_frp_paired"].sqltext)
    assert "normal_frp_min IS NULL AND normal_frp_max IS NULL" in check_text
    assert "normal_frp_min IS NOT NULL AND normal_frp_max IS NOT NULL" in check_text


def test_permanent_heat_source_normal_frp_range_check():
    checks = _check_constraints()
    assert "ck_permanent_heat_source_normal_frp_range" in checks
    check_text = str(checks["ck_permanent_heat_source_normal_frp_range"].sqltext)
    assert "normal_frp_min >= 0" in check_text
    assert "normal_frp_max >= normal_frp_min" in check_text
    # Defensive against MySQL's NULL/UNKNOWN CHECK semantics (the same
    # lesson documented in monitoring_zone's migration): the guard uses
    # an explicit IS NULL branch rather than relying on UNKNOWN
    # propagation alone.
    assert "normal_frp_min IS NULL" in check_text


def test_permanent_heat_source_has_exactly_seven_check_constraints():
    assert len(_check_constraints()) == 7


def test_permanent_heat_source_has_no_uniqueness_constraint():
    # Approved decision: overlapping heat sources are allowed, and
    # source_code was explicitly not added.
    unique_constraints = [
        c for c in PermanentHeatSource.__table__.constraints if isinstance(c, sa.UniqueConstraint)
    ]
    assert unique_constraints == []
    for column in PermanentHeatSource.__table__.columns:
        assert column.unique is not True


def test_permanent_heat_source_composite_index():
    indexes = {index.name: index for index in PermanentHeatSource.__table__.indexes}
    assert "ix_permanent_heat_source_zone_active_lookup" in indexes
    index = indexes["ix_permanent_heat_source_zone_active_lookup"]
    assert [c.name for c in index.columns] == ["zone_id", "is_active"]


def test_permanent_heat_source_has_no_standalone_is_active_index():
    for index in PermanentHeatSource.__table__.indexes:
        column_names = [c.name for c in index.columns]
        assert column_names != ["is_active"]


def test_permanent_heat_source_has_exactly_one_index():
    # Single composite index also serves as the FK-supporting index for
    # zone_id -- no redundant standalone zone_id index.
    assert len(PermanentHeatSource.__table__.indexes) == 1


def test_permanent_heat_source_model_has_no_deactivate_or_delete_method():
    # Hard delete is not supported anywhere in this phase; there is no
    # model-level delete/deactivate helper (deactivation is a plain
    # is_active attribute mutation via a future service, same as every
    # other table in this codebase).
    assert not hasattr(PermanentHeatSource, "delete")
    assert not hasattr(PermanentHeatSource, "deactivate")


def test_permanent_heat_source_docstring_documents_bangkok_local_time():
    assert "Asia/Bangkok" in (PermanentHeatSource.__doc__ or "")


def test_permanent_heat_source_docstring_documents_unknown_normal_range_semantics():
    docstring = PermanentHeatSource.__doc__ or ""
    assert "UNKNOWN" in docstring
    assert "full evaluation" in docstring


def test_permanent_heat_source_docstring_documents_overlap_and_no_hard_delete():
    docstring = PermanentHeatSource.__doc__ or ""
    assert "allowed" in docstring
    assert "Hard delete is not supported" in docstring


def test_permanent_heat_source_can_be_constructed_in_memory():
    # A plain in-memory model instance -- no session, no engine, no
    # database connection, no inserted row.
    source = PermanentHeatSource(
        zone_id=1,
        source_name="Fictional Test Factory",
        source_type="factory",
        latitude=Decimal("19.123456"),
        longitude=Decimal("100.123456"),
        radius_meter=Decimal("250.00"),
        is_active=True,
    )
    assert source.source_name == "Fictional Test Factory"
    assert source.source_type == "factory"
    assert source.normal_start_time is None
    assert source.normal_end_time is None
    assert source.normal_frp_min is None
    assert source.normal_frp_max is None
