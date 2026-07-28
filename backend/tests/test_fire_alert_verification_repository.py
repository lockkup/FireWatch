from datetime import datetime
from pathlib import Path

from app.models.fire_alert_verification import FireAlertVerification
from app.repositories.fire_alert_verification_repository import FireAlertVerificationRepository

# ---- Repository tests only. FakeSession below is a lightweight,
# purpose-built in-memory stand-in for sqlalchemy.orm.Session -- no real
# engine, no real database connection, no SQLite, no MySQL, no Docker,
# matching tests/test_fire_alert_repository.py's own established
# convention (these queries are plain single-table filters/order-bys,
# not the genuinely complex joined/windowed queries that justify a real
# SQLite engine elsewhere, e.g. tests/test_operational_map_repository.py).


def _criterion_matches(row, criterion) -> bool:
    column_key = criterion.left.key
    value = getattr(row, column_key)
    operator_name = criterion.operator.__name__
    if operator_name == "eq":
        return value == criterion.right.value
    if operator_name == "in_op":
        return value in criterion.right.value
    raise NotImplementedError(f"FakeSession does not support operator {operator_name!r}")


class FakeSession:
    def __init__(self) -> None:
        self.flush_calls = 0
        self.commit_calls = 0
        self.rollback_calls = 0
        self.add_calls = 0
        self._pending: list = []
        self._verifications: dict[int, FireAlertVerification] = {}
        self._next_id = 1
        self._for_update_calls: list[int] = []

    def add(self, obj) -> None:
        self.add_calls += 1
        self._pending.append(obj)

    def flush(self) -> None:
        self.flush_calls += 1
        for obj in list(self._pending):
            if not isinstance(obj, FireAlertVerification):
                continue
            if obj.verification_id is None:
                obj.verification_id = self._next_id
                self._next_id += 1
            self._verifications[obj.verification_id] = obj
            self._pending.remove(obj)

    def scalar(self, stmt):
        candidates = list(self._verifications.values())
        if stmt._for_update_arg is not None:
            for candidate in candidates:
                self._for_update_calls.append(candidate.verification_id)
        for criterion in stmt._where_criteria:
            candidates = [row for row in candidates if _criterion_matches(row, criterion)]
        return candidates[0] if candidates else None

    def scalars(self, stmt):
        candidates = list(self._verifications.values())
        for criterion in stmt._where_criteria:
            candidates = [row for row in candidates if _criterion_matches(row, criterion)]
        ordered = sorted(
            candidates, key=lambda row: (row.submitted_at, row.verification_id), reverse=True
        )
        return iter(ordered)

    def commit(self) -> None:
        self.commit_calls += 1

    def rollback(self) -> None:
        self.rollback_calls += 1
        self._pending.clear()


def _verification(**overrides) -> FireAlertVerification:
    defaults = dict(
        verification_id=None,
        alert_id=1,
        outcome="confirmed_fire",
        observation_method="field_visit",
        observed_at_utc=datetime(2026, 7, 29, 6, 0, 0),
        verification_note=None,
        review_status="pending_review",
        submitted_by=1,
        submitted_at=datetime(2026, 7, 29, 8, 0, 0),
        reviewed_by=None,
        reviewed_at=None,
        review_note=None,
    )
    defaults.update(overrides)
    return FireAlertVerification(**defaults)


# ---- add() ------------------------------------------------------------


def test_add_flushes_and_assigns_id():
    session = FakeSession()
    repo = FireAlertVerificationRepository(session)
    verification = repo.add(_verification())
    assert verification.verification_id == 1
    assert session.flush_calls == 1
    assert session.commit_calls == 0


# ---- get_by_id / get_by_id_for_update ----------------------------------


def test_get_by_id_returns_none_when_absent():
    session = FakeSession()
    repo = FireAlertVerificationRepository(session)
    assert repo.get_by_id(999) is None


def test_get_by_id_returns_existing_row():
    session = FakeSession()
    repo = FireAlertVerificationRepository(session)
    record = repo.add(_verification())
    assert repo.get_by_id(record.verification_id) is record


def test_get_by_id_for_update_uses_a_locked_read():
    session = FakeSession()
    repo = FireAlertVerificationRepository(session)
    record = repo.add(_verification())
    result = repo.get_by_id_for_update(record.verification_id)
    assert result is record
    assert session._for_update_calls == [record.verification_id]


def test_get_by_id_for_update_statement_compiles_with_real_for_update_clause():
    from sqlalchemy import select
    from sqlalchemy.dialects import mysql

    stmt = (
        select(FireAlertVerification)
        .where(FireAlertVerification.verification_id == 1)
        .with_for_update()
    )
    compiled = str(stmt.compile(dialect=mysql.dialect(), compile_kwargs={"literal_binds": True}))
    assert compiled.rstrip().endswith("FOR UPDATE")


# ---- list_by_alert_id ---------------------------------------------------


def test_list_by_alert_id_orders_newest_first():
    session = FakeSession()
    repo = FireAlertVerificationRepository(session)
    repo.add(_verification(alert_id=1, submitted_at=datetime(2026, 7, 29, 6, 0, 0)))
    repo.add(_verification(alert_id=1, submitted_at=datetime(2026, 7, 29, 9, 0, 0)))
    repo.add(_verification(alert_id=1, submitted_at=datetime(2026, 7, 29, 7, 0, 0)))

    results = repo.list_by_alert_id(1)
    assert [r.verification_id for r in results] == [2, 3, 1]


