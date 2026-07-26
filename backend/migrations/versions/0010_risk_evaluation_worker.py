"""create risk_evaluation_worker_status

Phase 3B3 -- Risk Evaluation Worker and Backfill. Creates
risk_evaluation_worker_status only. No existing table is altered by this
revision.

risk_evaluation_worker_status:

- A dedicated singleton-row claim/health status table for the new,
  separate risk-evaluation worker (app.workers.risk_evaluation_worker).
  Deliberately never provider_sync_status -- risk evaluation is not a
  provider synchronization operation (approved Phase 3B3 architecture
  decision 2). Exactly one row is ever expected in normal operation,
  identified by the fixed worker_name literal
  app.core.constants.RISK_EVALUATION_WORKER_NAME, created idempotently
  and race-safely by RiskEvaluationWorkerStatusRepository.initialize_if_absent().
- worker_name is the primary key (a fixed identity, not an
  auto-incrementing surrogate) -- mirroring provider_sync_status.provider
  being its own primary key for the same "one well-known row per worker"
  shape.
- is_running/heartbeat_at together back the atomic claim
  (RiskEvaluationWorkerStatusRepository.try_claim(): one guarded UPDATE,
  never SELECT-then-UPDATE) -- a claim succeeds only when is_enabled is
  true AND (is_running is false OR heartbeat_at is older than the stale
  threshold). heartbeat_at is a column distinct from updated_at (unlike
  provider_sync_status, which reuses updated_at for both purposes):
  heartbeat_at is the domain-specific "is this claim still alive" signal
  (set at claim time and again after every completed batch), while
  updated_at is this row's ordinary last-touched bookkeeping timestamp.
- last_status is CHECK-constrained to exactly the same four values as
  provider_sync_status.last_status ('never_run', 'success',
  'partial_failure', 'failed') -- a deliberately separate CHECK
  expression and a deliberately separate app.core.constants tuple
  (RISK_EVALUATION_WORKER_STATUSES), never shared across the two
  domains even though the vocabulary happens to be identical. The
  broader runner-level outcome vocabulary used by
  app.services.risk_evaluation_cycle_orchestrator
  ('skipped_already_running', 'configuration_error') is never written to
  this column, exactly mirroring provider_sync_status.last_status's own
  existing narrower-than-CycleResult.runner_outcome convention (see
  app/services/hotspot_ingestion_orchestrator.py).
- consecutive_failures >= 0 mirrors
  ck_provider_sync_status_consecutive_failures_non_negative exactly.
- No raw exception text, coordinate, URL, secret, CSV payload, or
  database URL column exists anywhere on this table -- only fixed,
  safe categorical/numeric/timestamp fields.

Column lengths and literal values here are written as migration-local
literals (never imported from app.core.constants), matching this
project's existing convention (see e.g. 0007_heat_source_permission.py,
0008_risk_scoring_policy.py, 0009_hotspot_risk_evaluation.py) -- a
historical migration must never depend on a mutable application
constant that could change after the migration has already shipped.

Revision ID: 0010_risk_evaluation_worker
Revises: 0009_hotspot_risk_evaluation
Create Date: 2026-07-26

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0010_risk_evaluation_worker"
down_revision: Union[str, None] = "0009_hotspot_risk_evaluation"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "risk_evaluation_worker_status",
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
            name="ck_risk_evaluation_worker_status_last_status_values",
        ),
        sa.CheckConstraint(
            "consecutive_failures >= 0",
            name="ck_risk_evaluation_worker_status_failures_non_negative",
        ),
    )


def downgrade() -> None:
    # MySQL's DROP TABLE removes the table's own indexes, unique
    # constraints, and foreign keys along with it in one statement -- no
    # index is dropped explicitly first (same lesson documented in every
    # prior migration's downgrade since 0006_monitoring_zone.py). This
    # table has no foreign key and no secondary index at all -- a single
    # well-known row keyed by its own primary key needs neither.
    op.drop_table("risk_evaluation_worker_status")
