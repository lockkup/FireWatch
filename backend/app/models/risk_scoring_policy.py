from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    UniqueConstraint,
    false,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import (
    RISK_SCORING_POLICY_BAND_NAME_MAX_LENGTH,
    RISK_SCORING_POLICY_VERSION_MAX_LENGTH,
)
from app.core.database import Base

# The exact CASE expression active_policy_slot is generated from --
# defined once so the model and any test/documentation referencing it
# never risk drifting out of sync with each other or with migration
# 0008_risk_scoring_policy.py, which must use this identical string.
ACTIVE_POLICY_SLOT_EXPRESSION = "CASE WHEN is_active = 1 THEN 1 ELSE NULL END"


class RiskScoringPolicyRecord(Base):
    """Persisted, versioned risk-scoring policy (Phase 3B1 -- Risk
    Scoring Policy Persistence Foundation).

    Deliberately named *Record* -- app.rules.risk_rule_engine already
    defines a pure, in-memory, ORM-free frozen dataclass named
    RiskScoringPolicy; this ORM class must never be confused with, and
    is never passed directly to, the Phase 3A engine. Only
    RiskScoringPolicyService's loader converts one of these rows (plus
    its RiskScoringPolicyBandRecord rows) into that pure dataclass --
    see app/services/risk_scoring_policy_service.py.

    Policy values and bands are immutable after registration (Phase 3B
    approved decision 4) -- only is_active may ever change, and only
    through RiskScoringPolicyService.activate_policy(), never a
    general-purpose update method. There is no hard-delete method
    anywhere in this phase, matching every other reference/configuration
    table in this codebase.

    active_policy_slot is a generated, read-only column (SQLAlchemy
    Computed(), never set directly by application code) that is 1 when
    is_active is true and NULL otherwise. MySQL's UNIQUE constraint on a
    nullable column permits any number of NULLs but at most one row with
    slot=1 -- this is the database-level enforcement of "at most one
    active policy" (approved decisions 6/7). Application-level
    SELECT ... FOR UPDATE (see
    RiskScoringPolicyRepository.get_active_for_update()) supports orderly
    activation but is never the sole protection -- this UNIQUE constraint
    is the final race-protection layer regardless of application logic
    (approved decision 8).

    No relationship() is declared to RiskScoringPolicyBandRecord,
    matching this codebase's existing convention (no model anywhere uses
    SQLAlchemy relationship()) and deliberately avoiding any
    collection-mutation surface (e.g. `policy.bands.append(...)`) that
    could bypass the "immutable after registration" rule -- bands are
    only ever read via RiskScoringPolicyRepository.list_bands().
    """

    __tablename__ = "risk_scoring_policy"
    __table_args__ = (
        UniqueConstraint("policy_version", name="uq_risk_scoring_policy_version"),
        UniqueConstraint("active_policy_slot", name="uq_risk_scoring_policy_active_slot"),
        CheckConstraint("score_min <= score_max", name="ck_risk_scoring_policy_score_range"),
        CheckConstraint(
            "permanent_source_adjustment <= 0",
            name="ck_risk_scoring_policy_permanent_source_adjustment_non_positive",
        ),
        CheckConstraint(
            "burn_permission_adjustment <= 0",
            name="ck_risk_scoring_policy_burn_permission_adjustment_non_positive",
        ),
    )

    policy_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    policy_version: Mapped[str] = mapped_column(
        String(RISK_SCORING_POLICY_VERSION_MAX_LENGTH), nullable=False
    )
    score_min: Mapped[int] = mapped_column(Integer, nullable=False)
    score_max: Mapped[int] = mapped_column(Integer, nullable=False)
    permanent_source_adjustment: Mapped[int] = mapped_column(Integer, nullable=False)
    burn_permission_adjustment: Mapped[int] = mapped_column(Integer, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())
    active_policy_slot: Mapped[int | None] = mapped_column(
        SmallInteger,
        Computed(ACTIVE_POLICY_SLOT_EXPRESSION, persisted=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())


class RiskScoringPolicyBandRecord(Base):
    """One inclusive [min_score, max_score] risk-level band belonging to
    a RiskScoringPolicyRecord (Phase 3B1).

    Immutable after registration, same as RiskScoringPolicyRecord itself
    -- no field on this table is ever updated once written, and there is
    no hard-delete method. Row-local integrity (min_score <= max_score,
    non-empty band_name, uniqueness per policy) is enforced by the
    database CHECK/UNIQUE constraints below; the cross-row invariant that
    one policy's bands together form a complete, gap-free, non-overlapping
    cover of [score_min, score_max] is NOT something MySQL can express
    across an arbitrary number of sibling rows -- that belongs to
    RiskScoringPolicyService, which reuses the existing Phase 3A
    RiskScoringPolicy dataclass's own __post_init__ validation for
    exactly this purpose (see app/rules/risk_rule_engine.py's
    _validate_bands()).
    """

    __tablename__ = "risk_scoring_policy_band"
    __table_args__ = (
        UniqueConstraint("policy_id", "band_name", name="uq_risk_scoring_policy_band_policy_band_name"),
        CheckConstraint("min_score <= max_score", name="ck_risk_scoring_policy_band_score_range"),
        Index(
            "ix_risk_scoring_policy_band_policy_min_max_lookup",
            "policy_id",
            "min_score",
            "max_score",
        ),
    )

    band_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    policy_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("risk_scoring_policy.policy_id", name="fk_risk_scoring_policy_band_policy_id"),
        nullable=False,
    )
    band_name: Mapped[str] = mapped_column(
        String(RISK_SCORING_POLICY_BAND_NAME_MAX_LENGTH), nullable=False
    )
    min_score: Mapped[int] = mapped_column(Integer, nullable=False)
    max_score: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
