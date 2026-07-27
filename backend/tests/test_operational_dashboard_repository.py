from datetime import datetime
from pathlib import Path

from app.models.fire_alert import FireAlert
from app.models.provider_sync_status import ProviderSyncStatus
from app.repositories.operational_dashboard_repository import OperationalDashboardRepository

# ---- Repository tests only. FakeSession below is a lightweight,
# purpose-built in-memory stand-in for sqlalchemy.orm.Session -- no real
# engine, no real database connection, no SQLite, no MySQL, no Docker,
# matching tests/test_fire_alert_repository_notifications.py's own
# established convention.


class _FakeResult:
    def __init__(self, rows: list[tuple]) -> None:
        self._rows = rows

    def all(self) -> list[tuple]:
        return self._rows


def _criterion_matches(row, criterion) -> bool:
    column_key = criterion.left.key
    value = getattr(row, column_key)
    operator_name = criterion.operator.__name__
    if operator_name == "in_op":
        return value in criterion.right.value
    raise NotImplementedError(f"FakeSession does not support operator {operator_name!r}")


class FakeSession:
    def __init__(self, alerts: list[FireAlert] | None = None, providers: list[ProviderSyncStatus] | None = None) -> None:
        self._alerts = alerts or []
        self._providers = providers or []
        self.add_calls = 0
        self.flush_calls = 0
        self.commit_calls = 0
        self.rollback_calls = 0

    def add(self, obj) -> None:  # pragma: no cover -- must never be called
        self.add_calls += 1
        raise AssertionError("OperationalDashboardRepository must never call db.add()")

    def flush(self) -> None:  # pragma: no cover -- must never be called
        self.flush_calls += 1
        raise AssertionError("OperationalDashboardRepository must never call db.flush()")

    def commit(self) -> None:  # pragma: no cover -- must never be called
        self.commit_calls += 1
        raise AssertionError("OperationalDashboardRepository must never call db.commit()")

    def rollback(self) -> None:  # pragma: no cover -- must never be called
        self.rollback_calls += 1
        raise AssertionError("OperationalDashboardRepository must never call db.rollback()")

    def execute(self, stmt) -> _FakeResult:
        candidates = list(self._alerts)
        for criterion in stmt._where_criteria:
            candidates = [row for row in candidates if _criterion_matches(row, criterion)]
        group_column = list(stmt.selected_columns)[0]
        group_key = group_column.key
        groups: dict[str, int] = {}
        for row in candidates:
            value = getattr(row, group_key)
            groups[value] = groups.get(value, 0) + 1
        return _FakeResult(list(groups.items()))

    def scalars(self, stmt):
        candidates = sorted(self._providers, key=lambda row: row.provider)
        return iter(candidates)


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


def _provider(name: str, **overrides) -> ProviderSyncStatus:
    defaults = dict(
        provider=name,
        is_enabled=True,
        is_running=False,
        last_status="success",
        consecutive_failures=0,
    )
    defaults.update(overrides)
    return ProviderSyncStatus(**defaults)


# ---- count_active_alerts_by_severity ---------------------------------------


def test_count_active_by_severity_excludes_resolved():
    alerts = [
        _alert(alert_id=1, alert_status="open", severity="high"),
        _alert(alert_id=2, alert_status="acknowledged", severity="critical"),
        _alert(alert_id=3, alert_status="resolved", severity="critical"),
    ]
    repo = OperationalDashboardRepository(FakeSession(alerts=alerts))
    counts = repo.count_active_alerts_by_severity()
    assert counts == {"high": 1, "critical": 1}


def test_count_active_by_severity_groups_multiple_of_same_severity():
    alerts = [
        _alert(alert_id=1, alert_status="open", severity="critical"),
        _alert(alert_id=2, alert_status="acknowledged", severity="critical"),
        _alert(alert_id=3, alert_status="open", severity="critical"),
    ]
    repo = OperationalDashboardRepository(FakeSession(alerts=alerts))
    counts = repo.count_active_alerts_by_severity()
    assert counts == {"critical": 3}


def test_count_active_by_severity_empty_when_no_alerts():
    repo = OperationalDashboardRepository(FakeSession(alerts=[]))
    assert repo.count_active_alerts_by_severity() == {}


# ---- count_alerts_by_status ------------------------------------------------


def test_count_alerts_by_status_includes_every_status():
    alerts = [
        _alert(alert_id=1, alert_status="open"),
        _alert(alert_id=2, alert_status="acknowledged"),
        _alert(alert_id=3, alert_status="resolved"),
        _alert(alert_id=4, alert_status="resolved"),
    ]
    repo = OperationalDashboardRepository(FakeSession(alerts=alerts))
    counts = repo.count_alerts_by_status()
    assert counts == {"open": 1, "acknowledged": 1, "resolved": 2}


def test_count_alerts_by_status_empty_when_no_alerts():
    repo = OperationalDashboardRepository(FakeSession(alerts=[]))
    assert repo.count_alerts_by_status() == {}


# ---- list_provider_sync_statuses -------------------------------------------


def test_list_provider_sync_statuses_orders_deterministically():
    providers = [_provider("NASA_FIRMS"), _provider("AAA_PROVIDER"), _provider("ZZZ_PROVIDER")]
    repo = OperationalDashboardRepository(FakeSession(providers=providers))
    result = repo.list_provider_sync_statuses()
    assert [p.provider for p in result] == ["AAA_PROVIDER", "NASA_FIRMS", "ZZZ_PROVIDER"]


def test_list_provider_sync_statuses_empty_when_none_exist():
    repo = OperationalDashboardRepository(FakeSession(providers=[]))
    assert repo.list_provider_sync_statuses() == []


# ---- read-only: no mutation, no transaction ownership ----------------------


def test_repository_never_mutates(monkeypatch):
    session = FakeSession(alerts=[_alert()], providers=[_provider("NASA_FIRMS")])
    repo = OperationalDashboardRepository(session)
    repo.count_active_alerts_by_severity()
    repo.count_alerts_by_status()
    repo.list_provider_sync_statuses()
    assert session.add_calls == 0
    assert session.flush_calls == 0
    assert session.commit_calls == 0
    assert session.rollback_calls == 0


def test_repository_exposes_exactly_the_approved_read_only_methods():
    public_methods = {
        name for name in dir(OperationalDashboardRepository) if not name.startswith("_")
    }
    assert public_methods == {
        "count_active_alerts_by_severity",
        "count_alerts_by_status",
        "list_provider_sync_statuses",
    }


def test_repository_source_has_no_mutation_calls():
    source = (
        Path(__file__).resolve().parent.parent
        / "app"
        / "repositories"
        / "operational_dashboard_repository.py"
    ).read_text(encoding="utf-8")
    for forbidden in (
        "self._db.add(",
        "self._db.flush(",
        "self._db.commit(",
        "self._db.rollback(",
        "self._db.delete(",
        "with_for_update(",
        ".begin_nested(",
    ):
        assert forbidden not in source
