from sqlalchemy import CheckConstraint, DateTime, Integer, String
from sqlalchemy import UniqueConstraint as SaUniqueConstraint

from app.core.constants import (
    FIRE_ALERT_GENERATION_POLICY_VERSION_MAX_LENGTH,
    FIRE_ALERT_SEVERITY_MAX_LENGTH,
    FIRE_ALERT_STATUS_MAX_LENGTH,
    FIRE_ALERT_TYPE_MAX_LENGTH,
)
from app.models.fire_alert import FireAlert

# ---- Model metadata tests: SQLAlchemy metadata inspection only. No
# engine is created and no database connection is made anywhere here.


def test_table_name():
    assert FireAlert.__tablename__ == "fire_alert"


def test_has_documented_columns():
    columns = {c.name for c in FireAlert.__table__.columns}
    assert columns == {
        "alert_id",
        "risk_evaluation_id",
        "hotspot_id",
        "monitoring_area_id",
        "zone_id",
        "alert_type",
        "severity",
        "risk_score",
        "alert_status",
        "generation_policy_version",
        "created_at",
        "updated_at",
        "acknowledged_at",
        "acknowledged_by",
        "resolved_at",
        "resolved_by",
    }


def test_primary_key():
    pk_columns = [c.name for c in FireAlert.__table__.primary_key.columns]
    assert pk_columns == ["alert_id"]
    assert FireAlert.__table__.c.alert_id.autoincrement in (True, "auto")


def test_risk_evaluation_id_and_hotspot_id_not_nullable():
    table = FireAlert.__table__
    assert table.c.risk_evaluation_id.nullable is False
    assert table.c.hotspot_id.nullable is False


def test_monitoring_area_id_and_zone_id_are_nullable():
    table = FireAlert.__table__
    assert table.c.monitoring_area_id.nullable is True
    assert table.c.zone_id.nullable is True


def test_alert_type_column():
    column = FireAlert.__table__.c.alert_type
    assert isinstance(column.type, String)
    assert column.type.length == FIRE_ALERT_TYPE_MAX_LENGTH
    assert column.nullable is False


def test_severity_column():
    column = FireAlert.__table__.c.severity
    assert isinstance(column.type, String)
    assert column.type.length == FIRE_ALERT_SEVERITY_MAX_LENGTH
    assert column.nullable is False


def test_risk_score_column():
    column = FireAlert.__table__.c.risk_score
    assert isinstance(column.type, Integer)
    assert column.nullable is False


def test_alert_status_column_defaults_to_open():
    column = FireAlert.__table__.c.alert_status
    assert isinstance(column.type, String)
    assert column.type.length == FIRE_ALERT_STATUS_MAX_LENGTH
    assert column.nullable is False
    assert column.server_default is not None
    assert "open" in str(column.server_default.arg)


def test_generation_policy_version_column():
    column = FireAlert.__table__.c.generation_policy_version
    assert isinstance(column.type, String)
    assert column.type.length == FIRE_ALERT_GENERATION_POLICY_VERSION_MAX_LENGTH
    assert column.nullable is False


def test_created_at_and_updated_at_columns():
    table = FireAlert.__table__
    for name in ("created_at", "updated_at"):
        column = table.c[name]
        assert isinstance(column.type, DateTime)
        assert column.nullable is False
        assert column.server_default is not None


# ---- constraints ------------------------------------------------------------


def _unique_constraints() -> dict[str, SaUniqueConstraint]:
    return {
        constraint.name: constraint
        for constraint in FireAlert.__table__.constraints
        if isinstance(constraint, SaUniqueConstraint)
    }


def _check_constraints() -> dict[str, CheckConstraint]:
    return {
        constraint.name: constraint
        for constraint in FireAlert.__table__.constraints
        if isinstance(constraint, CheckConstraint)
    }


def test_unique_risk_evaluation_id_constraint():
    unique = _unique_constraints()
    assert set(unique) == {"uq_fire_alert_risk_evaluation_id"}
    assert {c.name for c in unique["uq_fire_alert_risk_evaluation_id"].columns} == {
        "risk_evaluation_id"
    }


def test_check_constraints_present():
    checks = _check_constraints()
    assert set(checks) == {
        "ck_fire_alert_type_values",
        "ck_fire_alert_severity_values",
        "ck_fire_alert_status_values",
        "ck_fire_alert_risk_score_range",
        "ck_fire_alert_acknowledged_pairing",
        "ck_fire_alert_resolved_pairing",
        "ck_fire_alert_status_lifecycle_consistency",
        "ck_fire_alert_resolved_after_acknowledged",
    }


# ---- Phase 3D: lifecycle fields -----------------------------------------


