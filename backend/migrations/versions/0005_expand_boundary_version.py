"""expand boundary_version column length

Phase 2.6 -- District Boundary Import and Polygon Containment. Widens
monitoring_area.boundary_version from VARCHAR(50) to VARCHAR(64) so it
can hold a full lowercase SHA-256 hex digest (64 characters) computed
over the canonical boundary GeoJSON -- see
app/services/geometry_service.py. The 50-character limit was only ever
a Phase 2.1 provenance placeholder, set before any hashing scheme was
chosen (see the corrected MONITORING_AREA_BOUNDARY_VERSION_MAX_LENGTH
in app/core/constants.py). No other column, table, index, or
constraint is touched.

Revision ID: 0005_expand_boundary_version
Revises: 0004_audit_logging
Create Date: 2026-07-22

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0005_expand_boundary_version"
down_revision: Union[str, None] = "0004_audit_logging"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column(
        "monitoring_area",
        "boundary_version",
        existing_type=sa.String(length=50),
        type_=sa.String(length=64),
        existing_nullable=True,
    )


def assert_downgrade_is_safe(oversized_row_count: int) -> None:
    """Data-loss guard, factored out as a plain function so it is
    unit-testable without a live database or MigrationContext (see
    backend/tests/test_migration_0005_expand_boundary_version.py).

    Never truncates, rewrites, or deletes a value -- only refuses to
    proceed when shrinking the column back to VARCHAR(50) would corrupt
    a real 64-character SHA-256 boundary hash already stored.
    """
    if oversized_row_count:
        raise RuntimeError(
            "Refusing to downgrade monitoring_area.boundary_version to "
            f"VARCHAR(50): {oversized_row_count} row(s) hold a "
            "boundary_version longer than 50 characters. Downgrading would "
            "silently truncate authoritative boundary-hash data. Clear or "
            "resolve these values before downgrading."
        )


def downgrade() -> None:
    # Never silently truncate a real 64-character SHA-256 boundary hash.
    # If any stored value is already longer than 50 characters, shrinking
    # the column back to VARCHAR(50) would corrupt it -- abort instead.
    bind = op.get_bind()
    oversized_row_count = bind.execute(
        sa.text(
            "SELECT COUNT(*) FROM monitoring_area "
            "WHERE boundary_version IS NOT NULL "
            "AND CHAR_LENGTH(boundary_version) > 50"
        )
    ).scalar()

    assert_downgrade_is_safe(oversized_row_count)

    op.alter_column(
        "monitoring_area",
        "boundary_version",
        existing_type=sa.String(length=64),
        type_=sa.String(length=50),
        existing_nullable=True,
    )
