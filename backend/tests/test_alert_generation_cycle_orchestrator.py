from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from app.core.config import Settings
from app.services.alert_generation_cycle_orchestrator import (
    AlertGenerationCycleOrchestrator,
    AlertGenerationCycleResult,
    MissingEvaluationForAlertGenerationError,
)
from app.services.alert_generation_service import FireAlertPersistenceError

# ---- Orchestrator tests only. Every dependency (worker-status
# repository, candidate repository, evaluation repository, alert
# generation service) is a small hand-written fake injected through the
# constructor -- no real database, no real MySQL, no Docker. Matches
# tests/test_risk_evaluation_cycle_orchestrator.py's own established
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
            worker_name="alert_generation",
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

    def list_incremental_candidates(self, *, after_evaluation_id, limit):
        self.incremental_calls.append((after_evaluation_id, limit))
        page = self._incremental_pages.pop(0) if self._incremental_pages else []
        return page[:limit]

    def list_backfill_candidates(self, *, after_evaluation_id, limit):
        self.backfill_calls.append((after_evaluation_id, limit))
        page = self._backfill_pages.pop(0) if self._backfill_pages else []
        return page[:limit]


class FakeEvaluationRepository:
    def __init__(self, evaluations_by_id: dict[int, object] | None = None) -> None:
        self._evaluations = dict(evaluations_by_id or {})
        self.get_by_id_calls: list[int] = []

    def get_by_id(self, evaluation_id: int):
        self.get_by_id_calls.append(evaluation_id)
        if evaluation_id in self._evaluations:
            return self._evaluations[evaluation_id]
        return SimpleNamespace(evaluation_id=evaluation_id)


class FakeAlertService:
    def __init__(self, *, per_evaluation_outcome: dict | None = None) -> None:
        self._per_evaluation_outcome = per_evaluation_outcome or {}
        self.generate_calls: list[int] = []

    def generate_for_evaluation(self, evaluation):
        self.generate_calls.append(evaluation.evaluation_id)
        outcome = self._per_evaluation_outcome.get(evaluation.evaluation_id, "created")
        if isinstance(outcome, Exception):
            raise outcome
        return SimpleNamespace(outcome=outcome)


def _settings(**overrides) -> Settings:
    defaults = dict(
        DATABASE_NAME="firewatch_db",
        DATABASE_URL="mysql+pymysql://user:pw@127.0.0.1:3306/firewatch_db",
        ALERT_GENERATION_INTERVAL_MINUTES=60,
        ALERT_GENERATION_BATCH_SIZE=200,
    )
    defaults.update(overrides)
    return Settings(**defaults)


def _build_orchestrator(
    *,
    status_repository=None,
    candidate_repository=None,
    evaluation_repository=None,
    alert_service=None,
    settings=None,
    now=None,
):
    db = FakeDb()
    status_repository = status_repository or FakeStatusRepository()
    candidate_repository = candidate_repository or FakeCandidateRepository()
    evaluation_repository = evaluation_repository or FakeEvaluationRepository()
    alert_service = alert_service or FakeAlertService()
    now_fn = (lambda: now) if now is not None else None

    kwargs = dict(
        settings=settings or _settings(),
        status_repository=status_repository,
        candidate_repository=candidate_repository,
        evaluation_repository=evaluation_repository,
        alert_service=alert_service,
    )
    if now_fn is not None:
        kwargs["now_fn"] = now_fn

    orchestrator = AlertGenerationCycleOrchestrator(db, **kwargs)
    return orchestrator, db, status_repository, candidate_repository, evaluation_repository, alert_service


_NOW = datetime(2026, 1, 1, 12, 0, 0)


# ============================================================================
# claim / disabled / skip
# ============================================================================


def test_disabled_worker_never_attempts_claim_and_reports_success():
    status = FakeStatusRepository(is_enabled=False)
    orchestrator, db, status, candidates, evaluations, alerts = _build_orchestrator(
        status_repository=status, now=_NOW
    )

    result = orchestrator.run_cycle(mode="incremental", batch_size=100)

    assert result.runner_outcome == "success"
    assert status.claim_calls == []
    assert candidates.incremental_calls == []
    assert status.finalize_calls[-1]["last_status"] == "success"
    assert status.finalize_calls[-1]["consecutive_failures"] == 0


def test_fresh_claim_rejected_reports_skipped_already_running():
    status = FakeStatusRepository(claim_result=False)
    orchestrator, *_rest = _build_orchestrator(status_repository=status, now=_NOW)

    result = orchestrator.run_cycle(mode="incremental", batch_size=100)

    assert result.runner_outcome == "skipped_already_running"
    assert status.finalize_calls == []


def test_successful_claim_proceeds_and_finalizes():
    status = FakeStatusRepository(claim_result=True)
    orchestrator, *_rest = _build_orchestrator(status_repository=status, now=_NOW)

    result = orchestrator.run_cycle(mode="incremental", batch_size=100)

    assert len(status.claim_calls) == 1
    assert result.runner_outcome == "success"
    assert status.finalize_calls[-1]["last_status"] == "success"


def test_singleton_row_race_retried_after_rollback():
    from sqlalchemy.exc import IntegrityError

    status = FakeStatusRepository(
        raise_on_first_initialize=IntegrityError("INSERT ...", {}, Exception("Duplicate entry"))
    )
    orchestrator, db, status, *_rest = _build_orchestrator(status_repository=status, now=_NOW)

    result = orchestrator.run_cycle(mode="incremental", batch_size=100)

    assert status.initialize_call_count == 2
    assert db.rollback_count == 1
    assert result.runner_outcome == "success"


# ============================================================================
# ordering / pagination / batch size
# ============================================================================


def test_keyset_pagination_advances_after_evaluation_id_between_pages():
    candidates = FakeCandidateRepository(incremental_pages=[[1, 2], [5, 9], []])
    orchestrator, *_rest = _build_orchestrator(candidate_repository=candidates, now=_NOW)

    orchestrator.run_cycle(mode="incremental", batch_size=2)

    assert candidates.incremental_calls[0] == (None, 2)
    assert candidates.incremental_calls[1] == (2, 2)
    assert candidates.incremental_calls[2] == (9, 2)


def test_bounded_batch_size_passed_through_to_candidate_repository():
    candidates = FakeCandidateRepository(incremental_pages=[[]])
    orchestrator, *_rest = _build_orchestrator(candidate_repository=candidates, now=_NOW)

    orchestrator.run_cycle(mode="incremental", batch_size=37)

    assert candidates.incremental_calls[0][1] == 37


def test_max_evaluations_bounds_total_attempted_across_batches():
    candidates = FakeCandidateRepository(incremental_pages=[[1, 2, 3, 4, 5]])
    alerts = FakeAlertService()
    orchestrator, *_rest, alerts = _build_orchestrator(
        candidate_repository=candidates, alert_service=alerts, now=_NOW
    )

    result = orchestrator.run_cycle(mode="incremental", batch_size=100, max_evaluations=3)

    assert result.candidates_attempted == 3
    assert alerts.generate_calls == [1, 2, 3]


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

    assert len(status.heartbeat_calls) == 2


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


def test_not_eligible_and_existing_outcomes_count_as_processed():
    candidates = FakeCandidateRepository(incremental_pages=[[1, 2]])
    alerts = FakeAlertService(per_evaluation_outcome={1: "not_eligible", 2: "existing"})
    orchestrator, *_rest = _build_orchestrator(
        candidate_repository=candidates, alert_service=alerts, now=_NOW
    )

    result = orchestrator.run_cycle(mode="incremental", batch_size=100)

    assert result.runner_outcome == "success"
    assert result.candidates_succeeded == 2
    assert result.candidates_failed == 0


