from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.constants import (
    MONITORING_ZONE_ALERT_ACTION_MAX_LENGTH,
    MONITORING_ZONE_GEOMETRY_TYPES,
    MONITORING_ZONE_LATITUDE_MAX,
    MONITORING_ZONE_LATITUDE_MIN,
    MONITORING_ZONE_LONGITUDE_MAX,
    MONITORING_ZONE_LONGITUDE_MIN,
    MONITORING_ZONE_NAME_MAX_LENGTH,
    ZONE_RISK_SCORE_ADJUSTMENT_MAX,
    ZONE_RISK_SCORE_ADJUSTMENT_MIN,
)

# Unlike monitoring_area's boundary fields (Phase 2.6, CLI-import only),
# zone geometry is supplied directly through this schema -- README.md
# section 23 describes an admin drawing a shape (Polygon, Circle, or
# Line) through the management UI/API. `geojson` here is the caller's
# raw input for polygon/line; center_latitude/center_longitude/
# radius_meter are the caller's raw input for circle. The service (not
# this schema) is responsible for turning either into the stored
# canonical geometry_geojson/geometry_version -- these Create/Update
# schemas validate shape-conditional presence/absence of fields only,
# not geometry validity (that is geometry_service's job, reused from
# Phase 2.6, plus its Phase 2.7A extensions for circle/line).
#
# Point is not an accepted geometry_type here -- deferred to Phase 2.9
# (see app/core/constants.py's MONITORING_ZONE_GEOMETRY_TYPES).


class MonitoringZoneBase(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    monitoring_area_id: int
    area_type_id: int
    zone_name: str = Field(min_length=1, max_length=MONITORING_ZONE_NAME_MAX_LENGTH)
    geometry_type: Literal[MONITORING_ZONE_GEOMETRY_TYPES]
    geojson: dict[str, Any] | None = None
    center_latitude: float | None = Field(
        default=None, ge=MONITORING_ZONE_LATITUDE_MIN, le=MONITORING_ZONE_LATITUDE_MAX
    )
    center_longitude: float | None = Field(
        default=None, ge=MONITORING_ZONE_LONGITUDE_MIN, le=MONITORING_ZONE_LONGITUDE_MAX
    )
    radius_meter: float | None = Field(default=None, gt=0)
    buffer_meter: float | None = Field(default=None, gt=0)
    risk_score_adjustment: int = Field(
        default=0, ge=ZONE_RISK_SCORE_ADJUSTMENT_MIN, le=ZONE_RISK_SCORE_ADJUSTMENT_MAX
    )
    priority: int = 0
    alert_action: str | None = Field(default=None, max_length=MONITORING_ZONE_ALERT_ACTION_MAX_LENGTH)
    is_active: bool = True

    @model_validator(mode="after")
    def _validate_shape_specific_fields(self) -> "MonitoringZoneBase":
        if self.geometry_type == "polygon":
            if self.geojson is None:
                raise ValueError("polygon zones require geojson")
            if self.center_latitude is not None or self.center_longitude is not None:
                raise ValueError("polygon zones must not set center_latitude/center_longitude")
            if self.radius_meter is not None or self.buffer_meter is not None:
                raise ValueError("polygon zones must not set radius_meter or buffer_meter")
        elif self.geometry_type == "circle":
            if self.center_latitude is None or self.center_longitude is None:
                raise ValueError("circle zones require center_latitude and center_longitude")
            if self.radius_meter is None:
                raise ValueError("circle zones require radius_meter (> 0)")
            if self.geojson is not None or self.buffer_meter is not None:
                raise ValueError("circle zones must not set geojson or buffer_meter")
        elif self.geometry_type == "line":
            if self.geojson is None:
                raise ValueError("line zones require geojson")
            if self.buffer_meter is None:
                raise ValueError("line zones require buffer_meter (> 0)")
            if self.center_latitude is not None or self.center_longitude is not None:
                raise ValueError("line zones must not set center_latitude/center_longitude")
            if self.radius_meter is not None:
                raise ValueError("line zones must not set radius_meter")
        return self


class MonitoringZoneCreate(MonitoringZoneBase):
    pass


class MonitoringZoneUpdate(BaseModel):
    """Partial update for monitoring_zone. At least one field must be
    provided. Deliberately does not re-run MonitoringZoneBase's
    shape-specific cross-field validation -- a partial update may change
    only e.g. risk_score_adjustment without resupplying geometry, and
    validating shape-conditional fields against a request that doesn't
    include the existing persisted geometry_type belongs to the service
    layer (Phase 2.7B), not this schema.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    area_type_id: int | None = None
    zone_name: str | None = Field(default=None, min_length=1, max_length=MONITORING_ZONE_NAME_MAX_LENGTH)
    geometry_type: Literal[MONITORING_ZONE_GEOMETRY_TYPES] | None = None
    geojson: dict[str, Any] | None = None
    center_latitude: float | None = Field(
        default=None, ge=MONITORING_ZONE_LATITUDE_MIN, le=MONITORING_ZONE_LATITUDE_MAX
    )
    center_longitude: float | None = Field(
        default=None, ge=MONITORING_ZONE_LONGITUDE_MIN, le=MONITORING_ZONE_LONGITUDE_MAX
    )
    radius_meter: float | None = Field(default=None, gt=0)
    buffer_meter: float | None = Field(default=None, gt=0)
    risk_score_adjustment: int | None = Field(
        default=None, ge=ZONE_RISK_SCORE_ADJUSTMENT_MIN, le=ZONE_RISK_SCORE_ADJUSTMENT_MAX
    )
    priority: int | None = None
    alert_action: str | None = Field(default=None, max_length=MONITORING_ZONE_ALERT_ACTION_MAX_LENGTH)
    is_active: bool | None = None

    @model_validator(mode="after")
    def _reject_empty_update(self) -> "MonitoringZoneUpdate":
        if not self.model_fields_set:
            raise ValueError("Update request must include at least one field to change.")
        return self


class MonitoringZoneResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, from_attributes=True)

    zone_id: int
    monitoring_area_id: int
    area_type_id: int
    zone_name: str
    geometry_type: str
    geometry_geojson: dict[str, Any]
    geometry_version: str
    center_latitude: float
    center_longitude: float
    radius_meter: float | None
    buffer_meter: float | None
    risk_score_adjustment: int
    priority: int
    alert_action: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime
