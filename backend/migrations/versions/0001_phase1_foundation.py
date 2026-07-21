"""create Phase 1 foundation tables

Phase 1 foundation for FireWatch. Creates area_type and monitoring_area,
the two reference/configuration tables the rest of the schema builds on.

Reconstructed from the current SQLAlchemy models
(app/models/area_type.py, app/models/monitoring_area.py) as they exist in
this repository's git index -- i.e. before the uncommitted Phase 2.1
working-tree changes that added boundary_source/boundary_version to
monitoring_area. Those two columns are intentionally NOT created here;
they are added by revision 0002 instead, matching how the schema actually
evolved. This migration has not been applied to any database.

Revision ID: 0001_phase1_foundation
Revises:
Create Date: 2026-07-21

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0001_phase1_foundation"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "area_type",
        sa.Column("area_type_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("type_code", sa.String(length=50), nullable=False, unique=True),
        sa.Column("type_name", sa.String(length=100), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("map_color", sa.String(length=20), nullable=True),
        sa.Column("default_risk_score", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("default_alert_action", sa.String(length=100), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )

    op.create_table(
        "monitoring_area",
        sa.Column("monitoring_area_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("area_code", sa.String(length=50), nullable=False, unique=True),
        sa.Column("area_name", sa.String(length=150), nullable=False),
        sa.Column("province_name", sa.String(length=100), nullable=False),
        sa.Column("district_name", sa.String(length=100), nullable=False),
        sa.Column("boundary_geojson", sa.JSON(), nullable=True),
        sa.Column("buffer_meter", sa.Numeric(10, 2), nullable=False, server_default="0"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("monitoring_area")
    op.drop_table("area_type")
