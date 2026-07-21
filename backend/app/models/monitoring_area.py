from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, JSON, Numeric, String, func, true
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import (
    MONITORING_AREA_BOUNDARY_SOURCE_MAX_LENGTH,
    MONITORING_AREA_BOUNDARY_VERSION_MAX_LENGTH,
    MONITORING_AREA_CODE_MAX_LENGTH,
    MONITORING_AREA_DISTRICT_NAME_MAX_LENGTH,
    MONITORING_AREA_NAME_MAX_LENGTH,
    MONITORING_AREA_PROVINCE_NAME_MAX_LENGTH,
)
from app.core.database import Base


class MonitoringArea(Base):
    """Primary monitoring areas the system watches.

    Documented in README.md section 15 (`monitoring_area`). No foreign
    keys are documented for this table at this phase.
    """

    __tablename__ = "monitoring_area"

    monitoring_area_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    area_code: Mapped[str] = mapped_column(String(MONITORING_AREA_CODE_MAX_LENGTH), nullable=False, unique=True)
    area_name: Mapped[str] = mapped_column(String(MONITORING_AREA_NAME_MAX_LENGTH), nullable=False)
    province_name: Mapped[str] = mapped_column(
        String(MONITORING_AREA_PROVINCE_NAME_MAX_LENGTH), nullable=False
    )
    district_name: Mapped[str] = mapped_column(
        String(MONITORING_AREA_DISTRICT_NAME_MAX_LENGTH), nullable=False
    )
    boundary_geojson: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Provenance of the boundary polygon above (Phase 2.1). Not yet
    # populated with a real dataset -- see the Phase 2 implementation plan
    # §5. No geometry library or real district polygon is loaded here.
    boundary_source: Mapped[str | None] = mapped_column(
        String(MONITORING_AREA_BOUNDARY_SOURCE_MAX_LENGTH), nullable=True
    )
    boundary_version: Mapped[str | None] = mapped_column(
        String(MONITORING_AREA_BOUNDARY_VERSION_MAX_LENGTH), nullable=True
    )
    buffer_meter: Mapped[float] = mapped_column(Numeric(10, 2), nullable=False, server_default="0")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=true())
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )
