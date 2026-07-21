from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.constants import (
    AREA_TYPE_ALERT_ACTION_MAX_LENGTH,
    AREA_TYPE_CODE_MAX_LENGTH,
    AREA_TYPE_MAP_COLOR_MAX_LENGTH,
    AREA_TYPE_NAME_MAX_LENGTH,
    RISK_SCORE_MAX,
    RISK_SCORE_MIN,
)


class AreaTypeBase(BaseModel):
    """Shared fields for area_type (README.md section 15)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    type_code: str = Field(min_length=1, max_length=AREA_TYPE_CODE_MAX_LENGTH)
    type_name: str = Field(min_length=1, max_length=AREA_TYPE_NAME_MAX_LENGTH)
    description: str | None = None
    map_color: str | None = Field(default=None, max_length=AREA_TYPE_MAP_COLOR_MAX_LENGTH)
    default_risk_score: int = Field(default=RISK_SCORE_MIN, ge=RISK_SCORE_MIN, le=RISK_SCORE_MAX)
    default_alert_action: str | None = Field(default=None, max_length=AREA_TYPE_ALERT_ACTION_MAX_LENGTH)
    is_active: bool = True


class AreaTypeCreate(AreaTypeBase):
    pass


class AreaTypeUpdate(BaseModel):
    """Partial update for area_type. At least one field must be provided."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    type_code: str | None = Field(default=None, min_length=1, max_length=AREA_TYPE_CODE_MAX_LENGTH)
    type_name: str | None = Field(default=None, min_length=1, max_length=AREA_TYPE_NAME_MAX_LENGTH)
    description: str | None = None
    map_color: str | None = Field(default=None, max_length=AREA_TYPE_MAP_COLOR_MAX_LENGTH)
    default_risk_score: int | None = Field(default=None, ge=RISK_SCORE_MIN, le=RISK_SCORE_MAX)
    default_alert_action: str | None = Field(default=None, max_length=AREA_TYPE_ALERT_ACTION_MAX_LENGTH)
    is_active: bool | None = None

    @model_validator(mode="after")
    def reject_empty_update(self) -> "AreaTypeUpdate":
        if not self.model_fields_set:
            raise ValueError("Update request must include at least one field to change.")
        return self


class AreaTypeResponse(AreaTypeBase):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, from_attributes=True)

    area_type_id: int
    created_at: datetime
    updated_at: datetime
