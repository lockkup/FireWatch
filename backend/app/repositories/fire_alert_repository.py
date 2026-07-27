from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.fire_alert import FireAlert


class FireAlertDuplicateError(Exception):
    """Internal signal raised by FireAlertRepository.add() when a
    concurrent transaction won the race on risk_evaluation_id between
    this transaction's own idempotency check and its insert. Caught and
    handled by FireAlertGenerationService -- never expected to propagate
    out of this package, mirroring
    HotspotRiskEvaluationDuplicateError's identical role."""

    def __init__(self, risk_evaluation_id: int) -> None:
        super().__init__("fire_alert identity conflict detected during insert")
        self.risk_evaluation_id = risk_evaluation_id


class FireAlertRepository:
    """Persistence-only access to fire_alert (Phase 3C).

    Deliberately contains no business logic: eligibility evaluation and
    every transaction boundary (commit/rollback) belong to
    FireAlertGenerationService, not here -- this class only ever adds/
    flushes/reads, never commits or rolls back the outer transaction.
    There is no update, delete, acknowledge, or resolve method of any
    kind -- Phase 3C never mutates an already-created alert.
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    def get_by_risk_evaluation_id(self, risk_evaluation_id: int) -> FireAlert | None:
        """The exact risk_evaluation_id lookup backing both idempotent
        re-generation (an alert already exists -- return it, never
        insert a duplicate) and concurrent unique-race recovery (add()
        below re-selects by this same identity after losing a race)."""
        return self._db.scalar(
            select(FireAlert).where(FireAlert.risk_evaluation_id == risk_evaluation_id)
        )

    def add(self, alert: FireAlert) -> FireAlert:
        """Insert a new alert row.

        Wrapped in a nested transaction (SAVEPOINT) so a concurrent
        insert of the same risk_evaluation_id -- a race between this
        transaction's earlier get_by_risk_evaluation_id() check and this
        insert -- only rolls back this one row, not the caller's whole
        batch. Mirrors HotspotRiskEvaluationRepository.add()'s identical
        dedup-race pattern exactly: fire_alert has exactly one UNIQUE
        constraint (uq_fire_alert_risk_evaluation_id), so re-selecting by
        that identity after an IntegrityError reliably identifies the
        race without parsing driver-specific constraint-name text out of
        the raw exception."""
        try:
            with self._db.begin_nested():
                self._db.add(alert)
                self._db.flush()
        except IntegrityError as exc:
            existing = self.get_by_risk_evaluation_id(alert.risk_evaluation_id)
            if existing is not None:
                raise FireAlertDuplicateError(alert.risk_evaluation_id) from exc
            # Not the identity race -- some other, unrelated integrity
            # failure. Let it propagate so the caller's transaction
            # policy handles it.
            raise
        return alert
