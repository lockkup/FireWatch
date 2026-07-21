from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.constants import (
    ACQUISITION_TIME_RAW_MAX_LENGTH,
    CONFIDENCE_RAW_MAX_LENGTH,
    DEDUP_FINGERPRINT_LENGTH,
    INSTRUMENT_MAX_LENGTH,
    PROVIDER_DETECTION_ID_MAX_LENGTH,
    PROVIDER_NAME_MAX_LENGTH,
    PROVIDER_VERSION_MAX_LENGTH,
    SATELLITE_HOTSPOT_DAY_NIGHT_VALUES,
    SATELLITE_MAX_LENGTH,
    SOURCE_DATASET_MAX_LENGTH,
)


class SatelliteHotspotResponse(BaseModel):
    """Response schema for satellite_hotspot (Phase 2.1 data foundation).

    Read-only -- no create/update schema is defined because this table
    will only ever be written by the future provider ingestion service
    (Phase 2.2+), never accepted as public API input. `detected_at_utc` is
    returned as stored (naive UTC), matching this repository's existing
    convention of plain (non-timezone-aware) `datetime` fields; Bangkok
    conversion is deferred to later service/response code per the Phase 2
    plan, not implemented here.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, from_attributes=True)

    hotspot_id: int
    provider: str = Field(min_length=1, max_length=PROVIDER_NAME_MAX_LENGTH)
    source_dataset: str = Field(min_length=1, max_length=SOURCE_DATASET_MAX_LENGTH)
    provider_detection_id: str | None = Field(default=None, max_length=PROVIDER_DETECTION_ID_MAX_LENGTH)
    satellite: str | None = Field(default=None, max_length=SATELLITE_MAX_LENGTH)
    instrument: str | None = Field(default=None, max_length=INSTRUMENT_MAX_LENGTH)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    acquisition_date: date
    acquisition_time_raw: str | None = Field(default=None, max_length=ACQUISITION_TIME_RAW_MAX_LENGTH)
    detected_at_utc: datetime
    confidence_raw: str | None = Field(default=None, max_length=CONFIDENCE_RAW_MAX_LENGTH)
    confidence_normalized: int | None = Field(default=None, ge=0, le=100)
    frp: float | None = None
    brightness_primary: float | None = None
    brightness_secondary: float | None = None
    # Reuses the constants tuple as the Literal arguments so the allowed
    # value list is defined exactly once (also enforced by a DB CHECK
    # constraint on the same values).
    day_night: Literal[SATELLITE_HOTSPOT_DAY_NIGHT_VALUES] | None = None
    scan: float | None = None
    track: float | None = None
    provider_version: str | None = Field(default=None, max_length=PROVIDER_VERSION_MAX_LENGTH)
    raw_payload: dict[str, Any]
    monitoring_area_id: int | None = None
    is_within_monitoring_scope: bool
    ingestion_run_id: int
    dedup_fingerprint: str = Field(min_length=DEDUP_FINGERPRINT_LENGTH, max_length=DEDUP_FINGERPRINT_LENGTH)
    created_at: datetime
    updated_at: datetime
