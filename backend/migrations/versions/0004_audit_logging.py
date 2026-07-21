"""create audit logging

Phase 2.4c — Audit Logging. Creates audit_log only -- an immutable,
append-only record of authentication/authorization events
(auth.login.success, auth.login.failure, auth.logout.success,
auth.authorization.denied, auth.bootstrap_admin.created). No existing
table is altered by this revision.

actor_user_id is nullable and FK's to app_user.user_id -- null only for a
failed login attempt against a username that does not exist (there is no
actor to attribute). metadata_json holds only pre-sanitized, allowlisted
values (see app/services/audit_service.py's sanitize_metadata()) -- raw
request bodies, query strings, passwords, password hashes, and
session/CSRF tokens are never stored here.

Completely independent from GUTS ESS -- no shared identifier, foreign
key, or reference of any kind connects this table to anything outside
firewatch_db.

Revision ID: 0004_audit_logging
Revises: 0003_auth_foundation
Create Date: 2026-07-21

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0004_audit_logging"
down_revision: Union[str, None] = "0003_auth_foundation"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "audit_log",
        sa.Column("audit_log_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("actor_user_id", sa.Integer(), nullable=True),
        sa.Column("action", sa.String(length=100), nullable=False),
        sa.Column("resource_type", sa.String(length=50), nullable=False),
        sa.Column("resource_id", sa.String(length=64), nullable=True),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        sa.Column("http_method", sa.String(length=10), nullable=False),
        sa.Column("route", sa.String(length=255), nullable=False),
        sa.Column("result", sa.String(length=20), nullable=False),
        sa.Column("source_ip", sa.String(length=45), nullable=True),
        sa.Column("user_agent", sa.String(length=255), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["app_user.user_id"],
            name="fk_audit_log_actor_user_id",
        ),
        sa.CheckConstraint(
            "result IN ('success', 'failure')",
            name="ck_audit_log_result",
        ),
    )
    op.create_index("ix_audit_log_request_id", "audit_log", ["request_id"])
    op.create_index("ix_audit_log_created_at", "audit_log", ["created_at"])
    op.create_index(
        "ix_audit_log_resource_type_resource_id",
        "audit_log",
        ["resource_type", "resource_id"],
    )


def downgrade() -> None:
    # MySQL's DROP TABLE removes the table's own indexes, unique
    # constraints, and foreign keys along with it in one statement -- no
    # index is dropped explicitly first (see the Phase 2.1/2.2/2.4a
    # migration-downgrade correction reports for why: explicitly
    # dropping an FK-backed index ahead of its table can fail under
    # MySQL 8.4 with OperationalError 1553).
    op.drop_table("audit_log")
