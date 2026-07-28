from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import require_role
from app.core.constants import FIRE_ALERT_STATUSES
from app.core.database import get_db
from app.models.alert_generation_worker_status import AlertGenerationWorkerStatus
from app.models.provider_sync_status import ProviderSyncStatus
from app.models.risk_evaluation_worker_status import RiskEvaluationWorkerStatus
from app.models.user import AppUser
from app.rules.risk_rule_engine import (
    RISK_LEVEL_CRITICAL,
    RISK_LEVEL_HIGH,
    RISK_LEVEL_LOW,
    RISK_LEVEL_MEDIUM,
    RISK_LEVEL_WATCH,
)
from app.schemas.fire_alert import FireAlertResponse, FireAlertSummaryResponse
from app.schemas.operational_dashboard import (
    FireAlertSeverityBreakdown,
    FireAlertStatusBreakdown,
    OperationalDashboardResponse,
    ProviderSyncStatusSummary,
    WorkerStatusSummary,
)
from app.schemas.operational_map import (
    OperationalMapArea,
    OperationalMapEvent,
    OperationalMapResponse,
    OperationalMapZone,
)
from app.services.operational_dashboard_service import OperationalDashboardService
from app.services.operational_map_service import OperationalMapService

router = APIRouter(prefix="/operations", tags=["operations"])

# Phase 4C/4E: both GET /api/operations/dashboard and GET
# /api/operations/map are read-only for every authenticated role --
# there is no mutation on this router for RBAC to narrow, and (being
# GET-only) no CSRF dependency and no audit row.
_READ_ROLES = ("admin", "operator", "field_officer", "viewer")

# Phase 4E: risk_level's vocabulary is deliberately NOT a fixed
# CHECK-constrained set at the database layer (see
# app/core/constants.py HOTSPOT_RISK_EVALUATION_RISK_LEVEL_MAX_LENGTH's
# own comment) -- but every value Phase 3A's risk_rule_engine actually
# produces today is exactly this fixed set of five bands (see
# app/rules/risk_rule_engine.py RiskBand definitions). Query-parameter
# validation uses this existing, already-approved vocabulary -- never an
# invented one.
_RISK_LEVELS = (RISK_LEVEL_LOW, RISK_LEVEL_WATCH, RISK_LEVEL_MEDIUM, RISK_LEVEL_HIGH, RISK_LEVEL_CRITICAL)

_MAP_EVENT_LIMIT_DEFAULT = 500
_MAP_EVENT_LIMIT_MIN = 1
_MAP_EVENT_LIMIT_MAX = 1000

# Shared by provider_sync_status, risk_evaluation_worker_status, and
# alert_generation_worker_status -- all three CHECK-constrain last_status
# to the identical vocabulary ("never_run", "success", "partial_failure",
# "failed") and all three have an identical consecutive_failures >= 0
# column (see app/core/constants.py). needs_attention is therefore
# expressible identically across all three tables.
_ATTENTION_STATUSES = ("failed", "partial_failure")


def _needs_attention(*, last_status: str, consecutive_failures: int) -> bool:
    """Deterministic, safe fact derived only from already-committed
    categorical/numeric columns -- never an inferred health score,
    uptime figure, or SLA claim."""
    return last_status in _ATTENTION_STATUSES or consecutive_failures > 0


def _provider_sync_status_response(row: ProviderSyncStatus) -> ProviderSyncStatusSummary:
    return ProviderSyncStatusSummary(
        provider=row.provider,
        is_enabled=row.is_enabled,
        is_running=row.is_running,
        last_status=row.last_status,
        consecutive_failures=row.consecutive_failures,
        last_attempt_at=row.last_attempt_at,
        last_success_at=row.last_success_at,
        next_scheduled_at=row.next_scheduled_at,
        needs_attention=_needs_attention(
            last_status=row.last_status, consecutive_failures=row.consecutive_failures
        ),
    )


