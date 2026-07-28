from contextlib import contextmanager
from datetime import datetime
from typing import Iterator

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.constants import FIRE_ALERT_VERIFICATION_REVIEW_STATUS_PENDING
from app.core.security import now_naive_utc
from app.models.fire_alert import FireAlert
from app.models.fire_alert_verification import FireAlertVerification
from app.models.user import AppUser
from app.repositories.fire_alert_repository import FireAlertRepository
from app.repositories.fire_alert_verification_repository import FireAlertVerificationRepository
from app.services.audit_service import (
    AUDIT_RESULT_SUCCESS,
    AuditContext,
    AuditService,
)
from app.services.fire_alert_management_service import FireAlertNotFoundError

# ---- Phase 4F1: Field Verification Backend Foundation ----------------------
#
# A verification is a human observation submitted against an existing
# fire_alert row. This service owns every transaction boundary:
# FireAlertVerificationRepository/FireAlertRepository/AuditService here
# only ever flush, never commit or roll back. Every audit row written
# for a *successful* mutation is added to the same transaction as that
# mutation -- one self._db.commit() persists both together. A failed
# mutation (not found, duplicate active verification, invalid
# transition, or a persistence failure) never produces an audit row of
# any kind, and always ends in exactly one rollback.
#
# Deliberately never touches fire_alert.alert_status or any
# acknowledge/resolve lifecycle field (Phase 3D remains the only owner
# of that lifecycle), never touches satellite_hotspot or
# hotspot_risk_evaluation, never recalculates a score, and never
# generates another fire_alert row. There is no generic "update" method
# -- submit()/approve()/reject() are the only three mutations, mirroring
# FireAlertManagementService's acknowledge()/resolve() shape exactly.

RESOURCE_TYPE_FIRE_ALERT_VERIFICATION = "fire_alert_verification"
AUDIT_ACTION_FIRE_ALERT_VERIFICATION_SUBMITTED = "fire_alert_verification.submitted"
AUDIT_ACTION_FIRE_ALERT_VERIFICATION_APPROVED = "fire_alert_verification.approved"
AUDIT_ACTION_FIRE_ALERT_VERIFICATION_REJECTED = "fire_alert_verification.rejected"


class FireAlertVerificationNotFoundError(Exception):
    """Raised when no fire_alert_verification row exists for the given id,
    or when it exists but belongs to a different alert_id than the one
    requested -- both cases surface identically as a generic 404, never
    revealing which of the two actually happened."""

    def __init__(self, verification_id: int) -> None:
        self.verification_id = verification_id
        super().__init__(f"fire_alert_verification {verification_id} not found")


class FireAlertVerificationDuplicateActiveError(Exception):
    """Raised when a new submission is attempted while another
    pending_review or approved verification already exists for the
    alert (Phase 4F1 rules 2, 5, 6). A rejected verification never
    triggers this -- a new submission is always allowed after a
    rejection (rule 4)."""

    def __init__(self, alert_id: int) -> None:
        self.alert_id = alert_id
        super().__init__(f"an active verification already exists for fire_alert {alert_id}")


class FireAlertVerificationInvalidTransitionError(Exception):
    """Raised when approve()/reject() is attempted on a verification
    whose review_status is not 'pending_review' -- 'approved' and
    'rejected' are both terminal (Phase 4F1 rules 7, 8). Never carries
    request data beyond the current status label."""

    def __init__(self, current_status: str) -> None:
        self.current_status = current_status
        super().__init__(f"cannot review a verification with status '{current_status}'")


class FireAlertVerificationPersistenceError(Exception):
    """Raised for an unexpected database failure. Never carries the
    original driver exception's raw text -- only a generic, safe
    description. The original exception remains available via __cause__
    for internal diagnostics only, never for display to a caller."""


