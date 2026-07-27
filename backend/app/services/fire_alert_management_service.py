from contextlib import contextmanager
from datetime import datetime
from typing import Iterator

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.constants import (
    FIRE_ALERT_ALLOWED_TRANSITIONS,
    FIRE_ALERT_STATUS_ACKNOWLEDGED,
    FIRE_ALERT_STATUS_RESOLVED,
)
from app.core.security import now_naive_utc
from app.models.fire_alert import FireAlert
from app.models.user import AppUser
from app.repositories.fire_alert_repository import FireAlertRepository
from app.repositories.hotspot_repository import HotspotRepository
from app.repositories.hotspot_risk_evaluation_repository import HotspotRiskEvaluationRepository
from app.repositories.monitoring_area_repository import MonitoringAreaRepository
from app.repositories.monitoring_zone_repository import MonitoringZoneRepository
from app.schemas.fire_alert import FireAlertContext
from app.services.audit_service import (
    AUDIT_ACTION_FIRE_ALERT_ACKNOWLEDGED,
    AUDIT_ACTION_FIRE_ALERT_RESOLVED,
    AUDIT_RESULT_SUCCESS,
    RESOURCE_TYPE_FIRE_ALERT,
    AuditContext,
    AuditService,
)

# ---- Phase 3D: Fire Alert Query and Lifecycle Management API ---------------
#
# Owns every transaction boundary for a lifecycle mutation:
# FireAlertRepository and AuditService here only ever flush, never commit
# or roll back. Every audit row this service writes for a *successful*
# mutation is added to the same transaction as that mutation -- one
# self._db.commit() persists both together. A failed mutation (invalid
# transition, not found, or a persistence failure) never produces an
# audit row of any kind, and always ends in exactly one rollback.
#
# Never implements manual alert creation, generic alert editing, alert
# deletion, or reopen -- see app/models/fire_alert.py and
# app/repositories/fire_alert_repository.py, neither of which exposes
# any surface for those operations.


class FireAlertNotFoundError(Exception):
    """Raised when no fire_alert row exists for the given id."""

    def __init__(self, alert_id: int) -> None:
        self.alert_id = alert_id
        super().__init__(f"fire_alert {alert_id} not found")


class InvalidFireAlertTransitionError(Exception):
    """Raised when a requested lifecycle transition is not allowed from
    the alert's current status (Phase 3D's approved transition matrix:
    open->acknowledged, open->resolved, acknowledged->resolved only --
    see FIRE_ALERT_ALLOWED_TRANSITIONS in app/core/constants.py). Never
    carries request data beyond the two status labels involved."""

    def __init__(self, current_status: str, requested_status: str) -> None:
        self.current_status = current_status
        self.requested_status = requested_status
        super().__init__(f"cannot transition from '{current_status}' to '{requested_status}'")


class FireAlertPersistenceError(Exception):
    """Raised for an unexpected database failure. Never carries the
    original driver exception's raw text -- only a generic, safe
    description. The original exception remains available via __cause__
    for internal diagnostics only, never for display to a caller."""


