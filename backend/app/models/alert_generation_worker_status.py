from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, Integer, String, false, func, true
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import (
    ALERT_GENERATION_WORKER_NAME_MAX_LENGTH,
    ALERT_GENERATION_WORKER_STATUS_MAX_LENGTH,
    ALERT_GENERATION_WORKER_STATUSES,
)
from app.core.database import Base


class AlertGenerationWorkerStatus(Base):
    """Current claim/health state for the dedicated alert-generation
    worker (Phase 3C -- Fire Alert Generation and Persistence).

    Deliberately its own table, never risk_evaluation_worker_status or
    provider_sync_status -- alert generation is a separate pipeline from
    risk evaluation, decoupled precisely so a persisted risk evaluation
    can be retried later for alert creation if that creation previously
    failed (approved Phase 3C architecture decision 1). Exactly one
    well-known row is ever expected (worker_name ==
    app.core.constants.ALERT_GENERATION_WORKER_NAME), created idempotently
    and race-safely by
    AlertGenerationWorkerStatusRepository.initialize_if_absent(), mirroring
    RiskEvaluationWorkerStatus's identical singleton-row shape exactly.

    heartbeat_at is a column distinct from updated_at, matching
    RiskEvaluationWorkerStatus's own identical convention: heartbeat_at is
    the domain-specific "is this claim still alive" signal (set at claim
    time and after every completed batch), while updated_at is this row's
    ordinary last-touched bookkeeping timestamp.

    No raw exception text, coordinate, URL, secret, CSV payload, or
    database URL is ever stored in any column here -- only the fixed,
    safe categorical/numeric fields below.
    """

    __tablename__ = "alert_generation_worker_status"
    __table_args__ = (
        CheckConstraint(
            "last_status IN ({})".format(
                ", ".join(repr(v) for v in ALERT_GENERATION_WORKER_STATUSES)
            ),
            name="ck_alert_generation_worker_status_last_status_values",
        ),
        CheckConstraint(
            "consecutive_failures >= 0",
            name="ck_alert_generation_worker_status_failures_non_negative",
        ),
    )

    worker_name: Mapped[str] = mapped_column(
        String(ALERT_GENERATION_WORKER_NAME_MAX_LENGTH), primary_key=True
    )
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=true())
    is_running: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())
    last_status: Mapped[str] = mapped_column(
        String(ALERT_GENERATION_WORKER_STATUS_MAX_LENGTH), nullable=False, server_default="never_run"
    )
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    next_scheduled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )
