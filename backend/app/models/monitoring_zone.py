from datetime import datetime

from sqlalchemy import (
    CHAR,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    func,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import (
    MONITORING_ZONE_ALERT_ACTION_MAX_LENGTH,
    MONITORING_ZONE_GEOMETRY_TYPE_MAX_LENGTH,
    MONITORING_ZONE_GEOMETRY_TYPES,
    MONITORING_ZONE_GEOMETRY_VERSION_LENGTH,
    MONITORING_ZONE_NAME_MAX_LENGTH,
    ZONE_RISK_SCORE_ADJUSTMENT_MAX,
    ZONE_RISK_SCORE_ADJUSTMENT_MIN,
)
from app.core.database import Base


class MonitoringZone(Base):
    """Admin-drawn sub-area within a monitoring_area -- Polygon/MultiPolygon,
    Circle (center + radius_meter), or a buffered LineString/MultiLineString
    (README.md section 15 `monitoring_zone`, section 23's admin
    draw-a-shape workflow). Phase 2.7A.

    geometry_geojson always stores the canonical *raw* geometry for
    geometry_type (Polygon/MultiPolygon for 'polygon', a Point for
    'circle's center, LineString/MultiLineString for 'line') -- never a
    precomputed buffered polygon. The metric circle/buffer expansion is
    computed at classification time (app/services/zone_classification_service.py)
    using a local equirectangular approximation, not stored here.

    CHECK constraints (declared in migration 0006_monitoring_zone, and
    mirrored in __table_args__ below so SQLite/test tooling that
    introspects the model sees them too) tie radius_meter/buffer_meter
    nullability to geometry_type, and bound risk_score_adjustment to
    [-100, 100] -- a signed delta, unlike area_type.default_risk_score's
    absolute 0-100 scale.
    """

    __tablename__ = "monitoring_zone"
    __table_args__ = (
        CheckConstraint(
            "geometry_type IN ({})".format(
                ", ".join(repr(v) for v in MONITORING_ZONE_GEOMETRY_TYPES)
            ),
            name="ck_monitoring_zone_geometry_type",
        ),
        CheckConstraint(
            "center_latitude >= -90 AND center_latitude <= 90",
            name="ck_monitoring_zone_center_latitude_range",
        ),
        CheckConstraint(
            "center_longitude >= -180 AND center_longitude <= 180",
            name="ck_monitoring_zone_center_longitude_range",
        ),
        CheckConstraint(
            f"risk_score_adjustment >= {ZONE_RISK_SCORE_ADJUSTMENT_MIN}"
            f" AND risk_score_adjustment <= {ZONE_RISK_SCORE_ADJUSTMENT_MAX}",
            name="ck_monitoring_zone_risk_score_adjustment_range",
        ),
        CheckConstraint(
            "(geometry_type = 'polygon' AND radius_meter IS NULL AND buffer_meter IS NULL)"
            " OR (geometry_type = 'circle' AND radius_meter IS NOT NULL AND radius_meter > 0"
            " AND buffer_meter IS NULL)"
            " OR (geometry_type = 'line' AND buffer_meter IS NOT NULL AND buffer_meter > 0"
            " AND radius_meter IS NULL)",
            name="ck_monitoring_zone_shape_specific_fields",
        ),
        Index("ix_monitoring_zone_monitoring_area_id", "monitoring_area_id"),
        Index("ix_monitoring_zone_area_type_id", "area_type_id"),
        Index(
            "ix_monitoring_zone_area_active_lookup", "monitoring_area_id", "is_active"
        ),
    )

    zone_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    monitoring_area_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey(
            "monitoring_area.monitoring_area_id",
            name="fk_monitoring_zone_monitoring_area_id",
        ),
        nullable=False,
    )
    area_type_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("area_type.area_type_id", name="fk_monitoring_zone_area_type_id"),
        nullable=False,
    )
    zone_name: Mapped[str] = mapped_column(String(MONITORING_ZONE_NAME_MAX_LENGTH), nullable=False)
    geometry_type: Mapped[str] = mapped_column(
        String(MONITORING_ZONE_GEOMETRY_TYPE_MAX_LENGTH), nullable=False
    )
    geometry_geojson: Mapped[dict] = mapped_column(JSON, nullable=False)
    # SHA-256 hex digest -- always exactly 64 characters, so a fixed-length
    # CHAR is a more accurate MySQL type than a variable-length VARCHAR
    # (same reasoning as satellite_hotspot.dedup_fingerprint).
    geometry_version: Mapped[str] = mapped_column(
        CHAR(MONITORING_ZONE_GEOMETRY_VERSION_LENGTH), nullable=False
    )
    center_latitude: Mapped[float] = mapped_column(Numeric(9, 6), nullable=False)
    center_longitude: Mapped[float] = mapped_column(Numeric(9, 6), nullable=False)
    radius_meter: Mapped[float | None] = mapped_column(Numeric(10, 2), nullable=True)
    buffer_meter: Mapped[float | None] = mapped_column(Numeric(10, 2), nullable=True)
    risk_score_adjustment: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    priority: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    alert_action: Mapped[str | None] = mapped_column(
        String(MONITORING_ZONE_ALERT_ACTION_MAX_LENGTH), nullable=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=true())
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )
