from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.constants import RISK_SCORING_POLICY_ACTIVE_SLOT_VALUE
from app.models.risk_scoring_policy import RiskScoringPolicyBandRecord, RiskScoringPolicyRecord


class RiskScoringPolicyRepository:
    """Persistence-only access to risk_scoring_policy and
    risk_scoring_policy_band (Phase 3B1).

    Deliberately contains no business logic: whether a given policy
    *should* be activated, whether stored bands form a valid complete
    cover, and every transaction boundary (commit/rollback) all belong
    to RiskScoringPolicyService, not here -- this class only ever
    flushes. There is no update method for policy values/version/bands
    (they are immutable after registration) and no delete/hard-delete
    method of any kind, matching every other reference/configuration
    repository in this codebase. The only mutation this repository
    performs at all is set_active() -- and even that only ever sets the
    exact boolean value the caller supplies, never deciding it.
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    # ---- reads ------------------------------------------------------------

    def get_by_id(self, policy_id: int) -> RiskScoringPolicyRecord | None:
        return self._db.scalar(
            select(RiskScoringPolicyRecord).where(RiskScoringPolicyRecord.policy_id == policy_id)
        )

    def get_by_id_for_update(self, policy_id: int) -> RiskScoringPolicyRecord | None:
        """Row-locked read for RiskScoringPolicyService.activate_policy()
        -- a concurrent transaction attempting this same locked read
        blocks until this transaction commits or rolls back. Never
        commits or rolls back itself -- lock release is entirely the
        caller's normal commit()/rollback(), exactly like every other
        get_by_id_for_update() in this codebase (see
        BurnPermissionRepository.get_by_id_for_update())."""
        return self._db.scalar(
            select(RiskScoringPolicyRecord)
            .where(RiskScoringPolicyRecord.policy_id == policy_id)
            .with_for_update()
        )

    def get_by_version(self, policy_version: str) -> RiskScoringPolicyRecord | None:
        return self._db.scalar(
            select(RiskScoringPolicyRecord).where(
                RiskScoringPolicyRecord.policy_version == policy_version
            )
        )

    def get_active(self) -> RiskScoringPolicyRecord | None:
        """Filters on active_policy_slot, not is_active -- the UNIQUE
        constraint (and therefore the only index that exists for this
        lookup; is_active deliberately has no standalone index, see
        migration 0008) is on active_policy_slot, so this is the only
        filter that lets MySQL use that index instead of a full table
        scan."""
        return self._db.scalar(
            select(RiskScoringPolicyRecord).where(
                RiskScoringPolicyRecord.active_policy_slot == RISK_SCORING_POLICY_ACTIVE_SLOT_VALUE
            )
        )

    def get_active_for_update(self) -> RiskScoringPolicyRecord | None:
        """Row-locked equivalent of get_active(), for
        RiskScoringPolicyService.activate_policy() to safely deactivate
        whatever policy is currently active (if any) before activating a
        new one."""
        return self._db.scalar(
            select(RiskScoringPolicyRecord)
            .where(RiskScoringPolicyRecord.active_policy_slot == RISK_SCORING_POLICY_ACTIVE_SLOT_VALUE)
            .with_for_update()
        )

    def list_bands(self, policy_id: int) -> list[RiskScoringPolicyBandRecord]:
        """Every band row for one policy, in deterministic
        (min_score, max_score, band_id) order -- the exact order
        RiskScoringPolicyService needs to build a Phase 3A RiskBand
        tuple that _validate_bands() can check for contiguous,
        gap-free, non-overlapping coverage."""
        return list(
            self._db.scalars(
                select(RiskScoringPolicyBandRecord)
                .where(RiskScoringPolicyBandRecord.policy_id == policy_id)
                .order_by(
                    RiskScoringPolicyBandRecord.min_score,
                    RiskScoringPolicyBandRecord.max_score,
                    RiskScoringPolicyBandRecord.band_id,
                )
            )
        )

    # ---- writes (flush-only; never commit or rollback) -----------------

    def add_policy(self, record: RiskScoringPolicyRecord) -> RiskScoringPolicyRecord:
        self._db.add(record)
        self._db.flush()
        return record

    def add_band(self, record: RiskScoringPolicyBandRecord) -> RiskScoringPolicyBandRecord:
        self._db.add(record)
        self._db.flush()
        return record

    def set_active(self, record: RiskScoringPolicyRecord, is_active: bool) -> None:
        """Sets is_active to exactly the boolean the caller supplies --
        unconditional assignment, never an `if is_active:`-style guard
        that could silently skip a False value. Deciding *whether* a
        policy should become active or inactive is entirely
        RiskScoringPolicyService's responsibility; this method never
        makes that decision itself."""
        record.is_active = is_active
        self._db.flush()
