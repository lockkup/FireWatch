from datetime import datetime

from app.models.alert_generation_worker_status import AlertGenerationWorkerStatus
from app.models.fire_alert import FireAlert
from app.models.provider_sync_status import ProviderSyncStatus
from app.models.risk_evaluation_worker_status import RiskEvaluationWorkerStatus
from app.services.fire_alert_notification_service import FireAlertSummary
from app.services.operational_dashboard_service import OperationalDashboardService

# ---- Service tests only. Every dependency is a small, purpose-built
# hand-written fake implementing just the methods this service calls --
# no real engine, no real database connection, no SQLite, no MySQL, no
# Docker, matching this project's established convention (no
# unittest.mock usage anywhere in this backend test suite).


class FakeDashboardRepository:
    def __init__(self, severity_counts=None, status_counts=None, providers=None) -> None:
        self.severity_counts = severity_counts or {}
        self.status_counts = status_counts or {}
        self.providers = providers or []

    def count_active_alerts_by_severity(self):
        return self.severity_counts

    def count_alerts_by_status(self):
        return self.status_counts

    def list_provider_sync_statuses(self):
        return self.providers


class FakeFireAlertRepository:
    def __init__(self, alerts=None) -> None:
        self.alerts = alerts or []
        self.list_calls: list[dict] = []

    def list(self, **kwargs):
        self.list_calls.append(kwargs)
        return self.alerts


class FakeNotificationService:
    def __init__(self, summary: FireAlertSummary) -> None:
        self.summary = summary
        self.calls: list[int] = []

    def get_summary(self, user_id: int) -> FireAlertSummary:
        self.calls.append(user_id)
        return self.summary


class FakeWorkerStatusRepository:
    def __init__(self, row=None) -> None:
        self.row = row
        self.calls: list[str] = []

    def get_by_worker_name(self, worker_name: str):
        self.calls.append(worker_name)
        return self.row


def _summary(**overrides) -> FireAlertSummary:
    defaults = dict(
        unseen_count=0,
        active_count=0,
        open_count=0,
        critical_open_count=0,
        latest_alert_id=None,
        last_changed_at=None,
        last_seen_alert_id=None,
    )
    defaults.update(overrides)
    return FireAlertSummary(**defaults)


def _alert(**overrides) -> FireAlert:
    defaults = dict(
        alert_id=1,
        risk_evaluation_id=1,
        hotspot_id=1,
        monitoring_area_id=1,
        zone_id=1,
        alert_type="fire_risk",
        severity="high",
        risk_score=80,
        alert_status="open",
        generation_policy_version="phase3c-v1",
        created_at=datetime(2026, 7, 29, 8, 0, 0),
        updated_at=datetime(2026, 7, 29, 8, 0, 0),
    )
    defaults.update(overrides)
    return FireAlert(**defaults)


def _make_service(
    *,
    severity_counts=None,
    status_counts=None,
    providers=None,
    alerts=None,
    summary=None,
    risk_worker_row=None,
    alert_worker_row=None,
    now_fn=lambda: datetime(2026, 7, 29, 9, 0, 0),
):
    dashboard_repo = FakeDashboardRepository(
        severity_counts=severity_counts, status_counts=status_counts, providers=providers
    )
    fire_alert_repo = FakeFireAlertRepository(alerts=alerts)
    notifications = FakeNotificationService(summary or _summary())
    risk_worker_repo = FakeWorkerStatusRepository(risk_worker_row)
    alert_worker_repo = FakeWorkerStatusRepository(alert_worker_row)

    service = OperationalDashboardService(
        db=None,
        dashboard_repository=dashboard_repo,
        fire_alert_repository=fire_alert_repo,
        notification_service=notifications,
        risk_evaluation_worker_status_repository=risk_worker_repo,
        alert_generation_worker_status_repository=alert_worker_repo,
        now_fn=now_fn,
    )
    return service, dashboard_repo, fire_alert_repo, notifications, risk_worker_repo, alert_worker_repo


# ---- composition / reuse ----------------------------------------------------


def test_get_dashboard_uses_the_correct_user_id_for_unseen_summary():
    service, *_, notifications, _, _ = _make_service(summary=_summary(unseen_count=4))
    dashboard = service.get_dashboard(user_id=42)
    assert notifications.calls == [42]
    assert dashboard.alert_summary.unseen_count == 4


def test_get_dashboard_reuses_fire_alert_repository_list_for_recent_alerts():
    alerts = [_alert(alert_id=i) for i in range(1, 4)]
    service, _, fire_alert_repo, *_ = _make_service(alerts=alerts)
    dashboard = service.get_dashboard(user_id=1)
    assert dashboard.recent_alerts == alerts
    assert fire_alert_repo.list_calls == [{"limit": 5}]


