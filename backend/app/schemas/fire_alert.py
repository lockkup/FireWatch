from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

# Phase 3D -- Fire Alert Query and Lifecycle Management API.
#
# FireAlertResponse exposes only the safe operational fields listed in
# the approved Phase 3D scope -- every column on fire_alert itself, none
# more. FireAlertContext is a separate, explicitly-built read-only
# projection assembled by FireAlertManagementService from existing
# immutable records (satellite_hotspot, monitoring_area, monitoring_zone,
# hotspot_risk_evaluation) for GET /fire-alerts/{alert_id} only -- never
# from a SQLAlchemy relationship() on FireAlert (it has none, see
# app/models/fire_alert.py) and never including anything from the "do
# not expose" list (passwords, session/CSRF tokens, contact phone
# numbers, responsible-person data, raw GeoJSON, database URLs,
# exception text, FIRMS key/URL, or an ORM repr).


class FireAlertContext(BaseModel):
    """Safe, read-only context for one alert's detail view -- never
    mutates the joined hotspot/evaluation/area/zone records it reads
    from."""

    model_config = ConfigDict(extra="forbid")

    detected_at_utc: datetime
    latitude: float
    longitude: float
    monitoring_area_name: str | None
    zone_name: str | None
    reason_codes: list[Any]
    contributions: list[Any]


class FireAlertResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    alert_id: int
    risk_evaluation_id: int
    hotspot_id: int
    monitoring_area_id: int | None
    zone_id: int | None
    alert_type: str
    severity: str
    risk_score: int
    alert_status: str
    generation_policy_version: str
    created_at: datetime
    updated_at: datetime
    acknowledged_at: datetime | None
    acknowledged_by: int | None
    resolved_at: datetime | None
    resolved_by: int | None


class FireAlertDetailResponse(FireAlertResponse):
    """GET /fire-alerts/{alert_id} only -- adds the optional safe
    context projection. context is None only when the source hotspot
    record cannot be found (defensive only; every fire_alert row is
    always created from a real, already-persisted hotspot)."""

    context: FireAlertContext | None = None


# ---- Phase 4B: Web Alert Polling and Notification Center -------------------
#
# All three schemas below expose only aggregate counts, ids, and
# timestamps already safe under the Phase 3D FireAlertResponse contract
# -- never per-user identity beyond the caller's own state (there is no
# endpoint anywhere that accepts or returns another user's
# last_seen_alert_id).


class FireAlertSummaryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    unseen_count: int
    active_count: int
    open_count: int
    critical_open_count: int
    latest_alert_id: int | None
    last_changed_at: datetime | None
    last_seen_alert_id: int | None


class FireAlertUpdatesResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[FireAlertResponse]
    next_after_alert_id: int
    has_more: bool


class MarkFireAlertsSeenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    through_alert_id: int = Field(gt=0)
