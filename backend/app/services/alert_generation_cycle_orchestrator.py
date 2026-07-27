"""One-cycle alert-generation orchestration (Phase 3C -- Fire Alert
Generation and Persistence).

Ties together already-existing, already-tested building blocks without
duplicating any of their logic:

- AlertGenerationWorkerStatusRepository for the atomic claim/heartbeat/
  finalize on the dedicated alert_generation_worker_status singleton row
  -- never risk_evaluation_worker_status or provider_sync_status.
- AlertCandidateRepository for read-only, keyset-paginated candidate
  selection (incremental or backfill mode) -- never a change to
  risk-evaluation or FIRMS ingestion behavior.
- HotspotRiskEvaluationRepository (read-only get_by_id()) to load the
  full, already-committed evaluation row for each candidate id.
- FireAlertGenerationService for the actual eligibility check and
  persistence of each alert.

This orchestrator's own transaction responsibility is limited entirely
to alert_generation_worker_status: the atomic claim is committed before
any candidate is processed, a heartbeat is committed after every
completed batch, and the final status is committed independently
afterward -- never nested inside FireAlertGenerationService's own
per-evaluation transactions.

Each candidate evaluation is processed via its own
`generate_for_evaluation()` call so an isolated per-evaluation domain/
operational failure (FireAlertPersistenceError, a missing evaluation
row) never aborts the rest of the batch or cycle -- only an unexpected,
not-isolatable exception aborts the whole cycle safely. A "not_eligible"
or "existing" outcome is not an exception at all -- it counts as
successfully processed, mirroring
RiskEvaluationCycleOrchestrator's identical treatment of
"configuration_error"/"outside_monitoring_scope" evaluation outcomes.

No API endpoint, application startup task, frontend, notification,
delivery, FIRMS request, risk-scoring rule, or clustering/incident-
grouping code is implemented in this module.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.constants import (
    ALERT_GENERATION_STALE_THRESHOLD_MINIMUM_MINUTES,
    ALERT_GENERATION_STALE_THRESHOLD_MULTIPLIER,
    ALERT_GENERATION_WORKER_NAME,
)
from app.core.database import assert_firewatch_database
from app.repositories.alert_candidate_repository import AlertCandidateRepository
from app.repositories.alert_generation_worker_status_repository import (
    AlertGenerationWorkerStatusRepository,
)
from app.repositories.hotspot_risk_evaluation_repository import HotspotRiskEvaluationRepository
from app.services.alert_generation_service import (
    FireAlertGenerationService,
    FireAlertPersistenceError,
)

RunnerOutcome = Literal[
    "success", "partial_failure", "failed", "skipped_already_running"
]
AlertGenerationMode = Literal["incremental", "backfill"]


class MissingEvaluationForAlertGenerationError(Exception):
    """Raised internally when a candidate evaluation_id returned by
    AlertCandidateRepository no longer resolves to an existing
    hotspot_risk_evaluation row. hotspot_risk_evaluation is append-only
    and immutable (never deleted), so this is not expected to occur in
    practice -- it exists only as a defensive, safely-isolated failure
    path rather than an unhandled crash."""


def _now_naive_utc() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _stale_threshold_minutes(interval_minutes: int) -> int:
    return max(
        interval_minutes * ALERT_GENERATION_STALE_THRESHOLD_MULTIPLIER,
        ALERT_GENERATION_STALE_THRESHOLD_MINIMUM_MINUTES,
    )


@dataclass(frozen=True)
class AlertGenerationCycleResult:
    runner_outcome: RunnerOutcome
    candidates_attempted: int = 0
    candidates_succeeded: int = 0
    candidates_failed: int = 0


class AlertGenerationCycleOrchestrator:
    """Orchestrates exactly one alert-generation cycle (incremental or
    backfill). Stateless across calls -- construct fresh (or reuse) per
    cycle; run_cycle() is safe to call repeatedly."""

    def __init__(
        self,
        db: Session,
        *,
        settings: Settings | None = None,
        status_repository: AlertGenerationWorkerStatusRepository | None = None,
        candidate_repository: AlertCandidateRepository | None = None,
        evaluation_repository: HotspotRiskEvaluationRepository | None = None,
        alert_service: FireAlertGenerationService | None = None,
        now_fn=_now_naive_utc,
    ) -> None:
        self._db = db
        self._settings = settings or get_settings()
        self._status = status_repository or AlertGenerationWorkerStatusRepository(db)
        self._candidates = candidate_repository or AlertCandidateRepository(db)
        self._evaluations = evaluation_repository or HotspotRiskEvaluationRepository(db)
        self._alerts = alert_service or FireAlertGenerationService(db)
        self._now_fn = now_fn

    def run_cycle(
        self,
        *,
        mode: AlertGenerationMode,
        batch_size: int,
        max_evaluations: int | None = None,
    ) -> AlertGenerationCycleResult:
        # Explicitly uses this orchestrator's own (possibly injected, in
        # tests) settings -- never the process-wide get_settings() cache,
        # which a test double must not have to depend on.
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
            return AlertGenerationCycleResult(runner_outcome="success")

        stale_minutes = _stale_threshold_minutes(self._settings.ALERT_GENERATION_INTERVAL_MINUTES)
        stale_before = now - timedelta(minutes=stale_minutes)
        claimed = self._status.try_claim(
            ALERT_GENERATION_WORKER_NAME, now=now, stale_before=stale_before
        )
        self._db.commit()

        if not claimed:
            return AlertGenerationCycleResult(runner_outcome="skipped_already_running")

        try:
            attempted = 0
            succeeded = 0
            failed = 0
            after_evaluation_id: int | None = None

            while True:
                if max_evaluations is not None:
                    remaining = max_evaluations - attempted
                    if remaining <= 0:
                        break
                    this_batch_size = min(batch_size, remaining)
                else:
                    this_batch_size = batch_size

                if mode == "incremental":
                    candidate_ids = self._candidates.list_incremental_candidates(
                        after_evaluation_id=after_evaluation_id, limit=this_batch_size
                    )
                else:
                    candidate_ids = self._candidates.list_backfill_candidates(
                        after_evaluation_id=after_evaluation_id, limit=this_batch_size
                    )

                if not candidate_ids:
                    break
                after_evaluation_id = candidate_ids[-1]

                for evaluation_id in candidate_ids:
                    attempted += 1
                    try:
                        evaluation = self._evaluations.get_by_id(evaluation_id)
                        if evaluation is None:
                            raise MissingEvaluationForAlertGenerationError(
                                f"evaluation {evaluation_id} not found"
                            )
                        self._alerts.generate_for_evaluation(evaluation)
                        succeeded += 1
                    except (
                        FireAlertPersistenceError,
                        MissingEvaluationForAlertGenerationError,
                    ):
                        # An isolated per-evaluation domain/operational
                        # failure -- the cycle continues with the
                        # remaining candidates. Any other, unexpected
                        # exception is deliberately NOT caught here -- it
                        # propagates to the outer except below, aborting
                        # the whole cycle safely rather than continuing
                        # past a failure this orchestrator cannot
                        # reliably isolate.
                        failed += 1

                self._status.heartbeat(ALERT_GENERATION_WORKER_NAME, now=self._now_fn())
                self._db.commit()

            finished_at = self._now_fn()

            if attempted == 0:
                # Empty candidate set is success -- no real work
                # happened, so last_success_at is preserved rather than
                # updated, mirroring RiskEvaluationCycleOrchestrator's
                # identical "no eligible candidates" precedent.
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
            return AlertGenerationCycleResult(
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
        """Wraps AlertGenerationWorkerStatusRepository.initialize_if_absent()
        with one bounded retry after a full rollback -- mirrors
        RiskEvaluationCycleOrchestrator._initialize_status_row_safely()'s
        identical MySQL REPEATABLE READ race-recovery reasoning exactly."""
        try:
            return self._status.initialize_if_absent(ALERT_GENERATION_WORKER_NAME)
        except SQLAlchemyError:
            self._db.rollback()
            return self._status.initialize_if_absent(ALERT_GENERATION_WORKER_NAME)

    # ---- finalize helper ------------------------------------------------

    def _finalize(
        self,
        *,
        now: datetime,
        last_status: Literal["success", "partial_failure", "failed"],
        last_success_at: datetime | None,
        consecutive_failures: int,
    ) -> None:
        next_scheduled_at = now + timedelta(minutes=self._settings.ALERT_GENERATION_INTERVAL_MINUTES)
        self._status.finalize(
            ALERT_GENERATION_WORKER_NAME,
            last_status=last_status,
            now=now,
            last_success_at=last_success_at,
            consecutive_failures=consecutive_failures,
            next_scheduled_at=next_scheduled_at,
        )
        self._db.commit()
