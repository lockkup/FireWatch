from datetime import datetime, time
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Time,
    func,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import (
    PERMANENT_HEAT_SOURCE_NAME_MAX_LENGTH,
    PERMANENT_HEAT_SOURCE_TYPE_MAX_LENGTH,
    PERMANENT_HEAT_SOURCE_TYPES,
)
from app.core.database import Base


class PermanentHeatSource(Base):
    """A registered, administratively-known recurring heat emitter --
    factory, incinerator, waste site, or other regular burn point
    (README.md section 15 `permanent_heat_source`; section 26 rule 8 and
    section 31 rule 14 require that a matching source never permanently
    excludes or silently drops a hotspot). Phase 2.9A.

    Owns its own point-plus-radius footprint (latitude/longitude/
    radius_meter) rather than reusing monitoring_zone geometry --
    monitoring_zone.geometry_type intentionally remains exactly
    ('polygon', 'circle', 'line') after this phase; 'point' is not added
    (approved Phase 2.9A decision). zone_id is a required administrative
    FK to monitoring_zone only -- it groups a source under an existing
    admin-managed zone for reporting purposes; it is never used for
    containment math, which uses this row's own latitude/longitude/
    radius_meter (Phase 2.9B, not implemented here).

    normal_start_time/normal_end_time represent Asia/Bangkok LOCAL
    wall-clock time (see app/core/timezone.py), never UTC -- unlike
    satellite_hotspot.detected_at_utc/burn_permission's naive-UTC
    datetimes. Both being NULL means the normal operating window is
    UNKNOWN, not that the source runs 24 hours a day; an unknown normal
    range is exactly the case Phase 2.9B must treat as "requires full
    evaluation" rather than assume-safe. There is deliberately no CHECK
    requiring normal_start_time < normal_end_time -- a real overnight
    operating window (e.g. an incinerator running 22:00-04:00) can cross
    midnight, so start > end is a valid, expected state.

    normal_frp_min/normal_frp_max are likewise paired: both NULL means
    the normal FRP range is UNKNOWN (also "requires full evaluation" in
    Phase 2.9B), or both present with normal_frp_min >= 0 and
    normal_frp_max >= normal_frp_min.

    Overlapping permanent_heat_source records are explicitly allowed
    (approved decision) -- no uniqueness constraint of any kind is
    declared here. Hard delete is not supported in any phase;
    deactivation is the only lifecycle operation, via is_active.
    """

    __tablename__ = "permanent_heat_source"
    __table_args__ = (
        CheckConstraint(
            "latitude >= -90 AND latitude <= 90",
            name="ck_permanent_heat_source_latitude_range",
        ),
        CheckConstraint(
            "longitude >= -180 AND longitude <= 180",
            name="ck_permanent_heat_source_longitude_range",
        ),
        CheckConstraint(
            "radius_meter > 0",
            name="ck_permanent_heat_source_radius_meter_positive",
        ),
        CheckConstraint(
            "source_type IN ({})".format(
                ", ".join(repr(v) for v in PERMANENT_HEAT_SOURCE_TYPES)
            ),
            name="ck_permanent_heat_source_source_type",
        ),
        CheckConstraint(
            "(normal_start_time IS NULL AND normal_end_time IS NULL)"
            " OR (normal_start_time IS NOT NULL AND normal_end_time IS NOT NULL)",
            name="ck_permanent_heat_source_normal_time_paired",
        ),
        CheckConstraint(
            "(normal_frp_min IS NULL AND normal_frp_max IS NULL)"
            " OR (normal_frp_min IS NOT NULL AND normal_frp_max IS NOT NULL)",
            name="ck_permanent_heat_source_normal_frp_paired",
        ),
        CheckConstraint(
            "normal_frp_min IS NULL"
            " OR (normal_frp_min >= 0 AND normal_frp_max >= normal_frp_min)",
            name="ck_permanent_heat_source_normal_frp_range",
        ),
        Index(
            "ix_permanent_heat_source_zone_active_lookup",
            "zone_id",
            "is_active",
        ),
    )

    source_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    zone_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("monitoring_zone.zone_id", name="fk_permanent_heat_source_zone_id"),
        nullable=False,
    )
    source_name: Mapped[str] = mapped_column(
        String(PERMANENT_HEAT_SOURCE_NAME_MAX_LENGTH), nullable=False
    )
    source_type: Mapped[str] = mapped_column(
        String(PERMANENT_HEAT_SOURCE_TYPE_MAX_LENGTH), nullable=False
    )
    latitude: Mapped[Decimal] = mapped_column(Numeric(9, 6), nullable=False)
    longitude: Mapped[Decimal] = mapped_column(Numeric(9, 6), nullable=False)
    radius_meter: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    normal_start_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    normal_end_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    normal_frp_min: Mapped[Decimal | None] = mapped_column(Numeric(8, 2), nullable=True)
    normal_frp_max: Mapped[Decimal | None] = mapped_column(Numeric(8, 2), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=true())
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )
