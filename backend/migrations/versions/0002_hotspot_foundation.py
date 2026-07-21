"""create satellite hotspot ingestion foundation

Phase 2.1 data foundation for real satellite hotspot ingestion. Creates
hotspot_ingestion_run, provider_sync_status, and satellite_hotspot, and
adds boundary_source/boundary_version to monitoring_area (created by
revision 0001_phase1_foundation, which this revision builds on).

Written by hand against the SQLAlchemy models (no live database was
available to autogenerate against) and reviewed for MySQL 8 compatibility
(CHECK constraints require MySQL 8.0.16+). This migration has not been
applied to any database.

Split off from a single-revision chain into this second revision as part
of the Phase 2.1 migration-chain correction: the original single revision
referenced monitoring_area (via foreign keys and ADD COLUMN) without any
prior revision ever creating it. area_type and monitoring_area now come
from revision 0001_phase1_foundation instead, and this revision no longer
recreates either table.

Renamed to this shorter revision id (23 characters) because the original
name used in the prior migration-chain correction was 33 characters,
exceeding Alembic's default alembic_version.version_num VARCHAR(32)
column. That length mismatch caused `alembic upgrade head` to apply all
of this revision's DDL successfully but then fail while stamping
alembic_version -- see the Phase 2.1 migration-chain correction report.
Also adds latitude/longitude/confidence_normalized range CheckConstraints
to satellite_hotspot, matching the same addition to
app/models/satellite_hotspot.py.

Revision ID: 0002_hotspot_foundation
Revises: 0001_phase1_foundation
Create Date: 2026-07-21

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0002_hotspot_foundation"
down_revision: Union[str, None] = "0001_phase1_foundation"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "monitoring_area", sa.Column("boundary_source", sa.String(length=150), nullable=True)
    )
    op.add_column(
        "monitoring_area", sa.Column("boundary_version", sa.String(length=50), nullable=True)
    )

    op.create_table(
        "hotspot_ingestion_run",
        sa.Column("run_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("provider", sa.String(length=50), nullable=False),
        sa.Column("monitoring_area_id", sa.Integer(), nullable=False),
        sa.Column("requested_bbox", sa.JSON(), nullable=False),
        sa.Column("trigger_type", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("records_fetched", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("records_inserted", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("records_updated", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("records_duplicate", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("records_outside_scope", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(
            ["monitoring_area_id"],
            ["monitoring_area.monitoring_area_id"],
            name="fk_hotspot_ingestion_run_monitoring_area_id",
        ),
        sa.CheckConstraint(
            "trigger_type IN ('scheduled', 'manual')",
            name="ck_hotspot_ingestion_run_trigger_type",
        ),
        sa.CheckConstraint(
            "status IN ('running', 'success', 'partial_failure', 'failed')",
            name="ck_hotspot_ingestion_run_status",
        ),
    )
    op.create_index(
        "ix_hotspot_ingestion_run_provider_started_at",
        "hotspot_ingestion_run",
        ["provider", "started_at"],
    )

    op.create_table(
        "provider_sync_status",
        sa.Column("provider", sa.String(length=50), primary_key=True),
        sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("is_running", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("last_attempt_at", sa.DateTime(), nullable=True),
        sa.Column("last_success_at", sa.DateTime(), nullable=True),
        sa.Column(
            "last_status", sa.String(length=20), nullable=False, server_default="never_run"
        ),
        sa.Column("consecutive_failures", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_scheduled_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "last_status IN ('never_run', 'success', 'partial_failure', 'failed')",
            name="ck_provider_sync_status_last_status",
        ),
        sa.CheckConstraint(
            "consecutive_failures >= 0",
            name="ck_provider_sync_status_consecutive_failures_non_negative",
        ),
    )

    op.create_table(
        "satellite_hotspot",
        sa.Column("hotspot_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("provider", sa.String(length=50), nullable=False),
        sa.Column("source_dataset", sa.String(length=100), nullable=False),
        sa.Column("provider_detection_id", sa.String(length=100), nullable=True),
        sa.Column("satellite", sa.String(length=50), nullable=True),
        sa.Column("instrument", sa.String(length=50), nullable=True),
        sa.Column("latitude", sa.Numeric(9, 6), nullable=False),
        sa.Column("longitude", sa.Numeric(9, 6), nullable=False),
        sa.Column("acquisition_date", sa.Date(), nullable=False),
        sa.Column("acquisition_time_raw", sa.String(length=20), nullable=True),
        sa.Column("detected_at_utc", sa.DateTime(), nullable=False),
        sa.Column("confidence_raw", sa.String(length=20), nullable=True),
        sa.Column("confidence_normalized", sa.Integer(), nullable=True),
        sa.Column("frp", sa.Numeric(8, 2), nullable=True),
        sa.Column("brightness_primary", sa.Numeric(8, 2), nullable=True),
        sa.Column("brightness_secondary", sa.Numeric(8, 2), nullable=True),
        sa.Column("day_night", sa.String(length=1), nullable=True),
        sa.Column("scan", sa.Numeric(6, 3), nullable=True),
        sa.Column("track", sa.Numeric(6, 3), nullable=True),
        sa.Column("provider_version", sa.String(length=20), nullable=True),
        sa.Column("raw_payload", sa.JSON(), nullable=False),
        sa.Column("monitoring_area_id", sa.Integer(), nullable=True),
        sa.Column(
            "is_within_monitoring_scope",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("ingestion_run_id", sa.Integer(), nullable=False),
        sa.Column("dedup_fingerprint", sa.CHAR(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(
            ["monitoring_area_id"],
            ["monitoring_area.monitoring_area_id"],
            name="fk_satellite_hotspot_monitoring_area_id",
        ),
        sa.ForeignKeyConstraint(
            ["ingestion_run_id"],
            ["hotspot_ingestion_run.run_id"],
            name="fk_satellite_hotspot_ingestion_run_id",
        ),
        sa.UniqueConstraint(
            "dedup_fingerprint", name="uq_satellite_hotspot_dedup_fingerprint"
        ),
        sa.CheckConstraint(
            "day_night IS NULL OR day_night IN ('D', 'N')",
            name="ck_satellite_hotspot_day_night_values",
        ),
        sa.CheckConstraint(
            "latitude >= -90 AND latitude <= 90",
            name="ck_satellite_hotspot_latitude_range",
        ),
        sa.CheckConstraint(
            "longitude >= -180 AND longitude <= 180",
            name="ck_satellite_hotspot_longitude_range",
        ),
        sa.CheckConstraint(
            "confidence_normalized IS NULL OR confidence_normalized BETWEEN 0 AND 100",
            name="ck_satellite_hotspot_confidence_normalized_range",
        ),
    )
    op.create_index(
        "ix_satellite_hotspot_detected_at_utc", "satellite_hotspot", ["detected_at_utc"]
    )
    op.create_index(
        "ix_satellite_hotspot_provider_source_dataset",
        "satellite_hotspot",
        ["provider", "source_dataset"],
    )
    op.create_index(
        "ix_satellite_hotspot_monitoring_area_id", "satellite_hotspot", ["monitoring_area_id"]
    )
    op.create_index(
        "ix_satellite_hotspot_ingestion_run_id", "satellite_hotspot", ["ingestion_run_id"]
    )
    op.create_index(
        "ix_satellite_hotspot_scope_detected_at",
        "satellite_hotspot",
        ["is_within_monitoring_scope", "detected_at_utc"],
    )


def downgrade() -> None:
    # MySQL's DROP TABLE removes the table's foreign keys, indexes, unique
    # constraints, and CHECK constraints along with it in one statement, so
    # no index belonging to a table being dropped here is dropped
    # explicitly first. Explicitly dropping
    # ix_satellite_hotspot_ingestion_run_id ahead of the table it belongs
    # to previously failed under MySQL 8.4 with OperationalError 1553
    # ("needed in a foreign key constraint"), since InnoDB refuses to drop
    # an index that is still backing a live FK constraint -- see the Phase
    # 2.1 migration-downgrade correction report.
    op.drop_table("satellite_hotspot")

    op.drop_table("provider_sync_status")

    op.drop_table("hotspot_ingestion_run")

    op.drop_column("monitoring_area", "boundary_version")
    op.drop_column("monitoring_area", "boundary_source")
