from datetime import datetime

import pytest
from sqlalchemy import DateTime, Integer
from sqlalchemy.exc import IntegrityError, OperationalError

from app.models.fire_alert import FireAlert
from app.models.fire_alert_user_state import FireAlertUserState
from app.services.fire_alert_management_service import FireAlertNotFoundError
from app.services.fire_alert_notification_service import (
    FireAlertNotificationPersistenceError,
    FireAlertNotificationService,
)

# ---- Service tests only. FakeSession is a lightweight, purpose-built
# in-memory stand-in for sqlalchemy.orm.Session -- no real engine, no
# real database connection, no SQLite, no MySQL, no Docker. Mirrors the
# established convention in tests/test_fire_alert_management_service.py.


class _NoOpNestedTransaction:
    def __enter__(self) -> "_NoOpNestedTransaction":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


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
    def __init__(self, alerts: list[FireAlert] | None = None) -> None:
        self.commit_count = 0
        self.rollback_count = 0
        self._pending: list = []
        self._alerts: dict[int, FireAlert] = {a.alert_id: a for a in (alerts or [])}
        self._states: dict[int, FireAlertUserState] = {}
        self.force_error_on_flush: Exception | None = None
        self.force_error_on_commit: Exception | None = None

    def add(self, obj) -> None:
        self._pending.append(obj)

    def flush(self) -> None:
        if self.force_error_on_flush is not None:
            error = self.force_error_on_flush
            self.force_error_on_flush = None
            raise error
        for obj in list(self._pending):
            if isinstance(obj, FireAlertUserState):
                if obj.user_id in self._states:
                    self._pending.remove(obj)
                    raise IntegrityError(
                        "INSERT INTO fire_alert_user_state ...",
                        {},
                        Exception("Duplicate entry for key 'PRIMARY'"),
                    )
                self._states[obj.user_id] = obj
            self._pending.remove(obj)

    def scalar(self, stmt):
        entity = stmt.column_descriptions[0].get("entity")
        name = stmt.column_descriptions[0]["name"]

        if entity is FireAlertUserState:
            where = stmt.whereclause
            value = where.right.value
            return self._states.get(value)

        # FireAlert-backed statement -- either a plain entity SELECT or
        # a COUNT/MAX aggregate (see
        # tests/test_fire_alert_repository_notifications.py for the
        # identical dispatch-by-column-description convention).
        candidates = list(self._alerts.values())
        for criterion in stmt._where_criteria:
            candidates = [row for row in candidates if _criterion_matches(row, criterion)]

        if name == "count":
            return len(candidates)
        if name == "max":
            if not candidates:
                return None
            desc_type = stmt.column_descriptions[0]["type"]
            if isinstance(desc_type, Integer):
                return max(row.alert_id for row in candidates)
            if isinstance(desc_type, DateTime):
                return max(row.updated_at for row in candidates)
        # Plain single-row entity fetch (get_by_id).
        return candidates[0] if candidates else None

    def scalars(self, stmt):
        candidates = list(self._alerts.values())
        for criterion in stmt._where_criteria:
            candidates = [row for row in candidates if _criterion_matches(row, criterion)]
        ordered = sorted(candidates, key=lambda row: row.alert_id)
        limit = stmt._limit_clause.value if stmt._limit_clause is not None else None
        window = ordered if limit is None else ordered[:limit]
        return iter(window)

    def begin_nested(self) -> _NoOpNestedTransaction:
        return _NoOpNestedTransaction()

    def commit(self) -> None:
        if self.force_error_on_commit is not None:
            error = self.force_error_on_commit
            self.force_error_on_commit = None
            raise error
        self.commit_count += 1

    def rollback(self) -> None:
        self.rollback_count += 1
        self._pending.clear()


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


# ---- get_summary ----------------------------------------------------------


def test_empty_summary_when_no_alerts_and_no_state():
    service = FireAlertNotificationService(FakeSession([]))
    summary = service.get_summary(user_id=1)

    assert summary.unseen_count == 0
    assert summary.active_count == 0
    assert summary.open_count == 0
    assert summary.critical_open_count == 0
    assert summary.latest_alert_id is None
    assert summary.last_changed_at is None
    assert summary.last_seen_alert_id is None


