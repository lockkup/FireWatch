from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.hotspot_risk_evaluation import HotspotRiskEvaluation


class HotspotRiskEvaluationDuplicateError(Exception):
    """Internal signal raised by HotspotRiskEvaluationRepository.add()
    when a concurrent transaction won the race on
    (hotspot_id, policy_id, input_fingerprint) between this
    transaction's own idempotency check and its insert. Caught and
    handled by HotspotRiskEvaluationService -- never expected to
    propagate out of this package, matching
    HotspotDedupConflictError's identical role in
    app/services/hotspot_exceptions.py."""

    def __init__(self, hotspot_id: int, policy_id: int, input_fingerprint: str) -> None:
        super().__init__("hotspot_risk_evaluation identity conflict detected during insert")
        self.hotspot_id = hotspot_id
        self.policy_id = policy_id
        self.input_fingerprint = input_fingerprint


class HotspotRiskEvaluationRepository:
    """Persistence-only access to hotspot_risk_evaluation (Phase 3B2).

    Deliberately contains no business logic: scope resolution, policy
    loading, scoring, fingerprint computation, and every transaction
    boundary (commit/rollback) all belong to
    HotspotRiskEvaluationService, not here -- this class only ever
    flushes, never commits or rolls back the outer transaction. There is
    no update or delete method of any kind -- every row is append-only
    and immutable once written (approved Phase 3B2 rules 1 and 5).
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    def get_by_id(self, evaluation_id: int) -> HotspotRiskEvaluation | None:
        return self._db.scalar(
            select(HotspotRiskEvaluation).where(
                HotspotRiskEvaluation.evaluation_id == evaluation_id
            )
        )

    def find_by_unique_identity(
        self, hotspot_id: int, policy_id: int, input_fingerprint: str
    ) -> HotspotRiskEvaluation | None:
        """The exact (hotspot_id, policy_id, input_fingerprint) lookup
        backing both idempotent re-evaluation (a matching row already
        exists -- return it, never insert a duplicate) and concurrent
        unique-race recovery (add() below re-selects by this same
        identity after losing a race)."""
        return self._db.scalar(
            select(HotspotRiskEvaluation)
            .where(HotspotRiskEvaluation.hotspot_id == hotspot_id)
            .where(HotspotRiskEvaluation.policy_id == policy_id)
            .where(HotspotRiskEvaluation.input_fingerprint == input_fingerprint)
        )

    def add(self, evaluation: HotspotRiskEvaluation) -> HotspotRiskEvaluation:
        """Insert a new evaluation row.

        Wrapped in a nested transaction (SAVEPOINT) so a concurrent
        insert of the same (hotspot_id, policy_id, input_fingerprint) --
        a race between this transaction's earlier
        find_by_unique_identity() check and this insert -- only rolls
        back this one row, not the caller's whole batch. Mirrors
        HotspotRepository.add_hotspot()'s identical dedup-race pattern
        exactly: hotspot_risk_evaluation has exactly one UNIQUE
        constraint (uq_hotspot_risk_evaluation_identity), so re-selecting
        by that identity after an IntegrityError reliably identifies the
        race without parsing driver-specific constraint-name text out of
        the raw exception."""
        try:
            with self._db.begin_nested():
                self._db.add(evaluation)
                self._db.flush()
        except IntegrityError as exc:
            existing = self.find_by_unique_identity(
                evaluation.hotspot_id, evaluation.policy_id, evaluation.input_fingerprint
            )
            if existing is not None:
                raise HotspotRiskEvaluationDuplicateError(
                    evaluation.hotspot_id, evaluation.policy_id, evaluation.input_fingerprint
                ) from exc
            # Not the identity race -- some other, unrelated integrity
            # failure. Let it propagate so the caller's transaction
            # policy handles it.
            raise
        return evaluation
