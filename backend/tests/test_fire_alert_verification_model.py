from sqlalchemy import CheckConstraint, DateTime, Integer, String

from app.core.constants import (
    FIRE_ALERT_VERIFICATION_NOTE_MAX_LENGTH,
    FIRE_ALERT_VERIFICATION_OBSERVATION_METHOD_MAX_LENGTH,
    FIRE_ALERT_VERIFICATION_OUTCOME_MAX_LENGTH,
    FIRE_ALERT_VERIFICATION_REVIEW_STATUS_MAX_LENGTH,
)
from app.models.fire_alert_verification import FireAlertVerification

# ---- Model metadata tests: SQLAlchemy metadata inspection only. No
# engine is created and no database connection is made anywhere here.


def test_table_name():
    assert FireAlertVerification.__tablename__ == "fire_alert_verification"


def test_has_documented_columns():
    columns = {c.name for c in FireAlertVerification.__table__.columns}
    assert columns == {
        "verification_id",
        "alert_id",
        "outcome",
        "observation_method",
        "observed_at_utc",
        "verification_note",
        "review_status",
        "submitted_by",
        "submitted_at",
        "reviewed_by",
        "reviewed_at",
        "review_note",
        "created_at",
        "updated_at",
    }


def test_primary_key():
    pk_columns = [c.name for c in FireAlertVerification.__table__.primary_key.columns]
    assert pk_columns == ["verification_id"]
    assert FireAlertVerification.__table__.c.verification_id.autoincrement in (True, "auto")


def test_required_columns_not_nullable():
    table = FireAlertVerification.__table__
    for name in (
        "alert_id",
        "outcome",
        "observation_method",
        "observed_at_utc",
        "review_status",
        "submitted_by",
        "submitted_at",
        "created_at",
        "updated_at",
    ):
        assert table.c[name].nullable is False, name


def test_nullable_review_and_note_columns():
    table = FireAlertVerification.__table__
    for name in ("verification_note", "reviewed_by", "reviewed_at", "review_note"):
        assert table.c[name].nullable is True, name


def test_outcome_column():
    column = FireAlertVerification.__table__.c.outcome
    assert isinstance(column.type, String)
    assert column.type.length == FIRE_ALERT_VERIFICATION_OUTCOME_MAX_LENGTH


def test_observation_method_column():
    column = FireAlertVerification.__table__.c.observation_method
    assert isinstance(column.type, String)
    assert column.type.length == FIRE_ALERT_VERIFICATION_OBSERVATION_METHOD_MAX_LENGTH


def test_review_status_column_defaults_to_pending_review():
    column = FireAlertVerification.__table__.c.review_status
    assert isinstance(column.type, String)
    assert column.type.length == FIRE_ALERT_VERIFICATION_REVIEW_STATUS_MAX_LENGTH
    assert column.server_default is not None
    assert column.server_default.arg == "pending_review"


def test_note_columns_are_bounded_strings_never_text():
    for name in ("verification_note", "review_note"):
        column = FireAlertVerification.__table__.c[name]
        assert isinstance(column.type, String)
        assert column.type.length == FIRE_ALERT_VERIFICATION_NOTE_MAX_LENGTH


def test_timestamp_columns_are_datetime():
    table = FireAlertVerification.__table__
    for name in (
        "observed_at_utc",
        "submitted_at",
        "reviewed_at",
        "created_at",
        "updated_at",
    ):
        assert isinstance(table.c[name].type, DateTime), name


def test_submitted_at_has_server_default():
    column = FireAlertVerification.__table__.c.submitted_at
    assert column.server_default is not None


def test_updated_at_has_onupdate():
    column = FireAlertVerification.__table__.c.updated_at
    assert column.onupdate is not None


def test_foreign_keys_target_expected_tables_and_columns():
    table = FireAlertVerification.__table__
    fk_map = {
        fk.parent.name: (fk.column.table.name, fk.column.name) for fk in table.foreign_keys
    }
    assert fk_map["alert_id"] == ("fire_alert", "alert_id")
    assert fk_map["submitted_by"] == ("app_user", "user_id")
    assert fk_map["reviewed_by"] == ("app_user", "user_id")


def test_alert_id_is_not_unique():
    # Many verification rows may exist for the same alert over time
    # (rejected rows are preserved; a new submission is allowed
    # afterward) -- alert_id must never be a UNIQUE column.
    column = FireAlertVerification.__table__.c.alert_id
    assert column.unique is not True


def test_indexes_exist():
    index_names = {index.name for index in FireAlertVerification.__table__.indexes}
    assert index_names == {
        "ix_fire_alert_verification_alert_id",
        "ix_fire_alert_verification_review_status",
        "ix_fire_alert_verification_submitted_by",
        "ix_fire_alert_verification_submitted_at_verification_id",
    }


def test_composite_index_columns_in_order():
    table = FireAlertVerification.__table__
    composite = next(
        index
        for index in table.indexes
        if index.name == "ix_fire_alert_verification_submitted_at_verification_id"
    )
    assert [c.name for c in composite.columns] == ["submitted_at", "verification_id"]


def test_check_constraint_names_and_expressions():
    checks = {
        c.name: str(c.sqltext)
        for c in FireAlertVerification.__table__.constraints
        if isinstance(c, CheckConstraint)
    }
    assert set(checks) == {
        "ck_fire_alert_verification_outcome_values",
        "ck_fire_alert_verification_observation_method_values",
        "ck_fire_alert_verification_review_status_values",
        "ck_fire_alert_verification_review_status_consistency",
        "ck_fire_alert_verification_reviewed_after_submitted",
    }
    assert "confirmed_fire" in checks["ck_fire_alert_verification_outcome_values"]
    assert "no_fire" in checks["ck_fire_alert_verification_outcome_values"]
    assert "inconclusive" in checks["ck_fire_alert_verification_outcome_values"]

    assert "field_visit" in checks["ck_fire_alert_verification_observation_method_values"]
    assert "phone_report" in checks["ck_fire_alert_verification_observation_method_values"]
    assert "remote_review" in checks["ck_fire_alert_verification_observation_method_values"]
    assert "other" in checks["ck_fire_alert_verification_observation_method_values"]

    assert "pending_review" in checks["ck_fire_alert_verification_review_status_values"]
    assert "approved" in checks["ck_fire_alert_verification_review_status_values"]
    assert "rejected" in checks["ck_fire_alert_verification_review_status_values"]

    consistency = checks["ck_fire_alert_verification_review_status_consistency"]
    assert "reviewed_by IS NULL AND reviewed_at IS NULL" in consistency
    assert "reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL" in consistency
    assert "TRIM(review_note) <> ''" in consistency

    assert "reviewed_at >= submitted_at" in checks["ck_fire_alert_verification_reviewed_after_submitted"]


def test_no_photo_upload_ai_or_geolocation_columns():
    # Phase 4F1 explicitly excludes photo/file upload, camera/geolocation
    # access, AI classification, and dataset export from this phase.
    columns = {c.name for c in FireAlertVerification.__table__.columns}
    forbidden_markers = ("photo", "image", "file_path", "geo", "camera", "ai_", "model_")
    for column_name in columns:
        for marker in forbidden_markers:
            assert marker not in column_name.lower(), column_name


def test_no_training_label_column_persisted():
    # training_label_eligible/training_label are derived only in the
    # response schema -- never persisted (Phase 4F1 section F).
    columns = {c.name for c in FireAlertVerification.__table__.columns}
    assert "training_label" not in columns
    assert "training_label_eligible" not in columns
