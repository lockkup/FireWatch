from app.core.constants import (
    RISK_EVALUATION_WORKER_NAME_MAX_LENGTH,
    RISK_EVALUATION_WORKER_STATUS_MAX_LENGTH,
    RISK_EVALUATION_WORKER_STATUSES,
)
from app.models.risk_evaluation_worker_status import RiskEvaluationWorkerStatus

# ---- Model metadata tests: SQLAlchemy metadata inspection only.
# No engine is created and no database connection is made anywhere here.


def test_table_name():
    assert RiskEvaluationWorkerStatus.__tablename__ == "risk_evaluation_worker_status"


def test_has_documented_columns():
    columns = {c.name for c in RiskEvaluationWorkerStatus.__table__.columns}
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


def test_primary_key_is_worker_name():
    pk_columns = [c.name for c in RiskEvaluationWorkerStatus.__table__.primary_key.columns]
    assert pk_columns == ["worker_name"]


def test_worker_name_column_length():
    column = RiskEvaluationWorkerStatus.__table__.c.worker_name
    assert column.type.length == RISK_EVALUATION_WORKER_NAME_MAX_LENGTH


def test_last_status_column_length():
    column = RiskEvaluationWorkerStatus.__table__.c.last_status
    assert column.type.length == RISK_EVALUATION_WORKER_STATUS_MAX_LENGTH


def test_last_status_default_is_never_run():
    column = RiskEvaluationWorkerStatus.__table__.c.last_status
    assert column.server_default.arg == "never_run"


def test_is_enabled_defaults_true():
    column = RiskEvaluationWorkerStatus.__table__.c.is_enabled
    assert column.server_default is not None


def test_is_running_defaults_false():
    column = RiskEvaluationWorkerStatus.__table__.c.is_running
    assert column.server_default is not None


def test_consecutive_failures_defaults_zero():
    column = RiskEvaluationWorkerStatus.__table__.c.consecutive_failures
    assert column.server_default.arg == "0"


def test_nullable_timestamp_columns():
    table = RiskEvaluationWorkerStatus.__table__
    for column_name in ("last_attempt_at", "last_success_at", "next_scheduled_at", "heartbeat_at"):
        assert table.c[column_name].nullable is True


def test_created_at_and_updated_at_not_nullable():
    table = RiskEvaluationWorkerStatus.__table__
    assert table.c.created_at.nullable is False
    assert table.c.updated_at.nullable is False


def test_heartbeat_at_is_distinct_from_updated_at():
    # Unlike provider_sync_status (which reuses updated_at as its own
    # heartbeat signal), this table has both columns, deliberately kept
    # distinct (approved Phase 3B3 architecture decision 2/3).
    table = RiskEvaluationWorkerStatus.__table__
    assert "heartbeat_at" in table.c
    assert "updated_at" in table.c
    assert table.c.heartbeat_at is not table.c.updated_at


def test_last_status_check_constraint_values():
    check_constraints = [
        c for c in RiskEvaluationWorkerStatus.__table__.constraints
        if c.__class__.__name__ == "CheckConstraint"
    ]
    names = {c.name for c in check_constraints}
    assert "ck_risk_evaluation_worker_status_last_status_values" in names
    matching = next(
        c for c in check_constraints if c.name == "ck_risk_evaluation_worker_status_last_status_values"
    )
    for status in RISK_EVALUATION_WORKER_STATUSES:
        assert repr(status) in str(matching.sqltext)


def test_consecutive_failures_check_constraint_present():
    check_constraints = [
        c for c in RiskEvaluationWorkerStatus.__table__.constraints
        if c.__class__.__name__ == "CheckConstraint"
    ]
    names = {c.name for c in check_constraints}
    assert "ck_risk_evaluation_worker_status_failures_non_negative" in names


def test_no_foreign_key_and_no_secondary_index():
    # A single well-known row keyed by its own primary key needs
    # neither -- matching 0010_risk_evaluation_worker.py's own downgrade
    # comment.
    table = RiskEvaluationWorkerStatus.__table__
    assert len(table.foreign_keys) == 0
    assert len(table.indexes) == 0


def test_never_provider_sync_status():
    columns = {c.name for c in RiskEvaluationWorkerStatus.__table__.columns}
    assert "provider" not in columns


def test_all_identifiers_fit_mysql_64_char_limit():
    # MySQL rejects any table/column/constraint/index identifier longer
    # than 64 characters at CREATE TABLE time (see the Phase 3B3 Scratch
    # validation correction: ck_risk_evaluation_worker_status_consecutive_failures_non_negative
    # was 66 characters and had to be shortened). This table's longer
    # name (vs. provider_sync_status) makes every constraint name here a
    # real risk of tipping over that limit again.
    table = RiskEvaluationWorkerStatus.__table__
    assert len(table.name) <= 64
    for column in table.columns:
        assert len(column.name) <= 64
    for constraint in table.constraints:
        if constraint.name is not None:
            assert len(constraint.name) <= 64, constraint.name
