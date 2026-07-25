"""create permanent_heat_source and burn_permission

Phase 2.9A -- Known Heat Source and Burn Permission Persistence
Foundation. Creates permanent_heat_source and burn_permission only. No
existing table (including monitoring_zone) is altered by this revision --
monitoring_zone.geometry_type remains exactly ('polygon', 'circle',
'line'); 'point' is deliberately NOT added here (approved decision:
permanent_heat_source owns its own latitude/longitude/radius_meter
fields instead of reusing monitoring_zone geometry).

permanent_heat_source:

- zone_id is a required (NOT NULL) administrative FK to
  monitoring_zone.zone_id -- it groups a heat source under an existing
  admin-managed zone for reporting/administration; it is not itself used
  for containment math (containment uses the source's own
  latitude/longitude/radius_meter).
- source_type is constrained to exactly five approved values: 'factory',
  'incinerator', 'waste_site', 'regular_burn_point', 'other'.
- normal_start_time/normal_end_time (nullable TIME) represent
  Asia/Bangkok local wall-clock time (never UTC) -- see the model
  docstring. Both NULL means the normal operating window is unknown, not
  that the source runs 24 hours; deliberately no CHECK requiring
  start < end, since a real overnight operating window can cross
  midnight (e.g. 22:00-04:00).
- normal_frp_min/normal_frp_max (nullable, Numeric(8,2) matching
  satellite_hotspot.frp) are paired: either both NULL (unknown normal
  FRP range) or both present with normal_frp_min >= 0 and
  normal_frp_max >= normal_frp_min.
- Overlapping permanent_heat_source records are explicitly permitted
  (approved decision) -- no uniqueness constraint of any kind is added.
- No hard delete is supported anywhere in this phase; deactivation is
  the only lifecycle operation, via is_active (added later by a service
  in a future phase -- this migration only creates the column).

burn_permission:

- zone_id is a required (NOT NULL) FK to monitoring_zone.zone_id --
  spatial coverage for a permit is entirely delegated to its referenced
  zone's own geometry; no separate geometry column is stored here.
- permission_status is constrained to exactly four approved values:
  'pending', 'approved', 'revoked', 'cancelled'. 'future' and 'expired'
  are deliberately NOT stored values -- both are derived at query time
  from start_datetime/end_datetime (see
  BurnPermissionRepository.list_valid_for_zone_at()), never persisted.
- start_datetime/end_datetime are naive UTC (matching
  satellite_hotspot.detected_at_utc's existing convention), with a
  CHECK requiring start_datetime < end_datetime.
- Overlapping burn_permission records are explicitly permitted (approved
  decision) -- approval_reference is NOT made globally unique.
- No is_active column, no geometry column, no daily operating-window
  column, and no issuer/document/evidence column are added, per the
  approved Phase 2.9A decisions.

Column lengths and enumerated values here are written as migration-local
literals (never imported from app.core.constants), matching this
project's existing convention (see e.g. 0006_monitoring_zone.py, which
also hardcodes 'polygon'/'circle'/'line' and every String length
directly) -- a historical migration must never depend on a mutable
application constant that could change after the migration has already
shipped.

Revision ID: 0007_heat_source_permission
Revises: 0006_monitoring_zone
Create Date: 2026-07-24

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0007_heat_source_permission"
down_revision: Union[str, None] = "0006_monitoring_zone"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "permanent_heat_source",
        sa.Column("source_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("zone_id", sa.Integer(), nullable=False),
        sa.Column("source_name", sa.String(length=150), nullable=False),
        sa.Column("source_type", sa.String(length=30), nullable=False),
        sa.Column("latitude", sa.Numeric(9, 6), nullable=False),
        sa.Column("longitude", sa.Numeric(9, 6), nullable=False),
        sa.Column("radius_meter", sa.Numeric(10, 2), nullable=False),
        sa.Column("normal_start_time", sa.Time(), nullable=True),
        sa.Column("normal_end_time", sa.Time(), nullable=True),
        sa.Column("normal_frp_min", sa.Numeric(8, 2), nullable=True),
        sa.Column("normal_frp_max", sa.Numeric(8, 2), nullable=True),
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
            ["zone_id"],
            ["monitoring_zone.zone_id"],
            name="fk_permanent_heat_source_zone_id",
        ),
        sa.CheckConstraint(
            "latitude >= -90 AND latitude <= 90",
            name="ck_permanent_heat_source_latitude_range",
        ),
        sa.CheckConstraint(
            "longitude >= -180 AND longitude <= 180",
            name="ck_permanent_heat_source_longitude_range",
        ),
        sa.CheckConstraint(
            "radius_meter > 0",
            name="ck_permanent_heat_source_radius_meter_positive",
        ),
        sa.CheckConstraint(
            "source_type IN ('factory', 'incinerator', 'waste_site', "
            "'regular_burn_point', 'other')",
            name="ck_permanent_heat_source_source_type",
        ),
        sa.CheckConstraint(
            "(normal_start_time IS NULL AND normal_end_time IS NULL)"
            " OR (normal_start_time IS NOT NULL AND normal_end_time IS NOT NULL)",
            name="ck_permanent_heat_source_normal_time_paired",
        ),
        sa.CheckConstraint(
            "(normal_frp_min IS NULL AND normal_frp_max IS NULL)"
            " OR (normal_frp_min IS NOT NULL AND normal_frp_max IS NOT NULL)",
            name="ck_permanent_heat_source_normal_frp_paired",
        ),
        sa.CheckConstraint(
            "normal_frp_min IS NULL"
            " OR (normal_frp_min >= 0 AND normal_frp_max >= normal_frp_min)",
            name="ck_permanent_heat_source_normal_frp_range",
        ),
    )
    # Single composite index, leading with zone_id -- serves as both the
    # FK-supporting index and the active-heat-source-lookup index
    # (PermanentHeatSourceRepository.list_active_by_zone()), matching the
    # 0006_monitoring_zone precedent (ix_monitoring_zone_area_active_lookup)
    # of never adding a redundant standalone low-cardinality boolean index
    # on top of a composite that already covers the same filter.
    op.create_index(
        "ix_permanent_heat_source_zone_active_lookup",
        "permanent_heat_source",
        ["zone_id", "is_active"],
    )

    op.create_table(
        "burn_permission",
        sa.Column("permission_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("zone_id", sa.Integer(), nullable=False),
        sa.Column("approval_reference", sa.String(length=100), nullable=False),
        sa.Column("permission_type", sa.String(length=50), nullable=False),
        sa.Column("start_datetime", sa.DateTime(), nullable=False),
        sa.Column("end_datetime", sa.DateTime(), nullable=False),
        sa.Column("responsible_name", sa.String(length=150), nullable=False),
        sa.Column("contact_phone", sa.String(length=20), nullable=True),
        sa.Column(
            "permission_status", sa.String(length=20), nullable=False, server_default="pending"
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            nullable=False,
            server_default=sa.func.now(),
            onupdate=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["zone_id"],
            ["monitoring_zone.zone_id"],
            name="fk_burn_permission_zone_id",
        ),
        sa.CheckConstraint(
            "permission_status IN ('pending', 'approved', 'revoked', 'cancelled')",
            name="ck_burn_permission_status",
        ),
        sa.CheckConstraint(
            "start_datetime < end_datetime",
            name="ck_burn_permission_datetime_range",
        ),
    )
    # Single composite index, leading with zone_id -- serves as both the
    # FK-supporting index and BurnPermissionRepository.list_valid_for_zone_at()'s
    # lookup (zone_id + permission_status + the datetime range), same
    # no-redundant-index reasoning as permanent_heat_source above.
    op.create_index(
        "ix_burn_permission_zone_status_datetime_lookup",
        "burn_permission",
        ["zone_id", "permission_status", "start_datetime", "end_datetime"],
    )


def downgrade() -> None:
    # MySQL's DROP TABLE removes the table's own indexes, unique
    # constraints, and foreign keys along with it in one statement -- no
    # index is dropped explicitly first (same lesson documented in
    # 0006_monitoring_zone.py's downgrade). burn_permission is dropped
    # before permanent_heat_source per the approved safe reverse order,
    # though neither table references the other (both only FK to
    # monitoring_zone), so this ordering is a documented convention, not
    # a functional FK requirement.
    op.drop_table("burn_permission")
    op.drop_table("permanent_heat_source")
