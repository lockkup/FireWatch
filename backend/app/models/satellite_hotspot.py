from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    CHAR,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    UniqueConstraint,
    false,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import (
    ACQUISITION_TIME_RAW_MAX_LENGTH,
    CONFIDENCE_RAW_MAX_LENGTH,
    DAY_NIGHT_MAX_LENGTH,
    DEDUP_FINGERPRINT_LENGTH,
    INSTRUMENT_MAX_LENGTH,
    PROVIDER_DETECTION_ID_MAX_LENGTH,
    PROVIDER_NAME_MAX_LENGTH,
    PROVIDER_VERSION_MAX_LENGTH,
    SATELLITE_HOTSPOT_DAY_NIGHT_VALUES,
    SATELLITE_MAX_LENGTH,
    SOURCE_DATASET_MAX_LENGTH,
)
from app.core.database import Base


class SatelliteHotspot(Base):
    """Normalized raw satellite thermal detection (Phase 2.1 data foundation).

    A row here is a raw provider detection, not a confirmed wildfire and
    not an aggregated event -- clustering into `fire_event` and any risk
    scoring happen in later Phase 2 sub-phases, not here.

    Raw detections are immutable scientific source records in principle,
    so no soft-delete/mark_flag column is added (unlike `area_type` and
    `monitoring_area`, which are user-managed configuration entities where
    `is_active` toggles visibility). `updated_at` exists only so a later
    provider correction for the same physical detection -- matched by
    `dedup_fingerprint`, never by a new row -- can update mutable fields
    such as confidence/FRP in place; no such upsert logic is implemented
    in this phase.
    """

    __tablename__ = "satellite_hotspot"
    __table_args__ = (
        UniqueConstraint("dedup_fingerprint", name="uq_satellite_hotspot_dedup_fingerprint"),
        CheckConstraint(
            "day_night IS NULL OR day_night IN ({})".format(
                ", ".join(repr(v) for v in SATELLITE_HOTSPOT_DAY_NIGHT_VALUES)
            ),
            name="ck_satellite_hotspot_day_night_values",
        ),
        CheckConstraint(
            "latitude >= -90 AND latitude <= 90",
            name="ck_satellite_hotspot_latitude_range",
        ),
        CheckConstraint(
            "longitude >= -180 AND longitude <= 180",
            name="ck_satellite_hotspot_longitude_range",
        ),
        CheckConstraint(
            "confidence_normalized IS NULL OR confidence_normalized BETWEEN 0 AND 100",
            name="ck_satellite_hotspot_confidence_normalized_range",
        ),
        Index("ix_satellite_hotspot_detected_at_utc", "detected_at_utc"),
        Index("ix_satellite_hotspot_provider_source_dataset", "provider", "source_dataset"),
        Index("ix_satellite_hotspot_monitoring_area_id", "monitoring_area_id"),
        Index("ix_satellite_hotspot_ingestion_run_id", "ingestion_run_id"),
        Index(
            "ix_satellite_hotspot_scope_detected_at",
            "is_within_monitoring_scope",
            "detected_at_utc",
        ),
    )

    hotspot_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider: Mapped[str] = mapped_column(String(PROVIDER_NAME_MAX_LENGTH), nullable=False)
    source_dataset: Mapped[str] = mapped_column(String(SOURCE_DATASET_MAX_LENGTH), nullable=False)
    provider_detection_id: Mapped[str | None] = mapped_column(
        String(PROVIDER_DETECTION_ID_MAX_LENGTH), nullable=True
    )
    satellite: Mapped[str | None] = mapped_column(String(SATELLITE_MAX_LENGTH), nullable=True)
    instrument: Mapped[str | None] = mapped_column(String(INSTRUMENT_MAX_LENGTH), nullable=True)
    latitude: Mapped[float] = mapped_column(Numeric(9, 6), nullable=False)
    longitude: Mapped[float] = mapped_column(Numeric(9, 6), nullable=False)
    acquisition_date: Mapped[date] = mapped_column(Date, nullable=False)
    acquisition_time_raw: Mapped[str | None] = mapped_column(
        String(ACQUISITION_TIME_RAW_MAX_LENGTH), nullable=True
    )
    # Canonical detection timestamp. Asia/Bangkok conversion is derived by
    # response schemas or service code later (see app/core/timezone.py) --
    # no duplicated local-time column is stored here.
    detected_at_utc: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    confidence_raw: Mapped[str | None] = mapped_column(String(CONFIDENCE_RAW_MAX_LENGTH), nullable=True)
    confidence_normalized: Mapped[int | None] = mapped_column(Integer, nullable=True)
    frp: Mapped[float | None] = mapped_column(Numeric(8, 2), nullable=True)
    brightness_primary: Mapped[float | None] = mapped_column(Numeric(8, 2), nullable=True)
    brightness_secondary: Mapped[float | None] = mapped_column(Numeric(8, 2), nullable=True)
    day_night: Mapped[str | None] = mapped_column(String(DAY_NIGHT_MAX_LENGTH), nullable=True)
    scan: Mapped[float | None] = mapped_column(Numeric(6, 3), nullable=True)
    track: Mapped[float | None] = mapped_column(Numeric(6, 3), nullable=True)
    provider_version: Mapped[str | None] = mapped_column(String(PROVIDER_VERSION_MAX_LENGTH), nullable=True)
    raw_payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    monitoring_area_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey(
            "monitoring_area.monitoring_area_id",
            name="fk_satellite_hotspot_monitoring_area_id",
        ),
        nullable=True,
    )
    # Set by the future geographic containment check (Phase 2.3). Defaults
    # to false -- a detection is not assumed in-scope until checked.
    is_within_monitoring_scope: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())
    ingestion_run_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey(
            "hotspot_ingestion_run.run_id",
            name="fk_satellite_hotspot_ingestion_run_id",
        ),
        nullable=False,
    )
    # SHA-256 hex digest -- always exactly 64 characters, so a fixed-length
    # CHAR is a more accurate/efficient MySQL type than a variable-length
    # VARCHAR for this column.
    dedup_fingerprint: Mapped[str] = mapped_column(CHAR(DEDUP_FINGERPRINT_LENGTH), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )
