"""create fire_alert_user_state

Phase 4B -- Web Alert Polling and Notification Center. Creates exactly
one new table, fire_alert_user_state, tracking each app_user's
web-notification "seen" cursor over fire_alert. No existing table
(including fire_alert and every earlier migration) is altered by this
revision.

fire_alert_user_state:

- user_id is both the primary key and a foreign key to
  app_user.user_id -- at most one row per user is possible at all,
  enforced by the primary key itself (never a business-logic
  duplicate-check). last_seen_alert_id is a nullable foreign key to
  fire_alert.alert_id: NULL means "this user has never marked anything
  seen" (every unresolved alert counts as unseen in that case -- see
  app/services/fire_alert_notification_service.py), otherwise it is a
  monotonic cursor that only ever moves forward (enforced by an atomic
  conditional UPDATE at the service/repository layer, never a plain
  overwrite -- a per-row CHECK constraint cannot reference a row's own
  previous value in MySQL, so this invariant is not expressible as a
  static CHECK here).
- No FK below has an explicit ondelete -- deleting an app_user or a
  fire_alert row is not a capability this application has anywhere,
  and this table must never silently cascade-delete real user or alert
  history if that ever changed.
- No alert-delivery destination, personal contact field, raw message,
  exception, token, cookie, or credential column exists anywhere on
  this table.

Revision ID: 0013_fire_alert_user_state
Revises: 0012_fire_alert_lifecycle
Create Date: 2026-07-28

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0013_fire_alert_user_state"
down_revision: Union[str, None] = "0012_fire_alert_lifecycle"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "fire_alert_user_state",
        sa.Column("user_id", sa.Integer(), primary_key=True),
        sa.Column("last_seen_alert_id", sa.Integer(), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            nullable=False,
            server_default=sa.func.now(),
            onupdate=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["app_user.user_id"], name="fk_fire_alert_user_state_user_id"
        ),
        sa.ForeignKeyConstraint(
            ["last_seen_alert_id"],
            ["fire_alert.alert_id"],
            name="fk_fire_alert_user_state_last_seen_alert_id",
        ),
    )


def downgrade() -> None:
    # MySQL's DROP TABLE removes the table's own indexes/foreign keys
    # along with it in one statement -- no index or FK is dropped
    # explicitly first, matching every prior migration's downgrade
    # convention. Removes only fire_alert_user_state; fire_alert and
    # every earlier table are left completely untouched.
    op.drop_table("fire_alert_user_state")
