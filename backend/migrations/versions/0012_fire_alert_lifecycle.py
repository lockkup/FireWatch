"""add fire_alert lifecycle management fields

Phase 3D -- Fire Alert Query and Lifecycle Management API. Adds exactly
four nullable lifecycle columns to the existing fire_alert table
(created by revision 0011_fire_alert, never altered by this revision):
acknowledged_at, acknowledged_by, resolved_at, resolved_by. No other
table is touched.

acknowledged_by/resolved_by are foreign keys to app_user.user_id -- this
project's real login-account table/PK (app/models/user.py) -- never a
GUTS ESS identity of any kind, and never a second, separate "actor"
table invented for this phase.

Four CHECK constraints enforce, at the database layer, the exact
lifecycle truth table FireAlertManagementService's acknowledge()/
resolve() mutations are the only code path ever allowed to produce:

- ck_fire_alert_acknowledged_pairing: acknowledged_at/acknowledged_by
  are both NULL or both non-NULL -- never one without the other.
- ck_fire_alert_resolved_pairing: resolved_at/resolved_by are both NULL
  or both non-NULL -- never one without the other.
- ck_fire_alert_status_lifecycle_consistency: alert_status='open'
  requires every lifecycle field NULL; alert_status='acknowledged'
  requires both acknowledgement fields populated AND both resolution
  fields NULL; alert_status='resolved' requires both resolution fields
  populated (acknowledgement fields may be NULL -- a direct
  open->resolved transition never backfills an acknowledgement that
  never happened, per the approved Phase 3D lifecycle policy).
- ck_fire_alert_resolved_after_acknowledged: whenever both timestamps
  are present, resolved_at >= acknowledged_at -- a resolution can never
  be recorded as happening before its own acknowledgement.

No existing fire_alert column, constraint, or index from revision
0011_fire_alert is altered, renamed, or dropped by this revision.

Revision ID: 0012_fire_alert_lifecycle
Revises: 0011_fire_alert
Create Date: 2026-07-27

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0012_fire_alert_lifecycle"
down_revision: Union[str, None] = "0011_fire_alert"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("fire_alert", sa.Column("acknowledged_at", sa.DateTime(), nullable=True))
    op.add_column("fire_alert", sa.Column("acknowledged_by", sa.Integer(), nullable=True))
    op.add_column("fire_alert", sa.Column("resolved_at", sa.DateTime(), nullable=True))
    op.add_column("fire_alert", sa.Column("resolved_by", sa.Integer(), nullable=True))

    op.create_foreign_key(
        "fk_fire_alert_acknowledged_by",
        "fire_alert",
        "app_user",
        ["acknowledged_by"],
        ["user_id"],
    )
    op.create_foreign_key(
        "fk_fire_alert_resolved_by",
        "fire_alert",
        "app_user",
        ["resolved_by"],
        ["user_id"],
    )

    op.create_index("ix_fire_alert_alert_status", "fire_alert", ["alert_status"])
    op.create_index(
        "ix_fire_alert_created_at_alert_id", "fire_alert", ["created_at", "alert_id"]
    )

    op.create_check_constraint(
        "ck_fire_alert_acknowledged_pairing",
        "fire_alert",
        "(acknowledged_at IS NULL AND acknowledged_by IS NULL)"
        " OR (acknowledged_at IS NOT NULL AND acknowledged_by IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_fire_alert_resolved_pairing",
        "fire_alert",
        "(resolved_at IS NULL AND resolved_by IS NULL)"
        " OR (resolved_at IS NOT NULL AND resolved_by IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_fire_alert_status_lifecycle_consistency",
        "fire_alert",
        "(alert_status = 'open'"
        " AND acknowledged_at IS NULL AND acknowledged_by IS NULL"
        " AND resolved_at IS NULL AND resolved_by IS NULL)"
        " OR (alert_status = 'acknowledged'"
        " AND acknowledged_at IS NOT NULL AND acknowledged_by IS NOT NULL"
        " AND resolved_at IS NULL AND resolved_by IS NULL)"
        " OR (alert_status = 'resolved'"
        " AND resolved_at IS NOT NULL AND resolved_by IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_fire_alert_resolved_after_acknowledged",
        "fire_alert",
        "acknowledged_at IS NULL OR resolved_at IS NULL OR resolved_at >= acknowledged_at",
    )


def assert_downgrade_is_safe(lifecycle_row_count: int) -> None:
    """Data-loss guard, factored out as a plain function so it is
    unit-testable without a live database or MigrationContext (see
    backend/tests/test_migration_0012_fire_alert_lifecycle.py, mirroring
    0005_expand_boundary_version.py's own
    assert_downgrade_is_safe()/factoring convention).

    Refuses to downgrade if any row is acknowledged, resolved, or
    otherwise already carries lifecycle data -- dropping these columns
    would permanently destroy that history with no way to recover it.
    """
    if lifecycle_row_count:
        raise RuntimeError(
            "Refusing to downgrade fire_alert to revision 0011_fire_alert: "
            f"{lifecycle_row_count} row(s) are acknowledged, resolved, or "
            "otherwise already hold lifecycle data. Downgrading would "
            "permanently destroy that history. Resolve or clear these rows "
            "before downgrading."
        )


def downgrade() -> None:
    # Never silently discard acknowledge/resolve history. If any row is
    # not a plain, untouched 'open' alert, dropping these columns would
    # destroy that data -- abort instead.
    bind = op.get_bind()
    lifecycle_row_count = bind.execute(
        sa.text(
            "SELECT COUNT(*) FROM fire_alert WHERE alert_status != 'open' "
            "OR acknowledged_at IS NOT NULL OR acknowledged_by IS NOT NULL "
            "OR resolved_at IS NOT NULL OR resolved_by IS NOT NULL"
        )
    ).scalar()

    assert_downgrade_is_safe(lifecycle_row_count)

    op.drop_constraint("ck_fire_alert_resolved_after_acknowledged", "fire_alert", type_="check")
    op.drop_constraint("ck_fire_alert_status_lifecycle_consistency", "fire_alert", type_="check")
    op.drop_constraint("ck_fire_alert_resolved_pairing", "fire_alert", type_="check")
    op.drop_constraint("ck_fire_alert_acknowledged_pairing", "fire_alert", type_="check")

    op.drop_index("ix_fire_alert_created_at_alert_id", table_name="fire_alert")
    op.drop_index("ix_fire_alert_alert_status", table_name="fire_alert")

    op.drop_constraint("fk_fire_alert_resolved_by", "fire_alert", type_="foreignkey")
    op.drop_constraint("fk_fire_alert_acknowledged_by", "fire_alert", type_="foreignkey")

    op.drop_column("fire_alert", "resolved_by")
    op.drop_column("fire_alert", "resolved_at")
    op.drop_column("fire_alert", "acknowledged_by")
    op.drop_column("fire_alert", "acknowledged_at")
