"""create fire_alert and alert_generation_worker_status

Phase 3C -- Fire Alert Generation and Persistence. Creates fire_alert and
alert_generation_worker_status only. No existing table is altered by
this revision.

fire_alert:

- One row per eligible, committed hotspot_risk_evaluation row (Phase
  3B2 -- "scored" status, risk_level "high"/"critical"), created by the
  dedicated alert-generation service/worker (Phase 3C, deliberately
  never inside the risk-evaluation transaction -- approved Phase 3C
  architecture decision 1). risk_evaluation_id is both a foreign key to
  hotspot_risk_evaluation.evaluation_id and UNIQUE -- at most one alert
  per evaluation, and the final race guard for concurrent alert
  generation (see app/repositories/fire_alert_repository.py).
- hotspot_id is a foreign key to satellite_hotspot.hotspot_id (a direct
  copy of the source evaluation's own hotspot_id, never a join required
  to answer "which hotspot is this alert about"). monitoring_area_id/
  zone_id are nullable foreign keys mirroring
  hotspot_risk_evaluation.monitoring_area_id/zone_id exactly -- always
  populated for a "scored" evaluation (this table's only source), but
  modeled nullable here too for column-shape symmetry with that table.
- alert_type is CHECK-constrained to exactly one value today
  ("fire_risk") -- modeled as a real CHECK, never a hardcoded literal
  trusted only at the Python layer. severity is CHECK-constrained to
  ("high", "critical") -- the exact two risk levels the Phase 3C
  eligibility policy (phase3c-v1) ever converts into an alert.
  alert_status is CHECK-constrained to ("open", "acknowledged",
  "resolved") for forward column-shape compatibility, but every row
  Phase 3C ever writes has alert_status="open" -- no lifecycle-mutation
  method (acknowledge/resolve) exists anywhere in this phase.
  risk_score is bounded to the project's existing 0-100 scale (see
  README.md section 10 / RISK_SCORE_MIN/RISK_SCORE_MAX in
  app/core/constants.py) via an explicit CHECK, written as a migration-
  local literal (never imported from app.core.constants, matching this
  project's existing convention).
- generation_policy_version snapshots the exact immutable eligibility-
  policy version string ("phase3c-v1") active when this alert was
  created -- see app/services/alert_eligibility_policy.py.
- No raw message body, personal contact data, exception text, URL,
  credential, or notification destination column exists anywhere on
  this table.

alert_generation_worker_status:

- A dedicated singleton-row claim/health status table for the new,
  separate alert-generation worker
  (app.workers.alert_generation_worker), structurally identical to
  risk_evaluation_worker_status (Phase 3B3) but deliberately its own
  table -- alert generation is a separate pipeline, never
  risk_evaluation_worker_status or provider_sync_status. Exactly one row
  is ever expected in normal operation, identified by the fixed
  worker_name literal app.core.constants.ALERT_GENERATION_WORKER_NAME.
- is_running/heartbeat_at together back the atomic claim
  (AlertGenerationWorkerStatusRepository.try_claim(): one guarded
  UPDATE, never SELECT-then-UPDATE) -- a claim succeeds only when
  is_enabled is true AND (is_running is false OR heartbeat_at is older
  than the stale threshold). heartbeat_at is a column distinct from
  updated_at, mirroring risk_evaluation_worker_status's own identical
  convention.
- last_status is CHECK-constrained to the same four values as
  risk_evaluation_worker_status.last_status ('never_run', 'success',
  'partial_failure', 'failed') via a deliberately separate CHECK
  expression, never shared across the two domains even though the
  vocabulary happens to be identical.
- consecutive_failures >= 0 mirrors
  ck_risk_evaluation_worker_status_failures_non_negative exactly.
- No raw exception text, coordinate, URL, secret, CSV payload, or
  database URL column exists anywhere on this table.

Column lengths and literal values here are written as migration-local
literals (never imported from app.core.constants), matching this
project's existing convention (see e.g. 0009_hotspot_risk_evaluation.py,
0010_risk_evaluation_worker.py) -- a historical migration must never
depend on a mutable application constant that could change after the
migration has already shipped.

Revision ID: 0011_fire_alert
Revises: 0010_risk_evaluation_worker
Create Date: 2026-07-27

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0011_fire_alert"
down_revision: Union[str, None] = "0010_risk_evaluation_worker"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "fire_alert",
        sa.Column("alert_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("risk_evaluation_id", sa.Integer(), nullable=False),
        sa.Column("hotspot_id", sa.Integer(), nullable=False),
        sa.Column("monitoring_area_id", sa.Integer(), nullable=True),
        sa.Column("zone_id", sa.Integer(), nullable=True),
        sa.Column("alert_type", sa.String(length=20), nullable=False),
        sa.Column("severity", sa.String(length=20), nullable=False),
        sa.Column("risk_score", sa.Integer(), nullable=False),
        sa.Column("alert_status", sa.String(length=20), nullable=False, server_default="open"),
        sa.Column("generation_policy_version", sa.String(length=50), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            nullable=False,
            server_default=sa.func.now(),
            onupdate=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["risk_evaluation_id"],
            ["hotspot_risk_evaluation.evaluation_id"],
            name="fk_fire_alert_risk_evaluation_id",
        ),
        sa.ForeignKeyConstraint(
            ["hotspot_id"], ["satellite_hotspot.hotspot_id"], name="fk_fire_alert_hotspot_id"
        ),
        sa.ForeignKeyConstraint(
            ["monitoring_area_id"],
            ["monitoring_area.monitoring_area_id"],
            name="fk_fire_alert_monitoring_area_id",
        ),
        sa.ForeignKeyConstraint(
            ["zone_id"], ["monitoring_zone.zone_id"], name="fk_fire_alert_zone_id"
        ),
        sa.UniqueConstraint("risk_evaluation_id", name="uq_fire_alert_risk_evaluation_id"),
        sa.CheckConstraint("alert_type IN ('fire_risk')", name="ck_fire_alert_type_values"),
        sa.CheckConstraint(
            "severity IN ('high', 'critical')", name="ck_fire_alert_severity_values"
        ),
        sa.CheckConstraint(
            "alert_status IN ('open', 'acknowledged', 'resolved')",
            name="ck_fire_alert_status_values",
        ),
        sa.CheckConstraint(
            "risk_score >= 0 AND risk_score <= 100", name="ck_fire_alert_risk_score_range"
        ),
    )
    op.create_index("ix_fire_alert_hotspot_id", "fire_alert", ["hotspot_id"])
    op.create_index("ix_fire_alert_monitoring_area_id", "fire_alert", ["monitoring_area_id"])
    op.create_index("ix_fire_alert_zone_id", "fire_alert", ["zone_id"])

    op.create_table(
        "alert_generation_worker_status",
        sa.Column("worker_name", sa.String(length=50), primary_key=True),
        sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("is_running", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "last_status", sa.String(length=20), nullable=False, server_default="never_run"
        ),
        sa.Column("consecutive_failures", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_attempt_at", sa.DateTime(), nullable=True),
        sa.Column("last_success_at", sa.DateTime(), nullable=True),
        sa.Column("next_scheduled_at", sa.DateTime(), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            nullable=False,
            server_default=sa.func.now(),
            onupdate=sa.func.now(),
        ),
        sa.CheckConstraint(
            "last_status IN ('never_run', 'success', 'partial_failure', 'failed')",
            name="ck_alert_generation_worker_status_last_status_values",
        ),
        sa.CheckConstraint(
            "consecutive_failures >= 0",
            name="ck_alert_generation_worker_status_failures_non_negative",
        ),
    )


def downgrade() -> None:
    # MySQL's DROP TABLE removes the table's own indexes, unique
    # constraints, and foreign keys along with it in one statement -- no
    # index is dropped explicitly first (same lesson documented in every
    # prior migration's downgrade since 0006_monitoring_zone.py).
    # alert_generation_worker_status is dropped first even though neither
    # table has a foreign-key relationship to the other -- fire_alert is
    # still dropped independently below regardless of ordering.
    op.drop_table("alert_generation_worker_status")
    op.drop_table("fire_alert")
