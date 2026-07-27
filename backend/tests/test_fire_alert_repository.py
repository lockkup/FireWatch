from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy.exc import IntegrityError

from app.core.constants import FIRE_ALERT_STATUS_ACKNOWLEDGED, FIRE_ALERT_STATUS_RESOLVED
from app.models.fire_alert import FireAlert
from app.repositories.fire_alert_repository import FireAlertDuplicateError, FireAlertRepository

# ---- Repository tests only. FakeSession below is a lightweight,
# purpose-built in-memory stand-in for sqlalchemy.orm.Session: no real
# engine, no real database connection, no SQLite, no MySQL, no Docker,
# matching tests/test_hotspot_risk_evaluation_repository.py's own
# established convention.


def _criterion_matches(row, criterion) -> bool:
    column_key = criterion.left.key
    value = getattr(row, column_key)
    operator_name = criterion.operator.__name__
    if operator_name == "eq":
        return value == criterion.right.value
    if operator_name == "le":
        return value <= criterion.right.value
    if operator_name == "ge":
        return value >= criterion.right.value
    raise NotImplementedError(f"FakeSession does not support operator {operator_name!r}")


class _NoOpNestedTransaction:
    def __enter__(self) -> "_NoOpNestedTransaction":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


class FakeSession:
    def __init__(self) -> None:
        self.commit_count = 0
        self.rollback_count = 0
        self._pending: list = []
        self._alerts: dict[int, FireAlert] = {}
        self._next_alert_id = 1
        self.force_error_on_next_flush: Exception | None = None

    def add(self, obj) -> None:
        self._pending.append(obj)

    def flush(self) -> None:
        for obj in list(self._pending):
            if not isinstance(obj, FireAlert):
                continue
            if self.force_error_on_next_flush is not None:
                error = self.force_error_on_next_flush
                self.force_error_on_next_flush = None
                self._pending.remove(obj)
                raise error
            if obj.alert_id is None:
                duplicate = any(
                    a.risk_evaluation_id == obj.risk_evaluation_id for a in self._alerts.values()
                )
                if duplicate:
                    self._pending.remove(obj)
                    raise IntegrityError(
                        "INSERT INTO fire_alert ...",
                        {},
                        Exception("Duplicate entry for key 'uq_fire_alert_risk_evaluation_id'"),
                    )
                obj.alert_id = self._next_alert_id
                self._next_alert_id += 1
            self._alerts[obj.alert_id] = obj
            self._pending.remove(obj)

    def scalar(self, stmt):
        candidates = list(self._alerts.values())
        for criterion in stmt._where_criteria:
            candidates = [row for row in candidates if _criterion_matches(row, criterion)]
        return candidates[0] if candidates else None

    def scalars(self, stmt):
        candidates = list(self._alerts.values())
        for criterion in stmt._where_criteria:
            candidates = [row for row in candidates if _criterion_matches(row, criterion)]
        ordered = sorted(
            candidates, key=lambda row: (row.created_at, row.alert_id), reverse=True
        )
        offset = stmt._offset_clause.value if stmt._offset_clause is not None else 0
        limit = stmt._limit_clause.value if stmt._limit_clause is not None else None
        window = ordered[offset:] if limit is None else ordered[offset : offset + limit]
        return iter(window)

    def begin_nested(self) -> _NoOpNestedTransaction:
        return _NoOpNestedTransaction()

    def commit(self) -> None:
        self.commit_count += 1

    def rollback(self) -> None:
        self.rollback_count += 1
        self._pending.clear()


def _alert(**overrides) -> FireAlert:
    defaults = dict(
        risk_evaluation_id=1,
        hotspot_id=1,
        monitoring_area_id=1,
        zone_id=1,
        alert_type="fire_risk",
        severity="high",
        risk_score=80,
        alert_status="open",
        generation_policy_version="phase3c-v1",
        created_at=datetime(2026, 7, 27, 12, 0, 0),
    )
    defaults.update(overrides)
    return FireAlert(**defaults)


# ---- reads ------------------------------------------------------------


def test_get_by_risk_evaluation_id_returns_none_when_absent():
    session = FakeSession()
    repository = FireAlertRepository(session)
    assert repository.get_by_risk_evaluation_id(999) is None


def test_get_by_risk_evaluation_id_returns_existing_row():
    session = FakeSession()
    repository = FireAlertRepository(session)
    record = repository.add(_alert(risk_evaluation_id=42))

    assert repository.get_by_risk_evaluation_id(42) is record


# ---- writes: flush-only, never commit/rollback -------------------------


def test_add_inserts_new_row_and_assigns_id():
    session = FakeSession()
    repository = FireAlertRepository(session)
    alert = _alert()

    result = repository.add(alert)

    assert result is alert
    assert alert.alert_id == 1
    assert session.commit_count == 0
    assert session.rollback_count == 0


def test_add_raises_duplicate_error_on_identity_race():
    session = FakeSession()
    repository = FireAlertRepository(session)
    existing = repository.add(_alert(risk_evaluation_id=5))
    racer = _alert(risk_evaluation_id=5)

    with pytest.raises(FireAlertDuplicateError) as excinfo:
        repository.add(racer)

    assert excinfo.value.risk_evaluation_id == 5
    assert excinfo.value.__cause__ is not None
    assert isinstance(excinfo.value.__cause__, IntegrityError)
    # The loser was never actually stored.
    assert repository.get_by_risk_evaluation_id(5) is existing


def test_add_reraises_unrelated_integrity_error():
    session = FakeSession()
    repository = FireAlertRepository(session)
    session.force_error_on_next_flush = IntegrityError(
        "INSERT INTO fire_alert ...",
        {},
        Exception("Cannot add or update a child row: a foreign key constraint fails"),
    )
    alert = _alert(risk_evaluation_id=9)

    with pytest.raises(IntegrityError):
        repository.add(alert)

    # Confirms this was not misclassified as an identity conflict.
    assert repository.get_by_risk_evaluation_id(9) is None


def test_repository_never_calls_commit_or_rollback():
    session = FakeSession()
    repository = FireAlertRepository(session)

    alert = repository.add(_alert())
    repository.get_by_risk_evaluation_id(alert.risk_evaluation_id)

    assert session.commit_count == 0
    assert session.rollback_count == 0


# ---- Phase 3D: get_by_id / get_by_id_for_update ------------------------


def test_get_by_id_returns_none_when_absent():
    session = FakeSession()
    repository = FireAlertRepository(session)
    assert repository.get_by_id(999) is None


def test_get_by_id_returns_existing_row():
    session = FakeSession()
    repository = FireAlertRepository(session)
    record = repository.add(_alert())

    assert repository.get_by_id(record.alert_id) is record


def test_get_by_id_for_update_returns_existing_row():
    session = FakeSession()
    repository = FireAlertRepository(session)
    record = repository.add(_alert())

    assert repository.get_by_id_for_update(record.alert_id) is record


def test_get_by_id_for_update_emits_select_for_update():
    session = FakeSession()
    repository = FireAlertRepository(session)
    record = repository.add(_alert())
    captured_stmt = {}

    original_scalar = session.scalar

    def _capturing_scalar(stmt):
        captured_stmt["stmt"] = stmt
        return original_scalar(stmt)

    session.scalar = _capturing_scalar
    repository.get_by_id_for_update(record.alert_id)

    assert captured_stmt["stmt"]._for_update_arg is not None


def test_get_by_id_does_not_emit_select_for_update():
    session = FakeSession()
    repository = FireAlertRepository(session)
    record = repository.add(_alert())
    captured_stmt = {}

    original_scalar = session.scalar

    def _capturing_scalar(stmt):
        captured_stmt["stmt"] = stmt
        return original_scalar(stmt)

    session.scalar = _capturing_scalar
    repository.get_by_id(record.alert_id)

    assert captured_stmt["stmt"]._for_update_arg is None


# ---- Phase 3D: list() filters ------------------------------------------


def test_list_returns_all_when_no_filters():
    session = FakeSession()
    repository = FireAlertRepository(session)
    repository.add(_alert(risk_evaluation_id=1))
    repository.add(_alert(risk_evaluation_id=2))

    assert len(repository.list()) == 2


