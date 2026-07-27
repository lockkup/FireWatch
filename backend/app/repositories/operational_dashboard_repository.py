from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.constants import FIRE_ALERT_STATUS_ACKNOWLEDGED, FIRE_ALERT_STATUS_OPEN
from app.models.fire_alert import FireAlert
from app.models.provider_sync_status import ProviderSyncStatus

_ACTIVE_STATUSES = (FIRE_ALERT_STATUS_OPEN, FIRE_ALERT_STATUS_ACKNOWLEDGED)


class OperationalDashboardRepository:
    """Read-only aggregate queries for GET /api/operations/dashboard
    (Phase 4C).

    Every method here is select/scalar/scalars only -- no add, flush,
    commit, rollback, delete, or row lock of any kind, and no business
    logic of its own (eligibility, lifecycle, and worker-claim semantics
    all belong to their own existing services, never here -- this class
    only reads already-committed facts). Both count queries below are a
    single bounded GROUP BY statement each -- fire_alert is never loaded
    row-by-row into Python to be counted.

    Deliberately does not duplicate FireAlertRepository/
    FireAlertNotificationService/ProviderSyncStatusRepository/
    RiskEvaluationWorkerStatusRepository/AlertGenerationWorkerStatusRepository
    -- OperationalDashboardService composes this repository together
    with those existing ones instead of re-implementing any of their
    already-committed read logic.
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    def count_active_alerts_by_severity(self) -> dict[str, int]:
        """One GROUP BY query over exactly the active statuses (open,
        acknowledged) -- a resolved alert is never counted here. Returns
        only the severities actually present (today, always a subset of
        "high"/"critical" -- fire_alert.severity has no other value the
        CHECK constraint permits); the caller fills in the full,
        deterministic bucket set."""
        rows = self._db.execute(
            select(FireAlert.severity, func.count())
            .where(FireAlert.alert_status.in_(_ACTIVE_STATUSES))
            .group_by(FireAlert.severity)
        ).all()
        return {severity: count for severity, count in rows}

    def count_alerts_by_status(self) -> dict[str, int]:
        """One GROUP BY query over every fire_alert row's alert_status --
        returns only the statuses actually present; the caller fills in
        the full, deterministic bucket set (open/acknowledged/resolved)."""
        rows = self._db.execute(
            select(FireAlert.alert_status, func.count()).group_by(FireAlert.alert_status)
        ).all()
        return {status: count for status, count in rows}

    def list_provider_sync_statuses(self) -> list[ProviderSyncStatus]:
        """Every provider_sync_status row, ordered by provider name for
        deterministic output -- this table has no created_at/id column
        to order by instead (its primary key is the provider name
        itself)."""
        return list(
            self._db.scalars(select(ProviderSyncStatus).order_by(ProviderSyncStatus.provider))
        )