def test_isolated_per_evaluation_failure_continues_and_reports_partial_failure():
    candidates = FakeCandidateRepository(incremental_pages=[[1, 2, 3]])
    alerts = FakeAlertService(per_evaluation_outcome={2: FireAlertPersistenceError("boom")})
    orchestrator, db, status, *_rest, alerts = _build_orchestrator(
        candidate_repository=candidates, alert_service=alerts, now=_NOW
    )

    result = orchestrator.run_cycle(mode="incremental", batch_size=100)

    assert result.runner_outcome == "partial_failure"
    assert result.candidates_attempted == 3
    assert result.candidates_succeeded == 2
    assert result.candidates_failed == 1
    assert alerts.generate_calls == [1, 2, 3]
    assert status.finalize_calls[-1]["consecutive_failures"] == 0


def test_missing_evaluation_is_an_isolated_failure_not_a_crash():
    candidates = FakeCandidateRepository(incremental_pages=[[1, 2]])
    evaluations = FakeEvaluationRepository(evaluations_by_id={1: None})
    orchestrator, *_rest = _build_orchestrator(
        candidate_repository=candidates, evaluation_repository=evaluations, now=_NOW
    )

    result = orchestrator.run_cycle(mode="incremental", batch_size=100)

    assert result.runner_outcome == "partial_failure"
    assert result.candidates_failed == 1
    assert result.candidates_succeeded == 1


def test_complete_failure_increments_consecutive_failures_and_preserves_last_success_at():
    previous_success = datetime(2025, 12, 1)
    candidates = FakeCandidateRepository(incremental_pages=[[1, 2]])
    alerts = FakeAlertService(
        per_evaluation_outcome={
            1: FireAlertPersistenceError("boom"),
            2: FireAlertPersistenceError("boom"),
        }
    )
    status = FakeStatusRepository(last_success_at=previous_success, consecutive_failures=4)
    orchestrator, *_rest = _build_orchestrator(
        status_repository=status, candidate_repository=candidates, alert_service=alerts, now=_NOW
    )

    result = orchestrator.run_cycle(mode="incremental", batch_size=100)

    assert result.runner_outcome == "failed"
    assert status.finalize_calls[-1]["last_status"] == "failed"
    assert status.finalize_calls[-1]["consecutive_failures"] == 5
    assert status.finalize_calls[-1]["last_success_at"] == previous_success


def test_unexpected_exception_aborts_cycle_and_finalizes_failed():
    candidates = FakeCandidateRepository(incremental_pages=[[1, 2, 3]])
    alerts = FakeAlertService(per_evaluation_outcome={2: RuntimeError("unexpected")})
    orchestrator, db, status, *_rest = _build_orchestrator(
        candidate_repository=candidates, alert_service=alerts, now=_NOW
    )

    with pytest.raises(RuntimeError):
        orchestrator.run_cycle(mode="incremental", batch_size=100)

    assert status.finalize_calls[-1]["last_status"] == "failed"
    assert status.finalize_calls[-1]["consecutive_failures"] == 1
    assert db.rollback_count == 1


# ============================================================================
# next_scheduled_at determinism
# ============================================================================


def test_next_scheduled_at_deterministic_from_injected_clock():
    orchestrator, *_rest = _build_orchestrator(
        settings=_settings(ALERT_GENERATION_INTERVAL_MINUTES=45), now=_NOW
    )
    status = _rest[1]

    orchestrator.run_cycle(mode="incremental", batch_size=100)

    assert status.finalize_calls[-1]["next_scheduled_at"] == _NOW + timedelta(minutes=45)


# ============================================================================
# no forbidden integration surface
# ============================================================================


def test_module_has_no_forbidden_integration_surface():
    from pathlib import Path

    source = (
        Path(__file__).resolve().parent.parent
        / "app"
        / "services"
        / "alert_generation_cycle_orchestrator.py"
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
        "app.repositories.risk_evaluation_worker_status_repository",
    )
    for line in import_lines:
        for token in forbidden_module_substrings:
            assert token not in line
    assert "fastapi" not in source.lower()
    assert "apscheduler" not in source.lower()
    assert "celery" not in source.lower()
    assert "redis" not in source.lower()