def test_list_filters_by_alert_status():
    session = FakeSession()
    repository = FireAlertRepository(session)
    repository.add(_alert(risk_evaluation_id=1, alert_status="open"))
    repository.add(_alert(risk_evaluation_id=2, alert_status="resolved"))

    results = repository.list(alert_status="resolved")
    assert len(results) == 1
    assert results[0].alert_status == "resolved"


def test_list_filters_by_severity():
    session = FakeSession()
    repository = FireAlertRepository(session)
    repository.add(_alert(risk_evaluation_id=1, severity="high"))
    repository.add(_alert(risk_evaluation_id=2, severity="critical"))

    results = repository.list(severity="critical")
    assert len(results) == 1
    assert results[0].severity == "critical"


def test_list_filters_by_monitoring_area_id():
    session = FakeSession()
    repository = FireAlertRepository(session)
    repository.add(_alert(risk_evaluation_id=1, monitoring_area_id=1))
    repository.add(_alert(risk_evaluation_id=2, monitoring_area_id=2))

    results = repository.list(monitoring_area_id=2)
    assert len(results) == 1
    assert results[0].monitoring_area_id == 2


def test_list_filters_by_zone_id():
    session = FakeSession()
    repository = FireAlertRepository(session)
    repository.add(_alert(risk_evaluation_id=1, zone_id=1))
    repository.add(_alert(risk_evaluation_id=2, zone_id=2))

    results = repository.list(zone_id=2)
    assert len(results) == 1
    assert results[0].zone_id == 2


def test_list_filters_by_hotspot_id():
    session = FakeSession()
    repository = FireAlertRepository(session)
    repository.add(_alert(risk_evaluation_id=1, hotspot_id=1))
    repository.add(_alert(risk_evaluation_id=2, hotspot_id=2))

    results = repository.list(hotspot_id=2)
    assert len(results) == 1
    assert results[0].hotspot_id == 2


def test_list_created_from_and_created_to_are_inclusive():
    session = FakeSession()
    repository = FireAlertRepository(session)
    boundary_low = datetime(2026, 7, 27, 8, 0, 0)
    boundary_high = datetime(2026, 7, 27, 10, 0, 0)
    repository.add(_alert(risk_evaluation_id=1, created_at=boundary_low))
    repository.add(_alert(risk_evaluation_id=2, created_at=boundary_high))
    repository.add(_alert(risk_evaluation_id=3, created_at=datetime(2026, 7, 27, 12, 0, 0)))

    results = repository.list(created_from=boundary_low, created_to=boundary_high)
    assert {a.risk_evaluation_id for a in results} == {1, 2}


def test_list_combined_filters():
    session = FakeSession()
    repository = FireAlertRepository(session)
    repository.add(
        _alert(risk_evaluation_id=1, alert_status="open", severity="high", zone_id=1)
    )
    repository.add(
        _alert(risk_evaluation_id=2, alert_status="open", severity="critical", zone_id=1)
    )
    repository.add(
        _alert(risk_evaluation_id=3, alert_status="resolved", severity="high", zone_id=1)
    )

    results = repository.list(alert_status="open", severity="high", zone_id=1)
    assert len(results) == 1
    assert results[0].risk_evaluation_id == 1


def test_list_deterministic_ordering_newest_first():
    session = FakeSession()
    repository = FireAlertRepository(session)
    repository.add(
        _alert(risk_evaluation_id=1, created_at=datetime(2026, 7, 27, 8, 0, 0))
    )
    repository.add(
        _alert(risk_evaluation_id=2, created_at=datetime(2026, 7, 27, 8, 0, 0))
    )
    repository.add(
        _alert(risk_evaluation_id=3, created_at=datetime(2026, 7, 27, 9, 0, 0))
    )

    results = repository.list()
    assert [a.risk_evaluation_id for a in results] == [3, 2, 1]


def test_list_applies_skip_and_limit():
    session = FakeSession()
    repository = FireAlertRepository(session)
    for i in range(5):
        repository.add(
            _alert(risk_evaluation_id=i + 1, created_at=datetime(2026, 7, 27, 8, i, 0))
        )

    results = repository.list(skip=1, limit=2)
    assert len(results) == 2


# ---- Phase 3D: explicit lifecycle mutations ----------------------------


