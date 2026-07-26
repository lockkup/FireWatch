from pathlib import Path

import pytest
from sqlalchemy.exc import IntegrityError

from app.models.hotspot_risk_evaluation import HotspotRiskEvaluation
from app.repositories.hotspot_risk_evaluation_repository import (
    HotspotRiskEvaluationDuplicateError,
    HotspotRiskEvaluationRepository,
)

# ---- Repository tests only. FakeSession below is a lightweight,
# purpose-built in-memory stand-in for sqlalchemy.orm.Session: no real
# engine, no real database connection, no SQLite, no MySQL, no Docker,
# matching the established convention in tests/test_hotspot_repository.py
# and tests/test_risk_scoring_policy_repository.py.


class _NoOpNestedTransaction:
    def __enter__(self) -> "_NoOpNestedTransaction":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


def _flatten_predicates(whereclause) -> dict:
    """Flattens a (possibly chained, implicitly AND-ed) SQLAlchemy
    whereclause into a plain {column_key: value} dict -- handles both a
    single .where() call and several chained .where() calls, which
    HotspotRiskEvaluationRepository.find_by_unique_identity() relies on
    for its compound (hotspot_id, policy_id, input_fingerprint) lookup."""
    clauses = getattr(whereclause, "clauses", None)
    if clauses is not None:
        predicates: dict = {}
        for clause in clauses:
            predicates.update(_flatten_predicates(clause))
        return predicates
    return {whereclause.left.key: whereclause.right.value}


class FakeSession:
    def __init__(self) -> None:
        self.commit_count = 0
        self.rollback_count = 0
        self._pending: list = []
        self._evaluations: dict[int, HotspotRiskEvaluation] = {}
        self._next_evaluation_id = 1
        self.force_error_on_next_flush: Exception | None = None

    def add(self, obj) -> None:
        self._pending.append(obj)

    def flush(self) -> None:
        for obj in list(self._pending):
            if not isinstance(obj, HotspotRiskEvaluation):
                continue
            if self.force_error_on_next_flush is not None:
                error = self.force_error_on_next_flush
                self.force_error_on_next_flush = None
                self._pending.remove(obj)
                raise error
            duplicate = any(
                e.hotspot_id == obj.hotspot_id
                and e.policy_id == obj.policy_id
                and e.input_fingerprint == obj.input_fingerprint
                for e in self._evaluations.values()
            )
            if duplicate:
                self._pending.remove(obj)
                raise IntegrityError(
                    "INSERT INTO hotspot_risk_evaluation ...",
                    {},
                    Exception("Duplicate entry for key 'uq_hotspot_risk_evaluation_identity'"),
                )
            if obj.evaluation_id is None:
                obj.evaluation_id = self._next_evaluation_id
                self._next_evaluation_id += 1
            self._evaluations[obj.evaluation_id] = obj
            self._pending.remove(obj)

    def scalar(self, stmt):
        predicates = _flatten_predicates(stmt.whereclause)
        for row in self._evaluations.values():
            if all(getattr(row, key) == value for key, value in predicates.items()):
                return row
        return None

    def begin_nested(self) -> _NoOpNestedTransaction:
        return _NoOpNestedTransaction()

    def commit(self) -> None:
        self.commit_count += 1

    def rollback(self) -> None:
        self.rollback_count += 1
        self._pending.clear()


def _evaluation(**overrides) -> HotspotRiskEvaluation:
    defaults = dict(
        hotspot_id=1,
        policy_id=1,
        policy_version="phase3a-v1",
        input_fingerprint="a" * 64,
        evaluation_status="scored",
        monitoring_area_id=1,
        zone_id=1,
        base_score=40,
        zone_adjustment=5,
        raw_score=45,
        final_score=45,
        risk_level="medium",
        contributions=[{"rule_code": "base_area_type", "points": 40, "reason_code": "x"}],
        reason_codes=["base_area_type_score_applied"],
        confirmed_normal_source_ids=[],
        valid_permission_ids=[],
        requires_full_evaluation=True,
    )
    defaults.update(overrides)
    return HotspotRiskEvaluation(**defaults)


# ---- reads ----------------------------------------------------------------


def test_get_by_id_returns_none_when_absent():
    session = FakeSession()
    repository = HotspotRiskEvaluationRepository(session)
    assert repository.get_by_id(999) is None


def test_get_by_id_returns_existing_row():
    session = FakeSession()
    repository = HotspotRiskEvaluationRepository(session)
    record = repository.add(_evaluation())
    assert repository.get_by_id(record.evaluation_id) is record


