from sqlalchemy import CHAR, JSON, Boolean, CheckConstraint, DateTime, Integer, String
from sqlalchemy import UniqueConstraint as SaUniqueConstraint

from app.core.constants import (
    HOTSPOT_RISK_EVALUATION_INPUT_FINGERPRINT_LENGTH,
    HOTSPOT_RISK_EVALUATION_RISK_LEVEL_MAX_LENGTH,
    HOTSPOT_RISK_EVALUATION_STATUS_MAX_LENGTH,
    RISK_SCORING_POLICY_VERSION_MAX_LENGTH,
)
from app.models.hotspot_risk_evaluation import HotspotRiskEvaluation

# ---- Model metadata tests: SQLAlchemy metadata inspection only.
# No engine is created and no database connection is made anywhere here.


def test_table_name():
    assert HotspotRiskEvaluation.__tablename__ == "hotspot_risk_evaluation"


def test_has_documented_columns():
    columns = {c.name for c in HotspotRiskEvaluation.__table__.columns}
    assert columns == {
        "evaluation_id",
        "hotspot_id",
        "policy_id",
        "policy_version",
        "input_fingerprint",
        "evaluation_status",
        "monitoring_area_id",
        "zone_id",
        "base_score",
        "zone_adjustment",
        "raw_score",
        "final_score",
        "risk_level",
        "contributions",
        "reason_codes",
        "confirmed_normal_source_ids",
        "valid_permission_ids",
        "requires_full_evaluation",
        "created_at",
    }


def test_primary_key():
    pk_columns = [c.name for c in HotspotRiskEvaluation.__table__.primary_key.columns]
    assert pk_columns == ["evaluation_id"]
    assert HotspotRiskEvaluation.__table__.c.evaluation_id.autoincrement in (True, "auto")


def test_hotspot_id_and_policy_id_not_nullable():
    table = HotspotRiskEvaluation.__table__
    assert table.c.hotspot_id.nullable is False
    assert table.c.policy_id.nullable is False


def test_policy_version_column():
    column = HotspotRiskEvaluation.__table__.c.policy_version
    assert isinstance(column.type, String)
    assert column.type.length == RISK_SCORING_POLICY_VERSION_MAX_LENGTH
    assert column.nullable is False


def test_input_fingerprint_column():
    column = HotspotRiskEvaluation.__table__.c.input_fingerprint
    assert isinstance(column.type, CHAR)
    assert column.type.length == HOTSPOT_RISK_EVALUATION_INPUT_FINGERPRINT_LENGTH
    assert column.nullable is False


def test_evaluation_status_column():
    column = HotspotRiskEvaluation.__table__.c.evaluation_status
    assert isinstance(column.type, String)
    assert column.type.length == HOTSPOT_RISK_EVALUATION_STATUS_MAX_LENGTH
    assert column.nullable is False


def test_monitoring_area_id_and_zone_id_are_nullable():
    table = HotspotRiskEvaluation.__table__
    assert table.c.monitoring_area_id.nullable is True
    assert table.c.zone_id.nullable is True


def test_score_fields_are_nullable_integer():
    table = HotspotRiskEvaluation.__table__
    for name in ("base_score", "zone_adjustment", "raw_score", "final_score"):
        column = table.c[name]
        assert isinstance(column.type, Integer)
        assert column.nullable is True


def test_risk_level_column():
    column = HotspotRiskEvaluation.__table__.c.risk_level
    assert isinstance(column.type, String)
    assert column.type.length == HOTSPOT_RISK_EVALUATION_RISK_LEVEL_MAX_LENGTH
    assert column.nullable is True


def test_json_columns_are_not_nullable():
    table = HotspotRiskEvaluation.__table__
    for name in (
        "contributions",
        "reason_codes",
        "confirmed_normal_source_ids",
        "valid_permission_ids",
    ):
        column = table.c[name]
        assert isinstance(column.type, JSON)
        assert column.nullable is False


def test_requires_full_evaluation_column():
    column = HotspotRiskEvaluation.__table__.c.requires_full_evaluation
    assert isinstance(column.type, Boolean)
    assert column.nullable is False


def test_created_at_column():
    column = HotspotRiskEvaluation.__table__.c.created_at
    assert isinstance(column.type, DateTime)
    assert column.nullable is False
    assert column.server_default is not None


def test_has_no_updated_at_column():
    # Append-only/immutable -- there is nothing to timestamp an "update"
    # for, matching risk_scoring_policy's and audit_log's own
    # append-only precedent.
    columns = {c.name for c in HotspotRiskEvaluation.__table__.columns}
    assert "updated_at" not in columns


# ---- constraints ------------------------------------------------------------


def _unique_constraints() -> dict[str, SaUniqueConstraint]:
    return {
        constraint.name: constraint
        for constraint in HotspotRiskEvaluation.__table__.constraints
        if isinstance(constraint, SaUniqueConstraint)
    }


def _check_constraints() -> dict[str, CheckConstraint]:
    return {
        constraint.name: constraint
        for constraint in HotspotRiskEvaluation.__table__.constraints
        if isinstance(constraint, CheckConstraint)
    }


