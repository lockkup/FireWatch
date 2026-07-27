from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import (
    FIRE_ALERT_GENERATION_POLICY_VERSION_MAX_LENGTH,
    FIRE_ALERT_SEVERITIES,
    FIRE_ALERT_SEVERITY_MAX_LENGTH,
    FIRE_ALERT_STATUS_MAX_LENGTH,
    FIRE_ALERT_STATUSES,
    FIRE_ALERT_TYPE_MAX_LENGTH,
    FIRE_ALERT_TYPES,
    RISK_SCORE_MAX,
    RISK_SCORE_MIN,
)
from app.core.database import Base


class FireAlert(Base):
    """One fire alert generated from a single committed, "scored"
    hotspot_risk_evaluation row with risk_level "high" or "critical"
    (Phase 3C -- Fire Alert Generation and Persistence).

    Deliberately its own separate pipeline, never written inside the
    risk-evaluation transaction (approved Phase 3C architecture decision
    1) -- FireAlertGenerationService (app/services/alert_generation_service.py)
    owns every commit/rollback for this table, entirely independent of
    HotspotRiskEvaluationService's own per-evaluation transactions. This
    lets a persisted risk evaluation be retried later for alert creation
    if that creation previously failed, without ever re-running or
    invalidating the evaluation itself.

    UNIQUE(risk_evaluation_id) is both the primary business invariant
    (at most one alert per evaluation) and the final concurrent-duplicate
    race guard -- see FireAlertRepository.add()/FireAlertGenerationService
    for the insert-then-recover-by-re-select pattern this mirrors from
    HotspotRiskEvaluationRepository.add()/HotspotRiskEvaluationService.

    severity is written directly from the same risk_level the source
    evaluation carried (see app.services.alert_eligibility_policy's 1:1
    risk_level -> severity mapping) -- there is no code path that can
    write a severity disagreeing with the source evaluation's risk_level,
    so no additional cross-table CHECK is attempted here (MySQL cannot
    express a CHECK constraint that reads another table anyway).

    No raw message body, personal contact data, exception text, URL,
    credential, or notification destination is ever stored in any column
    here -- only fixed, safe categorical/numeric/timestamp fields, and no
    delete/update/acknowledge/resolve method exists anywhere in this
    phase (alert_status is always written as "open" and never changed
    again by any code in Phase 3C).
    """

    __tablename__ = "fire_alert"
    __table_args__ = (
        UniqueConstraint("risk_evaluation_id", name="uq_fire_alert_risk_evaluation_id"),
        CheckConstraint(
            "alert_type IN ({})".format(", ".join(repr(v) for v in FIRE_ALERT_TYPES)),
            name="ck_fire_alert_type_values",
        ),
        CheckConstraint(
            "severity IN ({})".format(", ".join(repr(v) for v in FIRE_ALERT_SEVERITIES)),
            name="ck_fire_alert_severity_values",
        ),
        CheckConstraint(
            "alert_status IN ({})".format(", ".join(repr(v) for v in FIRE_ALERT_STATUSES)),
            name="ck_fire_alert_status_values",
        ),
        CheckConstraint(
            f"risk_score >= {RISK_SCORE_MIN} AND risk_score <= {RISK_SCORE_MAX}",
            name="ck_fire_alert_risk_score_range",
        ),
        Index("ix_fire_alert_hotspot_id", "hotspot_id"),
        Index("ix_fire_alert_monitoring_area_id", "monitoring_area_id"),
        Index("ix_fire_alert_zone_id", "zone_id"),
    )

    alert_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    risk_evaluation_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey(
            "hotspot_risk_evaluation.evaluation_id", name="fk_fire_alert_risk_evaluation_id"
        ),
        nullable=False,
    )
    hotspot_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("satellite_hotspot.hotspot_id", name="fk_fire_alert_hotspot_id"),
        nullable=False,
    )
    monitoring_area_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey(
            "monitoring_area.monitoring_area_id", name="fk_fire_alert_monitoring_area_id"
        ),
        nullable=True,
    )
    zone_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("monitoring_zone.zone_id", name="fk_fire_alert_zone_id"),
        nullable=True,
    )
    alert_type: Mapped[str] = mapped_column(String(FIRE_ALERT_TYPE_MAX_LENGTH), nullable=False)
    severity: Mapped[str] = mapped_column(String(FIRE_ALERT_SEVERITY_MAX_LENGTH), nullable=False)
    risk_score: Mapped[int] = mapped_column(Integer, nullable=False)
    alert_status: Mapped[str] = mapped_column(
        String(FIRE_ALERT_STATUS_MAX_LENGTH), nullable=False, server_default="open"
    )
    generation_policy_version: Mapped[str] = mapped_column(
        String(FIRE_ALERT_GENERATION_POLICY_VERSION_MAX_LENGTH), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )
