from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.constants import PROVIDER_NAME_MAX_LENGTH, PROVIDER_SYNC_STATUSES


class ProviderSyncStatusResponse(BaseModel):
    """Response schema for provider_sync_status (Phase 2.1 data foundation).

    Read-only current-state snapshot -- no create/update schema is defined
    because this table will only ever be written by the future scheduler
    (Phase 2.8), never accepted as public API input.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, from_attributes=True)

    provider: str = Field(min_length=1, max_length=PROVIDER_NAME_MAX_LENGTH)
    is_enabled: bool
    is_running: bool
    last_attempt_at: datetime | None = None
    last_success_at: datetime | None = None
    last_status: Literal[PROVIDER_SYNC_STATUSES]
    consecutive_failures: int = Field(ge=0)
    next_scheduled_at: datetime | None = None
    updated_at: datetime
