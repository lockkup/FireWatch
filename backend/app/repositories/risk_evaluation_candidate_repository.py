from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from app.models.hotspot_risk_evaluation import HotspotRiskEvaluation
from app.models.satellite_hotspot import SatelliteHotspot


class RiskEvaluationCandidateRepository:
    """Narrowly-scoped, read-only candidate selection for the
    risk-evaluation worker (Phase 3B3 -- Risk Evaluation Worker and
    Backfill).

    Deliberately its own repository, never a change to FIRMS ingestion
    behavior or to HotspotRepository's own responsibilities -- this
    class only ever reads satellite_hotspot/hotspot_risk_evaluation, and
    never writes to either. Both methods use keyset pagination (a
    `WHERE hotspot_id > :after_hotspot_id ORDER BY hotspot_id ASC LIMIT
    :limit` shape) rather than growing OFFSET pagination, so query cost
    per batch stays constant regardless of how many hotspots have
    already been processed in this cycle.
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    def list_incremental_candidates(
        self, policy_id: int, *, after_hotspot_id: int | None, limit: int
    ) -> list[int]:
        """hotspot_id values, strictly ascending, with no existing
        hotspot_risk_evaluation row for `policy_id` -- a hotspot already
        evaluated under this exact policy is never re-selected in
        incremental mode. A hotspot evaluated under a *different*,
        no-longer-active policy is still a candidate here (there is no
        row for the *current* policy_id yet)."""
        no_existing_evaluation = ~exists(
            select(HotspotRiskEvaluation.evaluation_id).where(
                HotspotRiskEvaluation.hotspot_id == SatelliteHotspot.hotspot_id,
                HotspotRiskEvaluation.policy_id == policy_id,
            )
        )
        stmt = select(SatelliteHotspot.hotspot_id).where(no_existing_evaluation)
        if after_hotspot_id is not None:
            stmt = stmt.where(SatelliteHotspot.hotspot_id > after_hotspot_id)
        stmt = stmt.order_by(SatelliteHotspot.hotspot_id.asc()).limit(limit)
        return list(self._db.scalars(stmt))

    def list_backfill_candidates(
        self, *, after_hotspot_id: int | None, limit: int
    ) -> list[int]:
        """Every satellite_hotspot hotspot_id, strictly ascending,
        regardless of any prior evaluation -- backfill mode relies
        entirely on HotspotRiskEvaluationService's own fingerprint/
        idempotency guarantee (an unchanged hotspot re-resolves to its
        existing row; a changed one produces a new append-only row),
        never on this repository excluding already-evaluated
        hotspots."""
        stmt = select(SatelliteHotspot.hotspot_id)
        if after_hotspot_id is not None:
            stmt = stmt.where(SatelliteHotspot.hotspot_id > after_hotspot_id)
        stmt = stmt.order_by(SatelliteHotspot.hotspot_id.asc()).limit(limit)
        return list(self._db.scalars(stmt))
