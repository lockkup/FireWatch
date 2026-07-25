from datetime import datetime

import sqlalchemy as sa
from sqlalchemy import CheckConstraint, DateTime, String

from app.core.constants import (
    BURN_PERMISSION_APPROVAL_REFERENCE_MAX_LENGTH,
    BURN_PERMISSION_CONTACT_PHONE_MAX_LENGTH,
    BURN_PERMISSION_RESPONSIBLE_NAME_MAX_LENGTH,
    BURN_PERMISSION_STATUS_MAX_LENGTH,
    BURN_PERMISSION_STATUSES,
    BURN_PERMISSION_TYPE_MAX_LENGTH,
)
from app.models.burn_permission import BurnPermission

# ---- Model metadata tests: SQLAlchemy metadata inspection only. No
# engine is created, no database connection is made, and no row is
# inserted anywhere in these tests.


def test_burn_permission_table_name():
    assert BurnPermission.__tablename__ == "burn_permission"


def test_burn_permission_has_documented_columns_only():
    columns = {c.name for c in BurnPermission.__table__.columns}
    assert columns == {
        "permission_id",
        "zone_id",
        "approval_reference",
        "permission_type",
        "start_datetime",
        "end_datetime",
        "responsible_name",
        "contact_phone",
        "permission_status",
        "created_at",
        "updated_at",
    }


def test_burn_permission_has_no_is_active_or_geometry_columns():
    columns = {c.name for c in BurnPermission.__table__.columns}
    assert "is_active" not in columns
    assert not any("geometry" in name for name in columns)


def test_burn_permission_primary_key():
    pk_columns = [c.name for c in BurnPermission.__table__.primary_key.columns]
    assert pk_columns == ["permission_id"]
    assert BurnPermission.__table__.c.permission_id.autoincrement in (True, "auto")


def test_burn_permission_zone_id_foreign_key():
    fks = list(BurnPermission.__table__.c.zone_id.foreign_keys)
    assert len(fks) == 1
    assert fks[0].target_fullname == "monitoring_zone.zone_id"
    assert BurnPermission.__table__.c.zone_id.nullable is False


def test_burn_permission_only_one_foreign_key():
    assert len(BurnPermission.__table__.foreign_keys) == 1


def test_burn_permission_identity_columns():
    table = BurnPermission.__table__

    assert isinstance(table.c.approval_reference.type, String)
    assert table.c.approval_reference.type.length == BURN_PERMISSION_APPROVAL_REFERENCE_MAX_LENGTH
    assert table.c.approval_reference.nullable is False
    assert table.c.approval_reference.unique is not True

    assert isinstance(table.c.permission_type.type, String)
    assert table.c.permission_type.type.length == BURN_PERMISSION_TYPE_MAX_LENGTH
    assert table.c.permission_type.nullable is False

    assert isinstance(table.c.responsible_name.type, String)
    assert table.c.responsible_name.type.length == BURN_PERMISSION_RESPONSIBLE_NAME_MAX_LENGTH
    assert table.c.responsible_name.nullable is False

    assert isinstance(table.c.contact_phone.type, String)
    assert table.c.contact_phone.type.length == BURN_PERMISSION_CONTACT_PHONE_MAX_LENGTH
    assert table.c.contact_phone.nullable is True


def test_burn_permission_datetime_columns_are_naive_datetime():
    table = BurnPermission.__table__
    assert isinstance(table.c.start_datetime.type, DateTime)
    assert table.c.start_datetime.nullable is False
    assert isinstance(table.c.end_datetime.type, DateTime)
    assert table.c.end_datetime.nullable is False


def test_burn_permission_status_column_defaults_pending():
    table = BurnPermission.__table__
    assert isinstance(table.c.permission_status.type, String)
    assert table.c.permission_status.type.length == BURN_PERMISSION_STATUS_MAX_LENGTH
    assert table.c.permission_status.nullable is False
    assert table.c.permission_status.server_default.arg == "pending"


