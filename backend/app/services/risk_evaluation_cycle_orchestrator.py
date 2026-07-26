"""One-cycle risk-evaluation orchestration (Phase 3B3 -- Risk Evaluation
Worker and Backfill).

Ties together already-existing, already-tested building blocks without
duplicating any of their logic:

- RiskEvaluationWorkerStatusRepository for the atomic claim/heartbeat/
  finalize on the dedicated risk_evaluation_worker_status singleton row
  -- never provider_sync_status (approved Phase 3B3 architecture
  decision 2).
- RiskEvaluationCandidateRepository for read-only, keyset-paginated
  candidate selection (incremental or backfill mode) -- never a change
  to FIRMS ingestion behavior.
- HotspotRiskEvaluationService (Phase 3B2, unchanged apart from its
  smallest-additive `policy_snapshot` parameter) for the actual
  scope-resolution/scoring/persistence of each hotspot.

This orchestrator's own transaction responsibility is limited entirely
to risk_evaluation_worker_status: the atomic claim is committed before
any candidate is evaluated, a heartbeat is committed after every
completed batch, and the final status is committed independently
afterward -- never nested inside HotspotRiskEvaluationService's own
per-evaluation transactions (approved Phase 3B3 architecture decision
3).

The active Phase 3B1 policy is loaded exactly once per claimed cycle
(`HotspotRiskEvaluationService.load_active_policy_snapshot()`) and the
identical snapshot is passed into every `evaluate_many()` call for the
rest of that cycle -- never reloaded per batch or per hotspot (approved
Phase 3B3 architecture decision 5). A missing or invalid active policy
aborts the cycle before any candidate is even selected.

Each hotspot within a selected batch is evaluated via its own
`evaluate_many([hotspot_id], ...)` call so an isolated per-hotspot
domain/operational failure (HotspotRiskEvaluationPersistenceError,
HotspotNotFoundForEvaluationError) never aborts the rest of the batch or
cycle -- only an unexpected, not-per-hotspot-isolatable exception
aborts the whole cycle safely (approved Phase 3B3 architecture decision
6). A `configuration_error`/`outside_monitoring_scope` evaluation
outcome is not an exception at all -- `evaluate_many()` returns it
normally, so it counts as successfully processed, exactly as approved
Phase 3B3 architecture decision 4 requires.

No API endpoint, application startup task, frontend, alert, notification,
FIRMS request, or new risk-scoring rule is implemented in this module.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.constants import (
    RISK_EVALUATION_STALE_THRESHOLD_MINIMUM_MINUTES,
    RISK_EVALUATION_STALE_THRESHOLD_MULTIPLIER,
    RISK_EVALUATION_WORKER_NAME,
)
from app.core.database import assert_firewatch_database
from app.repositories.risk_evaluation_candidate_repository import RiskEvaluationCandidateRepository
from app.repositories.risk_evaluation_worker_status_repository import (
    RiskEvaluationWorkerStatusRepository,
)
from app.services.hotspot_risk_evaluation_service import (
    HotspotNotFoundForEvaluationError,
    HotspotRiskEvaluationPersistenceError,
    HotspotRiskEvaluationService,
    MissingActiveRiskPolicyForEvaluationError,
)

# Broader than risk_evaluation_worker_status.last_status's own
# CHECK-constrained values ('success'/'partial_failure'/'failed') --
# "skipped_already_running" and "configuration_error" are never written
# to that column, exactly mirroring
# app.services.hotspot_ingestion_orchestrator.RunnerOutcome's identical
# relationship to provider_sync_status.last_status.
RunnerOutcome = Literal[
    "success", "partial_failure", "failed", "skipped_already_running", "configuration_error"
]
EvaluationMode = Literal["incremental", "backfill"]


def _now_naive_utc() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _stale_threshold_minutes(interval_minutes: int) -> int:
    return max(
        interval_minutes * RISK_EVALUATION_STALE_THRESHOLD_MULTIPLIER,
        RISK_EVALUATION_STALE_THRESHOLD_MINIMUM_MINUTES,
    )


@dataclass(frozen=True)
class RiskEvaluationCycleResult:
    runner_outcome: RunnerOutcome
    candidates_attempted: int = 0
    candidates_succeeded: int = 0
    candidates_failed: int = 0


class RiskEvaluationCycleOrchestrator:
    """Orchestrates exactly one risk-evaluation cycle (incremental or
    backfill). Stateless across calls -- construct fresh (or reuse) per
    cycle; run_cycle() is safe to call repeatedly."""

    def __init__(
        self,
        db: Session,
        *,
        settings: Settings | None = None,
        status_repository: RiskEvaluationWorkerStatusRepository | None = None,
        candidate_repository: RiskEvaluationCandidateRepository | None = None,
        evaluation_service: HotspotRiskEvaluationService | None = None,
        now_fn=_now_naive_utc,
    ) -> None:
        self._db = db
        self._settings = settings or get_settings()
        self._status = status_repository or RiskEvaluationWorkerStatusRepository(db)
        self._candidates = candidate_repository or RiskEvaluationCandidateRepository(db)
        self._evaluations = evaluation_service or HotspotRiskEvaluationService(db)
        self._now_fn = now_fn

    def run_cycle(
        self,
        *,
        mode: EvaluationMode,
        batch_size: int,
        max_hotspots: int | None = None,
    ) -> RiskEvaluationCycleResult:
        # Explicitly uses this orchestrator's own (possibly injected, in
        # tests) settings -- never the process-wide get_settings()
        # cache, which a test double must not have to depend on.
        assert_firewatch_database(self._settings)

        now = self._now_fn()
        status_row = self._initialize_status_row_safely()
        previous_last_success_at = status_row.last_success_at
        previous_consecutive_failures = status_row.consecutive_failures

        if not status_row.is_enabled:
            self._db.commit()
            self._finalize(
                now=now,
                last_status="success",
                last_success_at=previous_last_success_at,
                consecutive_failures=0,
            )
            return RiskEvaluationCycleResult(runner_outcome="success")

        stale_minutes = _stale_threshold_minutes(self._settings.RISK_EVALUATION_INTERVAL_MINUTES)
        stale_before = now - timedelta(minutes=stale_minutes)
        claimed = self._status.try_claim(RISK_EVALUATION_WORKER_NAME, now=now, stale_before=stale_before)
        self._db.commit()

        if not claimed:
            return RiskEvaluationCycleResult(runner_outcome="skipped_already_running")

        try:
            try:
                policy_snapshot = self._evaluations.load_active_policy_snapshot()
            except MissingActiveRiskPolicyForEvaluationError:
                finished_at = self._now_fn()
                self._finalize(
                    now=finished_at,
                    last_status="failed",
                    last_success_at=previous_last_success_at,
                    consecutive_failures=previous_consecutive_failures + 1,
                )
                return RiskEvaluationCycleResult(runner_outcome="configuration_error")

            policy_record, _policy = policy_snapshot

            attempted = 0
            succeeded = 0
            failed = 0
            after_hotspot_id: int | None = None

            while True:
                if max_hotspots is not None:
                    remaining = max_hotspots - attempted
                    if remaining <= 0:
                        break
                    this_batch_size = min(batch_size, remaining)
                else:
                    this_batch_size = batch_size

                if mode == "incremental":
                    candidate_ids = self._candidates.list_incremental_candidates(
                        policy_record.policy_id, after_hotspot_id=after_hotspot_id, limit=this_batch_size
                    )
                else:
                    candidate_ids = self._candidates.list_backfill_candidates(
                        after_hotspot_id=after_hotspot_id, limit=this_batch_size
                    )

                if not candidate_ids:
                    break
                after_hotspot_id = candidate_ids[-1]

                for hotspot_id in candidate_ids:
                    attempted += 1
                    try:
                        self._evaluations.evaluate_many([hotspot_id], policy_snapshot=policy_snapshot)
                        succeeded += 1
                    except (HotspotRiskEvaluationPersistenceError, HotspotNotFoundForEvaluationError):
                        # An isolated per-hotspot domain/operational
                        # failure -- the cycle continues with the
                        # remaining candidates (approved Phase 3B3
                        # architecture decision 6). Any other,
                        # unexpected exception is deliberately NOT
                        # caught here -- it propagates to the outer
                        # except below, aborting the whole cycle safely
                        # rather than continuing past a failure this
                        # orchestrator cannot reliably isolate.
                        failed += 1

                self._status.heartbeat(RISK_EVALUATION_WORKER_NAME, now=self._now_fn())
                self._db.commit()

            finished_at = self._now_fn()

            if attempted == 0:
                # Empty candidate set is success (approved Phase 3B3
                # architecture decision 6) -- no real work happened, so
                # last_success_at is preserved rather than updated,
                # mirroring HotspotIngestionOrchestrator's identical
                # "no eligible monitoring area" precedent.
                last_status: Literal["success", "partial_failure", "failed"] = "success"
                runner_outcome: RunnerOutcome = "success"
                last_success_at = previous_last_success_at
                consecutive_failures = 0
            elif failed == 0:
                last_status = "success"
                runner_outcome = "success"
                last_success_at = finished_at
                consecutive_failures = 0
            elif succeeded > 0:
                last_status = "partial_failure"
                runner_outcome = "partial_failure"
                last_success_at = finished_at
                consecutive_failures = 0
            else:
                last_status = "failed"
                runner_outcome = "failed"
                last_success_at = previous_last_success_at
                consecutive_failures = previous_consecutive_failures + 1

            self._finalize(
                now=finished_at,
                last_status=last_status,
                last_success_at=last_success_at,
                consecutive_failures=consecutive_failures,
            )
            return RiskEvaluationCycleResult(
                runner_outcome=runner_outcome,
                candidates_attempted=attempted,
                candidates_succeeded=succeeded,
                candidates_failed=failed,
            )
        except Exception:
            self._db.rollback()
            self._finalize(
                now=self._now_fn(),
                last_status="failed",
                last_success_at=previous_last_success_at,
                consecutive_failures=previous_consecutive_failures + 1,
            )
            raise

    # ---- singleton-row initialization helper -----------------------------

    def _initialize_status_row_safely(self):
        """Wraps RiskEvaluationWorkerStatusRepository.initialize_if_absent()
        with one bounded retry after a full rollback.

        A concurrent first-creation race can leave the repository's own
        nested-SAVEPOINT recovery unable to find the winning row: under
        MySQL's REPEATABLE READ isolation, this transaction's consistent
        read view is fixed by initialize_if_absent()'s own leading
        SELECT, before either side has inserted anything -- a plain
        re-select after the SAVEPOINT rollback still cannot see a
        winner that committed after that snapshot was taken, so the
        original IntegrityError propagates. A full `self._db.rollback()`
        ends this transaction and its stale snapshot; retrying
        initialize_if_absent() once more starts a fresh transaction
        whose new snapshot reliably sees the now-committed winner. This
        retry lives here (the transaction owner), never inside the
        repository, which stays flush-only (approved Phase 3B3
        architecture decision 3)."""
        try:
            return self._status.initialize_if_absent(RISK_EVALUATION_WORKER_NAME)
        except SQLAlchemyError:
            self._db.rollback()
            return self._status.initialize_if_absent(RISK_EVALUATION_WORKER_NAME)

    # ---- finalize helper ------------------------------------------------

    def _finalize(
        self,
        *,
        now: datetime,
        last_status: Literal["success", "partial_failure", "failed"],
        last_success_at: datetime | None,
        consecutive_failures: int,
    ) -> None:
        next_scheduled_at = now + timedelta(minutes=self._settings.RISK_EVALUATION_INTERVAL_MINUTES)
        self._status.finalize(
            RISK_EVALUATION_WORKER_NAME,
            last_status=last_status,
            now=now,
            last_success_at=last_success_at,
            consecutive_failures=consecutive_failures,
            next_scheduled_at=next_scheduled_at,
        )
        self._db.commit()
