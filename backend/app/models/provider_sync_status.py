from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, Integer, String, false, func, true
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import (
    INGESTION_STATUS_MAX_LENGTH,
    PROVIDER_NAME_MAX_LENGTH,
    PROVIDER_SYNC_STATUSES,
)
from app.core.database import Base


class ProviderSyncStatus(Base):
    """Current synchronization state for one satellite provider.

    Phase 2.1 data foundation only. No scheduler or synchronization logic
    writes to this table yet, and no default provider row is seeded here.
    """

    __tablename__ = "provider_sync_status"
    __table_args__ = (
        CheckConstraint(
            "last_status IN ({})".format(", ".join(repr(v) for v in PROVIDER_SYNC_STATUSES)),
            name="ck_provider_sync_status_last_status",
        ),
        CheckConstraint(
            "consecutive_failures >= 0",
            name="ck_provider_sync_status_consecutive_failures_non_negative",
        ),
    )

    provider: Mapped[str] = mapped_column(String(PROVIDER_NAME_MAX_LENGTH), primary_key=True)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=true())
    is_running: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_status: Mapped[str] = mapped_column(
        String(INGESTION_STATUS_MAX_LENGTH), nullable=False, server_default="never_run"
    )
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    next_scheduled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )
