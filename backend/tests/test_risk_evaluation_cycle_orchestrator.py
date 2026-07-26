from datetime import datetime
from types import SimpleNamespace

import pytest

from app.core.config import Settings
from app.services.hotspot_risk_evaluation_service import (
    HotspotNotFoundForEvaluationError,
    HotspotRiskEvaluationPersistenceError,
    MissingActiveRiskPolicyForEvaluationError,
)
from app.services.risk_evaluation_cycle_orchestrator import (
    RiskEvaluationCycleOrchestrator,
    RiskEvaluationCycleResult,
)

# ---- Orchestrator tests only. Every dependency (worker-status
# repository, candidate repository, HotspotRiskEvaluationService) is a
# small hand-written fake injected through the constructor -- no real
# database, no real MySQL, no Docker. Matches
# tests/test_hotspot_ingestion_orchestrator.py's own established
# FakeDb/Fake*Repository convention exactly.


class FakeDb:
    def __init__(self) -> None:
        self.commit_count = 0
        self.rollback_count = 0

    def commit(self) -> None:
        self.commit_count += 1

    def rollback(self) -> None:
        self.rollback_count += 1


class FakeStatusRepository:
    def __init__(
        self,
        *,
        is_enabled: bool = True,
        is_running: bool = False,
        last_success_at: datetime | None = None,
        consecutive_failures: int = 0,
        claim_result: bool = True,
        raise_on_first_initialize: Exception | None = None,
    ) -> None:
        self.row = SimpleNamespace(
            worker_name="risk_evaluation",
            is_enabled=is_enabled,
            is_running=is_running,
            last_success_at=last_success_at,
            consecutive_failures=consecutive_failures,
        )
        self.claim_result = claim_result
        self.claim_calls: list[dict] = []
        self.heartbeat_calls: list[datetime] = []
        self.finalize_calls: list[dict] = []
        self._raise_on_first_initialize = raise_on_first_initialize
        self.initialize_call_count = 0

    def initialize_if_absent(self, worker_name: str):
        self.initialize_call_count += 1
        if self.initialize_call_count == 1 and self._raise_on_first_initialize is not None:
            raise self._raise_on_first_initialize
        return self.row

    def try_claim(self, worker_name: str, *, now, stale_before) -> bool:
        self.claim_calls.append({"now": now, "stale_before": stale_before})
        return self.claim_result

    def heartbeat(self, worker_name: str, *, now) -> None:
        self.heartbeat_calls.append(now)

    def finalize(self, worker_name: str, **kwargs) -> None:
        self.finalize_calls.append(kwargs)


class FakeCandidateRepository:
    def __init__(self, *, incremental_pages=None, backfill_pages=None) -> None:
        self._incremental_pages = list(incremental_pages or [])
        self._backfill_pages = list(backfill_pages or [])
        self.incremental_calls: list[tuple] = []
        self.backfill_calls: list[tuple] = []

    def list_incremental_candidates(self, policy_id: int, *, after_hotspot_id, limit):
        self.incremental_calls.append((policy_id, after_hotspot_id, limit))
        page = self._incremental_pages.pop(0) if self._incremental_pages else []
        return page[:limit]  # mirrors the real repository's SQL LIMIT semantics

    def list_backfill_candidates(self, *, after_hotspot_id, limit):
        self.backfill_calls.append((after_hotspot_id, limit))
        page = self._backfill_pages.pop(0) if self._backfill_pages else []
        return page[:limit]


_POLICY_SNAPSHOT = (SimpleNamespace(policy_id=1), SimpleNamespace(policy_version="phase3a-v1"))


class FakeEvaluationService:
    def __init__(self, *, policy_error: Exception | None = None, per_hotspot_outcome=None) -> None:
        self._policy_error = policy_error
        self._per_hotspot_outcome = per_hotspot_outcome or {}
        self.load_snapshot_call_count = 0
        self.evaluate_many_calls: list[tuple] = []

    def load_active_policy_snapshot(self):
        self.load_snapshot_call_count += 1
        if self._policy_error is not None:
            raise self._policy_error
        return _POLICY_SNAPSHOT

    def evaluate_many(self, hotspot_ids, *, policy_snapshot):
        self.evaluate_many_calls.append((list(hotspot_ids), policy_snapshot))
        results = []
        for hotspot_id in hotspot_ids:
            outcome = self._per_hotspot_outcome.get(hotspot_id, "ok")
            if isinstance(outcome, Exception):
                raise outcome
            results.append(SimpleNamespace(hotspot_id=hotspot_id, evaluation_status=outcome))
        return results


def _settings(**overrides) -> Settings:
    defaults = dict(
        DATABASE_NAME="firewatch_db",
        DATABASE_URL="mysql+pymysql://user:pw@127.0.0.1:3306/firewatch_db",
        RISK_EVALUATION_INTERVAL_MINUTES=60,
        RISK_EVALUATION_BATCH_SIZE=200,
    )
    defaults.update(overrides)
    return Settings(**defaults)


def _build_orchestrator(
    *,
    status_repository=None,
    candidate_repository=None,
    evaluation_service=None,
    settings=None,
    now=None,
):
    db = FakeDb()
    status_repository = status_repository or FakeStatusRepository()
    candidate_repository = candidate_repository or FakeCandidateRepository()
    evaluation_service = evaluation_service or FakeEvaluationService()
    now_fn = (lambda: now) if now is not None else None

    kwargs = dict(
        settings=settings or _settings(),
        status_repository=status_repository,
        candidate_repository=candidate_repository,
        evaluation_service=evaluation_service,
    )
    if now_fn is not None:
        kwargs["now_fn"] = now_fn

    orchestrator = RiskEvaluationCycleOrchestrator(db, **kwargs)
    return orchestrator, db, status_repository, candidate_repository, evaluation_service


_NOW = datetime(2026, 1, 1, 12, 0, 0)


# ============================================================================
# claim / disabled / skip
# ============================================================================


def test_disabled_worker_never_attempts_claim_and_reports_success():
    status = FakeStatusRepository(is_enabled=False)
    orchestrator, db, status, candidates, evaluations = _build_orchestrator(
        status_repository=status, now=_NOW
    )

    result = orchestrator.run_cycle(mode="incremental", batch_size=100)

    assert result.runner_outcome == "success"
    assert status.claim_calls == []
    assert evaluations.load_snapshot_call_count == 0
    assert candidates.incremental_calls == []
    assert status.finalize_calls[-1]["last_status"] == "success"
    assert status.finalize_calls[-1]["consecutive_failures"] == 0


def test_fresh_claim_rejected_reports_skipped_already_running():
    status = FakeStatusRepository(claim_result=False)
    orchestrator, *_rest, evaluations = _build_orchestrator(status_repository=status, now=_NOW)

    result = orchestrator.run_cycle(mode="incremental", batch_size=100)

    assert result.runner_outcome == "skipped_already_running"
    assert evaluations.load_snapshot_call_count == 0
    assert status.finalize_calls == []  # claim never succeeded -- nothing to finalize


def test_successful_claim_proceeds_and_finalizes():
    status = FakeStatusRepository(claim_result=True)
    orchestrator, db, status, candidates, evaluations = _build_orchestrator(
        status_repository=status, now=_NOW
    )

    result = orchestrator.run_cycle(mode="incremental", batch_size=100)

    assert len(status.claim_calls) == 1
    assert result.runner_outcome == "success"
    assert status.finalize_calls[-1]["last_status"] == "success"


def test_singleton_row_race_retried_after_rollback():
    # Reproduces the real Scratch-MySQL-discovered defect: a concurrent
    # first-creation race can leave initialize_if_absent()'s own
    # internal recovery unable to see the winning row (a stale
    # REPEATABLE READ snapshot), so the repository call raises. The
    # orchestrator must roll back and retry once, rather than letting
    # the exception escape or leaving the transaction unusable.
    from sqlalchemy.exc import IntegrityError

    status = FakeStatusRepository(
        raise_on_first_initialize=IntegrityError("INSERT ...", {}, Exception("Duplicate entry"))
    )
    orchestrator, db, status, candidates, evaluations = _build_orchestrator(
        status_repository=status, now=_NOW
    )

    result = orchestrator.run_cycle(mode="incremental", batch_size=100)

    assert status.initialize_call_count == 2
    assert db.rollback_count == 1
    assert result.runner_outcome == "success"  # the retry succeeded normally


# ============================================================================
# policy snapshot loaded exactly once per cycle
# ============================================================================


def test_missing_active_policy_aborts_before_any_candidate_selection():
    candidates = FakeCandidateRepository(incremental_pages=[[1, 2, 3]])
    evaluations = FakeEvaluationService(
        policy_error=MissingActiveRiskPolicyForEvaluationError("no active policy")
    )
    orchestrator, db, status, candidates, evaluations = _build_orchestrator(
        candidate_repository=candidates, evaluation_service=evaluations, now=_NOW
    )

    result = orchestrator.run_cycle(mode="incremental", batch_size=100)

    assert result.runner_outcome == "configuration_error"
    assert candidates.incremental_calls == []  # never even selected
    assert evaluations.evaluate_many_calls == []
    assert status.finalize_calls[-1]["last_status"] == "failed"
    assert status.finalize_calls[-1]["consecutive_failures"] == 1
    assert status.finalize_calls[-1]["last_success_at"] is None  # preserved


def test_policy_loaded_exactly_once_across_multiple_batches():
    candidates = FakeCandidateRepository(incremental_pages=[[1, 2], [3], []])
    evaluations = FakeEvaluationService()
    orchestrator, *_rest, evaluations = _build_orchestrator(
        candidate_repository=candidates, evaluation_service=evaluations, now=_NOW
    )

    result = orchestrator.run_cycle(mode="incremental", batch_size=2)

    assert result.candidates_attempted == 3
    assert evaluations.load_snapshot_call_count == 1
    # Every evaluate_many() call reuses the identical snapshot object.
    snapshots_used = {id(call[1]) for call in evaluations.evaluate_many_calls}
    assert len(snapshots_used) == 1


def test_evaluate_many_called_once_per_hotspot_with_shared_snapshot():
    candidates = FakeCandidateRepository(incremental_pages=[[1, 2, 3]])
    evaluations = FakeEvaluationService()
    orchestrator, *_rest, evaluations = _build_orchestrator(
        candidate_repository=candidates, evaluation_service=evaluations, now=_NOW
    )

    orchestrator.run_cycle(mode="incremental", batch_size=100)

    assert [call[0] for call in evaluations.evaluate_many_calls] == [[1], [2], [3]]


# ============================================================================
# ordering / pagination / batch size
# ============================================================================


def test_keyset_pagination_advances_after_hotspot_id_between_pages():
    candidates = FakeCandidateRepository(incremental_pages=[[1, 2], [5, 9], []])
    orchestrator, *_rest = _build_orchestrator(candidate_repository=candidates, now=_NOW)

    orchestrator.run_cycle(mode="incremental", batch_size=2)

    assert candidates.incremental_calls[0] == (1, None, 2)
    assert candidates.incremental_calls[1] == (1, 2, 2)
    assert candidates.incremental_calls[2] == (1, 9, 2)


def test_bounded_batch_size_passed_through_to_candidate_repository():
    candidates = FakeCandidateRepository(incremental_pages=[[]])
    orchestrator, *_rest = _build_orchestrator(candidate_repository=candidates, now=_NOW)

    orchestrator.run_cycle(mode="incremental", batch_size=37)

    assert candidates.incremental_calls[0][2] == 37