def test_lifecycle_columns_are_nullable():
    table = FireAlert.__table__
    for column_name in ("acknowledged_at", "acknowledged_by", "resolved_at", "resolved_by"):
        assert table.c[column_name].nullable is True


def test_acknowledged_pairing_check_mentions_both_columns():
    checks = _check_constraints()
    text = str(checks["ck_fire_alert_acknowledged_pairing"].sqltext)
    assert "acknowledged_at" in text
    assert "acknowledged_by" in text


def test_resolved_pairing_check_mentions_both_columns():
    checks = _check_constraints()
    text = str(checks["ck_fire_alert_resolved_pairing"].sqltext)
    assert "resolved_at" in text
    assert "resolved_by" in text


def test_status_lifecycle_consistency_check_covers_every_status():
    checks = _check_constraints()
    text = str(checks["ck_fire_alert_status_lifecycle_consistency"].sqltext)
    for status in ("open", "acknowledged", "resolved"):
        assert status in text


def test_resolved_after_acknowledged_check_present():
    checks = _check_constraints()
    text = str(checks["ck_fire_alert_resolved_after_acknowledged"].sqltext)
    assert "resolved_at" in text
    assert "acknowledged_at" in text


def test_alert_type_check_only_allows_fire_risk():
    checks = _check_constraints()
    text = str(checks["ck_fire_alert_type_values"].sqltext)
    assert "fire_risk" in text


def test_severity_check_only_allows_high_and_critical():
    checks = _check_constraints()
    text = str(checks["ck_fire_alert_severity_values"].sqltext)
    assert "high" in text
    assert "critical" in text
    assert "low" not in text
    assert "medium" not in text


def test_status_check_allows_lifecycle_values():
    checks = _check_constraints()
    text = str(checks["ck_fire_alert_status_values"].sqltext)
    for status in ("open", "acknowledged", "resolved"):
        assert status in text


def test_risk_score_range_check_matches_project_scale():
    checks = _check_constraints()
    text = str(checks["ck_fire_alert_risk_score_range"].sqltext)
    assert "0" in text
    assert "100" in text


# ---- foreign keys -----------------------------------------------------


def test_foreign_key_targets():
    table = FireAlert.__table__
    fk_by_column = {fk.parent.name: fk for fk in table.foreign_keys}
    assert (
        fk_by_column["risk_evaluation_id"].target_fullname
        == "hotspot_risk_evaluation.evaluation_id"
    )
    assert fk_by_column["hotspot_id"].target_fullname == "satellite_hotspot.hotspot_id"
    assert (
        fk_by_column["monitoring_area_id"].target_fullname
        == "monitoring_area.monitoring_area_id"
    )
    assert fk_by_column["zone_id"].target_fullname == "monitoring_zone.zone_id"
    assert fk_by_column["acknowledged_by"].target_fullname == "app_user.user_id"
    assert fk_by_column["resolved_by"].target_fullname == "app_user.user_id"


def test_exactly_six_foreign_keys():
    assert len(FireAlert.__table__.foreign_keys) == 6


def test_no_foreign_key_has_explicit_ondelete():
    for fk in FireAlert.__table__.foreign_keys:
        assert fk.ondelete is None


# ---- indexes ------------------------------------------------------------


def test_expected_indexes_present():
    indexes = {index.name: index for index in FireAlert.__table__.indexes}
    assert set(indexes) == {
        "ix_fire_alert_hotspot_id",
        "ix_fire_alert_monitoring_area_id",
        "ix_fire_alert_zone_id",
        "ix_fire_alert_alert_status",
        "ix_fire_alert_created_at_alert_id",
    }


# ---- no relationship()/cascade-delete surface -------------------------


def test_declares_no_relationship_mapping():
    from sqlalchemy import inspect as sa_inspect

    mapper = sa_inspect(FireAlert)
    assert list(mapper.relationships) == []


# ---- no update/delete/lifecycle-mutation surface on the model itself --


def test_model_class_has_no_lifecycle_mutation_methods():
    public_attrs = {
        name
        for name in dir(FireAlert)
        if not name.startswith("_") and name not in FireAlert.__table__.columns
    }
    forbidden = {"update", "delete", "acknowledge", "resolve", "remove"}
    assert not (public_attrs & forbidden)


def test_no_forbidden_columns_present():
    # No raw message body, personal contact data, exception text, URL,
    # credential, or notification destination is ever stored.
    columns = {c.name for c in FireAlert.__table__.columns}
    forbidden_substrings = (
        "message",
        "body",
        "phone",
        "email",
        "url",
        "password",
        "secret",
        "token",
        "webhook",
        "destination",
        "exception",
        "traceback",
    )
    for column_name in columns:
        for forbidden in forbidden_substrings:
            assert forbidden not in column_name.lower()
