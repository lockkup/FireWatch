from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import require_role
from app.core.database import get_db
from app.models.alert_generation_worker_status import AlertGenerationWorkerStatus
from app.models.provider_sync_status import ProviderSyncStatus
from app.models.risk_evaluation_worker_status import RiskEvaluationWorkerStatus
from app.models.user import AppUser
from app.schemas.fire_alert import FireAlertResponse, FireAlertSummaryResponse
from app.schemas.operational_dashboard import (
    FireAlertSeverityBreakdown,
    FireAlertStatusBreakdown,
    OperationalDashboardResponse,
    ProviderSyncStatusSummary,
    WorkerStatusSummary,
)
from app.services.operational_dashboard_service import OperationalDashboardService

router = APIRouter(prefix="/operations", tags=["operations"])

# Phase 4C: GET /api/operations/dashboard is read-only for every
# authenticated role -- there is no mutation on this router for RBAC to
# narrow, and (being GET-only) no CSRF dependency and no audit row.
_READ_ROLES = ("admin", "operator", "field_officer", "viewer")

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
