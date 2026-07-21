"""create authentication foundation

Phase 2.4a — Authentication Foundation. Creates app_user and user_session
only. Both tables are FireWatch-owned and completely independent from any
GUTS ESS system -- no shared identifier, foreign key, or reference of any
kind connects either table to anything outside firewatch_db.

app_user is deliberately named `app_user`, not `user`, to avoid any
ambiguity with MySQL's own `mysql.user` system table.

user_session stores only SHA-256 hashes of the session token and CSRF
token -- the raw values are never persisted anywhere. Session expiration
is absolute (set once at creation from Settings.AUTH_SESSION_HOURS) and is
never extended; there is no sliding-expiration behavior.

audit_log is explicitly out of scope for this migration -- that belongs
to Phase 2.4c. General role-based endpoint authorization (Phase 2.4b) and
row-level enforcement are not part of this migration either; `app_user.role`
is only stored and CHECK-constrained here.

Revision ID: 0003_auth_foundation
Revises: 0002_hotspot_foundation
Create Date: 2026-07-21

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0003_auth_foundation"
down_revision: Union[str, None] = "0002_hotspot_foundation"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "app_user",
        sa.Column("user_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("username", sa.String(length=50), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=True, unique=True),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("failed_login_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("locked_until", sa.DateTime(), nullable=True),
        sa.Column(
            "password_changed_at", sa.DateTime(), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "role IN ('admin', 'operator', 'field_officer', 'viewer')",
            name="ck_app_user_role",
        ),
        sa.CheckConstraint(
            "failed_login_count >= 0",
            name="ck_app_user_failed_login_count_non_negative",
        ),
    )
    # A single named unique index -- not an inline unique=True on the
    # column plus a separate index, which would produce two redundant
    # indexes on the same column (see the Phase 2.4a security-review
    # correction report).
    op.create_index("ix_app_user_username", "app_user", ["username"], unique=True)

    op.create_table(
        "user_session",
        sa.Column("session_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("session_token_hash", sa.String(length=64), nullable=False),
        sa.Column("csrf_token_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("user_agent", sa.String(length=255), nullable=True),
        sa.Column("ip_address", sa.String(length=45), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app_user.user_id"],
            name="fk_user_session_user_id",
        ),
    )
    op.create_index("ix_user_session_user_id", "user_session", ["user_id"])
    # A single named unique index -- same reasoning as ix_app_user_username
    # above.
    op.create_index(
        "ix_user_session_session_token_hash",
        "user_session",
        ["session_token_hash"],
        unique=True,
    )
    op.create_index("ix_user_session_expires_at", "user_session", ["expires_at"])


def downgrade() -> None:
    # MySQL's DROP TABLE removes the table's own indexes, unique
    # constraints, and foreign keys along with it in one statement -- no
    # index belonging to a table being dropped here is dropped explicitly
    # first (see the Phase 2.1/2.2 migration-downgrade correction report
    # for why: explicitly dropping an FK-backed index ahead of its table
    # can fail under MySQL 8.4 with OperationalError 1553).
    op.drop_table("user_session")
    op.drop_table("app_user")