def test_max_hotspots_bounds_total_attempted_across_batches():
    candidates = FakeCandidateRepository(incremental_pages=[[1, 2, 3, 4, 5]])
    evaluations = FakeEvaluationService()
    orchestrator, *_rest, evaluations = _build_orchestrator(
        candidate_repository=candidates, evaluation_service=evaluations, now=_NOW
    )

    result = orchestrator.run_cycle(mode="incremental", batch_size=100, max_hotspots=3)

    # Only the first 3 of the returned page are ever evaluated.
    assert result.candidates_attempted == 3
    assert [call[0][0] for call in evaluations.evaluate_many_calls] == [1, 2, 3]


# ============================================================================
# backfill mode
# ============================================================================


def test_backfill_mode_uses_backfill_candidate_query():
    candidates = FakeCandidateRepository(backfill_pages=[[1, 2], []])
    orchestrator, *_rest = _build_orchestrator(candidate_repository=candidates, now=_NOW)

    orchestrator.run_cycle(mode="backfill", batch_size=2)

    assert candidates.backfill_calls[0] == (None, 2)
    assert candidates.incremental_calls == []


# ============================================================================
# heartbeat
# ============================================================================


def test_heartbeat_recorded_once_per_batch():
    candidates = FakeCandidateRepository(incremental_pages=[[1], [2], []])
    status = FakeStatusRepository()
    orchestrator, *_rest = _build_orchestrator(
        status_repository=status, candidate_repository=candidates, now=_NOW
    )

    orchestrator.run_cycle(mode="incremental", batch_size=1)

    assert len(status.heartbeat_calls) == 2  # two non-empty batches


def test_heartbeat_not_recorded_for_empty_cycle():
    status = FakeStatusRepository()
    orchestrator, *_rest = _build_orchestrator(status_repository=status, now=_NOW)

    orchestrator.run_cycle(mode="incremental", batch_size=100)

    assert status.heartbeat_calls == []


# ============================================================================
# outcome classification
# ============================================================================


def test_empty_candidate_set_is_success_and_preserves_last_success_at():
    previous_success = datetime(2025, 12, 1)
    status = FakeStatusRepository(last_success_at=previous_success)
    orchestrator, *_rest = _build_orchestrator(status_repository=status, now=_NOW)

    result = orchestrator.run_cycle(mode="incremental", batch_size=100)

    assert result.runner_outcome == "success"
    assert result.candidates_attempted == 0
    assert status.finalize_calls[-1]["last_success_at"] == previous_success
    assert status.finalize_calls[-1]["consecutive_failures"] == 0


def test_configuration_error_and_outside_scope_evaluations_count_as_processed():
    candidates = FakeCandidateRepository(incremental_pages=[[1, 2]])
    evaluations = FakeEvaluationService(
        per_hotspot_outcome={1: "configuration_error", 2: "outside_monitoring_scope"}
    )
    orchestrator, *_rest = _build_orchestrator(
        candidate_repository=candidates, evaluation_service=evaluations, now=_NOW
    )

    result = orchestrator.run_cycle(mode="incremental", batch_size=100)

    # Neither status raised an exception -- both count as successfully
    # processed (approved Phase 3B3 architecture decision 4).
    assert result.runner_outcome == "success"
    assert result.candidates_succeeded == 2
    assert result.candidates_failed == 0


def test_isolated_per_hotspot_failure_continues_and_reports_partial_failure():
    candidates = FakeCandidateRepository(incremental_pages=[[1, 2, 3]])
    evaluations = FakeEvaluationService(
        per_hotspot_outcome={2: HotspotRiskEvaluationPersistenceError("boom")}
    )
    orchestrator, db, status, *_rest = _build_orchestrator(
        candidate_repository=candidates, evaluation_service=evaluations, now=_NOW
    )

    result = orchestrator.run_cycle(mode="incremental", batch_size=100)

    assert result.runner_outcome == "partial_failure"
    assert result.candidates_attempted == 3
    assert result.candidates_succeeded == 2
    assert result.candidates_failed == 1
    # hotspot 3 was still attempted after hotspot 2's isolated failure.
    assert [call[0][0] for call in evaluations.evaluate_many_calls] == [1, 2, 3]
    assert status.finalize_calls[-1]["consecutive_failures"] == 0


