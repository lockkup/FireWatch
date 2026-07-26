from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.risk_evaluation_worker_status import RiskEvaluationWorkerStatus


class RiskEvaluationWorkerStatusRepository:
    """Persistence-only access to risk_evaluation_worker_status (Phase
    3B3). Deliberately contains no scheduling policy beyond the atomic
    claim itself: try_claim() issues one guarded SQL UPDATE with its
    enabled/idle-or-stale condition baked into the WHERE clause -- never
    a separate SELECT-then-UPDATE, which would be a classic
    check-then-act race between two worker processes. This class only
    ever flushes, never commits or rolls back the outer transaction;
    the risk-evaluation cycle orchestrator owns every commit,
    independently from HotspotRiskEvaluationService's own per-evaluation
    transactions (approved Phase 3B3 architecture decision 3).
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    def get_by_worker_name(self, worker_name: str) -> RiskEvaluationWorkerStatus | None:
        return self._db.scalar(
            select(RiskEvaluationWorkerStatus).where(
                RiskEvaluationWorkerStatus.worker_name == worker_name
            )
        )

    def initialize_if_absent(self, worker_name: str) -> RiskEvaluationWorkerStatus:
        """Creates a fresh, never_run row for `worker_name` if one
        doesn't already exist -- idempotent and safe to call at the
        start of every cycle, including when two worker processes race
        to create the singleton row for the very first time.

        Wrapped in a nested transaction (SAVEPOINT): if a concurrent
        transaction's insert wins the race between this method's own
        get_by_worker_name() read and its insert, only this attempted
        insert is rolled back (not any other pending work), and the
        winner's row is re-selected and returned -- mirroring
        HotspotRepository.add_hotspot()'s identical dedup-race pattern.
        Never overwrites an existing row's state either way.
        """
        existing = self.get_by_worker_name(worker_name)
        if existing is not None:
            return existing

        row = RiskEvaluationWorkerStatus(worker_name=worker_name)
        try:
            with self._db.begin_nested():
                self._db.add(row)
                self._db.flush()
        except IntegrityError:
            winner = self.get_by_worker_name(worker_name)
            if winner is None:
                raise
            return winner
        return row

    def try_claim(self, worker_name: str, *, now: datetime, stale_before: datetime) -> bool:
        """Atomically claims `worker_name` for one cycle in a single
        guarded UPDATE. Succeeds (returns True) only if the row is
        currently enabled AND either idle (is_running=False) or its
        heartbeat (heartbeat_at) is older than `stale_before` -- an
        abandoned claim left behind by a crashed process. A disabled
        row can never be claimed, regardless of is_running/heartbeat_at
        (approved Phase 3B3 architecture decision 3). Only safe for a
        single MySQL instance: this relies on ordinary row-level locking
        during one UPDATE statement, not a distributed lock.
        """
        result = self._db.execute(
            update(RiskEvaluationWorkerStatus)
            .where(RiskEvaluationWorkerStatus.worker_name == worker_name)
            .where(RiskEvaluationWorkerStatus.is_enabled.is_(True))
            .where(
                (RiskEvaluationWorkerStatus.is_running.is_(False))
                | (RiskEvaluationWorkerStatus.heartbeat_at < stale_before)
            )
            .values(is_running=True, last_attempt_at=now, heartbeat_at=now, updated_at=now)
        )
        self._db.flush()
        return result.rowcount == 1

    def heartbeat(self, worker_name: str, *, now: datetime) -> None:
        """Updates only heartbeat_at (and the ordinary updated_at
        bookkeeping column) -- called after every completed batch so a
        crashed process's claim can later be recognized as stale."""
        self._db.execute(
            update(RiskEvaluationWorkerStatus)
            .where(RiskEvaluationWorkerStatus.worker_name == worker_name)
            .values(heartbeat_at=now, updated_at=now)
        )
        self._db.flush()

    def finalize(
        self,
        worker_name: str,
        *,
        last_status: str,
        now: datetime,
        last_success_at: datetime | None,
        consecutive_failures: int,
        next_scheduled_at: datetime,
    ) -> None:
        """Releases the claim (is_running=False) and records the
        cycle's outcome -- used for every terminal path (success,
        partial failure, total failure, configuration failure, and the
        exceptional path), never leaving is_running=True."""
        self._db.execute(
            update(RiskEvaluationWorkerStatus)
            .where(RiskEvaluationWorkerStatus.worker_name == worker_name)
            .values(
                is_running=False,
                last_status=last_status,
                last_success_at=last_success_at,
                consecutive_failures=consecutive_failures,
                next_scheduled_at=next_scheduled_at,
                updated_at=now,
            )
        )
        self._db.flush()
