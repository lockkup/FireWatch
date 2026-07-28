"""create fire_alert_verification

Phase 4F1 -- Field Verification Backend Foundation. Creates exactly one
new table, fire_alert_verification. No existing table (including
fire_alert and every earlier migration) is altered by this revision.

fire_alert_verification:

- Represents a human observation submitted against an existing
  fire_alert row -- deliberately its own separate table, never a new
  column on fire_alert itself and never reusing acknowledged_at/
  acknowledged_by/resolved_at/resolved_by (Phase 3D lifecycle fields).
  A verification records what a person observed in the field/by phone/
  by remote review; it is never itself an acknowledgement or
  resolution, never touches hotspot/risk-evaluation data, and never
  recalculates a score or generates another alert (Phase 4F1 section C/
  F). alert_id is a required foreign key to fire_alert.alert_id -- many
  verification rows may reference the same alert (a rejected
  verification is preserved, and a new submission is allowed
  afterward), so this is NOT unique, unlike fire_alert.risk_evaluation_id.
- outcome/observation_method are CHECK-constrained categorical columns,
  matching this project's existing "CHECK column, never a Python-only
  literal" convention (see fire_alert.alert_type/severity above).
  outcome: 'confirmed_fire', 'no_fire', 'inconclusive'.
  observation_method: 'field_visit', 'phone_report', 'remote_review',
  'other'.
- review_status defaults to 'pending_review' and is CHECK-constrained
  to exactly ('pending_review', 'approved', 'rejected') via
  ck_fire_alert_verification_review_status_values. A second, combined
  CHECK (ck_fire_alert_verification_review_status_consistency) mirrors
  fire_alert's own ck_fire_alert_status_lifecycle_consistency pattern
  exactly: 'pending_review' requires reviewed_by/reviewed_at both NULL;
  'approved' requires both non-NULL; 'rejected' requires both non-NULL
  AND a nonblank review_note (TRIM(review_note) <> '') -- a rejection
  must always carry a human-readable reason. approved/rejected are
  terminal -- FireAlertVerificationService never transitions out of
  either (enforced at the service layer; this CHECK only guards field
  shape, not the transition graph, since a per-row CHECK cannot see a
  row's own previous value in MySQL).
- ck_fire_alert_verification_reviewed_after_submitted mirrors
  fire_alert's own ck_fire_alert_resolved_after_acknowledged: whenever
  reviewed_at is present it must not be earlier than submitted_at.
- submitted_by/reviewed_by are foreign keys to app_user.user_id -- this
  project's real login-account table/PK, never a GUTS ESS identity of
  any kind and never a second, separate "actor" table invented for this
  phase (same reasoning as fire_alert.acknowledged_by/resolved_by in
  migration 0012).
- There is deliberately no UNIQUE constraint enforcing "at most one
  pending/approved verification per alert" -- that invariant is
  conditional (many rejected rows may coexist for the same alert_id)
  and cannot be expressed as a single static uniqueness constraint in
  MySQL 8.4 (no partial/filtered unique index support). It is instead
  enforced at the service layer by locking the parent fire_alert row
  (SELECT ... FOR UPDATE) before checking for an existing pending/
  approved row and inserting a new one -- see
  app/repositories/fire_alert_verification_repository.py and
  app/services/fire_alert_verification_service.py.
- verification_note/review_note are nullable bounded strings -- never
  TEXT, matching this project's existing "bounded String column, never
  an unbounded TEXT type" convention. Neither column is ever logged or
  included in audit metadata (see app/services/
  fire_alert_verification_service.py's own audit-metadata builder).
- No photo/file reference, camera/geolocation data, external-storage
  path, AI-classification field, or training-label column exists on
  this table -- training_label_eligible/training_label are derived
  read-only facts computed only in the response schema from outcome +
  review_status, never persisted (Phase 4F1 section F: "Do not persist
  redundant training-label state").
- No raw exception text, credential, session/CSRF token, or contact
  field exists anywhere on this table.

Column lengths and literal values here are written as migration-local
literals (never imported from app.core.constants), matching this
project's existing convention (see e.g. 0011_fire_alert.py's own
identical note).

Revision ID: 0014_fire_alert_verification
Revises: 0013_fire_alert_user_state
Create Date: 2026-07-29

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0014_fire_alert_verification"
down_revision: Union[str, None] = "0013_fire_alert_user_state"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "fire_alert_verification",
        sa.Column("verification_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("alert_id", sa.Integer(), nullable=False),
        sa.Column("outcome", sa.String(length=30), nullable=False),
        sa.Column("observation_method", sa.String(length=30), nullable=False),
        sa.Column("observed_at_utc", sa.DateTime(), nullable=False),
        sa.Column("verification_note", sa.String(length=1000), nullable=True),
        sa.Column(
            "review_status",
            sa.String(length=30),
            nullable=False,
            server_default="pending_review",
        ),
        sa.Column("submitted_by", sa.Integer(), nullable=False),
        sa.Column("submitted_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("reviewed_by", sa.Integer(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(), nullable=True),
        sa.Column("review_note", sa.String(length=1000), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            nullable=False,
            server_default=sa.func.now(),
            onupdate=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["alert_id"], ["fire_alert.alert_id"], name="fk_fire_alert_verification_alert_id"
        ),
        sa.ForeignKeyConstraint(
            ["submitted_by"], ["app_user.user_id"], name="fk_fire_alert_verification_submitted_by"
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by"], ["app_user.user_id"], name="fk_fire_alert_verification_reviewed_by"
        ),
        sa.CheckConstraint(
            "outcome IN ('confirmed_fire', 'no_fire', 'inconclusive')",
            name="ck_fire_alert_verification_outcome_values",
        ),
        sa.CheckConstraint(
            "observation_method IN ('field_visit', 'phone_report', 'remote_review', 'other')",
            name="ck_fire_alert_verification_observation_method_values",
        ),
        sa.CheckConstraint(
            "review_status IN ('pending_review', 'approved', 'rejected')",
            name="ck_fire_alert_verification_review_status_values",
        ),
        sa.CheckConstraint(
            "(review_status = 'pending_review'"
            " AND reviewed_by IS NULL AND reviewed_at IS NULL)"
            " OR (review_status = 'approved'"
            " AND reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL)"
            " OR (review_status = 'rejected'"
            " AND reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL"
            " AND review_note IS NOT NULL AND TRIM(review_note) <> '')",
            name="ck_fire_alert_verification_review_status_consistency",
        ),
        sa.CheckConstraint(
            "reviewed_at IS NULL OR reviewed_at >= submitted_at",
            name="ck_fire_alert_verification_reviewed_after_submitted",
        ),
    )
    op.create_index(
        "ix_fire_alert_verification_alert_id", "fire_alert_verification", ["alert_id"]
    )
    op.create_index(
        "ix_fire_alert_verification_review_status",
        "fire_alert_verification",
        ["review_status"],
    )
    op.create_index(
        "ix_fire_alert_verification_submitted_by",
        "fire_alert_verification",
        ["submitted_by"],
    )
    op.create_index(
        "ix_fire_alert_verification_submitted_at_verification_id",
        "fire_alert_verification",
        ["submitted_at", "verification_id"],
    )


def downgrade() -> None:
    # MySQL's DROP TABLE removes the table's own indexes/foreign keys
    # along with it in one statement -- no index or FK is dropped
    # explicitly first, matching every prior migration's downgrade
    # convention. Removes only fire_alert_verification; fire_alert and
    # every earlier table are left completely untouched.
    op.drop_table("fire_alert_verification")
