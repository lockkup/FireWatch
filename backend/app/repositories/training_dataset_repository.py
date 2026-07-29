from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.ai.feature_builder import TrainingDatasetSourceRow
from app.core.constants import (
    FIRE_ALERT_VERIFICATION_OUTCOME_CONFIRMED_FIRE,
    FIRE_ALERT_VERIFICATION_OUTCOME_NO_FIRE,
    FIRE_ALERT_VERIFICATION_REVIEW_STATUS_APPROVED,
)
from app.models.fire_alert import FireAlert
from app.models.fire_alert_verification import FireAlertVerification
from app.models.hotspot_risk_evaluation import HotspotRiskEvaluation
from app.models.satellite_hotspot import SatelliteHotspot

# ---- Phase 5.1: Verified AI Dataset Export Foundation ----------------------
#
# Read-only access for the training-dataset exporter only. Eligibility is
# review_status='approved' and outcome in (confirmed_fire, no_fire) --
# exactly app.schemas.fire_alert_verification.training_label_eligible()'s
# own two eligible combinations, filtered here at the SQL level instead of
# loading every verification row into Python.

_ELIGIBLE_OUTCOMES = (
    FIRE_ALERT_VERIFICATION_OUTCOME_CONFIRMED_FIRE,
    FIRE_ALERT_VERIFICATION_OUTCOME_NO_FIRE,
)


class TrainingDatasetRepository:
    """Read-only access to the exact committed lineage:
    fire_alert_verification -> fire_alert -> hotspot_risk_evaluation ->
    satellite_hotspot (Phase 5.1 section C).

    Deliberately joins on fire_alert.risk_evaluation_id ==
    hotspot_risk_evaluation.evaluation_id only -- the exact evaluation
    that generated the alert, never the latest or highest-id evaluation
    for the hotspot (Phase 5.1 section G). Both fire_alert.hotspot_id
    (aliased alert_hotspot_id below) and
    hotspot_risk_evaluation.hotspot_id (aliased evaluation_hotspot_id)
    are returned so the caller (training_dataset_export_service.py) can
    validate they agree, and evaluation_status is returned so the caller
    can validate it is 'scored' -- this repository performs no such
    business-rule validation itself, and does not filter rows out of the
    result set on that basis, so a lineage inconsistency is never
    silently dropped here; the caller decides to abort instead (Phase
    5.1 sections G/K).

    A single select().join() statement -- one execute() call, ordered by
    verification_id ascending for deterministic output. No add, flush,
    commit, rollback, update, or delete method exists here. Every join
    key on both sides is a primary key or a UNIQUE-constrained foreign
    key (fire_alert.risk_evaluation_id, hotspot_risk_evaluation.hotspot_id
    -> satellite_hotspot.hotspot_id), so this statement can never fan out
    more than one result row per eligible verification_id.
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    def list_eligible_source_rows(self, *, limit: int | None = None) -> list[TrainingDatasetSourceRow]:
        stmt = self._build_statement(limit=limit)
        rows = self._db.execute(stmt).all()
        return [
            TrainingDatasetSourceRow(
                verification_id=row.verification_id,
                alert_id=row.alert_id,
                review_status=row.review_status,
                outcome=row.outcome,
                risk_evaluation_id=row.risk_evaluation_id,
                alert_hotspot_id=row.alert_hotspot_id,
                evaluation_hotspot_id=row.evaluation_hotspot_id,
                evaluation_status=row.evaluation_status,
                monitoring_area_id=row.monitoring_area_id,
                zone_id=row.zone_id,
                valid_permission_ids=row.valid_permission_ids,
                confirmed_normal_source_ids=row.confirmed_normal_source_ids,
                provider=row.provider,
                source_dataset=row.source_dataset,
                satellite=row.satellite,
                instrument=row.instrument,
                latitude=row.latitude,
                longitude=row.longitude,
                detected_at_utc=row.detected_at_utc,
                confidence_normalized=row.confidence_normalized,
                frp=row.frp,
                brightness_primary=row.brightness_primary,
                brightness_secondary=row.brightness_secondary,
                day_night=row.day_night,
                scan=row.scan,
                track=row.track,
            )
            for row in rows
        ]

    def _build_statement(self, *, limit: int | None) -> Select:
        """Builds (but does not execute) the statement
        list_eligible_source_rows() runs -- split out only so tests can
        compile this exact statement against the MySQL dialect without a
        real database connection, matching
        OperationalMapRepository._build_map_events_statement()'s own
        convention (see tests/test_operational_map_repository.py)."""
        stmt = (
            select(
                FireAlertVerification.verification_id,
                FireAlertVerification.alert_id,
                FireAlertVerification.review_status,
                FireAlertVerification.outcome,
                FireAlert.risk_evaluation_id,
                FireAlert.hotspot_id.label("alert_hotspot_id"),
                HotspotRiskEvaluation.hotspot_id.label("evaluation_hotspot_id"),
                HotspotRiskEvaluation.evaluation_status,
                HotspotRiskEvaluation.monitoring_area_id,
                HotspotRiskEvaluation.zone_id,
                HotspotRiskEvaluation.valid_permission_ids,
                HotspotRiskEvaluation.confirmed_normal_source_ids,
                SatelliteHotspot.provider,
                SatelliteHotspot.source_dataset,
                SatelliteHotspot.satellite,
                SatelliteHotspot.instrument,
                SatelliteHotspot.latitude,
                SatelliteHotspot.longitude,
                SatelliteHotspot.detected_at_utc,
                SatelliteHotspot.confidence_normalized,
                SatelliteHotspot.frp,
                SatelliteHotspot.brightness_primary,
                SatelliteHotspot.brightness_secondary,
                SatelliteHotspot.day_night,
                SatelliteHotspot.scan,
                SatelliteHotspot.track,
            )
            .join(FireAlert, FireAlert.alert_id == FireAlertVerification.alert_id)
            .join(
                HotspotRiskEvaluation,
                HotspotRiskEvaluation.evaluation_id == FireAlert.risk_evaluation_id,
            )
            .join(
                SatelliteHotspot,
                SatelliteHotspot.hotspot_id == HotspotRiskEvaluation.hotspot_id,
            )
            .where(FireAlertVerification.review_status == FIRE_ALERT_VERIFICATION_REVIEW_STATUS_APPROVED)
            .where(FireAlertVerification.outcome.in_(_ELIGIBLE_OUTCOMES))
            .order_by(FireAlertVerification.verification_id.asc())
        )
        if limit is not None:
            stmt = stmt.limit(limit)
        return stmt
