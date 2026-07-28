from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.constants import (
    FIRE_ALERT_VERIFICATION_REVIEW_STATUS_APPROVED,
    FIRE_ALERT_VERIFICATION_REVIEW_STATUS_PENDING,
    FIRE_ALERT_VERIFICATION_REVIEW_STATUS_REJECTED,
)
from app.models.fire_alert_verification import FireAlertVerification

_ACTIVE_REVIEW_STATUSES = (
    FIRE_ALERT_VERIFICATION_REVIEW_STATUS_PENDING,
    FIRE_ALERT_VERIFICATION_REVIEW_STATUS_APPROVED,
)


class FireAlertVerificationRepository:
    """Persistence-only access to fire_alert_verification (Phase 4F1).

    Deliberately contains no business logic: duplicate-submission
    prevention, review-transition validation, and every transaction
    boundary (commit/rollback) belong to FireAlertVerificationService,
    not here -- this class only ever adds/flushes/reads, never commits
    or rolls back the outer transaction. There is no generic update or
    delete method of any kind -- mark_approved()/mark_rejected() below
    are the only two review-mutating methods, each applying exactly the
    fields its own name implies, mirroring
    FireAlertRepository.mark_acknowledged()/mark_resolved() exactly.
    Never touches fire_alert.alert_status, satellite_hotspot, or
    hotspot_risk_evaluation.
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    def add(self, verification: FireAlertVerification) -> FireAlertVerification:
        self._db.add(verification)
        self._db.flush()
        return verification

    def get_by_id(self, verification_id: int) -> FireAlertVerification | None:
        """Plain, unlocked read for GET history and for the not-found/
        alert-mismatch checks ahead of approve/reject -- never used
        ahead of the review mutation itself (see get_by_id_for_update()
        below)."""
        return self._db.scalar(
            select(FireAlertVerification).where(
                FireAlertVerification.verification_id == verification_id
            )
        )

    def get_by_id_for_update(self, verification_id: int) -> FireAlertVerification | None:
        """Row-locked read (SELECT ... FOR UPDATE) for approve()/reject()
        -- a concurrent transaction attempting this same locked read
        blocks until this transaction commits or rolls back, then
        observes the now-committed review_status, instead of two
        concurrent review transitions both reading 'pending_review' and
        both successfully overwriting each other. Always acquired after
        the parent fire_alert row's own lock (see
        FireAlertVerificationService), never before -- a consistent lock
        order (alert, then verification) avoids a deadlock against a
        concurrent submission also locking the same alert row first."""
        return self._db.scalar(
            select(FireAlertVerification)
            .where(FireAlertVerification.verification_id == verification_id)
            .with_for_update()
        )

    def list_by_alert_id(self, alert_id: int) -> list[FireAlertVerification]:
        """Every verification row for one alert, newest first
        (submitted_at DESC, verification_id DESC -- a stable tiebreaker
        for rows sharing the same submitted_at) -- includes rejected
        rows (never deleted) and, after a rejection, any later
        resubmission."""
        return list(
            self._db.scalars(
                select(FireAlertVerification)
                .where(FireAlertVerification.alert_id == alert_id)
                .order_by(
                    FireAlertVerification.submitted_at.desc(),
                    FireAlertVerification.verification_id.desc(),
                )
            )
        )

    def find_active_for_alert(self, alert_id: int) -> FireAlertVerification | None:
        """The exact 'pending_review' or 'approved' row for one alert, if
        one exists -- called only while the caller already holds the
        parent fire_alert row's FOR UPDATE lock (see
        FireAlertVerificationService.submit()), so this plain (unlocked)
        SELECT is still race-free: every concurrent submission attempt
        for the same alert_id is already serialized by that parent lock
        before reaching this check."""
        return self._db.scalar(
            select(FireAlertVerification)
            .where(FireAlertVerification.alert_id == alert_id)
            .where(FireAlertVerification.review_status.in_(_ACTIVE_REVIEW_STATUSES))
        )

    def mark_approved(
        self,
        verification: FireAlertVerification,
        *,
        reviewed_at: datetime,
        reviewed_by: int,
        review_note: str | None,
    ) -> None:
        """Applies exactly the four fields an approval changes --
        review_status, reviewed_at, reviewed_by, review_note. updated_at
        advances via the model's own onupdate=func.now() convention,
        never set explicitly here. The caller
        (FireAlertVerificationService.approve()) has already validated
        the transition is allowed before calling this method."""
        verification.review_status = FIRE_ALERT_VERIFICATION_REVIEW_STATUS_APPROVED
        verification.reviewed_at = reviewed_at
        verification.reviewed_by = reviewed_by
        verification.review_note = review_note
        self._db.flush()

    def mark_rejected(
        self,
        verification: FireAlertVerification,
        *,
        reviewed_at: datetime,
        reviewed_by: int,
        review_note: str,
    ) -> None:
        """Applies exactly the four fields a rejection changes --
        review_status, reviewed_at, reviewed_by, review_note. The caller
        (FireAlertVerificationService.reject()) has already validated
        the transition is allowed and that review_note is nonblank
        before calling this method."""
        verification.review_status = FIRE_ALERT_VERIFICATION_REVIEW_STATUS_REJECTED
        verification.reviewed_at = reviewed_at
        verification.reviewed_by = reviewed_by
        verification.review_note = review_note
        self._db.flush()
