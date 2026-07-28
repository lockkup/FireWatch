from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

# ---- Phase 4E: Live Fire Operations Map and Risk Visualization -------------
#
# Every field below is either an existing monitoring_area/monitoring_zone
# column (see app/models/monitoring_area.py, app/models/monitoring_zone.py
# -- unchanged from their Phase 2.5/2.7A response schemas) or a safe,
# already-committed fact read from hotspot_risk_evaluation/
# satellite_hotspot/fire_alert. Never exposes an ORM object, a dedup/
# input fingerprint, a raw provider payload, a database URL, a
# credential, FIRMS_MAP_KEY, exception text, or any responsible-person/
# contact/burn-permission personal data. No score is recalculated here --
# final_score/risk_level are always the exact value
# HotspotRiskEvaluationService already persisted.


class OperationalMapArea(BaseModel):
    """Safe projection of one monitoring_area row -- every field already
    exposed by MonitoringAreaResponse (Phase 2.5), plus boundary_source/
    boundary_version (never exposed there, since Phase 2.5 excludes
    boundary provenance from its own management-API response; both are
    safe plain strings, not personal or secret data). Includes every
    row regardless of is_active -- a deactivated area must not silently
    disappear from the map's boundary layer (Phase 4E section H); the
    frontend decides how to style an inactive boundary using is_active
    itself."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    monitoring_area_id: int
    area_code: str
    area_name: str
    province_name: str
    district_name: str
    boundary_geojson: dict[str, Any] | None
    boundary_source: str | None
    boundary_version: str | None
    is_active: bool


class OperationalMapZone(BaseModel):
    """Safe projection of one monitoring_zone row -- every field already
    exposed by MonitoringZoneResponse (Phase 2.7A), including
    center_latitude/center_longitude (required to render a 'circle'
    zone's center point -- see MonitoringGeometryPreview's identical
    reliance on these two fields). Includes every row regardless of
    is_active, for the same reason as OperationalMapArea above."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    zone_id: int
    monitoring_area_id: int
    area_type_id: int
    zone_name: str
    geometry_type: str
    geometry_geojson: dict[str, Any]
    center_latitude: float
    center_longitude: float
    radius_meter: float | None
    buffer_meter: float | None
    risk_score_adjustment: int
    is_active: bool


class OperationalMapEvent(BaseModel):
    """One map point: the latest successful (evaluation_status='scored')
    hotspot_risk_evaluation row for one hotspot, joined with its source
    satellite_hotspot's coordinates/detection time and (optionally) its
    related fire_alert. There is never more than one event per hotspot in
    a single response (see OperationalMapRepository.list_map_events).
    alert_id/alert_status/alert_severity are null together whenever no
    fire_alert row exists for this evaluation -- fire_alert generation is
    restricted to high/critical risk_level only (Phase 3C), so a
    low/watch/medium event legitimately has no alert."""

    model_config = ConfigDict(extra="forbid")

    risk_evaluation_id: int
    hotspot_id: int
    monitoring_area_id: int
    zone_id: int
    latitude: float
    longitude: float
    detected_at_utc: datetime
    risk_level: str
    final_score: int
    evaluation_status: str
    policy_version: str
    alert_id: int | None
    alert_status: str | None
    alert_severity: str | None


class OperationalMapResponse(BaseModel):
    """GET /api/operations/map response (Phase 4E). Read-only -- there is
    no corresponding create/update/delete schema anywhere in this
    module. truncated is true only when more matching events exist than
    the bounded `limit` returned (see OperationalMapRepository.
    list_map_events's limit+1 over-fetch); configuration_error_count is a
    separate aggregate (hotspots whose own latest evaluation attempt is
    'configuration_error') -- these hotspots are deliberately never
    included in `events` as a scored point."""

    model_config = ConfigDict(extra="forbid")

    generated_at_utc: datetime
    monitoring_areas: list[OperationalMapArea]
    monitoring_zones: list[OperationalMapZone]
    events: list[OperationalMapEvent]
    configuration_error_count: int
    truncated: bool
