from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.constants import (
    MONITORING_AREA_BUFFER_METER_MIN,
    MONITORING_AREA_CODE_MAX_LENGTH,
    MONITORING_AREA_DISTRICT_NAME_MAX_LENGTH,
    MONITORING_AREA_NAME_MAX_LENGTH,
    MONITORING_AREA_PROVINCE_NAME_MAX_LENGTH,
)


class MonitoringAreaBase(BaseModel):
    """Shared fields for monitoring_area (README.md section 15)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    area_code: str = Field(min_length=1, max_length=MONITORING_AREA_CODE_MAX_LENGTH)
    area_name: str = Field(min_length=1, max_length=MONITORING_AREA_NAME_MAX_LENGTH)
    province_name: str = Field(min_length=1, max_length=MONITORING_AREA_PROVINCE_NAME_MAX_LENGTH)
    district_name: str = Field(min_length=1, max_length=MONITORING_AREA_DISTRICT_NAME_MAX_LENGTH)
    boundary_geojson: dict[str, Any] | None = None
    buffer_meter: float = Field(default=0, ge=MONITORING_AREA_BUFFER_METER_MIN)
    is_active: bool = True


class MonitoringAreaCreate(MonitoringAreaBase):
    pass


class MonitoringAreaUpdate(BaseModel):
    """Partial update for monitoring_area. At least one field must be provided."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    area_code: str | None = Field(default=None, min_length=1, max_length=MONITORING_AREA_CODE_MAX_LENGTH)
    area_name: str | None = Field(default=None, min_length=1, max_length=MONITORING_AREA_NAME_MAX_LENGTH)
    province_name: str | None = Field(
        default=None, min_length=1, max_length=MONITORING_AREA_PROVINCE_NAME_MAX_LENGTH
    )
    district_name: str | None = Field(
        default=None, min_length=1, max_length=MONITORING_AREA_DISTRICT_NAME_MAX_LENGTH
    )
    boundary_geojson: dict[str, Any] | None = None
    buffer_meter: float | None = Field(default=None, ge=MONITORING_AREA_BUFFER_METER_MIN)
    is_active: bool | None = None

    @model_validator(mode="after")
    def reject_empty_update(self) -> "MonitoringAreaUpdate":
        if not self.model_fields_set:
            raise ValueError("Update request must include at least one field to change.")
        return self


class MonitoringAreaResponse(MonitoringAreaBase):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, from_attributes=True)

    monitoring_area_id: int
    created_at: datetime
    updated_at: datetime