def test_find_by_unique_identity_returns_none_when_absent():
    session = FakeSession()
    repository = HotspotRiskEvaluationRepository(session)
    assert repository.find_by_unique_identity(1, 1, "a" * 64) is None


def test_find_by_unique_identity_returns_matching_row():
    session = FakeSession()
    repository = HotspotRiskEvaluationRepository(session)
    record = repository.add(_evaluation(hotspot_id=7, policy_id=3, input_fingerprint="b" * 64))

    found = repository.find_by_unique_identity(7, 3, "b" * 64)

    assert found is record


def test_find_by_unique_identity_requires_all_three_fields_to_match():
    session = FakeSession()
    repository = HotspotRiskEvaluationRepository(session)
    repository.add(_evaluation(hotspot_id=1, policy_id=1, input_fingerprint="c" * 64))

    # Same hotspot_id/policy_id, different fingerprint -- must not match.
    assert repository.find_by_unique_identity(1, 1, "d" * 64) is None
    # Same hotspot_id/fingerprint, different policy_id -- must not match.
    assert repository.find_by_unique_identity(1, 2, "c" * 64) is None


# ---- writes: flush-only, never commit/rollback ---------------------------


def test_add_inserts_new_row_and_assigns_id():
    session = FakeSession()
    repository = HotspotRiskEvaluationRepository(session)
    evaluation = _evaluation()

    result = repository.add(evaluation)

    assert result is evaluation
    assert evaluation.evaluation_id == 1
    assert session.commit_count == 0
    assert session.rollback_count == 0


def test_add_raises_duplicate_error_on_identity_race():
    session = FakeSession()
    repository = HotspotRiskEvaluationRepository(session)
    existing = repository.add(_evaluation(hotspot_id=5, policy_id=2, input_fingerprint="e" * 64))
    racer = _evaluation(hotspot_id=5, policy_id=2, input_fingerprint="e" * 64)

    with pytest.raises(HotspotRiskEvaluationDuplicateError) as excinfo:
        repository.add(racer)

    assert excinfo.value.hotspot_id == 5
    assert excinfo.value.policy_id == 2
    assert excinfo.value.input_fingerprint == "e" * 64
    assert excinfo.value.__cause__ is not None
    assert isinstance(excinfo.value.__cause__, IntegrityError)
    # The loser was never actually stored.
    assert repository.find_by_unique_identity(5, 2, "e" * 64) is existing


def test_add_reraises_unrelated_integrity_error():
    session = FakeSession()
    repository = HotspotRiskEvaluationRepository(session)
    session.force_error_on_next_flush = IntegrityError(
        "INSERT INTO hotspot_risk_evaluation ...",
        {},
        Exception("Cannot add or update a child row: a foreign key constraint fails"),
    )
    evaluation = _evaluation(hotspot_id=9, policy_id=1, input_fingerprint="f" * 64)

    with pytest.raises(IntegrityError):
        repository.add(evaluation)

    # Confirms this was not misclassified as an identity conflict.
    assert repository.find_by_unique_identity(9, 1, "f" * 64) is None


def test_repository_never_calls_commit_or_rollback():
    session = FakeSession()
    repository = HotspotRiskEvaluationRepository(session)

    evaluation = repository.add(_evaluation())
    repository.get_by_id(evaluation.evaluation_id)
    repository.find_by_unique_identity(
        evaluation.hotspot_id, evaluation.policy_id, evaluation.input_fingerprint
    )

    assert session.commit_count == 0
    assert session.rollback_count == 0


# ---- no update/delete method of any kind ---------------------------------


def test_repository_has_no_update_or_delete_method():
    forbidden_names = ("update", "delete", "remove", "hard_delete", "purge", "deactivate")
    for name in forbidden_names:
        assert not hasattr(HotspotRiskEvaluationRepository, name)


def test_repository_exposes_exactly_the_approved_public_methods():
    public_methods = {
        name for name in dir(HotspotRiskEvaluationRepository) if not name.startswith("_")
    }
    assert public_methods == {"get_by_id", "find_by_unique_identity", "add"}


# ---- uses SQLAlchemy 2.0 select(), not legacy query() ----------------------


def test_repository_uses_select_not_legacy_query():
    source = Path(__file__).resolve().parent.parent.joinpath(
        "app", "repositories", "hotspot_risk_evaluation_repository.py"
    ).read_text(encoding="utf-8")

    assert "db.query(" not in source
    assert ".query(" not in source
    assert "from sqlalchemy import select" in source
    assert "self._db.scalar(" in source
