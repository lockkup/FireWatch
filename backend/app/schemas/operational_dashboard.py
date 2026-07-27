from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.schemas.fire_alert import FireAlertResponse, FireAlertSummaryResponse

# ---- Phase 4C: Operational Dashboard and Alert Analytics -------------------
#
# Every field below is either a safe Phase 3D/4B response already
# committed (FireAlertResponse/FireAlertSummaryResponse, reused
# unchanged) or a plain count/categorical-column projection of an
# existing worker-status table. Never exposes database URLs,
# FIRMS_MAP_KEY, request URLs, raw exception text, CSV payloads,
# credentials, personal contact data, or an ORM object.


class FireAlertSeverityBreakdown(BaseModel):
    """Active (open or acknowledged) alert counts by severity. low/watch/
    medium are always 0 -- fire_alert.severity is CHECK-constrained to
    exactly ("high", "critical") (see app/models/fire_alert.py), so these
    three buckets can never be anything but the true, deterministic
    count of zero. They are included so the response always exposes the
    same stable bucket set."""

    model_config = ConfigDict(extra="forbid")

    low: int
    watch: int
    medium: int
    high: int
    critical: int


class FireAlertStatusBreakdown(BaseModel):
    model_config = ConfigDict(extra="forbid")

    open: int
    acknowledged: int
    resolved: int


class ProviderSyncStatusSummary(BaseModel):
    """Safe projection of one provider_sync_status row (Phase 2.8A) --
    every field is an existing column on that table except
    needs_attention, which is deterministically derived from
    last_status/consecutive_failures alone (see
    app/api/endpoints/operations.py) -- never an inferred health score,
    uptime figure, or SLA claim."""

    model_config = ConfigDict(extra="forbid")

    provider: str
    is_enabled: bool
    is_running: bool
    last_status: str
    consecutive_failures: int
    last_attempt_at: datetime | None
    last_success_at: datetime | None
    next_scheduled_at: datetime | None
    needs_attention: bool


class WorkerStatusSummary(BaseModel):
    """Safe projection of one risk_evaluation_worker_status or
    alert_generation_worker_status row (Phase 3B3/3C) -- both tables
    share an identical column shape, so one schema serves either.
    needs_attention is derived exactly as in ProviderSyncStatusSummary."""

    model_config = ConfigDict(extra="forbid")

    worker_name: str
    is_enabled: bool
    is_running: bool
    last_status: str
    consecutive_failures: int
    last_attempt_at: datetime | None
    last_success_at: datetime | None
    next_scheduled_at: datetime | None
    heartbeat_at: datetime | None
    needs_attention: bool


class OperationalDashboardResponse(BaseModel):
    """GET /api/operations/dashboard response (Phase 4C). Read-only --
    there is no corresponding create/update/delete schema anywhere in
    this module."""

    model_config = ConfigDict(extra="forbid")

    generated_at_utc: datetime
    alert_summary: FireAlertSummaryResponse
    active_alerts_by_severity: FireAlertSeverityBreakdown
    alerts_by_status: FireAlertStatusBreakdown
    recent_alerts: list[FireAlertResponse]
    provider_sync_statuses: list[ProviderSyncStatusSummary]
    risk_evaluation_worker_status: WorkerStatusSummary | None
    alert_generation_worker_status: WorkerStatusSummary | None