def test_burn_permission_timestamps():
    table = BurnPermission.__table__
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
        for constraint in BurnPermission.__table__.constraints
        if isinstance(constraint, CheckConstraint)
    }


def test_burn_permission_status_check_matches_constant():
    checks = _check_constraints()
    assert "ck_burn_permission_status" in checks
    check_text = str(checks["ck_burn_permission_status"].sqltext)
    for value in BURN_PERMISSION_STATUSES:
        assert repr(value) in check_text


def test_burn_permission_status_check_excludes_future_and_expired():
    checks = _check_constraints()
    check_text = str(checks["ck_burn_permission_status"].sqltext)
    assert "future" not in check_text
    assert "expired" not in check_text


def test_burn_permission_statuses_constant_is_exactly_four_approved_values():
    assert BURN_PERMISSION_STATUSES == ("pending", "approved", "revoked", "cancelled")


def test_burn_permission_datetime_range_check():
    checks = _check_constraints()
    assert "ck_burn_permission_datetime_range" in checks
    assert "start_datetime < end_datetime" in str(
        checks["ck_burn_permission_datetime_range"].sqltext
    )


def test_burn_permission_has_exactly_two_check_constraints():
    assert len(_check_constraints()) == 2


def test_burn_permission_has_no_uniqueness_constraint():
    # Approved decision: overlapping permits are allowed, and
    # approval_reference is explicitly not globally unique.
    unique_constraints = [
        c for c in BurnPermission.__table__.constraints if isinstance(c, sa.UniqueConstraint)
    ]
    assert unique_constraints == []
    for column in BurnPermission.__table__.columns:
        assert column.unique is not True


def test_burn_permission_composite_index():
    indexes = {index.name: index for index in BurnPermission.__table__.indexes}
    assert "ix_burn_permission_zone_status_datetime_lookup" in indexes
    index = indexes["ix_burn_permission_zone_status_datetime_lookup"]
    assert [c.name for c in index.columns] == [
        "zone_id",
        "permission_status",
        "start_datetime",
        "end_datetime",
    ]


def test_burn_permission_has_exactly_one_index():
    # Composite index also serves as the FK-supporting index for zone_id
    # -- no redundant standalone zone_id index.
    assert len(BurnPermission.__table__.indexes) == 1


def test_burn_permission_model_has_no_deactivate_or_delete_method():
    # Hard delete is not supported; a permit is deactivated only by
    # changing permission_status via a future service, never by deleting
    # the row.
    assert not hasattr(BurnPermission, "delete")
    assert not hasattr(BurnPermission, "deactivate")


def test_burn_permission_docstring_documents_currently_valid_definition():
    docstring = BurnPermission.__doc__ or ""
    assert "approved" in docstring
    assert "inclusive" in docstring.lower()


def test_burn_permission_docstring_documents_derived_future_and_expired():
    docstring = BurnPermission.__doc__ or ""
    assert "derived" in docstring.lower()


def test_burn_permission_docstring_documents_overlap_and_no_hard_delete():
    docstring = BurnPermission.__doc__ or ""
    assert "allowed" in docstring
    assert "Hard delete is not supported" in docstring


def test_burn_permission_can_be_constructed_in_memory():
    # A plain in-memory model instance -- no session, no engine, no
    # database connection, no inserted row.
    permission = BurnPermission(
        zone_id=1,
        approval_reference="FICTIONAL-REF-0001",
        permission_type="agricultural",
        start_datetime=datetime(2026, 1, 1, 0, 0, 0),
        end_datetime=datetime(2026, 1, 2, 0, 0, 0),
        responsible_name="Fictional Responsible Person",
        permission_status="approved",
    )
    assert permission.approval_reference == "FICTIONAL-REF-0001"
    assert permission.permission_status == "approved"
    assert permission.contact_phone is None