def test_hotspot_not_found_is_also_an_isolated_failure():
    candidates = FakeCandidateRepository(incremental_pages=[[1, 2]])
    evaluations = FakeEvaluationService(
        per_hotspot_outcome={1: HotspotNotFoundForEvaluationError(1)}
    )
    orchestrator, *_rest = _build_orchestrator(
        candidate_repository=candidates, evaluation_service=evaluations, now=_NOW
    )

    result = orchestrator.run_cycle(mode="incremental", batch_size=100)

    assert result.runner_outcome == "partial_failure"
    assert result.candidates_failed == 1


def test_complete_failure_increments_consecutive_failures_and_preserves_last_success_at():
    previous_success = datetime(2025, 12, 1)
    candidates = FakeCandidateRepository(incremental_pages=[[1, 2]])
    evaluations = FakeEvaluationService(
        per_hotspot_outcome={
            1: HotspotRiskEvaluationPersistenceError("boom"),
            2: HotspotRiskEvaluationPersistenceError("boom"),
        }
    )
    status = FakeStatusRepository(last_success_at=previous_success, consecutive_failures=4)
    orchestrator, *_rest = _build_orchestrator(
        status_repository=status, candidate_repository=candidates, evaluation_service=evaluations, now=_NOW
    )

    result = orchestrator.run_cycle(mode="incremental", batch_size=100)

    assert result.runner_outcome == "failed"
    assert status.finalize_calls[-1]["last_status"] == "failed"
    assert status.finalize_calls[-1]["consecutive_failures"] == 5
    assert status.finalize_calls[-1]["last_success_at"] == previous_success


def test_unexpected_exception_aborts_cycle_and_finalizes_failed():
    candidates = FakeCandidateRepository(incremental_pages=[[1, 2, 3]])
    evaluations = FakeEvaluationService(per_hotspot_outcome={2: RuntimeError("unexpected")})
    orchestrator, db, status, *_rest = _build_orchestrator(
        candidate_repository=candidates, evaluation_service=evaluations, now=_NOW
    )

    with pytest.raises(RuntimeError):
        orchestrator.run_cycle(mode="incremental", batch_size=100)

    assert status.finalize_calls[-1]["last_status"] == "failed"
    assert status.finalize_calls[-1]["consecutive_failures"] == 1
    assert db.rollback_count == 1
    # hotspot 3 was never reached -- an unexpected failure is NOT
    # isolated the way HotspotRiskEvaluationPersistenceError is.
    assert [call[0][0] for call in evaluations.evaluate_many_calls] == [1, 2]


# ============================================================================
# next_scheduled_at determinism
# ============================================================================


def test_next_scheduled_at_deterministic_from_injected_clock():
    orchestrator, *_rest, evaluations = _build_orchestrator(
        settings=_settings(RISK_EVALUATION_INTERVAL_MINUTES=45), now=_NOW
    )
    status = _rest[1]

    orchestrator.run_cycle(mode="incremental", batch_size=100)

    from datetime import timedelta

    assert status.finalize_calls[-1]["next_scheduled_at"] == _NOW + timedelta(minutes=45)


# ============================================================================
# no evaluation table mutation surface, no worker/scheduler-forbidden imports
# ============================================================================


def test_module_has_no_forbidden_integration_surface():
    from pathlib import Path

    source = (
        Path(__file__).resolve().parent.parent
        / "app"
        / "services"
        / "risk_evaluation_cycle_orchestrator.py"
    ).read_text(encoding="utf-8")
    import_lines = [
        line
        for line in source.splitlines()
        if line.startswith("from app.") or line.startswith("import app.")
    ]
    forbidden_module_substrings = (
        "app.api",
        "app.routers",
        "app.integrations.firms",
        "app.models.provider_sync_status",
        "app.repositories.provider_sync_status_repository",
    )
    for line in import_lines:
        for token in forbidden_module_substrings:
            assert token not in line
    assert "fastapi" not in source.lower()
    assert "apscheduler" not in source.lower()
    assert "celery" not in source.lower()
