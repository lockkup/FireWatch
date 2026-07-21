from datetime import datetime

import pytest
from pydantic import ValidationError
from sqlalchemy import Boolean, CheckConstraint, DateTime, Integer, String

from app.core.constants import (
    INGESTION_STATUS_MAX_LENGTH,
    PROVIDER_NAME_MAX_LENGTH,
    PROVIDER_SYNC_STATUSES,
)
from app.models.provider_sync_status import ProviderSyncStatus
from app.schemas.provider_sync_status import ProviderSyncStatusResponse

# ---- Model metadata tests: SQLAlchemy metadata inspection only.
# No engine is created, no database connection is made, and no default
# provider row is created anywhere in these tests.


def test_provider_sync_status_table_name():
    assert ProviderSyncStatus.__tablename__ == "provider_sync_status"


def test_provider_sync_status_has_documented_columns():
    columns = {c.name for c in ProviderSyncStatus.__table__.columns}
    assert columns == {
        "provider",
        "is_enabled",
        "is_running",
        "last_attempt_at",
        "last_success_at",
        "last_status",
        "consecutive_failures",
        "next_scheduled_at",
        "updated_at",
    }


def test_provider_sync_status_primary_key_is_provider():
    pk_columns = [c.name for c in ProviderSyncStatus.__table__.primary_key.columns]
    assert pk_columns == ["provider"]
    assert isinstance(ProviderSyncStatus.__table__.c.provider.type, String)
    assert ProviderSyncStatus.__table__.c.provider.type.length == PROVIDER_NAME_MAX_LENGTH


def test_provider_sync_status_column_types_and_constraints():
    table = ProviderSyncStatus.__table__

    assert isinstance(table.c.is_enabled.type, Boolean)
    assert table.c.is_enabled.nullable is False
    assert table.c.is_enabled.server_default is not None

    assert isinstance(table.c.is_running.type, Boolean)
    assert table.c.is_running.nullable is False
    assert table.c.is_running.server_default is not None

    assert isinstance(table.c.last_attempt_at.type, DateTime)
    assert table.c.last_attempt_at.nullable is True

    assert isinstance(table.c.last_success_at.type, DateTime)
    assert table.c.last_success_at.nullable is True

    assert isinstance(table.c.last_status.type, String)
    assert table.c.last_status.type.length == INGESTION_STATUS_MAX_LENGTH
    assert table.c.last_status.nullable is False
    assert table.c.last_status.server_default is not None

    assert isinstance(table.c.consecutive_failures.type, Integer)
    assert table.c.consecutive_failures.nullable is False

    assert isinstance(table.c.next_scheduled_at.type, DateTime)
    assert table.c.next_scheduled_at.nullable is True

    assert isinstance(table.c.updated_at.type, DateTime)
    assert table.c.updated_at.nullable is False


def test_provider_sync_status_has_last_status_check_constraint():
    check_constraint_names = {
        constraint.name
        for constraint in ProviderSyncStatus.__table__.constraints
        if isinstance(constraint, CheckConstraint)
    }
    assert "ck_provider_sync_status_last_status" in check_constraint_names


def test_provider_sync_status_has_consecutive_failures_non_negative_check_constraint():
    # Matches migrations/versions/0001_...py's
    # ck_provider_sync_status_consecutive_failures_non_negative exactly --
    # see the Phase 2.1 correction report.
    check_constraints = {
        constraint.name: constraint
        for constraint in ProviderSyncStatus.__table__.constraints
        if isinstance(constraint, CheckConstraint)
    }
    name = "ck_provider_sync_status_consecutive_failures_non_negative"
    assert name in check_constraints
    assert "consecutive_failures >= 0" in str(check_constraints[name].sqltext)


def test_provider_sync_status_server_default_values_unchanged():
    import sqlalchemy as sa

    table = ProviderSyncStatus.__table__

    assert isinstance(table.c.is_enabled.server_default.arg, sa.True_)
    assert isinstance(table.c.is_running.server_default.arg, sa.False_)
    assert table.c.last_status.server_default.arg == "never_run"
    assert table.c.consecutive_failures.server_default.arg == "0"
    assert table.c.updated_at.server_default.arg.name == "now"


def test_provider_sync_status_has_no_foreign_keys():
    assert list(ProviderSyncStatus.__table__.foreign_keys) == []


def test_provider_sync_statuses_constant():
    assert set(PROVIDER_SYNC_STATUSES) == {"never_run", "success", "partial_failure", "failed"}


# ---- Schema tests: pure Pydantic validation, no I/O.


def _valid_status_kwargs() -> dict:
    return dict(
        provider="NASA_FIRMS",
        is_enabled=True,
        is_running=False,
        last_attempt_at=None,
        last_success_at=None,
        last_status="never_run",
        consecutive_failures=0,
        next_scheduled_at=None,
        updated_at=datetime(2026, 1, 1),
    )


def test_provider_sync_status_response_reads_from_orm_instance():
    # Constructs a plain in-memory model instance -- no session, no engine,
    # no database connection, no inserted rows.
    instance = ProviderSyncStatus(**_valid_status_kwargs())

    response = ProviderSyncStatusResponse.model_validate(instance)

    assert response.provider == "NASA_FIRMS"
    assert response.last_status == "never_run"


def test_provider_sync_status_response_rejects_extra_fields():
    kwargs = _valid_status_kwargs()
    kwargs["unexpected_field"] = "x"

    with pytest.raises(ValidationError):
        ProviderSyncStatusResponse(**kwargs)


def test_provider_sync_status_response_rejects_invalid_last_status():
    kwargs = _valid_status_kwargs()
    kwargs["last_status"] = "unknown"

    with pytest.raises(ValidationError):
        ProviderSyncStatusResponse(**kwargs)


def test_provider_sync_status_response_rejects_negative_consecutive_failures():
    kwargs = _valid_status_kwargs()
    kwargs["consecutive_failures"] = -1

    with pytest.raises(ValidationError):
        ProviderSyncStatusResponse(**kwargs)