class FireAlertManagementService:
    def __init__(
        self,
        db: Session,
        *,
        fire_alert_repository: FireAlertRepository | None = None,
        hotspot_repository: HotspotRepository | None = None,
        monitoring_area_repository: MonitoringAreaRepository | None = None,
        monitoring_zone_repository: MonitoringZoneRepository | None = None,
        risk_evaluation_repository: HotspotRiskEvaluationRepository | None = None,
        audit_service: AuditService | None = None,
    ) -> None:
        self._db = db
        self._alerts = fire_alert_repository or FireAlertRepository(db)
        self._hotspots = hotspot_repository or HotspotRepository(db)
        self._monitoring_areas = monitoring_area_repository or MonitoringAreaRepository(db)
        self._monitoring_zones = monitoring_zone_repository or MonitoringZoneRepository(db)
        self._risk_evaluations = risk_evaluation_repository or HotspotRiskEvaluationRepository(db)
        self._audit = audit_service or AuditService(db)

    # ---- reads --------------------------------------------------------

    def list_alerts(
        self,
        *,
        alert_status: str | None = None,
        severity: str | None = None,
        monitoring_area_id: int | None = None,
        zone_id: int | None = None,
        hotspot_id: int | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        skip: int = 0,
        limit: int = 100,
    ) -> list[FireAlert]:
        return self._alerts.list(
            alert_status=alert_status,
            severity=severity,
            monitoring_area_id=monitoring_area_id,
            zone_id=zone_id,
            hotspot_id=hotspot_id,
            created_from=created_from,
            created_to=created_to,
            skip=skip,
            limit=limit,
        )

    def get_alert(self, alert_id: int) -> FireAlert:
        alert = self._alerts.get_by_id(alert_id)
        if alert is None:
            raise FireAlertNotFoundError(alert_id)
        return alert

    def get_alert_context(self, alert: FireAlert) -> FireAlertContext | None:
        """Builds the safe read-only detail projection for one alert
        from existing immutable records -- never mutates the joined
        hotspot/evaluation/area/zone rows it reads. Returns None only if
        the source hotspot cannot be found (defensive only; every
        fire_alert row is always created from a real, already-persisted
        hotspot -- see app/services/alert_generation_service.py)."""
        hotspot = self._hotspots.get_by_id(alert.hotspot_id)
        if hotspot is None:
            return None

        evaluation = self._risk_evaluations.get_by_id(alert.risk_evaluation_id)
        monitoring_area = (
            self._monitoring_areas.get_by_id(alert.monitoring_area_id)
            if alert.monitoring_area_id is not None
            else None
        )
        zone = self._monitoring_zones.get_by_id(alert.zone_id) if alert.zone_id is not None else None

        return FireAlertContext(
            detected_at_utc=hotspot.detected_at_utc,
            latitude=float(hotspot.latitude),
            longitude=float(hotspot.longitude),
            monitoring_area_name=monitoring_area.area_name if monitoring_area is not None else None,
            zone_name=zone.zone_name if zone is not None else None,
            reason_codes=list(evaluation.reason_codes) if evaluation is not None else [],
            contributions=list(evaluation.contributions) if evaluation is not None else [],
        )

    # ---- mutations ------------------------------------------------------

    @contextmanager
    def _locked_transaction(self) -> Iterator[None]:
        """Ensures the transaction get_by_id_for_update() begins -- and,
        if a row is found, the row lock it acquires -- always ends in
        exactly one commit or rollback, even when a post-lock
        business-rule check (wrong lifecycle status, not-found) fails
        before _finalize_mutation() is ever reached. Mirrors
        BurnPermissionService._locked_transaction()'s identical role and
        exception policy exactly: FireAlertNotFoundError/
        InvalidFireAlertTransitionError are rolled back and re-raised
        unchanged; a SQLAlchemyError (e.g. from the locked read itself)
        is rolled back and re-raised as the existing sanitized
        FireAlertPersistenceError."""
        try:
            yield
        except (FireAlertNotFoundError, InvalidFireAlertTransitionError):
            self._db.rollback()
            raise
        except SQLAlchemyError as exc:
            self._db.rollback()
            raise FireAlertPersistenceError(
                "fire alert mutation failed unexpectedly during persistence"
            ) from exc

    def _get_for_update(self, alert_id: int) -> FireAlert:
        alert = self._alerts.get_by_id_for_update(alert_id)
        if alert is None:
            raise FireAlertNotFoundError(alert_id)
        return alert

    def _audit_metadata(self, *, previous_status: str, alert: FireAlert) -> dict:
        """Exactly the five safe fields approved for Phase 3D audit
        metadata -- never coordinates, risk contributions, raw reason
        text, actor credentials, exception text, or personal data."""
        return {
            "previous_status": previous_status,
            "new_status": alert.alert_status,
            "severity": alert.severity,
            "monitoring_area_id": alert.monitoring_area_id,
            "zone_id": alert.zone_id,
        }

    def acknowledge(
        self, alert_id: int, *, actor: AppUser, audit_context: AuditContext
    ) -> FireAlert:
        with self._locked_transaction():
            alert = self._get_for_update(alert_id)
            previous_status = alert.alert_status
            if (previous_status, FIRE_ALERT_STATUS_ACKNOWLEDGED) not in FIRE_ALERT_ALLOWED_TRANSITIONS:
                raise InvalidFireAlertTransitionError(previous_status, FIRE_ALERT_STATUS_ACKNOWLEDGED)

            try:
                self._alerts.mark_acknowledged(
                    alert, acknowledged_at=now_naive_utc(), acknowledged_by=actor.user_id
                )
                self._audit.record(
                    action=AUDIT_ACTION_FIRE_ALERT_ACKNOWLEDGED,
                    resource_type=RESOURCE_TYPE_FIRE_ALERT,
                    resource_id=str(alert.alert_id),
                    result=AUDIT_RESULT_SUCCESS,
                    context=audit_context,
                    actor_user_id=actor.user_id,
                    metadata=self._audit_metadata(previous_status=previous_status, alert=alert),
                )
                self._db.commit()
            except SQLAlchemyError as exc:
                self._db.rollback()
                raise FireAlertPersistenceError(
                    "fire alert mutation failed unexpectedly during persistence"
                ) from exc

            return alert

    def resolve(self, alert_id: int, *, actor: AppUser, audit_context: AuditContext) -> FireAlert:
        with self._locked_transaction():
            alert = self._get_for_update(alert_id)
            previous_status = alert.alert_status
            if (previous_status, FIRE_ALERT_STATUS_RESOLVED) not in FIRE_ALERT_ALLOWED_TRANSITIONS:
                raise InvalidFireAlertTransitionError(previous_status, FIRE_ALERT_STATUS_RESOLVED)

            try:
                self._alerts.mark_resolved(
                    alert, resolved_at=now_naive_utc(), resolved_by=actor.user_id
                )
                self._audit.record(
                    action=AUDIT_ACTION_FIRE_ALERT_RESOLVED,
                    resource_type=RESOURCE_TYPE_FIRE_ALERT,
                    resource_id=str(alert.alert_id),
                    result=AUDIT_RESULT_SUCCESS,
                    context=audit_context,
                    actor_user_id=actor.user_id,
                    metadata=self._audit_metadata(previous_status=previous_status, alert=alert),
                )
                self._db.commit()
            except SQLAlchemyError as exc:
                self._db.rollback()
                raise FireAlertPersistenceError(
                    "fire alert mutation failed unexpectedly during persistence"
                ) from exc

            return alert
