from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from app.models.fire_alert import FireAlert
from app.models.hotspot_risk_evaluation import HotspotRiskEvaluation

# The exact eligibility-adjacent selection criteria approved for
# candidate selection (Phase 3C section 4) -- deliberately duplicated
# here as a plain SQL filter rather than imported from
# app.services.alert_eligibility_policy, which stays pure/DB-free and
# operates on one already-loaded row at a time. Both this filter and
# that policy module encode the identical "scored" + "high"/"critical"
# rule; neither invents a third criterion the other lacks.
_ELIGIBLE_RISK_LEVELS = ("high", "critical")


class AlertCandidateRepository:
    """Narrowly-scoped, read-only candidate selection for the
    alert-generation worker (Phase 3C -- Fire Alert Generation and
    Persistence).

    Deliberately its own repository, never a change to
    HotspotRiskEvaluationRepository's own responsibilities or to the
    risk-evaluation worker -- this class only ever reads
    hotspot_risk_evaluation/fire_alert, and never writes to either. Both
    methods use keyset pagination (a
    `WHERE evaluation_id > :after_evaluation_id ORDER BY evaluation_id ASC
    LIMIT :limit` shape) rather than growing OFFSET pagination, so query
    cost per batch stays constant regardless of how many evaluations have
    already been processed in this cycle.
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    def list_incremental_candidates(
        self, *, after_evaluation_id: int | None, limit: int
    ) -> list[int]:
        """evaluation_id values, strictly ascending, that are "scored"
        with risk_level "high"/"critical" and have no existing fire_alert
        row -- an evaluation already alerted is never re-selected in
        incremental mode."""
        no_existing_alert = ~exists(
            select(FireAlert.alert_id).where(
                FireAlert.risk_evaluation_id == HotspotRiskEvaluation.evaluation_id
            )
        )
        stmt = (
            select(HotspotRiskEvaluation.evaluation_id)
            .where(HotspotRiskEvaluation.evaluation_status == "scored")
            .where(HotspotRiskEvaluation.risk_level.in_(_ELIGIBLE_RISK_LEVELS))
            .where(no_existing_alert)
        )
        if after_evaluation_id is not None:
            stmt = stmt.where(HotspotRiskEvaluation.evaluation_id > after_evaluation_id)
        stmt = stmt.order_by(HotspotRiskEvaluation.evaluation_id.asc()).limit(limit)
        return list(self._db.scalars(stmt))

    def list_backfill_candidates(
        self, *, after_evaluation_id: int | None, limit: int
    ) -> list[int]:
        """Every "scored" hotspot_risk_evaluation evaluation_id with
        risk_level "high"/"critical", strictly ascending, regardless of
        any existing fire_alert row -- backfill mode relies entirely on
        FireAlertGenerationService's own idempotency guarantee (an
        already-alerted evaluation resolves to "existing", never a
        duplicate insert), never on this repository excluding
        already-alerted evaluations."""
        stmt = (
            select(HotspotRiskEvaluation.evaluation_id)
            .where(HotspotRiskEvaluation.evaluation_status == "scored")
            .where(HotspotRiskEvaluation.risk_level.in_(_ELIGIBLE_RISK_LEVELS))
        )
        if after_evaluation_id is not None:
            stmt = stmt.where(HotspotRiskEvaluation.evaluation_id > after_evaluation_id)
        stmt = stmt.order_by(HotspotRiskEvaluation.evaluation_id.asc()).limit(limit)
        return list(self._db.scalars(stmt))
