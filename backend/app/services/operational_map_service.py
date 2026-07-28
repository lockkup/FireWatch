from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from sqlalchemy.orm import Session

from app.core.security import now_naive_utc
from app.models.monitoring_area import MonitoringArea
from app.models.monitoring_zone import MonitoringZone
from app.repositories.operational_map_repository import MapEventRow, OperationalMapRepository

# ---- Phase 4E: Live Fire Operations Map and Risk Visualization -------------
#
# Read-only composition only: this service never creates, scores, or
# classifies a hotspot/evaluation/alert, and never commits or rolls back
# any transaction (there is nothing to commit -- every repository call it
# makes is a plain read). It never recomputes final_score/risk_level --
# both are always exactly what OperationalMapRepository read from the
# already-persisted hotspot_risk_evaluation row.


@dataclass(frozen=True)
class OperationalMap:
    generated_at_utc: datetime
    monitoring_areas: list[MonitoringArea]
    monitoring_zones: list[MonitoringZone]
    events: list[MapEventRow]
    configuration_error_count: int
    truncated: bool


class OperationalMapService:
    def __init__(
        self,
        db: Session,
        *,
        repository: OperationalMapRepository | None = None,
        now_fn: Callable[[], datetime] = now_naive_utc,
    ) -> None:
        self._repo = repository or OperationalMapRepository(db)
        self._now_fn = now_fn

    def get_map(
        self,
        *,
        monitoring_area_id: int | None,
        risk_level: str | None,
        alert_status: str | None,
        alert_only: bool,
        detected_from: datetime | None,
        detected_to: datetime | None,
        limit: int,
    ) -> OperationalMap:
        events, truncated = self._repo.list_map_events(
            monitoring_area_id=monitoring_area_id,
            risk_level=risk_level,
            alert_status=alert_status,
            alert_only=alert_only,
            detected_from=detected_from,
            detected_to=detected_to,
            limit=limit,
        )

        return OperationalMap(
            generated_at_utc=self._now_fn(),
            monitoring_areas=self._repo.list_monitoring_areas(),
            monitoring_zones=self._repo.list_monitoring_zones(),
            events=events,
            configuration_error_count=self._repo.count_configuration_error_hotspots(),
            truncated=truncated,
        )
