from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import (
    FIRE_ALERT_VERIFICATION_NOTE_MAX_LENGTH,
    FIRE_ALERT_VERIFICATION_OBSERVATION_METHOD_MAX_LENGTH,
    FIRE_ALERT_VERIFICATION_OBSERVATION_METHODS,
    FIRE_ALERT_VERIFICATION_OUTCOME_MAX_LENGTH,
    FIRE_ALERT_VERIFICATION_OUTCOMES,
    FIRE_ALERT_VERIFICATION_REVIEW_STATUS_MAX_LENGTH,
    FIRE_ALERT_VERIFICATION_REVIEW_STATUSES,
)
from app.core.database import Base


class FireAlertVerification(Base):
    """One human observation submitted against an existing fire_alert row
    (Phase 4F1 -- Field Verification Backend Foundation).

    Deliberately its own table, entirely separate from fire_alert's own
    alert_status/acknowledged_*/resolved_* lifecycle columns (Phase 3D) --
    a verification is never an acknowledgement or a resolution, and this
    model/its repository/service never write to fire_alert.alert_status
    or any lifecycle field. Also never touches satellite_hotspot or
    hotspot_risk_evaluation, never recalculates a score, and never
    generates another fire_alert row.

    alert_id is a plain (non-unique) foreign key -- many verification
    rows may exist for the same alert over time: a rejected verification
    is preserved forever, and a new submission is allowed afterward (a
    fresh row, never an edit of the rejected one). At most one row per
    alert may be 'pending_review' or 'approved' at a time, but this
    invariant is conditional (many 'rejected' rows may coexist) and
    cannot be expressed as a static uniqueness constraint in MySQL 8.4 --
    it is enforced only at the service layer by locking the parent
    fire_alert row before checking for an existing pending/approved
    row and inserting (see
    app/repositories/fire_alert_verification_repository.py).

    The ck_fire_alert_verification_review_status_consistency CHECK below
    mirrors fire_alert's own ck_fire_alert_status_lifecycle_consistency
    exactly: 'pending_review' requires reviewed_by/reviewed_at both
    NULL; 'approved' requires both non-NULL; 'rejected' requires both
    non-NULL AND a nonblank review_note. 'approved' and 'rejected' are
    both terminal -- FireAlertVerificationService never transitions out
    of either (enforced at the service layer; a per-row CHECK cannot see
    a row's own previous value in MySQL).

    No photo/file reference, camera/geolocation data, external-storage
    path, AI-classification field, or training-label column exists here
    -- training-label eligibility is derived only in the response schema
    from (review_status, outcome), never persisted.
    """

    __tablename__ = "fire_alert_verification"
    __table_args__ = (
        CheckConstraint(
            "outcome IN ({})".format(
                ", ".join(repr(v) for v in FIRE_ALERT_VERIFICATION_OUTCOMES)
            ),
            name="ck_fire_alert_verification_outcome_values",
        ),
        CheckConstraint(
            "observation_method IN ({})".format(
                ", ".join(repr(v) for v in FIRE_ALERT_VERIFICATION_OBSERVATION_METHODS)
            ),
            name="ck_fire_alert_verification_observation_method_values",
        ),
        CheckConstraint(
            "review_status IN ({})".format(
                ", ".join(repr(v) for v in FIRE_ALERT_VERIFICATION_REVIEW_STATUSES)
            ),
            name="ck_fire_alert_verification_review_status_values",
        ),
        CheckConstraint(
            "(review_status = 'pending_review'"
            " AND reviewed_by IS NULL AND reviewed_at IS NULL)"
            " OR (review_status = 'approved'"
            " AND reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL)"
            " OR (review_status = 'rejected'"
            " AND reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL"
            " AND review_note IS NOT NULL AND TRIM(review_note) <> '')",
            name="ck_fire_alert_verification_review_status_consistency",
        ),
        CheckConstraint(
            "reviewed_at IS NULL OR reviewed_at >= submitted_at",
            name="ck_fire_alert_verification_reviewed_after_submitted",
        ),
        Index("ix_fire_alert_verification_alert_id", "alert_id"),
        Index("ix_fire_alert_verification_review_status", "review_status"),
        Index("ix_fire_alert_verification_submitted_by", "submitted_by"),
        Index(
            "ix_fire_alert_verification_submitted_at_verification_id",
            "submitted_at",
            "verification_id",
        ),
    )

    verification_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    alert_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("fire_alert.alert_id", name="fk_fire_alert_verification_alert_id"),
        nullable=False,
    )
    outcome: Mapped[str] = mapped_column(
        String(FIRE_ALERT_VERIFICATION_OUTCOME_MAX_LENGTH), nullable=False
    )
    observation_method: Mapped[str] = mapped_column(
        String(FIRE_ALERT_VERIFICATION_OBSERVATION_METHOD_MAX_LENGTH), nullable=False
    )
    observed_at_utc: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    verification_note: Mapped[str | None] = mapped_column(
        String(FIRE_ALERT_VERIFICATION_NOTE_MAX_LENGTH), nullable=True
    )
    review_status: Mapped[str] = mapped_column(
        String(FIRE_ALERT_VERIFICATION_REVIEW_STATUS_MAX_LENGTH),
        nullable=False,
        server_default="pending_review",
    )
    submitted_by: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("app_user.user_id", name="fk_fire_alert_verification_submitted_by"),
        nullable=False,
    )
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
    reviewed_by: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("app_user.user_id", name="fk_fire_alert_verification_reviewed_by"),
        nullable=True,
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    review_note: Mapped[str | None] = mapped_column(
        String(FIRE_ALERT_VERIFICATION_NOTE_MAX_LENGTH), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )
