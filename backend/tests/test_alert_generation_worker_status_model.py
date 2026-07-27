from sqlalchemy import Boolean, CheckConstraint, DateTime, Integer, String

from app.core.constants import (
    ALERT_GENERATION_WORKER_NAME_MAX_LENGTH,
    ALERT_GENERATION_WORKER_STATUS_MAX_LENGTH,
)
from app.models.alert_generation_worker_status import AlertGenerationWorkerStatus

# ---- Model metadata tests: SQLAlchemy metadata inspection only. No
# engine is created and no database connection is made anywhere here.


def test_table_name():
    assert AlertGenerationWorkerStatus.__tablename__ == "alert_generation_worker_status"


def test_has_documented_columns():
    columns = {c.name for c in AlertGenerationWorkerStatus.__table__.columns}
    assert columns == {
        "worker_name",
        "is_enabled",
        "is_running",
        "last_status",
        "consecutive_failures",
        "last_attempt_at",
        "last_success_at",
        "next_scheduled_at",
        "heartbeat_at",
        "created_at",
        "updated_at",
    }


def test_worker_name_is_primary_key():
    pk_columns = [c.name for c in AlertGenerationWorkerStatus.__table__.primary_key.columns]
    assert pk_columns == ["worker_name"]
    column = AlertGenerationWorkerStatus.__table__.c.worker_name
    assert isinstance(column.type, String)
    assert column.type.length == ALERT_GENERATION_WORKER_NAME_MAX_LENGTH


def test_is_enabled_and_is_running_columns():
    table = AlertGenerationWorkerStatus.__table__
    assert isinstance(table.c.is_enabled.type, Boolean)
    assert table.c.is_enabled.nullable is False
    assert isinstance(table.c.is_running.type, Boolean)
    assert table.c.is_running.nullable is False


def test_last_status_column():
    column = AlertGenerationWorkerStatus.__table__.c.last_status
    assert isinstance(column.type, String)
    assert column.type.length == ALERT_GENERATION_WORKER_STATUS_MAX_LENGTH
    assert column.nullable is False


def test_consecutive_failures_column():
    column = AlertGenerationWorkerStatus.__table__.c.consecutive_failures
    assert isinstance(column.type, Integer)
    assert column.nullable is False


def test_heartbeat_at_distinct_from_updated_at():
    table = AlertGenerationWorkerStatus.__table__
    assert isinstance(table.c.heartbeat_at.type, DateTime)
    assert table.c.heartbeat_at.nullable is True
    assert isinstance(table.c.updated_at.type, DateTime)
    assert table.c.updated_at.nullable is False


def test_nullable_timestamp_columns():
    table = AlertGenerationWorkerStatus.__table__
    for name in ("last_attempt_at", "last_success_at", "next_scheduled_at", "heartbeat_at"):
        assert table.c[name].nullable is True


# ---- constraints ------------------------------------------------------------


def _check_constraints() -> dict[str, CheckConstraint]:
    return {
        constraint.name: constraint
        for constraint in AlertGenerationWorkerStatus.__table__.constraints
        if isinstance(constraint, CheckConstraint)
    }


def test_check_constraints_present():
    checks = _check_constraints()
    assert set(checks) == {
        "ck_alert_generation_worker_status_last_status_values",
        "ck_alert_generation_worker_status_failures_non_negative",
    }


def test_last_status_check_lists_all_four_statuses():
    checks = _check_constraints()
    text = str(checks["ck_alert_generation_worker_status_last_status_values"].sqltext)
    for status in ("never_run", "success", "partial_failure", "failed"):
        assert status in text


def test_consecutive_failures_check_non_negative():
    checks = _check_constraints()
    text = str(checks["ck_alert_generation_worker_status_failures_non_negative"].sqltext)
    assert "consecutive_failures >= 0" in text


# ---- no foreign keys, no relationship() -------------------------------


def test_no_foreign_keys():
    assert len(AlertGenerationWorkerStatus.__table__.foreign_keys) == 0


def test_declares_no_relationship_mapping():
    from sqlalchemy import inspect as sa_inspect

    mapper = sa_inspect(AlertGenerationWorkerStatus)
    assert list(mapper.relationships) == []


def test_no_forbidden_columns_present():
    columns = {c.name for c in AlertGenerationWorkerStatus.__table__.columns}
    forbidden_substrings = (
        "message",
        "exception",
        "traceback",
        "url",
        "password",
        "secret",
        "coordinate",
        "payload",
    )
    for column_name in columns:
        for forbidden in forbidden_substrings:
            assert forbidden not in column_name.lower()
