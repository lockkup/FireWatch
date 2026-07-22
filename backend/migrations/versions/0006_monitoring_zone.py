"""create monitoring_zone

Phase 2.7A -- Monitoring Zone Management and Classification. Creates
monitoring_zone only -- an admin-drawn sub-area within a monitoring_area
(Polygon/MultiPolygon, a Circle, or a buffered LineString/MultiLineString)
carrying its own area_type override, risk_score_adjustment, and
priority. No existing table is altered by this revision.

Unlike monitoring_area's boundary fields (Phase 2.6, populated later by
a trusted CLI import), monitoring_zone.geometry_geojson/geometry_version
are NOT NULL -- zone geometry is supplied directly through the
management API at creation time (README.md section 23's admin
draw-a-shape workflow), so there is no "boundary not yet configured"
state for a zone the way there is for a monitoring_area.

geometry_type is exactly one of 'polygon', 'circle', 'line' (Point as
an independent zone type is deferred to Phase 2.9 -- see
app/core/constants.py's MONITORING_ZONE_GEOMETRY_TYPES). A CHECK
constraint ties radius_meter/buffer_meter nullability to geometry_type:
polygon requires both null; circle requires radius_meter IS NOT NULL
AND radius_meter > 0 (buffer_meter null); line requires buffer_meter
IS NOT NULL AND buffer_meter > 0 (radius_meter null). The explicit IS
NOT NULL guard on top of the `> 0` comparison is required, not
redundant -- MySQL's three-valued SQL logic treats `NULL > 0` as
UNKNOWN, and a CHECK constraint only rejects a row when its expression
evaluates to FALSE, never UNKNOWN, so `radius_meter > 0` alone would
silently accept a circle row with radius_meter=NULL (confirmed by a
disposable-MySQL scratch validation during Phase 2.7A; see
backend/tests/test_migration_0006_monitoring_zone.py). geometry_geojson
always stores the canonical *raw* geometry for
the type (Polygon/MultiPolygon for polygon, a Point for circle's
center, LineString/MultiLineString for line) -- never a precomputed
buffered polygon; the metric buffer/circle expansion happens at
classification time via the equirectangular distance utility (Phase
2.7A) and is cached separately from geometry_geojson.

risk_score_adjustment is a signed delta (-100..100), unlike
area_type.default_risk_score's absolute 0-100 scale -- a zone may
reduce risk (e.g. a cleared firebreak) as well as increase it. priority
breaks ties when multiple active zones in the same monitoring_area
match a point; the classification service raises
AmbiguousMonitoringZoneError rather than silently picking one if
multiple matching zones share the same highest priority (see
app/services/zone_classification_service.py).

Revision ID: 0006_monitoring_zone
Revises: 0005_expand_boundary_version
Create Date: 2026-07-22

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0006_monitoring_zone"
down_revision: Union[str, None] = "0005_expand_boundary_version"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "monitoring_zone",
        sa.Column("zone_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("monitoring_area_id", sa.Integer(), nullable=False),
        sa.Column("area_type_id", sa.Integer(), nullable=False),
        sa.Column("zone_name", sa.String(length=150), nullable=False),
        sa.Column("geometry_type", sa.String(length=20), nullable=False),
        sa.Column("geometry_geojson", sa.JSON(), nullable=False),
        sa.Column("geometry_version", sa.CHAR(length=64), nullable=False),
        sa.Column("center_latitude", sa.Numeric(9, 6), nullable=False),
        sa.Column("center_longitude", sa.Numeric(9, 6), nullable=False),
        sa.Column("radius_meter", sa.Numeric(10, 2), nullable=True),
        sa.Column("buffer_meter", sa.Numeric(10, 2), nullable=True),
        sa.Column("risk_score_adjustment", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("alert_action", sa.String(length=100), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            nullable=False,
            server_default=sa.func.now(),
            onupdate=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["monitoring_area_id"],
            ["monitoring_area.monitoring_area_id"],
            name="fk_monitoring_zone_monitoring_area_id",
        ),
        sa.ForeignKeyConstraint(
            ["area_type_id"],
            ["area_type.area_type_id"],
            name="fk_monitoring_zone_area_type_id",
        ),
        sa.CheckConstraint(
            "geometry_type IN ('polygon', 'circle', 'line')",
            name="ck_monitoring_zone_geometry_type",
        ),
        sa.CheckConstraint(
            "center_latitude >= -90 AND center_latitude <= 90",
            name="ck_monitoring_zone_center_latitude_range",
        ),
        sa.CheckConstraint(
            "center_longitude >= -180 AND center_longitude <= 180",
            name="ck_monitoring_zone_center_longitude_range",
        ),
        sa.CheckConstraint(
            "risk_score_adjustment >= -100 AND risk_score_adjustment <= 100",
            name="ck_monitoring_zone_risk_score_adjustment_range",
        ),
        sa.CheckConstraint(
            "(geometry_type = 'polygon' AND radius_meter IS NULL AND buffer_meter IS NULL)"
            " OR (geometry_type = 'circle' AND radius_meter IS NOT NULL AND radius_meter > 0"
            " AND buffer_meter IS NULL)"
            " OR (geometry_type = 'line' AND buffer_meter IS NOT NULL AND buffer_meter > 0"
            " AND radius_meter IS NULL)",
            name="ck_monitoring_zone_shape_specific_fields",
        ),
    )
    # Plain FK-lookup indexes (matching e.g.
    # ix_satellite_hotspot_monitoring_area_id in 0002_hotspot_foundation).
    op.create_index(
        "ix_monitoring_zone_monitoring_area_id", "monitoring_zone", ["monitoring_area_id"]
    )
    op.create_index("ix_monitoring_zone_area_type_id", "monitoring_zone", ["area_type_id"])
    # Composite index for the deterministic active-zone classification
    # lookup (MonitoringZoneRepository.list_active_for_monitoring_area()):
    # filters by monitoring_area_id + is_active together. Deliberately no
    # separate single-column is_active index -- this composite already
    # covers that filter and a standalone low-cardinality boolean index
    # would be redundant (see the Phase 2.4a no-redundant-index
    # correction referenced elsewhere in this migration chain).
    op.create_index(
        "ix_monitoring_zone_area_active_lookup",
        "monitoring_zone",
        ["monitoring_area_id", "is_active"],
    )


def downgrade() -> None:
    # MySQL's DROP TABLE removes the table's own indexes, unique
    # constraints, and foreign keys along with it in one statement -- no
    # index is dropped explicitly first (see the Phase 2.1/2.2/2.4a
    # migration-downgrade correction reports for why: explicitly
    # dropping an FK-backed index ahead of its table can fail under
    # MySQL 8.4 with OperationalError 1553).
    op.drop_table("monitoring_zone")