def test_summary_exact_count_semantics():
    alerts = [
        _alert(alert_id=1, alert_status="open", severity="critical"),
        _alert(alert_id=2, alert_status="open", severity="high"),
        _alert(alert_id=3, alert_status="acknowledged", severity="critical"),
        _alert(alert_id=4, alert_status="resolved", severity="critical"),
    ]
    service = FireAlertNotificationService(FakeSession(alerts))
    summary = service.get_summary(user_id=1)

    assert summary.active_count == 3  # open(2) + acknowledged(1)
    assert summary.open_count == 2
    assert summary.critical_open_count == 1  # only alert_id=1
    assert summary.latest_alert_id == 4


def test_summary_resolved_alerts_excluded_from_unseen():
    alerts = [
        _alert(alert_id=1, alert_status="resolved"),
        _alert(alert_id=2, alert_status="open"),
    ]
    service = FireAlertNotificationService(FakeSession(alerts))
    summary = service.get_summary(user_id=1)
    assert summary.unseen_count == 1


def test_summary_unseen_uses_last_seen_cursor_when_present():
    session = FakeSession(
        [
            _alert(alert_id=1, alert_status="open"),
            _alert(alert_id=2, alert_status="open"),
            _alert(alert_id=3, alert_status="open"),
        ]
    )
    session._states[1] = FireAlertUserState(user_id=1, last_seen_alert_id=2, last_seen_at=None)
    service = FireAlertNotificationService(session)

    summary = service.get_summary(user_id=1)
    assert summary.unseen_count == 1  # only alert_id=3
    assert summary.last_seen_alert_id == 2


def test_summary_latest_id_and_last_changed_at():
    alerts = [
        _alert(alert_id=1, updated_at=datetime(2026, 7, 28, 8, 0, 0)),
        _alert(alert_id=2, updated_at=datetime(2026, 7, 28, 12, 0, 0)),
    ]
    service = FireAlertNotificationService(FakeSession(alerts))
    summary = service.get_summary(user_id=1)
    assert summary.latest_alert_id == 2
    assert summary.last_changed_at == datetime(2026, 7, 28, 12, 0, 0)


# ---- list_updates (keyset pagination) --------------------------------------


def test_list_updates_returns_items_after_cursor_ascending():
    alerts = [_alert(alert_id=i) for i in (3, 1, 2)]
    service = FireAlertNotificationService(FakeSession(alerts))
    page = service.list_updates(user_id=1, after_alert_id=0, limit=10)
    assert [a.alert_id for a in page.items] == [1, 2, 3]
    assert page.has_more is False
    assert page.next_after_alert_id == 3


def test_list_updates_has_more_true_when_extra_page_exists():
    alerts = [_alert(alert_id=i) for i in range(1, 6)]
    service = FireAlertNotificationService(FakeSession(alerts))
    page = service.list_updates(user_id=1, after_alert_id=0, limit=2)
    assert [a.alert_id for a in page.items] == [1, 2]
    assert page.has_more is True
    assert page.next_after_alert_id == 2


def test_list_updates_next_cursor_unchanged_when_no_new_items():
    service = FireAlertNotificationService(FakeSession([]))
    page = service.list_updates(user_id=1, after_alert_id=7, limit=10)
    assert page.items == []
    assert page.has_more is False
    assert page.next_after_alert_id == 7


def test_list_updates_does_not_expose_another_users_state():
    # user_id is accepted for interface symmetry but never used to
    # filter or branch this query -- two different users requesting the
    # same after_alert_id get an identical page.
    alerts = [_alert(alert_id=1), _alert(alert_id=2)]
    session = FakeSession(alerts)
    service = FireAlertNotificationService(session)
    page_user_1 = service.list_updates(user_id=1, after_alert_id=0, limit=10)
    page_user_2 = service.list_updates(user_id=2, after_alert_id=0, limit=10)
    assert [a.alert_id for a in page_user_1.items] == [a.alert_id for a in page_user_2.items]


# ---- mark_seen_through: validation, first-creation, monotonicity ---------


def test_mark_seen_through_missing_alert_raises_not_found():
    service = FireAlertNotificationService(FakeSession([]))
    with pytest.raises(FireAlertNotFoundError):
        service.mark_seen_through(user_id=1, through_alert_id=99)


def test_mark_seen_through_missing_alert_creates_no_state_and_does_not_commit():
    session = FakeSession([])
    service = FireAlertNotificationService(session)
    with pytest.raises(FireAlertNotFoundError):
        service.mark_seen_through(user_id=1, through_alert_id=99)
    assert session._states == {}
    assert session.commit_count == 0


