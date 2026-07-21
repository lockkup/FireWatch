from datetime import datetime

import pytest
from pydantic import ValidationError
from sqlalchemy import JSON, CheckConstraint, DateTime, Integer, String, Text

from app.core.constants import (
    INGESTION_RUN_STATUSES,
    INGESTION_STATUS_MAX_LENGTH,
    INGESTION_TRIGGER_TYPES,
    PROVIDER_NAME_MAX_LENGTH,
    TRIGGER_TYPE_MAX_LENGTH,
)
from app.models.hotspot_ingestion_run import HotspotIngestionRun
from app.schemas.hotspot_ingestion_run import HotspotIngestionRunResponse

# ---- Model metadata tests: SQLAlchemy metadata inspection only.
# No engine is created and no database connection is made anywhere here.


def test_hotspot_ingestion_run_table_name():
    assert HotspotIngestionRun.__tablename__ == "hotspot_ingestion_run"


def test_hotspot_ingestion_run_has_documented_columns():
    columns = {c.name for c in HotspotIngestionRun.__table__.columns}
    assert columns == {
        "run_id",
        "provider",
        "monitoring_area_id",
        "requested_bbox",
        "trigger_type",
        "status",
        "started_at",
        "finished_at",
        "records_fetched",
        "records_inserted",
        "records_updated",
        "records_duplicate",
        "records_outside_scope",
        "error_message",
        "created_at",
    }


def test_hotspot_ingestion_run_primary_key():
    pk_columns = [c.name for c in HotspotIngestionRun.__table__.primary_key.columns]
    assert pk_columns == ["run_id"]
    assert HotspotIngestionRun.__table__.c.run_id.autoincrement in (True, "auto")


def test_hotspot_ingestion_run_column_types_and_constraints():
    table = HotspotIngestionRun.__table__

    assert isinstance(table.c.provider.type, String)
    assert table.c.provider.type.length == PROVIDER_NAME_MAX_LENGTH
    assert table.c.provider.nullable is False

    assert isinstance(table.c.monitoring_area_id.type, Integer)
    assert table.c.monitoring_area_id.nullable is False

    assert isinstance(table.c.requested_bbox.type, JSON)
    assert table.c.requested_bbox.nullable is False

    assert isinstance(table.c.trigger_type.type, String)
    assert table.c.trigger_type.type.length == TRIGGER_TYPE_MAX_LENGTH
    assert table.c.trigger_type.nullable is False

    assert isinstance(table.c.status.type, String)
    assert table.c.status.type.length == INGESTION_STATUS_MAX_LENGTH
    assert table.c.status.nullable is False

    assert isinstance(table.c.started_at.type, DateTime)
    assert table.c.started_at.nullable is False

    assert isinstance(table.c.finished_at.type, DateTime)
    assert table.c.finished_at.nullable is True

    for counter in (
        "records_fetched",
        "records_inserted",
        "records_updated",
        "records_duplicate",
        "records_outside_scope",
    ):
        column = table.c[counter]
        assert isinstance(column.type, Integer)
        assert column.nullable is False
        assert column.server_default is not None

    assert isinstance(table.c.error_message.type, Text)
    assert table.c.error_message.nullable is True

    assert isinstance(table.c.created_at.type, DateTime)
    assert table.c.created_at.nullable is False


def test_hotspot_ingestion_run_foreign_key_targets_monitoring_area():
    fks = list(HotspotIngestionRun.__table__.c.monitoring_area_id.foreign_keys)
    assert len(fks) == 1
    assert fks[0].target_fullname == "monitoring_area.monitoring_area_id"


def test_hotspot_ingestion_run_foreign_key_name_matches_migration():
    # Must match the explicit name in
    # migrations/versions/0001_create_satellite_hotspot_ingestion_foundation.py
    # exactly -- see the Phase 2.1 correction report.
    fks = list(HotspotIngestionRun.__table__.c.monitoring_area_id.foreign_keys)
    assert fks[0].constraint.name == "fk_hotspot_ingestion_run_monitoring_area_id"


def test_hotspot_ingestion_run_server_default_values_unchanged():
    table = HotspotIngestionRun.__table__

    for counter in (
        "records_fetched",
        "records_inserted",
        "records_updated",
        "records_duplicate",
        "records_outside_scope",
    ):
        assert table.c[counter].server_default.arg == "0", counter

    assert table.c.created_at.server_default.arg.name == "now"


def test_hotspot_ingestion_run_has_provider_started_at_index():
    index_column_tuples = {
        tuple(column.name for column in index.columns)
        for index in HotspotIngestionRun.__table__.indexes
    }
    assert ("provider", "started_at") in index_column_tuples


def test_hotspot_ingestion_run_has_trigger_type_and_status_check_constraints():
    check_constraint_names = {
        constraint.name
        for constraint in HotspotIngestionRun.__table__.constraints
        if isinstance(constraint, CheckConstraint)
    }
    assert "ck_hotspot_ingestion_run_trigger_type" in check_constraint_names
    assert "ck_hotspot_ingestion_run_status" in check_constraint_names


def test_ingestion_trigger_types_and_statuses_constants():
    assert set(INGESTION_TRIGGER_TYPES) == {"scheduled", "manual"}
    assert set(INGESTION_RUN_STATUSES) == {"running", "success", "partial_failure", "failed"}


# ---- Schema tests: pure Pydantic validation, no I/O.


def _valid_run_kwargs() -> dict:
    return dict(
        run_id=1,
        provider="NASA_FIRMS",
        monitoring_area_id=1,
        requested_bbox={"west": 100.9, "south": 19.4, "east": 101.2, "north": 19.7},
        trigger_type="manual",
        status="success",
        started_at=datetime(2026, 1, 1, 6, 0),
        finished_at=datetime(2026, 1, 1, 6, 1),
        records_fetched=0,
        records_inserted=0,
        records_updated=0,
        records_duplicate=0,
        records_outside_scope=0,
        error_message=None,
        created_at=datetime(2026, 1, 1, 6, 0),
    )


def test_hotspot_ingestion_run_response_reads_from_orm_instance():
    # Constructs a plain in-memory model instance -- no session, no engine,
    # no database connection, no inserted rows.
    instance = HotspotIngestionRun(**_valid_run_kwargs())

    response = HotspotIngestionRunResponse.model_validate(instance)

    assert response.run_id == 1
    assert response.trigger_type == "manual"
    assert response.status == "success"


def test_hotspot_ingestion_run_response_rejects_extra_fields():
    kwargs = _valid_run_kwargs()
    kwargs["unexpected_field"] = "x"

    with pytest.raises(ValidationError):
        HotspotIngestionRunResponse(**kwargs)


def test_hotspot_ingestion_run_response_rejects_invalid_status():
    kwargs = _valid_run_kwargs()
    kwargs["status"] = "not-a-real-status"

    with pytest.raises(ValidationError):
        HotspotIngestionRunResponse(**kwargs)


def test_hotspot_ingestion_run_response_rejects_invalid_trigger_type():
    kwargs = _valid_run_kwargs()
    kwargs["trigger_type"] = "webhook"

    with pytest.raises(ValidationError):
        HotspotIngestionRunResponse(**kwargs)


def test_hotspot_ingestion_run_response_rejects_negative_counters():
    kwargs = _valid_run_kwargs()
    kwargs["records_inserted"] = -1

    with pytest.raises(ValidationError):
        HotspotIngestionRunResponse(**kwargs)
