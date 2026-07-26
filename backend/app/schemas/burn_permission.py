from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.constants import (
    BURN_PERMISSION_APPROVAL_REFERENCE_MAX_LENGTH,
    BURN_PERMISSION_CONTACT_PHONE_MAX_LENGTH,
    BURN_PERMISSION_RESPONSIBLE_NAME_MAX_LENGTH,
    BURN_PERMISSION_TYPE_MAX_LENGTH,
)

# Phase 2.9C2 -- Burn Permission Lifecycle Management API.
#
# permission_status deliberately does NOT appear in either Create or
# Update -- Create always starts "pending" (enforced by
# BurnPermissionService.create(), never by a caller-supplied value);
# every other transition happens only through the dedicated
# approve/revoke/cancel action endpoints, never through a general
# field update. See app/services/burn_permission_service.py for the
# transition matrix this enforces.
#
# start_datetime/end_datetime are naive UTC (matching
# satellite_hotspot.detected_at_utc's existing convention) -- a
# timezone-aware value is rejected outright, never silently converted.
# Only zone_id is numeric here (no float lat/long/radius/FRP as in
# permanent_heat_source), so it is the only field needing the explicit
# bool-rejection guard (bool is an int subclass, so Pydantic v2's
# default lax coercion would otherwise silently accept True/False as
# 1/0 -- see permanent_heat_source.py's identical, already-verified
# concern).
#
# BurnPermissionUpdate deliberately does NOT re-run
# BurnPermissionBase's start_datetime < end_datetime cross-validation --
# a partial update may touch only one side of the pair while the other
# retains its already-valid stored value. Only BurnPermissionService can
# see the current stored row, so it owns validating the *effective
# final* range before any mutation (Phase 2.9C2 section F) -- this
# schema only validates what a single request payload can see in
# isolation. contact_phone's Field(min_length=1) naturally distinguishes
# None ("not provided", constraint skipped) from a stripped-to-empty
# whitespace-only string (rejected) -- confirmed empirically against
# this project's installed Pydantic 2.10.4 before writing this file, no
# extra validator needed.


class BurnPermissionBase(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    zone_id: int = Field(gt=0)
    approval_reference: str = Field(
        min_length=1, max_length=BURN_PERMISSION_APPROVAL_REFERENCE_MAX_LENGTH
    )
    permission_type: str = Field(min_length=1, max_length=BURN_PERMISSION_TYPE_MAX_LENGTH)
    start_datetime: datetime
    end_datetime: datetime
    responsible_name: str = Field(
        min_length=1, max_length=BURN_PERMISSION_RESPONSIBLE_NAME_MAX_LENGTH
    )
    contact_phone: str | None = Field(
        default=None, min_length=1, max_length=BURN_PERMISSION_CONTACT_PHONE_MAX_LENGTH
    )

    @field_validator("zone_id", mode="before")
    @classmethod
    def _reject_bool_zone_id(cls, value):
        if isinstance(value, bool):
            raise ValueError("must be a numeric value, not a boolean")
        return value

    @field_validator("start_datetime", "end_datetime")
    @classmethod
    def _reject_timezone_aware(cls, value: datetime) -> datetime:
        if value.tzinfo is not None and value.tzinfo.utcoffset(value) is not None:
            raise ValueError("must be a naive UTC datetime, not timezone-aware")
        return value

    @model_validator(mode="after")
    def _validate_datetime_range(self) -> "BurnPermissionBase":
        if self.start_datetime >= self.end_datetime:
            raise ValueError("start_datetime must be strictly before end_datetime")
        return self


class BurnPermissionCreate(BurnPermissionBase):
    pass


class BurnPermissionUpdate(BaseModel):
    """Partial update for burn_permission. At least one field must be
    provided. Deliberately does not re-run BurnPermissionBase's
    start_datetime < end_datetime cross-validation -- see this module's
    docstring; the service validates the effective final state instead.
    permission_status is never accepted here -- see this module's
    docstring."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    zone_id: int | None = Field(default=None, gt=0)
    approval_reference: str | None = Field(
        default=None, min_length=1, max_length=BURN_PERMISSION_APPROVAL_REFERENCE_MAX_LENGTH
    )
    permission_type: str | None = Field(
        default=None, min_length=1, max_length=BURN_PERMISSION_TYPE_MAX_LENGTH
    )
    start_datetime: datetime | None = None
    end_datetime: datetime | None = None
    responsible_name: str | None = Field(
        default=None, min_length=1, max_length=BURN_PERMISSION_RESPONSIBLE_NAME_MAX_LENGTH
    )
    contact_phone: str | None = Field(
        default=None, min_length=1, max_length=BURN_PERMISSION_CONTACT_PHONE_MAX_LENGTH
    )

    @field_validator("zone_id", mode="before")
    @classmethod
    def _reject_bool_zone_id(cls, value):
        if isinstance(value, bool):
            raise ValueError("must be a numeric value, not a boolean")
        return value

    @field_validator("start_datetime", "end_datetime")
    @classmethod
    def _reject_timezone_aware(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is not None and value.tzinfo.utcoffset(value) is not None:
            raise ValueError("must be a naive UTC datetime, not timezone-aware")
        return value

    @model_validator(mode="after")
    def _reject_empty_update(self) -> "BurnPermissionUpdate":
        if not self.model_fields_set:
            raise ValueError("Update request must include at least one field to change.")
        return self


class BurnPermissionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, from_attributes=True)

    permission_id: int
    zone_id: int
    approval_reference: str
    permission_type: str
    start_datetime: datetime
    end_datetime: datetime
    responsible_name: str
    contact_phone: str | None
    permission_status: str
    created_at: datetime
    updated_at: datetime
