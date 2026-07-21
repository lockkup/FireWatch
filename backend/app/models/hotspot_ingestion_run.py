from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import (
    INGESTION_RUN_STATUSES,
    INGESTION_STATUS_MAX_LENGTH,
    INGESTION_TRIGGER_TYPES,
    PROVIDER_NAME_MAX_LENGTH,
    TRIGGER_TYPE_MAX_LENGTH,
)
from app.core.database import Base


class HotspotIngestionRun(Base):
    """Audit record of one attempted satellite hotspot synchronization.

    Phase 2.1 data foundation only. No ingestion service writes to this
    table yet (see Phase 2.3 of the Phase 2 implementation plan) and no
    sample rows are created anywhere in this repository.
    """

    __tablename__ = "hotspot_ingestion_run"
    __table_args__ = (
        CheckConstraint(
            "trigger_type IN ({})".format(", ".join(repr(v) for v in INGESTION_TRIGGER_TYPES)),
            name="ck_hotspot_ingestion_run_trigger_type",
        ),
        CheckConstraint(
            "status IN ({})".format(", ".join(repr(v) for v in INGESTION_RUN_STATUSES)),
            name="ck_hotspot_ingestion_run_status",
        ),
        Index("ix_hotspot_ingestion_run_provider_started_at", "provider", "started_at"),
    )

    run_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider: Mapped[str] = mapped_column(String(PROVIDER_NAME_MAX_LENGTH), nullable=False)
    monitoring_area_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey(
            "monitoring_area.monitoring_area_id",
            name="fk_hotspot_ingestion_run_monitoring_area_id",
        ),
        nullable=False,
    )
    requested_bbox: Mapped[dict] = mapped_column(JSON, nullable=False)
    trigger_type: Mapped[str] = mapped_column(String(TRIGGER_TYPE_MAX_LENGTH), nullable=False)
    status: Mapped[str] = mapped_column(String(INGESTION_STATUS_MAX_LENGTH), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    records_fetched: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    records_inserted: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    records_updated: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    records_duplicate: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    records_outside_scope: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