def _worker_status_response(
    row: RiskEvaluationWorkerStatus | AlertGenerationWorkerStatus | None,
) -> WorkerStatusSummary | None:
    """None (not_initialized) only when the worker's singleton row has
    never been created -- see *WorkerStatusRepository.initialize_if_absent(),
    never called from this read-only endpoint."""
    if row is None:
        return None
    return WorkerStatusSummary(
        worker_name=row.worker_name,
        is_enabled=row.is_enabled,
        is_running=row.is_running,
        last_status=row.last_status,
        consecutive_failures=row.consecutive_failures,
        last_attempt_at=row.last_attempt_at,
        last_success_at=row.last_success_at,
        next_scheduled_at=row.next_scheduled_at,
        heartbeat_at=row.heartbeat_at,
        needs_attention=_needs_attention(
            last_status=row.last_status, consecutive_failures=row.consecutive_failures
        ),
    )


@router.get("/dashboard", response_model=OperationalDashboardResponse)
def get_operational_dashboard(
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_READ_ROLES)),
) -> OperationalDashboardResponse:
    service = OperationalDashboardService(db)
    dashboard = service.get_dashboard(user.user_id)

    return OperationalDashboardResponse(
        generated_at_utc=dashboard.generated_at_utc,
        alert_summary=FireAlertSummaryResponse.model_validate(dashboard.alert_summary),
        active_alerts_by_severity=FireAlertSeverityBreakdown(**dashboard.active_alerts_by_severity),
        alerts_by_status=FireAlertStatusBreakdown(**dashboard.alerts_by_status),
        recent_alerts=[FireAlertResponse.model_validate(alert) for alert in dashboard.recent_alerts],
        provider_sync_statuses=[
            _provider_sync_status_response(row) for row in dashboard.provider_sync_statuses
        ],
        risk_evaluation_worker_status=_worker_status_response(dashboard.risk_evaluation_worker_status),
        alert_generation_worker_status=_worker_status_response(dashboard.alert_generation_worker_status),
    )


# ---- Phase 4E: GET /api/operations/map -------------------------------------


def _map_area_response(area) -> OperationalMapArea:
    return OperationalMapArea.model_validate(area)


def _map_zone_response(zone) -> OperationalMapZone:
    return OperationalMapZone.model_validate(zone)


def _map_event_response(event) -> OperationalMapEvent:
    return OperationalMapEvent(
        risk_evaluation_id=event.risk_evaluation_id,
        hotspot_id=event.hotspot_id,
        monitoring_area_id=event.monitoring_area_id,
        zone_id=event.zone_id,
        latitude=event.latitude,
        longitude=event.longitude,
        detected_at_utc=event.detected_at_utc,
        risk_level=event.risk_level,
        final_score=event.final_score,
        evaluation_status=event.evaluation_status,
        policy_version=event.policy_version,
        alert_id=event.alert_id,
        alert_status=event.alert_status,
        alert_severity=event.alert_severity,
    )


@router.get("/map", response_model=OperationalMapResponse)
def get_operational_map(
    monitoring_area_id: int | None = Query(default=None, gt=0),
    risk_level: str | None = Query(default=None),
    alert_status: str | None = Query(default=None),
    alert_only: bool = Query(default=False),
    detected_from: datetime | None = Query(default=None),
    detected_to: datetime | None = Query(default=None),
    limit: int = Query(
        default=_MAP_EVENT_LIMIT_DEFAULT, ge=_MAP_EVENT_LIMIT_MIN, le=_MAP_EVENT_LIMIT_MAX
    ),
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role(*_READ_ROLES)),
) -> OperationalMapResponse:
    if risk_level is not None and risk_level not in _RISK_LEVELS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"risk_level must be one of {list(_RISK_LEVELS)}.",
        )
    if alert_status is not None and alert_status not in FIRE_ALERT_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"alert_status must be one of {list(FIRE_ALERT_STATUSES)}.",
        )
    if detected_from is not None and detected_to is not None and detected_to < detected_from:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="detected_to must be greater than or equal to detected_from.",
        )

    service = OperationalMapService(db)
    operational_map = service.get_map(
        monitoring_area_id=monitoring_area_id,
        risk_level=risk_level,
        alert_status=alert_status,
        alert_only=alert_only,
        detected_from=detected_from,
        detected_to=detected_to,
        limit=limit,
    )

    return OperationalMapResponse(
        generated_at_utc=operational_map.generated_at_utc,
        monitoring_areas=[_map_area_response(area) for area in operational_map.monitoring_areas],
        monitoring_zones=[_map_zone_response(zone) for zone in operational_map.monitoring_zones],
        events=[_map_event_response(event) for event in operational_map.events],
        configuration_error_count=operational_map.configuration_error_count,
        truncated=operational_map.truncated,
    )
