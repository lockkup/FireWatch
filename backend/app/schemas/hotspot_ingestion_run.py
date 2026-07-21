from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.constants import (
    INGESTION_RUN_STATUSES,
    INGESTION_TRIGGER_TYPES,
    PROVIDER_NAME_MAX_LENGTH,
)


class HotspotIngestionRunResponse(BaseModel):
    """Response schema for hotspot_ingestion_run (Phase 2.1 data foundation).

    Read-only audit record -- no create/update schema is defined because
    this table will only ever be written by the future ingestion service
    (Phase 2.3+), never accepted as public API input.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, from_attributes=True)

    run_id: int
    provider: str = Field(min_length=1, max_length=PROVIDER_NAME_MAX_LENGTH)
    monitoring_area_id: int
    requested_bbox: dict[str, Any]
    # Reuses the constants tuples as the Literal arguments so the allowed
    # value list is defined exactly once (also enforced by a DB CHECK
    # constraint on the same values).
    trigger_type: Literal[INGESTION_TRIGGER_TYPES]
    status: Literal[INGESTION_RUN_STATUSES]
    started_at: datetime
    finished_at: datetime | None = None
    records_fetched: int = Field(ge=0)
    records_inserted: int = Field(ge=0)
    records_updated: int = Field(ge=0)
    records_duplicate: int = Field(ge=0)
    records_outside_scope: int = Field(ge=0)
    error_message: str | None = None
    created_at: datetime