def test_mark_seen_through_creates_state_row_on_first_use():
    alerts = [_alert(alert_id=5)]
    session = FakeSession(alerts)
    service = FireAlertNotificationService(session, now_fn=lambda: datetime(2026, 7, 28, 9, 0, 0))

    summary = service.mark_seen_through(user_id=1, through_alert_id=5)

    assert summary.last_seen_alert_id == 5
    assert session._states[1].last_seen_alert_id == 5
    assert session._states[1].last_seen_at == datetime(2026, 7, 28, 9, 0, 0)
    assert session.commit_count == 1


def test_mark_seen_through_advances_existing_cursor():
    alerts = [_alert(alert_id=5), _alert(alert_id=10)]
    session = FakeSession(alerts)
    session._states[1] = FireAlertUserState(user_id=1, last_seen_alert_id=5, last_seen_at=None)
    service = FireAlertNotificationService(session, now_fn=lambda: datetime(2026, 7, 28, 9, 0, 0))

    summary = service.mark_seen_through(user_id=1, through_alert_id=10)
    assert summary.last_seen_alert_id == 10


def test_mark_seen_through_never_moves_cursor_backward():
    alerts = [_alert(alert_id=5), _alert(alert_id=10)]
    session = FakeSession(alerts)
    session._states[1] = FireAlertUserState(user_id=1, last_seen_alert_id=10, last_seen_at=None)
    service = FireAlertNotificationService(session)

    summary = service.mark_seen_through(user_id=1, through_alert_id=5)
    assert summary.last_seen_alert_id == 10  # unchanged -- lower request is a no-op


def test_concurrent_mark_seen_out_of_order_stores_maximum():
    # Simulates two "concurrent" mark-seen requests completing in
    # reverse order -- regardless of call order, the maximum requested
    # alert_id is what remains stored (proven with real concurrent
    # MySQL sessions during Scratch validation; this unit test proves
    # the outcome invariant deterministically).
    alerts = [_alert(alert_id=5), _alert(alert_id=10)]
    session = FakeSession(alerts)
    service = FireAlertNotificationService(session)

    service.mark_seen_through(user_id=1, through_alert_id=10)
    final_summary = service.mark_seen_through(user_id=1, through_alert_id=5)

    assert final_summary.last_seen_alert_id == 10


def test_mark_seen_through_commits_exactly_once():
    alerts = [_alert(alert_id=5)]
    session = FakeSession(alerts)
    service = FireAlertNotificationService(session)
    service.mark_seen_through(user_id=1, through_alert_id=5)
    assert session.commit_count == 1
    assert session.rollback_count == 0


def test_mark_seen_through_flush_failure_rolls_back_exactly_once():
    alerts = [_alert(alert_id=5)]
    session = FakeSession(alerts)
    session.force_error_on_flush = OperationalError(
        "UPDATE fire_alert_user_state SET secret='x'", {}, Exception("simulated: hunter2")
    )
    service = FireAlertNotificationService(session)

    with pytest.raises(FireAlertNotificationPersistenceError) as excinfo:
        service.mark_seen_through(user_id=1, through_alert_id=5)

    assert session.rollback_count == 1
    assert session.commit_count == 0
    assert "hunter2" not in str(excinfo.value)
    assert "UPDATE" not in str(excinfo.value)


def test_mark_seen_through_commit_failure_rolls_back_exactly_once():
    alerts = [_alert(alert_id=5)]
    session = FakeSession(alerts)
    session.force_error_on_commit = OperationalError("COMMIT", {}, Exception("simulated: hunter2"))
    service = FireAlertNotificationService(session)

    with pytest.raises(FireAlertNotificationPersistenceError):
        service.mark_seen_through(user_id=1, through_alert_id=5)

    assert session.rollback_count == 1


def test_mark_seen_through_returns_sanitized_summary_only():
    alerts = [_alert(alert_id=5)]
    session = FakeSession(alerts)
    service = FireAlertNotificationService(session)
    summary = service.mark_seen_through(user_id=1, through_alert_id=5)
    # Only the seven documented summary fields -- nothing else.
    assert set(vars(summary).keys()) == {
        "unseen_count",
        "active_count",
        "open_count",
        "critical_open_count",
        "latest_alert_id",
        "last_changed_at",
        "last_seen_alert_id",
    }