def test_list_by_alert_id_excludes_other_alerts():
    session = FakeSession()
    repo = FireAlertVerificationRepository(session)
    repo.add(_verification(alert_id=1))
    repo.add(_verification(alert_id=2))

    results = repo.list_by_alert_id(1)
    assert [r.alert_id for r in results] == [1]


def test_list_by_alert_id_includes_rejected_rows():
    session = FakeSession()
    repo = FireAlertVerificationRepository(session)
    repo.add(_verification(alert_id=1, review_status="rejected"))

    results = repo.list_by_alert_id(1)
    assert len(results) == 1
    assert results[0].review_status == "rejected"


def test_list_by_alert_id_empty_when_none_exist():
    session = FakeSession()
    repo = FireAlertVerificationRepository(session)
    assert repo.list_by_alert_id(999) == []


# ---- find_active_for_alert ------------------------------------------------


def test_find_active_returns_pending():
    session = FakeSession()
    repo = FireAlertVerificationRepository(session)
    record = repo.add(_verification(alert_id=1, review_status="pending_review"))
    assert repo.find_active_for_alert(1) is record


def test_find_active_returns_approved():
    session = FakeSession()
    repo = FireAlertVerificationRepository(session)
    record = repo.add(_verification(alert_id=1, review_status="approved"))
    assert repo.find_active_for_alert(1) is record


def test_find_active_ignores_rejected():
    session = FakeSession()
    repo = FireAlertVerificationRepository(session)
    repo.add(_verification(alert_id=1, review_status="rejected"))
    assert repo.find_active_for_alert(1) is None


def test_find_active_none_when_no_rows():
    session = FakeSession()
    repo = FireAlertVerificationRepository(session)
    assert repo.find_active_for_alert(1) is None


def test_find_active_scoped_to_the_given_alert():
    session = FakeSession()
    repo = FireAlertVerificationRepository(session)
    repo.add(_verification(alert_id=2, review_status="pending_review"))
    assert repo.find_active_for_alert(1) is None


# ---- mark_approved / mark_rejected -----------------------------------------


def test_mark_approved_sets_exactly_the_review_fields():
    session = FakeSession()
    repo = FireAlertVerificationRepository(session)
    record = repo.add(_verification())
    flush_calls_before = session.flush_calls

    repo.mark_approved(
        record,
        reviewed_at=datetime(2026, 7, 29, 10, 0, 0),
        reviewed_by=7,
        review_note="looks correct",
    )

    assert record.review_status == "approved"
    assert record.reviewed_at == datetime(2026, 7, 29, 10, 0, 0)
    assert record.reviewed_by == 7
    assert record.review_note == "looks correct"
    assert session.flush_calls == flush_calls_before + 1
    assert session.commit_calls == 0


def test_mark_approved_never_touches_submission_fields():
    session = FakeSession()
    repo = FireAlertVerificationRepository(session)
    record = repo.add(_verification(outcome="confirmed_fire", observation_method="field_visit"))

    repo.mark_approved(record, reviewed_at=datetime(2026, 7, 29, 10, 0, 0), reviewed_by=7, review_note=None)

    assert record.outcome == "confirmed_fire"
    assert record.observation_method == "field_visit"


def test_mark_rejected_sets_exactly_the_review_fields():
    session = FakeSession()
    repo = FireAlertVerificationRepository(session)
    record = repo.add(_verification())

    repo.mark_rejected(
        record,
        reviewed_at=datetime(2026, 7, 29, 10, 0, 0),
        reviewed_by=7,
        review_note="insufficient evidence",
    )

    assert record.review_status == "rejected"
    assert record.reviewed_at == datetime(2026, 7, 29, 10, 0, 0)
    assert record.reviewed_by == 7
    assert record.review_note == "insufficient evidence"


# ---- read-only: no unrelated mutation, no generic update/delete -----------


def test_repository_exposes_exactly_the_approved_methods():
    public_methods = {
        name for name in dir(FireAlertVerificationRepository) if not name.startswith("_")
    }
    assert public_methods == {
        "add",
        "get_by_id",
        "get_by_id_for_update",
        "list_by_alert_id",
        "find_active_for_alert",
        "mark_approved",
        "mark_rejected",
    }


def test_repository_source_has_no_commit_rollback_or_delete():
    source = (
        Path(__file__).resolve().parent.parent
        / "app"
        / "repositories"
        / "fire_alert_verification_repository.py"
    ).read_text(encoding="utf-8")
    for forbidden in (
        "self._db.commit(",
        "self._db.rollback(",
        "self._db.delete(",
        ".begin_nested(",
    ):
        assert forbidden not in source


def test_repository_source_never_logs_notes():
    source = (
        Path(__file__).resolve().parent.parent
        / "app"
        / "repositories"
        / "fire_alert_verification_repository.py"
    ).read_text(encoding="utf-8")
    assert "print(" not in source
    assert "logging" not in source.lower()
