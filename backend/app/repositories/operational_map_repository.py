from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.fire_alert import FireAlert
from app.models.hotspot_risk_evaluation import HotspotRiskEvaluation
from app.models.monitoring_area import MonitoringArea
from app.models.monitoring_zone import MonitoringZone
from app.models.satellite_hotspot import SatelliteHotspot
from app.rules.risk_rule_engine import EVALUATION_STATUS_CONFIGURATION_ERROR, EVALUATION_STATUS_SCORED


@dataclass(frozen=True)
class MapEventRow:
    """One safe, read-only map point -- never an ORM object (see
    OperationalMapRepository.list_map_events)."""

    risk_evaluation_id: int
    hotspot_id: int
    monitoring_area_id: int
    zone_id: int
    latitude: float
    longitude: float
    detected_at_utc: datetime
    risk_level: str
    final_score: int
    evaluation_status: str
    policy_version: str
    alert_id: int | None
    alert_status: str | None
    alert_severity: str | None


class OperationalMapRepository:
    """Read-only queries for GET /api/operations/map (Phase 4E).

    Every method here is select/scalar/scalars/execute only -- no add,
    flush, commit, rollback, delete, or row lock of any kind, and no
    business logic of its own (scope resolution, scoring, and alert
    eligibility all belong to their own existing services, never here --
    this class only reads already-committed facts).

    list_map_events() is the one query with genuine relational
    complexity: "the latest hotspot_risk_evaluation row per hotspot"
    is computed with a ROW_NUMBER() OVER (PARTITION BY hotspot_id ORDER
    BY evaluation_id DESC) window, restricted up front to
    evaluation_status='scored' rows only (hotspot_risk_evaluation is
    append-only and immutable -- see its own model docstring -- so the
    highest evaluation_id per hotspot_id is always deterministically the
    latest attempt). This is a single bounded SQL statement (two nested
    subqueries compiled together, not two round trips) -- no evaluation
    row is ever loaded into Python only to be filtered/grouped there,
    and there is never more than one event per hotspot_id in the
    returned rows. count_configuration_error_hotspots() runs the
    identical ranking idea over every evaluation status (not just
    'scored') to answer a different question: how many hotspots'
    *current* (most recent) evaluation attempt is 'configuration_error'
    -- these are deliberately excluded from list_map_events() and
    exposed only as this separate aggregate count (Phase 4E section H).
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    def list_monitoring_areas(self) -> list[MonitoringArea]:
        """Every monitoring_area row, active or not -- a deactivated area
        must not silently vanish from the map's boundary layer (Phase 4E
        section H). is_active is exposed on OperationalMapArea so the
        frontend decides how to style it."""
        return list(
            self._db.scalars(select(MonitoringArea).order_by(MonitoringArea.monitoring_area_id.asc()))
        )

    def list_monitoring_zones(self) -> list[MonitoringZone]:
        """Every monitoring_zone row, active or not -- same reasoning as
        list_monitoring_areas() above."""
        return list(self._db.scalars(select(MonitoringZone).order_by(MonitoringZone.zone_id.asc())))

    def count_configuration_error_hotspots(self) -> int:
        ranked = (
            select(
                HotspotRiskEvaluation.hotspot_id,
                HotspotRiskEvaluation.evaluation_status,
                func.row_number()
                .over(
                    partition_by=HotspotRiskEvaluation.hotspot_id,
                    order_by=HotspotRiskEvaluation.evaluation_id.desc(),
                )
                .label("rn"),
            ).subquery()
        )
        stmt = (
            select(func.count())
            .select_from(ranked)
            .where(ranked.c.rn == 1, ranked.c.evaluation_status == EVALUATION_STATUS_CONFIGURATION_ERROR)
        )
        return self._db.scalar(stmt) or 0

    def list_map_events(
        self,
        *,
        monitoring_area_id: int | None,
        risk_level: str | None,
        alert_status: str | None,
        alert_only: bool,
        detected_from: datetime | None,
        detected_to: datetime | None,
        limit: int,
    ) -> tuple[list[MapEventRow], bool]:
        """Returns (events, truncated). Fetches `limit + 1` rows (never
        unbounded) so truncation can be reported without a second COUNT
        query; the caller never sees more than `limit` rows. Deterministic
        ordering: detected_at_utc DESC, hotspot_id DESC,
        risk_evaluation_id DESC (Phase 4E section J's recommended order
        -- there is no pre-existing map-specific ordering contract to
        follow instead)."""
        stmt = self._build_map_events_statement(
            monitoring_area_id=monitoring_area_id,
            risk_level=risk_level,
            alert_status=alert_status,
            alert_only=alert_only,
            detected_from=detected_from,
            detected_to=detected_to,
            limit=limit,
        )

        rows = self._db.execute(stmt).all()
        truncated = len(rows) > limit
        bounded_rows = rows[:limit]

        events = [
            MapEventRow(
                risk_evaluation_id=row.evaluation_id,
                hotspot_id=row.hotspot_id,
                monitoring_area_id=row.monitoring_area_id,
                zone_id=row.zone_id,
                latitude=float(row.latitude),
                longitude=float(row.longitude),
                detected_at_utc=row.detected_at_utc,
                risk_level=row.risk_level,
                final_score=row.final_score,
                evaluation_status=row.evaluation_status,
                policy_version=row.policy_version,
                alert_id=row.alert_id,
                alert_status=row.alert_status,
                alert_severity=row.severity,
            )
            for row in bounded_rows
        ]
        return events, truncated

    def _build_map_events_statement(
        self,
        *,
        monitoring_area_id: int | None,
        risk_level: str | None,
        alert_status: str | None,
        alert_only: bool,
        detected_from: datetime | None,
        detected_to: datetime | None,
        limit: int,
    ):
        """Builds (but does not execute) the statement list_map_events()
        runs -- split out only so tests can compile this exact statement
        against the MySQL dialect without a real database connection
        (see tests/test_operational_map_repository.py)."""
        ranked = (
            select(
                HotspotRiskEvaluation.evaluation_id,
                HotspotRiskEvaluation.hotspot_id,
                HotspotRiskEvaluation.monitoring_area_id,
                HotspotRiskEvaluation.zone_id,
                HotspotRiskEvaluation.final_score,
                HotspotRiskEvaluation.risk_level,
                HotspotRiskEvaluation.evaluation_status,
                HotspotRiskEvaluation.policy_version,
                func.row_number()
                .over(
                    partition_by=HotspotRiskEvaluation.hotspot_id,
                    order_by=HotspotRiskEvaluation.evaluation_id.desc(),
                )
                .label("rn"),
            )
            .where(HotspotRiskEvaluation.evaluation_status == EVALUATION_STATUS_SCORED)
            .subquery()
        )
        latest = select(ranked).where(ranked.c.rn == 1).subquery()

        stmt = (
            select(
                latest.c.evaluation_id,
                latest.c.hotspot_id,
                latest.c.monitoring_area_id,
                latest.c.zone_id,
                latest.c.final_score,
                latest.c.risk_level,
                latest.c.evaluation_status,
                latest.c.policy_version,
                SatelliteHotspot.latitude,
                SatelliteHotspot.longitude,
                SatelliteHotspot.detected_at_utc,
                FireAlert.alert_id,
                FireAlert.alert_status,
                FireAlert.severity,
            )
            .join(SatelliteHotspot, SatelliteHotspot.hotspot_id == latest.c.hotspot_id)
            .outerjoin(FireAlert, FireAlert.risk_evaluation_id == latest.c.evaluation_id)
        )

        if monitoring_area_id is not None:
            stmt = stmt.where(latest.c.monitoring_area_id == monitoring_area_id)
        if risk_level is not None:
            stmt = stmt.where(latest.c.risk_level == risk_level)
        if detected_from is not None:
            stmt = stmt.where(SatelliteHotspot.detected_at_utc >= detected_from)
        if detected_to is not None:
            stmt = stmt.where(SatelliteHotspot.detected_at_utc <= detected_to)
        if alert_status is not None:
            stmt = stmt.where(FireAlert.alert_status == alert_status)
        if alert_only:
            stmt = stmt.where(FireAlert.alert_id.isnot(None))

        stmt = stmt.order_by(
            SatelliteHotspot.detected_at_utc.desc(),
            latest.c.hotspot_id.desc(),
            latest.c.evaluation_id.desc(),
        ).limit(limit + 1)

        return stmt
