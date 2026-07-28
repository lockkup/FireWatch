from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.constants import (
    FIRE_ALERT_VERIFICATION_NOTE_MAX_LENGTH,
    FIRE_ALERT_VERIFICATION_OBSERVATION_METHODS,
    FIRE_ALERT_VERIFICATION_OUTCOME_CONFIRMED_FIRE,
    FIRE_ALERT_VERIFICATION_OUTCOME_NO_FIRE,
    FIRE_ALERT_VERIFICATION_OUTCOMES,
    FIRE_ALERT_VERIFICATION_REVIEW_STATUS_APPROVED,
    FIRE_ALERT_VERIFICATION_REVIEW_STATUSES,
    FIRE_ALERT_VERIFICATION_TRAINING_LABEL_NEGATIVE,
    FIRE_ALERT_VERIFICATION_TRAINING_LABEL_POSITIVE,
)

# ---- Phase 4F1: Field Verification Backend Foundation ----------------------
#
# A verification is a human observation submitted against an existing
# fire_alert row -- entirely separate from fire_alert.alert_status and
# its Phase 3D acknowledge/resolve lifecycle. These schemas never expose
# an ORM object, a credential, a session/CSRF token, raw exception text,
# or unrelated user data. training_label_eligible/training_label are
# derived read-only facts computed here from (review_status, outcome)
# only -- never persisted (see app/models/fire_alert_verification.py).


class FireAlertVerificationSubmitRequest(BaseModel):
    """POST /fire-alerts/{alert_id}/verifications request body."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    outcome: Literal[FIRE_ALERT_VERIFICATION_OUTCOMES]
    observation_method: Literal[FIRE_ALERT_VERIFICATION_OBSERVATION_METHODS]
    observed_at_utc: datetime
    verification_note: str | None = Field(
        default=None, max_length=FIRE_ALERT_VERIFICATION_NOTE_MAX_LENGTH
    )


class FireAlertVerificationRejectRequest(BaseModel):
    """POST /fire-alerts/{alert_id}/verifications/{verification_id}/reject
    request body. review_note is required and must be nonblank -- the
    database-level ck_fire_alert_verification_review_status_consistency
    CHECK enforces this too, but this schema rejects a blank value with
    a safe 422 before any database round trip is attempted."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    review_note: str = Field(min_length=1, max_length=FIRE_ALERT_VERIFICATION_NOTE_MAX_LENGTH)

    @field_validator("review_note")
    @classmethod
    def _reject_blank_note(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("review_note must not be blank")
        return value


class FireAlertVerificationApproveRequest(BaseModel):
    """POST /fire-alerts/{alert_id}/verifications/{verification_id}/approve
    request body. review_note is optional here -- approval does not
    require a reason the way rejection does."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    review_note: str | None = Field(
        default=None, max_length=FIRE_ALERT_VERIFICATION_NOTE_MAX_LENGTH
    )


class FireAlertVerificationResponse(BaseModel):
    """Safe projection of one fire_alert_verification row -- every field
    is an existing column on that table except training_label_eligible/
    training_label, which are derived only from (review_status, outcome)
    below, never persisted."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    verification_id: int
    alert_id: int
    outcome: str
    observation_method: str
    observed_at_utc: datetime
    verification_note: str | None
    review_status: str
    submitted_by: int
    submitted_at: datetime
    reviewed_by: int | None
    reviewed_at: datetime | None
    review_note: str | None
    training_label_eligible: bool
    training_label: str | None
    created_at: datetime
    updated_at: datetime


def training_label_eligible(*, review_status: str, outcome: str) -> bool:
    """approved+confirmed_fire or approved+no_fire only -- every other
    combination (pending_review, rejected, or approved+inconclusive) is
    not eligible. Pure function, never touches the database -- reused
    identically by the response builder and by
    FireAlertVerificationService (Phase 4F1 section F)."""
    if review_status != FIRE_ALERT_VERIFICATION_REVIEW_STATUS_APPROVED:
        return False
    return outcome in (
        FIRE_ALERT_VERIFICATION_OUTCOME_CONFIRMED_FIRE,
        FIRE_ALERT_VERIFICATION_OUTCOME_NO_FIRE,
    )


def training_label(*, review_status: str, outcome: str) -> str | None:
    """positive for approved+confirmed_fire, negative for approved+
    no_fire, null otherwise -- derived only, never persisted."""
    if review_status != FIRE_ALERT_VERIFICATION_REVIEW_STATUS_APPROVED:
        return None
    if outcome == FIRE_ALERT_VERIFICATION_OUTCOME_CONFIRMED_FIRE:
        return FIRE_ALERT_VERIFICATION_TRAINING_LABEL_POSITIVE
    if outcome == FIRE_ALERT_VERIFICATION_OUTCOME_NO_FIRE:
        return FIRE_ALERT_VERIFICATION_TRAINING_LABEL_NEGATIVE
    return None


def build_verification_response(verification) -> FireAlertVerificationResponse:
    """Builds the safe response, computing the two derived training-label
    fields from the persisted (review_status, outcome) -- never from
    caller input, never recalculated as a score. Built field-by-field
    (never FireAlertVerificationResponse.model_validate(verification)
    directly) since the ORM row itself has no training_label_eligible/
    training_label attribute for from_attributes to read."""
    return FireAlertVerificationResponse(
        verification_id=verification.verification_id,
        alert_id=verification.alert_id,
        outcome=verification.outcome,
        observation_method=verification.observation_method,
        observed_at_utc=verification.observed_at_utc,
        verification_note=verification.verification_note,
        review_status=verification.review_status,
        submitted_by=verification.submitted_by,
        submitted_at=verification.submitted_at,
        reviewed_by=verification.reviewed_by,
        reviewed_at=verification.reviewed_at,
        review_note=verification.review_note,
        training_label_eligible=training_label_eligible(
            review_status=verification.review_status, outcome=verification.outcome
        ),
        training_label=training_label(
            review_status=verification.review_status, outcome=verification.outcome
        ),
        created_at=verification.created_at,
        updated_at=verification.updated_at,
    )
