from sqlalchemy import Boolean, CheckConstraint, Computed, DateTime, Integer, SmallInteger, String
from sqlalchemy import UniqueConstraint as SaUniqueConstraint

from app.core.constants import (
    RISK_SCORING_POLICY_ACTIVE_SLOT_VALUE,
    RISK_SCORING_POLICY_BAND_NAME_MAX_LENGTH,
    RISK_SCORING_POLICY_VERSION_MAX_LENGTH,
)
from app.models.risk_scoring_policy import (
    ACTIVE_POLICY_SLOT_EXPRESSION,
    RiskScoringPolicyBandRecord,
    RiskScoringPolicyRecord,
)
from app.rules.risk_rule_engine import RiskScoringPolicy

# ---- Model metadata tests: SQLAlchemy metadata inspection only.
# No engine is created and no database connection is made anywhere here.


def test_risk_scoring_policy_table_name():
    assert RiskScoringPolicyRecord.__tablename__ == "risk_scoring_policy"


def test_risk_scoring_policy_band_table_name():
    assert RiskScoringPolicyBandRecord.__tablename__ == "risk_scoring_policy_band"


def test_risk_scoring_policy_has_documented_columns():
    columns = {c.name for c in RiskScoringPolicyRecord.__table__.columns}
    assert columns == {
        "policy_id",
        "policy_version",
        "score_min",
        "score_max",
        "permanent_source_adjustment",
        "burn_permission_adjustment",
        "is_active",
        "active_policy_slot",
        "created_at",
    }


def test_risk_scoring_policy_band_has_documented_columns():
    columns = {c.name for c in RiskScoringPolicyBandRecord.__table__.columns}
    assert columns == {"band_id", "policy_id", "band_name", "min_score", "max_score", "created_at"}


def test_risk_scoring_policy_primary_key():
    pk_columns = [c.name for c in RiskScoringPolicyRecord.__table__.primary_key.columns]
    assert pk_columns == ["policy_id"]
    assert RiskScoringPolicyRecord.__table__.c.policy_id.autoincrement in (True, "auto")


def test_risk_scoring_policy_band_primary_key():
    pk_columns = [c.name for c in RiskScoringPolicyBandRecord.__table__.primary_key.columns]
    assert pk_columns == ["band_id"]
    assert RiskScoringPolicyBandRecord.__table__.c.band_id.autoincrement in (True, "auto")


def test_risk_scoring_policy_version_column():
    column = RiskScoringPolicyRecord.__table__.c.policy_version
    assert isinstance(column.type, String)
    assert column.type.length == RISK_SCORING_POLICY_VERSION_MAX_LENGTH
    assert column.nullable is False


def test_risk_scoring_policy_score_and_adjustment_columns_are_integer_not_null():
    table = RiskScoringPolicyRecord.__table__
    for name in (
        "score_min",
        "score_max",
        "permanent_source_adjustment",
        "burn_permission_adjustment",
    ):
        column = table.c[name]
        assert isinstance(column.type, Integer)
        assert column.nullable is False


def test_risk_scoring_policy_is_active_column():
    column = RiskScoringPolicyRecord.__table__.c.is_active
    assert isinstance(column.type, Boolean)
    assert column.nullable is False
    assert column.server_default is not None


def test_risk_scoring_policy_created_at_column():
    column = RiskScoringPolicyRecord.__table__.c.created_at
    assert isinstance(column.type, DateTime)
    assert column.nullable is False
    assert column.server_default is not None


def test_risk_scoring_policy_has_no_updated_at_column():
    # Immutable-after-registration (approved decision 4) -- there is
    # nothing to timestamp an "update" for, matching audit_log's own
    # append-only precedent (no updated_at column either).
    columns = {c.name for c in RiskScoringPolicyRecord.__table__.columns}
    assert "updated_at" not in columns


# ---- generated active_policy_slot column -----------------------------------


def test_active_policy_slot_is_mapped_as_computed():
    column = RiskScoringPolicyRecord.__table__.c.active_policy_slot
    assert isinstance(column.computed, Computed)
    assert column.computed.persisted is True
    assert str(column.computed.sqltext) == ACTIVE_POLICY_SLOT_EXPRESSION


def test_active_policy_slot_expression_matches_documented_value():
    assert "is_active = 1" in ACTIVE_POLICY_SLOT_EXPRESSION
    assert f"THEN {RISK_SCORING_POLICY_ACTIVE_SLOT_VALUE} ELSE NULL" in ACTIVE_POLICY_SLOT_EXPRESSION


def test_active_policy_slot_is_nullable_small_integer():
    column = RiskScoringPolicyRecord.__table__.c.active_policy_slot
    assert isinstance(column.type, SmallInteger)
    assert column.nullable is True


# ---- constraints ------------------------------------------------------------


def _policy_unique_constraints() -> dict[str, SaUniqueConstraint]:
    return {
        constraint.name: constraint
        for constraint in RiskScoringPolicyRecord.__table__.constraints
        if isinstance(constraint, SaUniqueConstraint)
    }


def _policy_check_constraints() -> dict[str, CheckConstraint]:
    return {
        constraint.name: constraint
        for constraint in RiskScoringPolicyRecord.__table__.constraints
        if isinstance(constraint, CheckConstraint)
    }


def test_risk_scoring_policy_unique_constraints():
    unique = _policy_unique_constraints()
    assert set(unique) == {
        "uq_risk_scoring_policy_version",
        "uq_risk_scoring_policy_active_slot",
    }
    assert {c.name for c in unique["uq_risk_scoring_policy_version"].columns} == {"policy_version"}
    assert {c.name for c in unique["uq_risk_scoring_policy_active_slot"].columns} == {
        "active_policy_slot"
    }


