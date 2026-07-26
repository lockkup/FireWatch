from datetime import datetime

from sqlalchemy import (
    CHAR,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import (
    HOTSPOT_RISK_EVALUATION_INPUT_FINGERPRINT_LENGTH,
    HOTSPOT_RISK_EVALUATION_RISK_LEVEL_MAX_LENGTH,
    HOTSPOT_RISK_EVALUATION_STATUS_MAX_LENGTH,
    HOTSPOT_RISK_EVALUATION_STATUSES,
    RISK_SCORING_POLICY_VERSION_MAX_LENGTH,
)
from app.core.database import Base


class HotspotRiskEvaluation(Base):
    """Append-only, immutable risk-evaluation attempt for one persisted
    satellite_hotspot row (Phase 3B2 -- Hotspot Risk Evaluation
    Persistence and Integration).

    satellite_hotspot itself is never updated by this phase -- every
    resolved fact (scope status, matched area/zone, score, risk level,
    heat-source/permission context) lives only here, one row per
    distinct evaluation attempt. There is no update or delete method
    anywhere in HotspotRiskEvaluationRepository -- a changed policy or a
    changed classification input always creates a new row (see
    input_fingerprint below), never an in-place edit of an old one.

    input_fingerprint is a 64-character lowercase SHA-256 hex digest
    (app.services.risk_input_fingerprint.compute_risk_input_fingerprint())
    over every fact capable of changing this row's content -- hotspot
    identity/detection inputs, the snapshotted policy's identity and
    immutable scoring values/bands, scope status, selected area/zone
    ids, base score/zone adjustment, heat-source evaluation facts, and
    requires_full_evaluation. Combined with the UNIQUE
    (hotspot_id, policy_id, input_fingerprint) constraint below, an
    identical re-evaluation is always an idempotent no-op that returns
    the existing row rather than inserting a duplicate.

    policy_id/policy_version are always populated, even for a
    'outside_monitoring_scope'/'configuration_error' row that never
    reaches app.rules.risk_rule_engine -- exactly one active policy is
    loaded once per evaluate-many cycle (see
    HotspotRiskEvaluationService), and every row produced by that cycle
    snapshots its identity, so a later policy change never silently
    reinterprets an already-persisted evaluation.

    The ck_hotspot_risk_evaluation_status_field_consistency CHECK below
    is this table's own database-level enforcement of the approved
    scope-resolution rules (see docs/risk-scoring.md): a 'scored' row
    always has every score field plus zone_id/monitoring_area_id
    populated; every other status always has every score field NULL.
    """

    __tablename__ = "hotspot_risk_evaluation"
    __table_args__ = (
        UniqueConstraint(
            "hotspot_id",
            "policy_id",
            "input_fingerprint",
            name="uq_hotspot_risk_evaluation_identity",
        ),
        CheckConstraint(
            "evaluation_status IN ({})".format(
                ", ".join(repr(v) for v in HOTSPOT_RISK_EVALUATION_STATUSES)
            ),
            name="ck_hotspot_risk_evaluation_status_values",
        ),
        CheckConstraint(
            "(evaluation_status = 'scored' AND base_score IS NOT NULL"
            " AND zone_adjustment IS NOT NULL AND raw_score IS NOT NULL"
            " AND final_score IS NOT NULL AND risk_level IS NOT NULL"
            " AND zone_id IS NOT NULL AND monitoring_area_id IS NOT NULL)"
            " OR (evaluation_status != 'scored' AND base_score IS NULL"
            " AND zone_adjustment IS NULL AND raw_score IS NULL"
            " AND final_score IS NULL AND risk_level IS NULL)",
            name="ck_hotspot_risk_evaluation_status_field_consistency",
        ),
        CheckConstraint(
            "zone_id IS NULL OR monitoring_area_id IS NOT NULL",
            name="ck_hotspot_risk_evaluation_zone_requires_area",
        ),
        CheckConstraint(
            "requires_full_evaluation = 1",
            name="ck_hotspot_risk_evaluation_requires_full_evaluation_true",
        ),
        Index("ix_hotspot_risk_evaluation_policy_id", "policy_id"),
        Index("ix_hotspot_risk_evaluation_monitoring_area_id", "monitoring_area_id"),
        Index("ix_hotspot_risk_evaluation_zone_id", "zone_id"),
    )

    evaluation_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    hotspot_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("satellite_hotspot.hotspot_id", name="fk_hotspot_risk_evaluation_hotspot_id"),
        nullable=False,
    )
    policy_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("risk_scoring_policy.policy_id", name="fk_hotspot_risk_evaluation_policy_id"),
        nullable=False,
    )
    policy_version: Mapped[str] = mapped_column(
        String(RISK_SCORING_POLICY_VERSION_MAX_LENGTH), nullable=False
    )
    # SHA-256 hex digest -- always exactly 64 characters, matching every
    # other fixed-length-digest column in this project (e.g.
    # satellite_hotspot.dedup_fingerprint).
    input_fingerprint: Mapped[str] = mapped_column(
        CHAR(HOTSPOT_RISK_EVALUATION_INPUT_FINGERPRINT_LENGTH), nullable=False
    )
    evaluation_status: Mapped[str] = mapped_column(
        String(HOTSPOT_RISK_EVALUATION_STATUS_MAX_LENGTH), nullable=False
    )
    monitoring_area_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey(
            "monitoring_area.monitoring_area_id",
            name="fk_hotspot_risk_evaluation_monitoring_area_id",
        ),
        nullable=True,
    )
    zone_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("monitoring_zone.zone_id", name="fk_hotspot_risk_evaluation_zone_id"),
        nullable=True,
    )
    base_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    zone_adjustment: Mapped[int | None] = mapped_column(Integer, nullable=True)
    raw_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    final_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    risk_level: Mapped[str | None] = mapped_column(
        String(HOTSPOT_RISK_EVALUATION_RISK_LEVEL_MAX_LENGTH), nullable=True
    )
    contributions: Mapped[list] = mapped_column(JSON, nullable=False)
    reason_codes: Mapped[list] = mapped_column(JSON, nullable=False)
    confirmed_normal_source_ids: Mapped[list] = mapped_column(JSON, nullable=False)
    valid_permission_ids: Mapped[list] = mapped_column(JSON, nullable=False)
    requires_full_evaluation: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
