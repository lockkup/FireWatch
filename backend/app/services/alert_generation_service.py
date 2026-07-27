"""Alert-generation service: turns one committed, immutable
hotspot_risk_evaluation row into at most one fire_alert row (Phase 3C --
Fire Alert Generation and Persistence).

Deliberately a separate pipeline from risk evaluation -- never invoked
inside HotspotRiskEvaluationService's own transaction, and never assumes
alert creation always succeeds from the risk-evaluation worker's point
of view (approved Phase 3C architecture decision 1). This lets an
already-persisted risk evaluation be retried later (by the alert
generation worker's own incremental/backfill sweep) if alert creation
previously failed, without ever touching or re-running the evaluation
itself.

No API endpoint, router, frontend, notification, LINE/Email/SMS/Push/
webhook delivery, FIRMS change, risk-scoring change, hotspot mutation,
clustering, or incident-grouping code is implemented in this module.
"""

from dataclasses import dataclass
from typing import Literal

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.constants import FIRE_ALERT_STATUS_OPEN, FIRE_ALERT_TYPE_FIRE_RISK
from app.models.fire_alert import FireAlert
from app.models.hotspot_risk_evaluation import HotspotRiskEvaluation
from app.repositories.fire_alert_repository import FireAlertDuplicateError, FireAlertRepository
from app.services.alert_eligibility_policy import (
    ALERT_ELIGIBILITY_POLICY_VERSION,
    RiskEvaluationEligibilityInput,
    evaluate_alert_eligibility,
)

AlertGenerationOutcome = Literal["created", "existing", "not_eligible"]


class FireAlertPersistenceError(Exception):
    """Raised for an unexpected database failure while persisting one
    alert. Never carries the original driver exception's raw text --
    only a generic, safe description. The original exception remains
    available via __cause__ for internal diagnostics only."""


@dataclass(frozen=True)
class AlertGenerationResult:
    outcome: AlertGenerationOutcome
    alert: FireAlert | None = None


class FireAlertGenerationService:
    """Evaluates a single hotspot_risk_evaluation row against the pure
    phase3c-v1 eligibility policy and, if eligible, persists exactly one
    fire_alert row.

    Owns every transaction boundary: FireAlertRepository only ever adds/
    flushes/reads, never commits or rolls back (mirroring
    HotspotRiskEvaluationService's identical convention). A successful
    creation commits exactly once; an "existing" or "not_eligible"
    result performs no data mutation.
    """

    def __init__(self, db: Session, *, alert_repository: FireAlertRepository | None = None) -> None:
        self._db = db
        self._alerts = alert_repository or FireAlertRepository(db)

    def generate_for_evaluation(self, evaluation: HotspotRiskEvaluation) -> AlertGenerationResult:
        eligibility = evaluate_alert_eligibility(
            RiskEvaluationEligibilityInput(
                evaluation_status=evaluation.evaluation_status,
                risk_level=evaluation.risk_level,
                final_score=evaluation.final_score,
            )
        )
        if eligibility.outcome == "not_eligible":
            # No repository call, no commit, no rollback -- an
            # ineligible evaluation performs no mutation whatsoever.
            return AlertGenerationResult(outcome="not_eligible")

        try:
            return self._persist(evaluation, severity=eligibility.severity)
        except SQLAlchemyError as exc:
            self._db.rollback()
            raise FireAlertPersistenceError(
                "fire alert could not be persisted due to an unexpected persistence failure"
            ) from exc

    def _persist(self, evaluation: HotspotRiskEvaluation, *, severity: str) -> AlertGenerationResult:
        existing = self._alerts.get_by_risk_evaluation_id(evaluation.evaluation_id)
        if existing is not None:
            # Nothing new to persist -- still commits (a harmless no-op
            # on an unmodified session), matching
            # HotspotRiskEvaluationService._persist()'s identical
            # "existing" path.
            self._db.commit()
            return AlertGenerationResult(outcome="existing", alert=existing)

        candidate = FireAlert(
            risk_evaluation_id=evaluation.evaluation_id,
            hotspot_id=evaluation.hotspot_id,
            monitoring_area_id=evaluation.monitoring_area_id,
            zone_id=evaluation.zone_id,
            alert_type=FIRE_ALERT_TYPE_FIRE_RISK,
            severity=severity,
            risk_score=evaluation.final_score,
            alert_status=FIRE_ALERT_STATUS_OPEN,
            generation_policy_version=ALERT_ELIGIBILITY_POLICY_VERSION,
        )

        try:
            inserted = self._alerts.add(candidate)
        except FireAlertDuplicateError:
            # The clean case: the repository's own nested SAVEPOINT
            # already isolated the failed insert -- the outer
            # transaction needs no rollback of its own.
            winner = self._alerts.get_by_risk_evaluation_id(evaluation.evaluation_id)
            if winner is None:
                self._db.rollback()
                raise FireAlertPersistenceError(
                    "fire alert identity conflict reported but no existing row was "
                    "found on re-select"
                )
            self._db.commit()
            return AlertGenerationResult(outcome="existing", alert=winner)
        except SQLAlchemyError as exc:
            # A concurrent insert race on the same unique identity does
            # not always surface as a clean duplicate-key IntegrityError
            # -- InnoDB may instead resolve it as a deadlock
            # (OperationalError) when neither competing row already
            # exists at read time. Roll back fully and re-check by the
            # exact unique identity before concluding this was a
            # genuine, unrelated failure -- the loser must safely
            # recover and return the winner, not just the narrower
            # duplicate-key manifestation of the same race. Never masks
            # an unrelated failure as a successful idempotency recovery.
            self._db.rollback()
            winner = self._alerts.get_by_risk_evaluation_id(evaluation.evaluation_id)
            if winner is not None:
                self._db.commit()
                return AlertGenerationResult(outcome="existing", alert=winner)
            raise FireAlertPersistenceError(
                "fire alert could not be persisted due to an unexpected persistence failure"
            ) from exc

        self._db.commit()
        return AlertGenerationResult(outcome="created", alert=inserted)
