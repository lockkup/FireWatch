"""create hotspot_risk_evaluation

Phase 3B2 -- Hotspot Risk Evaluation Persistence and Integration.
Creates hotspot_risk_evaluation only. No existing table is altered by
this revision. satellite_hotspot is never touched -- every resolved
risk-evaluation fact lives exclusively in this new, append-only table
(approved Phase 3B2 rule 1). No update or delete is ever performed
against this table by application code; a changed policy or a changed
classification input always produces a new row instead (see
input_fingerprint below).

hotspot_risk_evaluation:

- One row per distinct evaluation attempt for one satellite_hotspot
  row. hotspot_id/policy_id/policy_version/input_fingerprint together
  identify that attempt; every other field (evaluation_status,
  monitoring_area_id, zone_id, base_score, zone_adjustment, raw_score,
  final_score, risk_level, contributions, reason_codes,
  confirmed_normal_source_ids, valid_permission_ids,
  requires_full_evaluation) is the resolved outcome for that attempt.
- policy_id/policy_version are always populated -- exactly one active
  risk_scoring_policy row is loaded once per evaluate-many cycle and
  snapshotted onto every row that cycle produces, even a row whose
  evaluation_status never reaches app.rules.risk_rule_engine (a
  hotspot outside every monitoring area, or inside one with no
  matching zone, has no scoring concept at all).
- input_fingerprint is a 64-character lowercase SHA-256 hex digest
  (app.services.risk_input_fingerprint.compute_risk_input_fingerprint())
  over every fact capable of changing this row's content. Combined with
  UNIQUE (hotspot_id, policy_id, input_fingerprint), an identical
  re-evaluation is always an idempotent no-op that resolves to the
  existing row rather than inserting a duplicate (approved Phase 3B2
  rule 7) -- this is the actual database-level enforcement of
  idempotency, not merely an application-level convention.
- ck_hotspot_risk_evaluation_status_field_consistency is the
  database-level enforcement of the approved scope-resolution rules
  (see docs/risk-scoring.md): a 'scored' row always has base_score,
  zone_adjustment, raw_score, final_score, risk_level, zone_id, and
  monitoring_area_id all populated; every other evaluation_status
  always has all five score/level fields NULL.
  ck_hotspot_risk_evaluation_zone_requires_area additionally forbids a
  zone_id without its owning monitoring_area_id -- a zone can never be
  matched without first resolving the monitoring area it belongs to.
  ck_hotspot_risk_evaluation_requires_full_evaluation_true is the
  database-level mirror of the Phase 2.9B/3A never-drop guarantee
  (approved Phase 3B2 rule 4): requires_full_evaluation is never
  anything but true for any row this project ever writes.
- contributions/reason_codes/confirmed_normal_source_ids/
  valid_permission_ids are plain JSON arrays of already-safe
  scalars/IDs -- never executable code, an ORM repr, or raw exception
  text, matching app.rules.risk_rule_engine's and
  app.services.heat_source_classification_service's own existing
  no-raw-value guarantees.
- No redundant single-column index is added for hotspot_id -- the
  UNIQUE (hotspot_id, policy_id, input_fingerprint) constraint already
  leads with hotspot_id and serves every hotspot_id lookup, matching
  this project's existing no-redundant-index convention (see e.g.
  risk_scoring_policy's active_policy_slot unique index in
  0008_risk_scoring_policy.py). policy_id/monitoring_area_id/zone_id
  each get their own explicit index since none of them leads any other
  index on this table.
- No cascading delete: none of the four foreign keys below declares an
  explicit ondelete, matching this project's established convention
  (see e.g. permanent_heat_source/burn_permission's FK to
  monitoring_zone) of never silently adding cascading deletion.

Column lengths and literal values here are written as migration-local
literals (never imported from app.core.constants), matching this
project's existing convention (see e.g. 0007_heat_source_permission.py,
0008_risk_scoring_policy.py) -- a historical migration must never
depend on a mutable application constant that could change after the
migration has already shipped.

Revision ID: 0009_hotspot_risk_evaluation
Revises: 0008_risk_scoring_policy
Create Date: 2026-07-26

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0009_hotspot_risk_evaluation"
down_revision: Union[str, None] = "0008_risk_scoring_policy"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "hotspot_risk_evaluation",
        sa.Column("evaluation_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("hotspot_id", sa.Integer(), nullable=False),
        sa.Column("policy_id", sa.Integer(), nullable=False),
        sa.Column("policy_version", sa.String(length=50), nullable=False),
        sa.Column("input_fingerprint", sa.CHAR(64), nullable=False),
        sa.Column("evaluation_status", sa.String(length=30), nullable=False),
        sa.Column("monitoring_area_id", sa.Integer(), nullable=True),
        sa.Column("zone_id", sa.Integer(), nullable=True),
        sa.Column("base_score", sa.Integer(), nullable=True),
        sa.Column("zone_adjustment", sa.Integer(), nullable=True),
        sa.Column("raw_score", sa.Integer(), nullable=True),
        sa.Column("final_score", sa.Integer(), nullable=True),
        sa.Column("risk_level", sa.String(length=20), nullable=True),
        sa.Column("contributions", sa.JSON(), nullable=False),
        sa.Column("reason_codes", sa.JSON(), nullable=False),
        sa.Column("confirmed_normal_source_ids", sa.JSON(), nullable=False),
        sa.Column("valid_permission_ids", sa.JSON(), nullable=False),
        sa.Column("requires_full_evaluation", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(
            ["hotspot_id"],
            ["satellite_hotspot.hotspot_id"],
            name="fk_hotspot_risk_evaluation_hotspot_id",
        ),
        sa.ForeignKeyConstraint(
            ["policy_id"],
            ["risk_scoring_policy.policy_id"],
            name="fk_hotspot_risk_evaluation_policy_id",
        ),
        sa.ForeignKeyConstraint(
            ["monitoring_area_id"],
            ["monitoring_area.monitoring_area_id"],
            name="fk_hotspot_risk_evaluation_monitoring_area_id",
        ),
        sa.ForeignKeyConstraint(
            ["zone_id"],
            ["monitoring_zone.zone_id"],
            name="fk_hotspot_risk_evaluation_zone_id",
        ),
        sa.UniqueConstraint(
            "hotspot_id",
            "policy_id",
            "input_fingerprint",
            name="uq_hotspot_risk_evaluation_identity",
        ),
        sa.CheckConstraint(
            "evaluation_status IN ('scored', 'outside_monitoring_scope', 'configuration_error')",
            name="ck_hotspot_risk_evaluation_status_values",
        ),
        sa.CheckConstraint(
            "(evaluation_status = 'scored' AND base_score IS NOT NULL"
            " AND zone_adjustment IS NOT NULL AND raw_score IS NOT NULL"
            " AND final_score IS NOT NULL AND risk_level IS NOT NULL"
            " AND zone_id IS NOT NULL AND monitoring_area_id IS NOT NULL)"
            " OR (evaluation_status != 'scored' AND base_score IS NULL"
            " AND zone_adjustment IS NULL AND raw_score IS NULL"
            " AND final_score IS NULL AND risk_level IS NULL)",
            name="ck_hotspot_risk_evaluation_status_field_consistency",
        ),
        sa.CheckConstraint(
            "zone_id IS NULL OR monitoring_area_id IS NOT NULL",
            name="ck_hotspot_risk_evaluation_zone_requires_area",
        ),
        sa.CheckConstraint(
            "requires_full_evaluation = 1",
            name="ck_hotspot_risk_evaluation_requires_full_evaluation_true",
        ),
    )
    op.create_index(
        "ix_hotspot_risk_evaluation_policy_id", "hotspot_risk_evaluation", ["policy_id"]
    )
    op.create_index(
        "ix_hotspot_risk_evaluation_monitoring_area_id",
        "hotspot_risk_evaluation",
        ["monitoring_area_id"],
    )
    op.create_index(
        "ix_hotspot_risk_evaluation_zone_id", "hotspot_risk_evaluation", ["zone_id"]
    )


def downgrade() -> None:
    # MySQL's DROP TABLE removes the table's own indexes, unique
    # constraints, and foreign keys along with it in one statement -- no
    # index is dropped explicitly first (same lesson documented in
    # 0006_monitoring_zone.py/0007_heat_source_permission.py/
    # 0008_risk_scoring_policy.py's downgrades).
    op.drop_table("hotspot_risk_evaluation")