class FireAlertVerificationService:
    def __init__(
        self,
        db: Session,
        *,
        verification_repository: FireAlertVerificationRepository | None = None,
        fire_alert_repository: FireAlertRepository | None = None,
        audit_service: AuditService | None = None,
    ) -> None:
        self._db = db
        self._verifications = verification_repository or FireAlertVerificationRepository(db)
        self._alerts = fire_alert_repository or FireAlertRepository(db)
        self._audit = audit_service or AuditService(db)

    # ---- reads --------------------------------------------------------

    def _get_alert(self, alert_id: int) -> FireAlert:
        alert = self._alerts.get_by_id(alert_id)
        if alert is None:
            raise FireAlertNotFoundError(alert_id)
        return alert

    def list_for_alert(self, alert_id: int) -> list[FireAlertVerification]:
        self._get_alert(alert_id)
        return self._verifications.list_by_alert_id(alert_id)

    # ---- mutations ------------------------------------------------------

    @contextmanager
    def _locked_transaction(self) -> Iterator[None]:
        """Ensures the transaction the parent fire_alert row's FOR UPDATE
        lock begins in always ends in exactly one commit or rollback,
        even when a post-lock business-rule check (duplicate active
        verification, invalid transition, not-found) fails before the
        mutation is ever reached. Mirrors
        FireAlertManagementService._locked_transaction()'s identical role
        and exception policy exactly."""
        try:
            yield
        except (
            FireAlertNotFoundError,
            FireAlertVerificationNotFoundError,
            FireAlertVerificationDuplicateActiveError,
            FireAlertVerificationInvalidTransitionError,
        ):
            self._db.rollback()
            raise
        except SQLAlchemyError as exc:
            self._db.rollback()
            raise FireAlertVerificationPersistenceError(
                "fire alert verification failed unexpectedly during persistence"
            ) from exc

    def _audit_metadata(
        self, *, alert_id: int, verification_id: int, outcome: str, review_status: str
    ) -> dict:
        """Exactly the four safe fields approved for Phase 4F1 audit
        metadata -- never verification_note, review_note, coordinates,
        actor credentials, or exception text (Phase 4F1 section K)."""
        return {
            "alert_id": alert_id,
            "verification_id": verification_id,
            "outcome": outcome,
            "review_status": review_status,
        }

    def submit(
        self,
        alert_id: int,
        *,
        outcome: str,
        observation_method: str,
        observed_at_utc: datetime,
        verification_note: str | None,
        actor: AppUser,
        audit_context: AuditContext,
    ) -> FireAlertVerification:
        with self._locked_transaction():
            # Locks the parent fire_alert row first -- every concurrent
            # submission attempt for this same alert_id is serialized
            # here before either transaction's duplicate-active check
            # below can run (Phase 4F1 section G).
            alert = self._alerts.get_by_id_for_update(alert_id)
            if alert is None:
                raise FireAlertNotFoundError(alert_id)

            existing = self._verifications.find_active_for_alert(alert_id)
            if existing is not None:
                raise FireAlertVerificationDuplicateActiveError(alert_id)

            try:
                verification = FireAlertVerification(
                    alert_id=alert_id,
                    outcome=outcome,
                    observation_method=observation_method,
                    observed_at_utc=observed_at_utc,
                    verification_note=verification_note,
                    review_status=FIRE_ALERT_VERIFICATION_REVIEW_STATUS_PENDING,
                    submitted_by=actor.user_id,
                )
                self._verifications.add(verification)
                self._audit.record(
                    action=AUDIT_ACTION_FIRE_ALERT_VERIFICATION_SUBMITTED,
                    resource_type=RESOURCE_TYPE_FIRE_ALERT_VERIFICATION,
                    resource_id=str(verification.verification_id),
                    result=AUDIT_RESULT_SUCCESS,
                    context=audit_context,
                    actor_user_id=actor.user_id,
                    metadata=self._audit_metadata(
                        alert_id=alert_id,
                        verification_id=verification.verification_id,
                        outcome=verification.outcome,
                        review_status=verification.review_status,
                    ),
                )
                self._db.commit()
            except SQLAlchemyError as exc:
                self._db.rollback()
                raise FireAlertVerificationPersistenceError(
                    "fire alert verification failed unexpectedly during persistence"
                ) from exc

            return verification

    def _get_for_review(self, alert_id: int, verification_id: int) -> FireAlertVerification:
        # Locks the parent fire_alert row first, then the target
        # verification row -- this consistent lock order (alert, then
        # verification) is identical to submit()'s own order above, so a
        # concurrent submit()/approve()/reject() on the same alert can
        # never deadlock against this method (Phase 4F1 section G).
        alert = self._alerts.get_by_id_for_update(alert_id)
        if alert is None:
            raise FireAlertNotFoundError(alert_id)

        verification = self._verifications.get_by_id_for_update(verification_id)
        if verification is None or verification.alert_id != alert_id:
            raise FireAlertVerificationNotFoundError(verification_id)

        return verification

    def approve(
        self,
        alert_id: int,
        verification_id: int,
        *,
        review_note: str | None,
        actor: AppUser,
        audit_context: AuditContext,
    ) -> FireAlertVerification:
        with self._locked_transaction():
            verification = self._get_for_review(alert_id, verification_id)
            if verification.review_status != FIRE_ALERT_VERIFICATION_REVIEW_STATUS_PENDING:
                raise FireAlertVerificationInvalidTransitionError(verification.review_status)

            try:
                self._verifications.mark_approved(
                    verification,
                    reviewed_at=now_naive_utc(),
                    reviewed_by=actor.user_id,
                    review_note=review_note,
                )
                self._audit.record(
                    action=AUDIT_ACTION_FIRE_ALERT_VERIFICATION_APPROVED,
                    resource_type=RESOURCE_TYPE_FIRE_ALERT_VERIFICATION,
                    resource_id=str(verification.verification_id),
                    result=AUDIT_RESULT_SUCCESS,
                    context=audit_context,
                    actor_user_id=actor.user_id,
                    metadata=self._audit_metadata(
                        alert_id=alert_id,
                        verification_id=verification.verification_id,
                        outcome=verification.outcome,
                        review_status=verification.review_status,
                    ),
                )
                self._db.commit()
            except SQLAlchemyError as exc:
                self._db.rollback()
                raise FireAlertVerificationPersistenceError(
                    "fire alert verification failed unexpectedly during persistence"
                ) from exc

            return verification

    def reject(
        self,
        alert_id: int,
        verification_id: int,
        *,
        review_note: str,
        actor: AppUser,
        audit_context: AuditContext,
    ) -> FireAlertVerification:
        with self._locked_transaction():
            verification = self._get_for_review(alert_id, verification_id)
            if verification.review_status != FIRE_ALERT_VERIFICATION_REVIEW_STATUS_PENDING:
                raise FireAlertVerificationInvalidTransitionError(verification.review_status)

            try:
                self._verifications.mark_rejected(
                    verification,
                    reviewed_at=now_naive_utc(),
                    reviewed_by=actor.user_id,
                    review_note=review_note,
                )
                self._audit.record(
                    action=AUDIT_ACTION_FIRE_ALERT_VERIFICATION_REJECTED,
                    resource_type=RESOURCE_TYPE_FIRE_ALERT_VERIFICATION,
                    resource_id=str(verification.verification_id),
                    result=AUDIT_RESULT_SUCCESS,
                    context=audit_context,
                    actor_user_id=actor.user_id,
                    metadata=self._audit_metadata(
                        alert_id=alert_id,
                        verification_id=verification.verification_id,
                        outcome=verification.outcome,
                        review_status=verification.review_status,
                    ),
                )
                self._db.commit()
            except SQLAlchemyError as exc:
                self._db.rollback()
                raise FireAlertVerificationPersistenceError(
                    "fire alert verification failed unexpectedly during persistence"
                ) from exc

            return verification