def test_unique_identity_constraint():
    unique = _unique_constraints()
    assert set(unique) == {"uq_hotspot_risk_evaluation_identity"}
    assert {c.name for c in unique["uq_hotspot_risk_evaluation_identity"].columns} == {
        "hotspot_id",
        "policy_id",
        "input_fingerprint",
    }


def test_check_constraints_present():
    checks = _check_constraints()
    assert set(checks) == {
        "ck_hotspot_risk_evaluation_status_values",
        "ck_hotspot_risk_evaluation_status_field_consistency",
        "ck_hotspot_risk_evaluation_zone_requires_area",
        "ck_hotspot_risk_evaluation_requires_full_evaluation_true",
    }


def test_status_values_check_lists_all_three_statuses():
    checks = _check_constraints()
    text = str(checks["ck_hotspot_risk_evaluation_status_values"].sqltext)
    for status in ("scored", "outside_monitoring_scope", "configuration_error"):
        assert status in text


def test_status_field_consistency_check_covers_every_score_field():
    checks = _check_constraints()
    text = str(checks["ck_hotspot_risk_evaluation_status_field_consistency"].sqltext)
    assert "evaluation_status = 'scored'" in text
    for field in (
        "base_score",
        "zone_adjustment",
        "raw_score",
        "final_score",
        "risk_level",
        "zone_id",
        "monitoring_area_id",
    ):
        assert field in text


def test_zone_requires_area_check_text():
    checks = _check_constraints()
    text = str(checks["ck_hotspot_risk_evaluation_zone_requires_area"].sqltext)
    assert "zone_id IS NULL" in text
    assert "monitoring_area_id IS NOT NULL" in text


def test_requires_full_evaluation_check_forces_true():
    checks = _check_constraints()
    text = str(checks["ck_hotspot_risk_evaluation_requires_full_evaluation_true"].sqltext)
    assert "requires_full_evaluation = 1" in text


def test_risk_level_is_not_constrained_to_a_fixed_vocabulary():
    # A future policy version may introduce a different band vocabulary
    # (see docs/risk-scoring.md) -- risk_level must never be CHECK-
    # constrained to today's five band names.
    checks = _check_constraints()
    for check in checks.values():
        assert "risk_level IN" not in str(check.sqltext)


# ---- foreign keys -----------------------------------------------------


def test_foreign_key_targets():
    table = HotspotRiskEvaluation.__table__
    fk_by_column = {fk.parent.name: fk for fk in table.foreign_keys}
    assert fk_by_column["hotspot_id"].target_fullname == "satellite_hotspot.hotspot_id"
    assert fk_by_column["policy_id"].target_fullname == "risk_scoring_policy.policy_id"
    assert (
        fk_by_column["monitoring_area_id"].target_fullname
        == "monitoring_area.monitoring_area_id"
    )
    assert fk_by_column["zone_id"].target_fullname == "monitoring_zone.zone_id"


def test_exactly_four_foreign_keys():
    assert len(HotspotRiskEvaluation.__table__.foreign_keys) == 4


def test_no_foreign_key_has_explicit_ondelete():
    for fk in HotspotRiskEvaluation.__table__.foreign_keys:
        assert fk.ondelete is None


# ---- indexes ------------------------------------------------------------


def test_expected_indexes_present():
    indexes = {index.name: index for index in HotspotRiskEvaluation.__table__.indexes}
    assert set(indexes) == {
        "ix_hotspot_risk_evaluation_policy_id",
        "ix_hotspot_risk_evaluation_monitoring_area_id",
        "ix_hotspot_risk_evaluation_zone_id",
    }
    assert [c.name for c in indexes["ix_hotspot_risk_evaluation_policy_id"].columns] == [
        "policy_id"
    ]
    assert [
        c.name for c in indexes["ix_hotspot_risk_evaluation_monitoring_area_id"].columns
    ] == ["monitoring_area_id"]
    assert [c.name for c in indexes["ix_hotspot_risk_evaluation_zone_id"].columns] == [
        "zone_id"
    ]


def test_no_redundant_hotspot_id_index():
    # The UNIQUE (hotspot_id, policy_id, input_fingerprint) constraint
    # already leads with hotspot_id and serves every hotspot_id lookup
    # -- no separate standalone index on hotspot_id alone is added.
    indexes = list(HotspotRiskEvaluation.__table__.indexes)
    for index in indexes:
        assert [c.name for c in index.columns] != ["hotspot_id"]


# ---- no relationship()/cascade-delete surface -------------------------


def test_declares_no_relationship_mapping():
    from sqlalchemy import inspect as sa_inspect

    mapper = sa_inspect(HotspotRiskEvaluation)
    assert list(mapper.relationships) == []


# ---- immutability: no update/delete surface on the model itself -------


def test_model_class_has_no_extra_public_helper_methods():
    # A plain declarative model -- no update()/delete()/deactivate()
    # convenience method is ever added to the ORM class itself.
    public_attrs = {
        name
        for name in dir(HotspotRiskEvaluation)
        if not name.startswith("_") and name not in HotspotRiskEvaluation.__table__.columns
    }
    forbidden = {"update", "delete", "deactivate", "remove"}
    assert not (public_attrs & forbidden)