def test_get_dashboard_sets_generated_at_utc_from_injected_clock():
    fixed_now = datetime(2026, 7, 29, 12, 34, 56)
    service, *_ = _make_service(now_fn=lambda: fixed_now)
    dashboard = service.get_dashboard(user_id=1)
    assert dashboard.generated_at_utc == fixed_now


# ---- severity/status bucket completion --------------------------------------


def test_severity_buckets_fill_missing_with_zero():
    service, *_ = _make_service(severity_counts={"high": 3, "critical": 1})
    dashboard = service.get_dashboard(user_id=1)
    assert dashboard.active_alerts_by_severity == {
        "low": 0,
        "watch": 0,
        "medium": 0,
        "high": 3,
        "critical": 1,
    }


def test_severity_buckets_all_zero_when_no_active_alerts():
    service, *_ = _make_service(severity_counts={})
    dashboard = service.get_dashboard(user_id=1)
    assert dashboard.active_alerts_by_severity == {
        "low": 0,
        "watch": 0,
        "medium": 0,
        "high": 0,
        "critical": 0,
    }


def test_status_buckets_fill_missing_with_zero():
    service, *_ = _make_service(status_counts={"open": 2})
    dashboard = service.get_dashboard(user_id=1)
    assert dashboard.alerts_by_status == {"open": 2, "acknowledged": 0, "resolved": 0}


def test_status_buckets_exact_values_when_all_present():
    service, *_ = _make_service(status_counts={"open": 1, "acknowledged": 2, "resolved": 3})
    dashboard = service.get_dashboard(user_id=1)
    assert dashboard.alerts_by_status == {"open": 1, "acknowledged": 2, "resolved": 3}


# ---- provider sync statuses --------------------------------------------------


def test_provider_sync_statuses_passthrough():
    providers = [ProviderSyncStatus(provider="NASA_FIRMS", is_enabled=True, is_running=False, last_status="success", consecutive_failures=0)]
    service, *_ = _make_service(providers=providers)
    dashboard = service.get_dashboard(user_id=1)
    assert dashboard.provider_sync_statuses == providers


def test_provider_sync_statuses_empty_list_when_none_exist():
    service, *_ = _make_service(providers=[])
    dashboard = service.get_dashboard(user_id=1)
    assert dashboard.provider_sync_statuses == []


# ---- worker status: present and not_initialized -----------------------------


def test_risk_evaluation_worker_status_uses_the_correct_worker_name():
    service, _, _, _, risk_worker_repo, _ = _make_service()
    service.get_dashboard(user_id=1)
    assert risk_worker_repo.calls == ["risk_evaluation"]


def test_alert_generation_worker_status_uses_the_correct_worker_name():
    service, _, _, _, _, alert_worker_repo = _make_service()
    service.get_dashboard(user_id=1)
    assert alert_worker_repo.calls == ["alert_generation"]


def test_missing_risk_evaluation_worker_status_is_none():
    service, *_ = _make_service(risk_worker_row=None)
    dashboard = service.get_dashboard(user_id=1)
    assert dashboard.risk_evaluation_worker_status is None


def test_missing_alert_generation_worker_status_is_none():
    service, *_ = _make_service(alert_worker_row=None)
    dashboard = service.get_dashboard(user_id=1)
    assert dashboard.alert_generation_worker_status is None


def test_present_risk_evaluation_worker_status_is_passed_through():
    row = RiskEvaluationWorkerStatus(worker_name="risk_evaluation", last_status="success", consecutive_failures=0)
    service, *_ = _make_service(risk_worker_row=row)
    dashboard = service.get_dashboard(user_id=1)
    assert dashboard.risk_evaluation_worker_status is row


def test_present_alert_generation_worker_status_is_passed_through():
    row = AlertGenerationWorkerStatus(worker_name="alert_generation", last_status="success", consecutive_failures=0)
    service, *_ = _make_service(alert_worker_row=row)
    dashboard = service.get_dashboard(user_id=1)
    assert dashboard.alert_generation_worker_status is row


# ---- no duplicated Phase 4B summary logic -----------------------------------


def test_service_does_not_recompute_unseen_count_itself():
    # The service must forward exactly what FireAlertNotificationService
    # returns -- it must never independently recompute unseen_count,
    # active_count, open_count, or critical_open_count.
    summary = _summary(unseen_count=7, active_count=9, open_count=5, critical_open_count=2)
    service, *_ = _make_service(summary=summary)
    dashboard = service.get_dashboard(user_id=1)
    assert dashboard.alert_summary is summary
