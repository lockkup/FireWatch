from datetime import datetime, time

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.constants import PERMANENT_HEAT_SOURCE_NAME_MAX_LENGTH, PERMANENT_HEAT_SOURCE_TYPES

# Phase 2.9C1 -- Permanent Heat Source Management API.
#
# Pydantic v2's default (lax) coercion silently accepts bool for a
# float/int field (True/False -> 1.0/0.0) and does not reject Infinity
# unless allow_inf_nan=False is set explicitly (NaN is already rejected
# by any ge/le bound, since every comparison against NaN is False --
# confirmed empirically against this project's installed Pydantic
# 2.10.4 before writing this file). Every numeric field below therefore
# carries allow_inf_nan=False, and _reject_bool_numeric_fields (a
# mode="before" validator, matching the isinstance(value, bool) guard
# already used in heat_source_classification_service.py's own input
# validation) explicitly rejects bool input before Pydantic's own
# coercion ever runs.
#
# Both PermanentHeatSourceCreate (via PermanentHeatSourceBase) and
# PermanentHeatSourceUpdate validate normal_start_time/normal_end_time
# and normal_frp_min/normal_frp_max as an all-or-nothing pair -- but
# PermanentHeatSourceUpdate does NOT enforce "both present or both
# null" at the schema level (see _reject_empty_update below): a partial
# update may legitimately touch only one of the pair while the other
# stays at its already-valid stored value, or may explicitly clear one
# side of an already-configured pair as a step toward clearing both.
# Only PermanentHeatSourceService can see the current stored row, so it
# owns validating the *effective final* pairing before any mutation
# (Phase 2.9C1 section E) -- this schema only validates what a single
# request payload can see in isolation.

_NUMERIC_FIELD_NAMES = (
    "zone_id",
    "latitude",
    "longitude",
    "radius_meter",
    "normal_frp_min",
    "normal_frp_max",
)


class PermanentHeatSourceBase(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    zone_id: int = Field(gt=0)
    source_name: str = Field(min_length=1, max_length=PERMANENT_HEAT_SOURCE_NAME_MAX_LENGTH)
    source_type: str
    latitude: float = Field(ge=-90.0, le=90.0, allow_inf_nan=False)
    longitude: float = Field(ge=-180.0, le=180.0, allow_inf_nan=False)
    radius_meter: float = Field(gt=0, allow_inf_nan=False)
    normal_start_time: time | None = None
    normal_end_time: time | None = None
    normal_frp_min: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    normal_frp_max: float | None = Field(default=None, allow_inf_nan=False)
    is_active: bool = True

    @field_validator(*_NUMERIC_FIELD_NAMES, mode="before")
    @classmethod
    def _reject_bool_numeric_fields(cls, value):
        if isinstance(value, bool):
            raise ValueError("must be a numeric value, not a boolean")
        return value

    @field_validator("source_type")
    @classmethod
    def _validate_source_type(cls, value: str) -> str:
        if value not in PERMANENT_HEAT_SOURCE_TYPES:
            raise ValueError(f"source_type must be one of {sorted(PERMANENT_HEAT_SOURCE_TYPES)}")
        return value

    @model_validator(mode="after")
    def _validate_paired_fields(self) -> "PermanentHeatSourceBase":
        if (self.normal_start_time is None) != (self.normal_end_time is None):
            raise ValueError(
                "normal_start_time and normal_end_time must both be set or both be null"
            )
        if (self.normal_frp_min is None) != (self.normal_frp_max is None):
            raise ValueError("normal_frp_min and normal_frp_max must both be set or both be null")
        if (
            self.normal_frp_min is not None
            and self.normal_frp_max is not None
            and self.normal_frp_max < self.normal_frp_min
        ):
            raise ValueError("normal_frp_max must be greater than or equal to normal_frp_min")
        return self


class PermanentHeatSourceCreate(PermanentHeatSourceBase):
    pass


class PermanentHeatSourceUpdate(BaseModel):
    """Partial update for permanent_heat_source. At least one field must
    be provided. Deliberately does not re-run
    PermanentHeatSourceBase's paired-field cross-validation -- see this
    module's docstring; the service validates the effective final state
    instead."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    zone_id: int | None = Field(default=None, gt=0)
    source_name: str | None = Field(
        default=None, min_length=1, max_length=PERMANENT_HEAT_SOURCE_NAME_MAX_LENGTH
    )
    source_type: str | None = None
    latitude: float | None = Field(default=None, ge=-90.0, le=90.0, allow_inf_nan=False)
    longitude: float | None = Field(default=None, ge=-180.0, le=180.0, allow_inf_nan=False)
    radius_meter: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    normal_start_time: time | None = None
    normal_end_time: time | None = None
    normal_frp_min: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    normal_frp_max: float | None = Field(default=None, allow_inf_nan=False)
    is_active: bool | None = None

    @field_validator(*_NUMERIC_FIELD_NAMES, mode="before")
    @classmethod
    def _reject_bool_numeric_fields(cls, value):
        if isinstance(value, bool):
            raise ValueError("must be a numeric value, not a boolean")
        return value

    @field_validator("source_type")
    @classmethod
    def _validate_source_type(cls, value: str | None) -> str | None:
        if value is not None and value not in PERMANENT_HEAT_SOURCE_TYPES:
            raise ValueError(f"source_type must be one of {sorted(PERMANENT_HEAT_SOURCE_TYPES)}")
        return value

    @model_validator(mode="after")
    def _reject_empty_update(self) -> "PermanentHeatSourceUpdate":
        if not self.model_fields_set:
            raise ValueError("Update request must include at least one field to change.")
        return self


class PermanentHeatSourceResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, from_attributes=True)

    source_id: int
    zone_id: int
    source_name: str
    source_type: str
    latitude: float
    longitude: float
    radius_meter: float
    normal_start_time: time | None
    normal_end_time: time | None
    normal_frp_min: float | None
    normal_frp_max: float | None
    is_active: bool
    created_at: datetime
    updated_at: datetime
