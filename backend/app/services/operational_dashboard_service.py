from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from sqlalchemy.orm import Session

from app.core.constants import ALERT_GENERATION_WORKER_NAME, RISK_EVALUATION_WORKER_NAME
from app.core.security import now_naive_utc
from app.models.alert_generation_worker_status import AlertGenerationWorkerStatus
from app.models.fire_alert import FireAlert
from app.models.provider_sync_status import ProviderSyncStatus
from app.models.risk_evaluation_worker_status import RiskEvaluationWorkerStatus
from app.repositories.alert_generation_worker_status_repository import (
    AlertGenerationWorkerStatusRepository,
)
from app.repositories.fire_alert_repository import FireAlertRepository
from app.repositories.operational_dashboard_repository import OperationalDashboardRepository
from app.repositories.risk_evaluation_worker_status_repository import (
    RiskEvaluationWorkerStatusRepository,
)
from app.services.fire_alert_notification_service import FireAlertNotificationService, FireAlertSummary

# ---- Phase 4C: Operational Dashboard and Alert Analytics -------------------
#
# Read-only composition only: this service never creates an alert,
# evaluation, hotspot, monitoring area, policy, or worker-state row, and
# never commits or rolls back any transaction (there is nothing to
# commit -- every repository call it makes is a plain read). It reuses
# FireAlertNotificationService.get_summary() for alert_summary instead of
# duplicating the Phase 4B unseen-cursor rules, and reuses
# FireAlertRepository.list()/*WorkerStatusRepository.get_by_worker_name()
# for recent alerts and worker status instead of re-implementing their
# already-committed read logic.

# fire_alert.severity is CHECK-constrained to exactly ("high", "critical")
# -- see app/core/constants.py FIRE_ALERT_SEVERITIES and
# app/models/fire_alert.py's ck_fire_alert_severity_values. "low",
# "watch", and "medium" can never appear on a real row; they are included
# here only so the response always exposes the full, stable bucket set
# the frontend renders -- their count is always and only ever the true,
# deterministic zero of "no alert with that severity exists", never an
# invented business status.
_SEVERITY_BUCKETS = ("low", "watch", "medium", "high", "critical")
_STATUS_BUCKETS = ("open", "acknowledged", "resolved")
_RECENT_ALERTS_LIMIT = 5


@dataclass(frozen=True)
class OperationalDashboard:
    generated_at_utc: datetime
    alert_summary: FireAlertSummary
    active_alerts_by_severity: dict[str, int]
    alerts_by_status: dict[str, int]
    recent_alerts: list[FireAlert]
    provider_sync_statuses: list[ProviderSyncStatus]
    risk_evaluation_worker_status: RiskEvaluationWorkerStatus | None
    alert_generation_worker_status: AlertGenerationWorkerStatus | None


class OperationalDashboardService:
    def __init__(
        self,
        db: Session,
        *,
        dashboard_repository: OperationalDashboardRepository | None = None,
        fire_alert_repository: FireAlertRepository | None = None,
        notification_service: FireAlertNotificationService | None = None,
        risk_evaluation_worker_status_repository: RiskEvaluationWorkerStatusRepository | None = None,
        alert_generation_worker_status_repository: AlertGenerationWorkerStatusRepository | None = None,
        now_fn: Callable[[], datetime] = now_naive_utc,
    ) -> None:
        self._dashboard = dashboard_repository or OperationalDashboardRepository(db)
        self._alerts = fire_alert_repository or FireAlertRepository(db)
        self._notifications = notification_service or FireAlertNotificationService(db)
        self._risk_worker = (
            risk_evaluation_worker_status_repository or RiskEvaluationWorkerStatusRepository(db)
        )
        self._alert_worker = (
            alert_generation_worker_status_repository or AlertGenerationWorkerStatusRepository(db)
        )
        self._now_fn = now_fn

    def get_dashboard(self, user_id: int) -> OperationalDashboard:
        severity_counts = self._dashboard.count_active_alerts_by_severity()
        status_counts = self._dashboard.count_alerts_by_status()

        return OperationalDashboard(
            generated_at_utc=self._now_fn(),
            alert_summary=self._notifications.get_summary(user_id),
            active_alerts_by_severity={
                bucket: severity_counts.get(bucket, 0) for bucket in _SEVERITY_BUCKETS
            },
            alerts_by_status={bucket: status_counts.get(bucket, 0) for bucket in _STATUS_BUCKETS},
            recent_alerts=self._alerts.list(limit=_RECENT_ALERTS_LIMIT),
            provider_sync_statuses=self._dashboard.list_provider_sync_statuses(),
            risk_evaluation_worker_status=self._risk_worker.get_by_worker_name(
                RISK_EVALUATION_WORKER_NAME
            ),
            alert_generation_worker_status=self._alert_worker.get_by_worker_name(
                ALERT_GENERATION_WORKER_NAME
            ),
        )
