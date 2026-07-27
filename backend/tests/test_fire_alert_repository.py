from pathlib import Path

import pytest
from sqlalchemy.exc import IntegrityError

from app.models.fire_alert import FireAlert
from app.repositories.fire_alert_repository import FireAlertDuplicateError, FireAlertRepository

# ---- Repository tests only. FakeSession below is a lightweight,
# purpose-built in-memory stand-in for sqlalchemy.orm.Session: no real
# engine, no real database connection, no SQLite, no MySQL, no Docker,
# matching tests/test_hotspot_risk_evaluation_repository.py's own
# established convention.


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
            if obj.alert_id is None:
                obj.alert_id = self._next_alert_id
                self._next_alert_id += 1
            self._alerts[obj.alert_id] = obj
            self._pending.remove(obj)

    def scalar(self, stmt):
        where = stmt.whereclause
        value = where.right.value
        for row in self._alerts.values():
            if row.risk_evaluation_id == value:
                return row
        return None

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
    )
    defaults.update(overrides)
    return FireAlert(**defaults)


# ---- reads ----------------------------------------------------------------


def test_get_by_risk_evaluation_id_returns_none_when_absent():
    session = FakeSession()
    repository = FireAlertRepository(session)
    assert repository.get_by_risk_evaluation_id(999) is None


def test_get_by_risk_evaluation_id_returns_existing_row():
    session = FakeSession()
    repository = FireAlertRepository(session)
    record = repository.add(_alert(risk_evaluation_id=42))

    assert repository.get_by_risk_evaluation_id(42) is record


# ---- writes: flush-only, never commit/rollback -----------------------------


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


# ---- no update/delete/lifecycle-mutation method of any kind ----------------


def test_repository_has_no_update_or_delete_method():
    forbidden_names = (
        "update",
        "delete",
        "remove",
        "hard_delete",
        "purge",
        "acknowledge",
        "resolve",
    )
    for name in forbidden_names:
        assert not hasattr(FireAlertRepository, name)


def test_repository_exposes_exactly_the_approved_public_methods():
    public_methods = {name for name in dir(FireAlertRepository) if not name.startswith("_")}
    assert public_methods == {"get_by_risk_evaluation_id", "add"}


# ---- uses SQLAlchemy 2.0 select(), not legacy query() ----------------------


def test_repository_uses_select_not_legacy_query():
    source = (
        Path(__file__).resolve().parent.parent
        / "app"
        / "repositories"
        / "fire_alert_repository.py"
    ).read_text(encoding="utf-8")

    assert "db.query(" not in source
    assert ".query(" not in source
    assert "from sqlalchemy import select" in source
    assert "self._db.scalar(" in source
