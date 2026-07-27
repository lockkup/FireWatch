from datetime import datetime

from sqlalchemy import DateTime, Integer

from app.models.fire_alert import FireAlert
from app.repositories.fire_alert_repository import FireAlertRepository

# ---- Phase 4B: notification-summary aggregate reads. FakeSession below
# is a lightweight, purpose-built in-memory stand-in for
# sqlalchemy.orm.Session -- no real engine, no real database connection,
# no SQLite, no MySQL, no Docker, matching
# tests/test_fire_alert_repository.py's own established convention.
# column_descriptions[0]["name"]/["type"] reliably distinguishes a
# COUNT query, a MAX(alert_id) query, and a MAX(updated_at) query from
# each other and from a plain entity SELECT.


def _criterion_matches(row, criterion) -> bool:
    column_key = criterion.left.key
    value = getattr(row, column_key)
    operator_name = criterion.operator.__name__
    if operator_name == "eq":
        return value == criterion.right.value
    if operator_name == "ne":
        return value != criterion.right.value
    if operator_name == "gt":
        return value > criterion.right.value
    if operator_name == "in_op":
        return value in criterion.right.value
    raise NotImplementedError(f"FakeSession does not support operator {operator_name!r}")


class FakeSession:
    def __init__(self, alerts: list[FireAlert]) -> None:
        self._alerts = alerts

    def scalar(self, stmt):
        candidates = list(self._alerts)
        for criterion in stmt._where_criteria:
            candidates = [row for row in candidates if _criterion_matches(row, criterion)]

        desc = stmt.column_descriptions[0]
        name = desc["name"]
        if name == "count":
            return len(candidates)
        if name == "max":
            if not candidates:
                return None
            if isinstance(desc["type"], Integer):
                return max(row.alert_id for row in candidates)
            if isinstance(desc["type"], DateTime):
                return max(row.updated_at for row in candidates)
            raise NotImplementedError(f"FakeSession does not support max type {desc['type']!r}")
        raise NotImplementedError(f"FakeSession.scalar does not support column description {desc!r}")

    def scalars(self, stmt):
        candidates = list(self._alerts)
        for criterion in stmt._where_criteria:
            candidates = [row for row in candidates if _criterion_matches(row, criterion)]
        ordered = sorted(candidates, key=lambda row: row.alert_id)
        limit = stmt._limit_clause.value if stmt._limit_clause is not None else None
        window = ordered if limit is None else ordered[:limit]
        return iter(window)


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
        created_at=datetime(2026, 7, 28, 8, 0, 0),
        updated_at=datetime(2026, 7, 28, 8, 0, 0),
    )
    defaults.update(overrides)
    return FireAlert(**defaults)


# ---- count_unseen -----------------------------------------------------


def test_count_unseen_with_null_cursor_counts_every_unresolved_alert():
    alerts = [
        _alert(alert_id=1, alert_status="open"),
        _alert(alert_id=2, alert_status="acknowledged"),
        _alert(alert_id=3, alert_status="resolved"),
    ]
    repo = FireAlertRepository(FakeSession(alerts))
    assert repo.count_unseen(None) == 2


def test_count_unseen_with_cursor_only_counts_alerts_above_it():
    alerts = [
        _alert(alert_id=1, alert_status="open"),
        _alert(alert_id=2, alert_status="open"),
        _alert(alert_id=3, alert_status="open"),
    ]
    repo = FireAlertRepository(FakeSession(alerts))
    assert repo.count_unseen(1) == 2


def test_count_unseen_excludes_resolved_even_above_cursor():
    alerts = [
        _alert(alert_id=1, alert_status="open"),
        _alert(alert_id=2, alert_status="resolved"),
    ]
    repo = FireAlertRepository(FakeSession(alerts))
    assert repo.count_unseen(0) == 1


def test_count_unseen_zero_when_no_alerts():
    repo = FireAlertRepository(FakeSession([]))
    assert repo.count_unseen(None) == 0


# ---- count_active / count_open / count_critical_open -----------------


def test_count_active_counts_open_and_acknowledged_only():
    alerts = [
        _alert(alert_id=1, alert_status="open"),
        _alert(alert_id=2, alert_status="acknowledged"),
        _alert(alert_id=3, alert_status="resolved"),
    ]
    repo = FireAlertRepository(FakeSession(alerts))
    assert repo.count_active() == 2


def test_count_open_counts_open_only():
    alerts = [
        _alert(alert_id=1, alert_status="open"),
        _alert(alert_id=2, alert_status="acknowledged"),
    ]
    repo = FireAlertRepository(FakeSession(alerts))
    assert repo.count_open() == 1


def test_count_critical_open_requires_both_open_and_critical():
    alerts = [
        _alert(alert_id=1, alert_status="open", severity="critical"),
        _alert(alert_id=2, alert_status="open", severity="high"),
        _alert(alert_id=3, alert_status="acknowledged", severity="critical"),
    ]
    repo = FireAlertRepository(FakeSession(alerts))
    assert repo.count_critical_open() == 1


# ---- latest_alert_id / last_changed_at --------------------------------


def test_get_latest_alert_id_returns_max_id():
    alerts = [_alert(alert_id=1), _alert(alert_id=5), _alert(alert_id=3)]
    repo = FireAlertRepository(FakeSession(alerts))
    assert repo.get_latest_alert_id() == 5


def test_get_latest_alert_id_none_when_no_alerts():
    repo = FireAlertRepository(FakeSession([]))
    assert repo.get_latest_alert_id() is None


def test_get_last_changed_at_returns_max_updated_at():
    alerts = [
        _alert(alert_id=1, updated_at=datetime(2026, 7, 28, 8, 0, 0)),
        _alert(alert_id=2, updated_at=datetime(2026, 7, 28, 10, 0, 0)),
    ]
    repo = FireAlertRepository(FakeSession(alerts))
    assert repo.get_last_changed_at() == datetime(2026, 7, 28, 10, 0, 0)


def test_get_last_changed_at_none_when_no_alerts():
    repo = FireAlertRepository(FakeSession([]))
    assert repo.get_last_changed_at() is None


# ---- list_after (keyset pagination) -----------------------------------


def test_list_after_returns_only_ids_greater_than_cursor():
    alerts = [_alert(alert_id=1), _alert(alert_id=2), _alert(alert_id=3)]
    repo = FireAlertRepository(FakeSession(alerts))
    result = repo.list_after(1, limit=10)
    assert [a.alert_id for a in result] == [2, 3]


def test_list_after_orders_ascending():
    alerts = [_alert(alert_id=3), _alert(alert_id=1), _alert(alert_id=2)]
    repo = FireAlertRepository(FakeSession(alerts))
    result = repo.list_after(0, limit=10)
    assert [a.alert_id for a in result] == [1, 2, 3]


def test_list_after_respects_limit():
    alerts = [_alert(alert_id=i) for i in range(1, 6)]
    repo = FireAlertRepository(FakeSession(alerts))
    result = repo.list_after(0, limit=2)
    assert [a.alert_id for a in result] == [1, 2]


def test_list_after_empty_when_no_newer_alerts():
    alerts = [_alert(alert_id=1)]
    repo = FireAlertRepository(FakeSession(alerts))
    assert repo.list_after(1, limit=10) == []
