from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text, func, true
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import (
    AREA_TYPE_ALERT_ACTION_MAX_LENGTH,
    AREA_TYPE_CODE_MAX_LENGTH,
    AREA_TYPE_MAP_COLOR_MAX_LENGTH,
    AREA_TYPE_NAME_MAX_LENGTH,
)
from app.core.database import Base


class AreaType(Base):
    """Reference table of monitoring area types.

    Documented in README.md section 15 (`area_type`). No foreign keys are
    documented for this table at this phase.
    """

    __tablename__ = "area_type"

    area_type_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    type_code: Mapped[str] = mapped_column(String(AREA_TYPE_CODE_MAX_LENGTH), nullable=False, unique=True)
    type_name: Mapped[str] = mapped_column(String(AREA_TYPE_NAME_MAX_LENGTH), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    map_color: Mapped[str | None] = mapped_column(String(AREA_TYPE_MAP_COLOR_MAX_LENGTH), nullable=True)
    default_risk_score: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    default_alert_action: Mapped[str | None] = mapped_column(
        String(AREA_TYPE_ALERT_ACTION_MAX_LENGTH), nullable=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=true())
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )
