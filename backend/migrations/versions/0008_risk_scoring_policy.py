"""create risk_scoring_policy and risk_scoring_policy_band

Phase 3B1 -- Risk Scoring Policy Persistence Foundation. Creates
risk_scoring_policy and risk_scoring_policy_band only. No existing table
is altered by this revision, and no row is seeded -- the approved
"phase3a-v1" policy is registered and activated by a separate, explicit,
idempotent script (scripts/seed_risk_scoring_policy.py), never inserted
here (Phase 3B approved decision 9). hotspot_risk_evaluation, alert, and
notification tables are all deferred to a later Phase 3B2/3C migration --
not created by this revision.

risk_scoring_policy:

- policy_version, score_min, score_max, permanent_source_adjustment, and
  burn_permission_adjustment together mirror the Phase 3A
  app.rules.risk_rule_engine.RiskScoringPolicy pure dataclass's own
  fields exactly -- this table is a persisted registry of policy
  parameter *sets*, never executable code or an arbitrary expression.
- Policy values are immutable after registration (approved decision 4);
  only is_active may ever change, via a dedicated activation service,
  never a general-purpose UPDATE.
- active_policy_slot is a generated column (MySQL
  `GENERATED ALWAYS AS (...) STORED`, via SQLAlchemy's Computed()) that
  evaluates to 1 when is_active is true and NULL otherwise. Combined
  with a UNIQUE constraint on this column, MySQL permits any number of
  NULLs (any number of inactive policies) but at most one row with
  slot=1 (at most one active policy) -- this is the actual database-level
  enforcement of "at most one active policy" (approved decisions 6/7).
  Application-level SELECT ... FOR UPDATE may support an orderly
  activation sequence, but this UNIQUE constraint is the final
  race-protection layer regardless (approved decision 8).
- CHECK score_min <= score_max, CHECK permanent_source_adjustment <= 0,
  and CHECK burn_permission_adjustment <= 0 all mirror the exact
  row-local validation app.rules.risk_rule_engine._validate_policy()
  already performs in-process. MySQL does NOT and cannot enforce this
  policy's *bands* forming a complete, gap-free, non-overlapping cover
  of [score_min, score_max] -- that cross-row invariant belongs entirely
  to RiskScoringPolicyService, which reuses the existing Phase 3A
  RiskScoringPolicy dataclass's own __post_init__ validation for exactly
  this purpose.
- No redundant standalone index is added on is_active -- the UNIQUE
  active_policy_slot index already serves every active-policy lookup
  (see RiskScoringPolicyRepository.get_active()/get_active_for_update()),
  matching this project's existing no-redundant-index convention (see
  e.g. 0007_heat_source_permission.py).

risk_scoring_policy_band:

- One inclusive [min_score, max_score] row per named band
  ('low'/'watch'/'medium'/'high'/'critical' for phase3a-v1, though this
  table does not itself constrain band_name to that exact set -- a
  future policy version could introduce a different band vocabulary,
  validated the same way by RiskScoringPolicyService).
- UNIQUE (policy_id, band_name) prevents two bands with the same name
  under one policy; CHECK min_score <= max_score is the same row-local
  check _validate_bands() performs. The composite lookup index
  (policy_id, min_score, max_score) supports
  RiskScoringPolicyRepository.list_bands()'s deterministic
  min_score/max_score/band_id ordering.
- policy_id has no explicit ondelete -- matching this project's
  established convention (see e.g. permanent_heat_source/burn_permission's
  FK to monitoring_zone) of never silently adding cascading deletion;
  the database default (RESTRICT) applies.

Column lengths and literal values here are written as migration-local
literals (never imported from app.core.constants), matching this
project's existing convention (see e.g. 0007_heat_source_permission.py)
-- a historical migration must never depend on a mutable application
constant that could change after the migration has already shipped.

Revision ID: 0008_risk_scoring_policy
Revises: 0007_heat_source_permission
Create Date: 2026-07-26

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0008_risk_scoring_policy"
down_revision: Union[str, None] = "0007_heat_source_permission"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "risk_scoring_policy",
        sa.Column("policy_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("policy_version", sa.String(length=50), nullable=False),
        sa.Column("score_min", sa.Integer(), nullable=False),
        sa.Column("score_max", sa.Integer(), nullable=False),
        sa.Column("permanent_source_adjustment", sa.Integer(), nullable=False),
        sa.Column("burn_permission_adjustment", sa.Integer(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "active_policy_slot",
            sa.SmallInteger(),
            sa.Computed("CASE WHEN is_active = 1 THEN 1 ELSE NULL END", persisted=True),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("policy_version", name="uq_risk_scoring_policy_version"),
        sa.UniqueConstraint("active_policy_slot", name="uq_risk_scoring_policy_active_slot"),
        sa.CheckConstraint("score_min <= score_max", name="ck_risk_scoring_policy_score_range"),
        sa.CheckConstraint(
            "permanent_source_adjustment <= 0",
            name="ck_risk_scoring_policy_permanent_source_adjustment_non_positive",
        ),
        sa.CheckConstraint(
            "burn_permission_adjustment <= 0",
            name="ck_risk_scoring_policy_burn_permission_adjustment_non_positive",
        ),
    )

    op.create_table(
        "risk_scoring_policy_band",
        sa.Column("band_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("policy_id", sa.Integer(), nullable=False),
        sa.Column("band_name", sa.String(length=20), nullable=False),
        sa.Column("min_score", sa.Integer(), nullable=False),
        sa.Column("max_score", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(
            ["policy_id"],
            ["risk_scoring_policy.policy_id"],
            name="fk_risk_scoring_policy_band_policy_id",
        ),
        sa.UniqueConstraint(
            "policy_id", "band_name", name="uq_risk_scoring_policy_band_policy_band_name"
        ),
        sa.CheckConstraint("min_score <= max_score", name="ck_risk_scoring_policy_band_score_range"),
    )
    # Composite lookup index, leading with policy_id -- serves both the
    # FK-supporting index and RiskScoringPolicyRepository.list_bands()'s
    # deterministic ordering, matching the established
    # no-redundant-index convention (see e.g.
    # ix_permanent_heat_source_zone_active_lookup in 0007).
    op.create_index(
        "ix_risk_scoring_policy_band_policy_min_max_lookup",
        "risk_scoring_policy_band",
        ["policy_id", "min_score", "max_score"],
    )


def downgrade() -> None:
    # MySQL's DROP TABLE removes the table's own indexes, unique
    # constraints, and foreign keys along with it in one statement -- no
    # index is dropped explicitly first (same lesson documented in
    # 0006_monitoring_zone.py/0007_heat_source_permission.py's
    # downgrades). risk_scoring_policy_band is dropped first because it
    # holds the foreign key into risk_scoring_policy.
    op.drop_table("risk_scoring_policy_band")
    op.drop_table("risk_scoring_policy")