def test_risk_scoring_policy_check_constraints():
    checks = _policy_check_constraints()
    assert set(checks) == {
        "ck_risk_scoring_policy_score_range",
        "ck_risk_scoring_policy_permanent_source_adjustment_non_positive",
        "ck_risk_scoring_policy_burn_permission_adjustment_non_positive",
    }
    assert "score_min <= score_max" in str(checks["ck_risk_scoring_policy_score_range"].sqltext)
    assert "permanent_source_adjustment <= 0" in str(
        checks["ck_risk_scoring_policy_permanent_source_adjustment_non_positive"].sqltext
    )
    assert "burn_permission_adjustment <= 0" in str(
        checks["ck_risk_scoring_policy_burn_permission_adjustment_non_positive"].sqltext
    )


def test_risk_scoring_policy_has_no_foreign_keys():
    assert list(RiskScoringPolicyRecord.__table__.foreign_keys) == []


def test_risk_scoring_policy_band_foreign_key():
    fks = list(RiskScoringPolicyBandRecord.__table__.c.policy_id.foreign_keys)
    assert len(fks) == 1
    assert fks[0].target_fullname == "risk_scoring_policy.policy_id"
    assert RiskScoringPolicyBandRecord.__table__.c.policy_id.nullable is False


def test_risk_scoring_policy_band_only_one_foreign_key():
    assert len(RiskScoringPolicyBandRecord.__table__.foreign_keys) == 1


def test_risk_scoring_policy_band_foreign_key_has_no_explicit_ondelete():
    fk = list(RiskScoringPolicyBandRecord.__table__.c.policy_id.foreign_keys)[0]
    assert fk.ondelete is None


def test_risk_scoring_policy_band_name_column():
    column = RiskScoringPolicyBandRecord.__table__.c.band_name
    assert isinstance(column.type, String)
    assert column.type.length == RISK_SCORING_POLICY_BAND_NAME_MAX_LENGTH
    assert column.nullable is False


def test_risk_scoring_policy_band_score_columns_are_integer_not_null():
    table = RiskScoringPolicyBandRecord.__table__
    for name in ("min_score", "max_score"):
        column = table.c[name]
        assert isinstance(column.type, Integer)
        assert column.nullable is False


def test_risk_scoring_policy_band_unique_constraint():
    unique = [
        c
        for c in RiskScoringPolicyBandRecord.__table__.constraints
        if isinstance(c, SaUniqueConstraint)
    ]
    assert len(unique) == 1
    assert unique[0].name == "uq_risk_scoring_policy_band_policy_band_name"
    assert {c.name for c in unique[0].columns} == {"policy_id", "band_name"}


def test_risk_scoring_policy_band_check_constraint():
    checks = {
        c.name: c
        for c in RiskScoringPolicyBandRecord.__table__.constraints
        if isinstance(c, CheckConstraint)
    }
    assert set(checks) == {"ck_risk_scoring_policy_band_score_range"}
    assert "min_score <= max_score" in str(checks["ck_risk_scoring_policy_band_score_range"].sqltext)


def test_risk_scoring_policy_band_composite_lookup_index():
    indexes = {index.name: index for index in RiskScoringPolicyBandRecord.__table__.indexes}
    assert "ix_risk_scoring_policy_band_policy_min_max_lookup" in indexes
    index = indexes["ix_risk_scoring_policy_band_policy_min_max_lookup"]
    assert [c.name for c in index.columns] == ["policy_id", "min_score", "max_score"]


def test_risk_scoring_policy_has_no_redundant_is_active_index():
    # Every active-policy lookup goes through the UNIQUE
    # active_policy_slot index instead (see
    # RiskScoringPolicyRepository.get_active()) -- no separate
    # standalone index on is_active is added.
    indexes = list(RiskScoringPolicyRecord.__table__.indexes)
    for index in indexes:
        assert [c.name for c in index.columns] != ["is_active"]


# ---- no relationship()/cascade-delete surface -------------------------


def test_risk_scoring_policy_declares_no_relationship_mapping():
    from sqlalchemy import inspect as sa_inspect

    mapper = sa_inspect(RiskScoringPolicyRecord)
    assert list(mapper.relationships) == []


def test_risk_scoring_policy_band_declares_no_relationship_mapping():
    from sqlalchemy import inspect as sa_inspect

    mapper = sa_inspect(RiskScoringPolicyBandRecord)
    assert list(mapper.relationships) == []


# ---- ORM class vs. pure Phase 3A dataclass: no ambiguous collision ---------


def test_orm_record_classes_are_distinct_from_pure_phase3a_dataclass():
    assert RiskScoringPolicyRecord is not RiskScoringPolicy
    assert RiskScoringPolicyRecord.__name__ != RiskScoringPolicy.__name__
    assert RiskScoringPolicyRecord.__name__ == "RiskScoringPolicyRecord"


def test_orm_record_class_names_end_with_record_suffix():
    assert RiskScoringPolicyRecord.__name__.endswith("Record")
    assert RiskScoringPolicyBandRecord.__name__.endswith("Record")


def test_pure_dataclass_is_not_a_sqlalchemy_mapped_class():
    from sqlalchemy import inspect as sa_inspect
    from sqlalchemy.exc import NoInspectionAvailable

    try:
        sa_inspect(RiskScoringPolicy)
        mapped = True
    except NoInspectionAvailable:
        mapped = False
    assert mapped is False