def test_mark_acknowledged_sets_exactly_lifecycle_fields():
    session = FakeSession()
    repository = FireAlertRepository(session)
    alert = repository.add(_alert())
    acknowledged_at = datetime(2026, 7, 27, 13, 0, 0)

    repository.mark_acknowledged(alert, acknowledged_at=acknowledged_at, acknowledged_by=7)

    assert alert.alert_status == FIRE_ALERT_STATUS_ACKNOWLEDGED
    assert alert.acknowledged_at == acknowledged_at
    assert alert.acknowledged_by == 7
    assert alert.resolved_at is None
    assert alert.resolved_by is None


def test_mark_acknowledged_never_touches_immutable_fields():
    session = FakeSession()
    repository = FireAlertRepository(session)
    alert = repository.add(_alert(risk_score=80, severity="high"))

    repository.mark_acknowledged(
        alert, acknowledged_at=datetime(2026, 7, 27, 13, 0, 0), acknowledged_by=7
    )

    assert alert.risk_score == 80
    assert alert.severity == "high"
    assert alert.risk_evaluation_id == 1
    assert alert.hotspot_id == 1


def test_mark_resolved_sets_exactly_lifecycle_fields():
    session = FakeSession()
    repository = FireAlertRepository(session)
    alert = repository.add(_alert())
    resolved_at = datetime(2026, 7, 27, 14, 0, 0)

    repository.mark_resolved(alert, resolved_at=resolved_at, resolved_by=9)

    assert alert.alert_status == FIRE_ALERT_STATUS_RESOLVED
    assert alert.resolved_at == resolved_at
    assert alert.resolved_by == 9


def test_mark_resolved_leaves_acknowledged_fields_untouched_on_direct_resolve():
    session = FakeSession()
    repository = FireAlertRepository(session)
    alert = repository.add(_alert())

    repository.mark_resolved(alert, resolved_at=datetime(2026, 7, 27, 14, 0, 0), resolved_by=9)

    assert alert.acknowledged_at is None
    assert alert.acknowledged_by is None


def test_mark_acknowledged_and_mark_resolved_never_call_commit_or_rollback():
    session = FakeSession()
    repository = FireAlertRepository(session)
    alert = repository.add(_alert())

    repository.mark_acknowledged(
        alert, acknowledged_at=datetime(2026, 7, 27, 13, 0, 0), acknowledged_by=7
    )
    repository.mark_resolved(alert, resolved_at=datetime(2026, 7, 27, 14, 0, 0), resolved_by=9)

    assert session.commit_count == 0
    assert session.rollback_count == 0


# ---- no update/delete/generic-setter method of any kind ----------------


def test_repository_has_no_update_or_delete_method():
    forbidden_names = (
        "update",
        "delete",
        "remove",
        "hard_delete",
        "purge",
        "apply_changes",
        "set_status",
    )
    for name in forbidden_names:
        assert not hasattr(FireAlertRepository, name)


def test_repository_exposes_exactly_the_approved_public_methods():
    public_methods = {name for name in dir(FireAlertRepository) if not name.startswith("_")}
    assert public_methods == {
        "get_by_risk_evaluation_id",
        "add",
        "get_by_id",
        "get_by_id_for_update",
        "list",
        "mark_acknowledged",
        "mark_resolved",
        # Phase 4B: indexed aggregate reads for the notification summary
        # (see tests/test_fire_alert_repository_notifications.py).
        "count_unseen",
        "count_active",
        "count_open",
        "count_critical_open",
        "get_latest_alert_id",
        "get_last_changed_at",
        "list_after",
    }


# ---- uses SQLAlchemy 2.0 select(), not legacy query() ------------------


def test_repository_uses_select_not_legacy_query():
    source = (
        Path(__file__).resolve().parent.parent
        / "app"
        / "repositories"
        / "fire_alert_repository.py"
    ).read_text(encoding="utf-8")

    assert "db.query(" not in source
    assert ".query(" not in source
    assert "from sqlalchemy import" in source
    assert "select" in source
    assert "self._db.scalar(" in source


def test_repository_never_calls_commit_or_rollback_in_source():
    source = (
        Path(__file__).resolve().parent.parent
        / "app"
        / "repositories"
        / "fire_alert_repository.py"
    ).read_text(encoding="utf-8")
    assert "self._db.commit(" not in source
    assert "self._db.rollback(" not in source
