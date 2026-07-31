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
    """Shared fields for monitoring_area (README.md section 15).

    Deliberately excludes boundary_geojson (and the model's
    boundary_source/boundary_version, which have never been exposed in
    any schema) -- polygon-boundary data belongs to Phase 2.6 (boundary
    import), not the Phase 2.5 management API. boundary_geojson remains
    readable on MonitoringAreaResponse only (the pre-existing, already
    documented response contract) but is never accepted by Create or
    Update, so no Phase 2.5 request can write it.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    area_code: str = Field(min_length=1, max_length=MONITORING_AREA_CODE_MAX_LENGTH)
    area_name: str = Field(min_length=1, max_length=MONITORING_AREA_NAME_MAX_LENGTH)
    province_name: str = Field(min_length=1, max_length=MONITORING_AREA_PROVINCE_NAME_MAX_LENGTH)
    district_name: str = Field(min_length=1, max_length=MONITORING_AREA_DISTRICT_NAME_MAX_LENGTH)
    buffer_meter: float = Field(default=0, ge=MONITORING_AREA_BUFFER_METER_MIN)
    is_active: bool = True


class MonitoringAreaCreate(MonitoringAreaBase):
    pass


class MonitoringAreaUpdate(BaseModel):
    """Partial update for monitoring_area. At least one field must be
    provided. Boundary fields are intentionally not accepted here -- see
    MonitoringAreaBase."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    area_code: str | None = Field(default=None, min_length=1, max_length=MONITORING_AREA_CODE_MAX_LENGTH)
    area_name: str | None = Field(default=None, min_length=1, max_length=MONITORING_AREA_NAME_MAX_LENGTH)
    province_name: str | None = Field(
        default=None, min_length=1, max_length=MONITORING_AREA_PROVINCE_NAME_MAX_LENGTH
    )
    district_name: str | None = Field(
        default=None, min_length=1, max_length=MONITORING_AREA_DISTRICT_NAME_MAX_LENGTH
    )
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
    # Read-only here -- part of the pre-existing response contract, but
    # never accepted by Create/Update (Phase 2.6 boundary-import scope).
    # boundary_source/boundary_version added in Phase 6.1E-R3 so the web
    # boundary editor can display current status and send
    # expected_boundary_version back on its next save -- still never
    # accepted by Create/Update, only by the dedicated
    # MonitoringAreaBoundaryUpdate schema below.
    boundary_geojson: dict[str, Any] | None = None
    boundary_source: str | None = None
    boundary_version: str | None = None
    created_at: datetime
    updated_at: datetime


class MonitoringAreaBoundaryUpdate(BaseModel):
    """Dedicated request schema for PUT /monitoring-areas/{id}/boundary
    (Phase 6.1E-R3 -- interactive web boundary editing). Deliberately
    separate from MonitoringAreaCreate/MonitoringAreaUpdate, which
    still reject boundary fields entirely (see MonitoringAreaBase).

    boundary_source is never accepted here either -- the endpoint always
    stores the fixed "interactive_editor" source
    (monitoring_area_boundary_service.BOUNDARY_SOURCE_INTERACTIVE_EDITOR).
    geojson is validated exclusively by the existing authoritative
    validate_and_canonicalize_boundary() (Polygon/MultiPolygon only,
    never repaired) -- this schema only checks that a JSON object was
    supplied at all.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    geojson: dict[str, Any]
    expected_boundary_version: str | None = None
