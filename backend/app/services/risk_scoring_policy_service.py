from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.risk_scoring_policy import RiskScoringPolicyBandRecord, RiskScoringPolicyRecord
from app.repositories.risk_scoring_policy_repository import RiskScoringPolicyRepository
from app.rules.risk_rule_engine import (
    RiskBand,
    RiskScoringPolicy,
    RiskScoringPolicyError,
)

# ---- errors -------------------------------------------------------------
#
# Every message below is a short, generic, developer-authored string --
# never a raw stored database value, a raw policy_version, a raw driver
# exception message, or SQL text.


class MissingActiveRiskPolicyError(Exception):
    """Raised by load_active_policy() when no risk_scoring_policy row is
    currently active."""


class InvalidStoredRiskPolicyError(Exception):
    """Raised by load_active_policy() when the active policy's stored
    values/bands fail the existing Phase 3A RiskScoringPolicy
    validation (score range, adjustment direction, band coverage, etc).
    The original RiskScoringPolicyError remains available via
    __cause__ for internal diagnostics only, never for display."""


class RiskPolicyNotFoundError(Exception):
    """Raised by activate_policy() when policy_id does not reference an
    existing risk_scoring_policy row."""


class PolicyVersionConflictError(Exception):
    """Raised by register_policy() when policy_version is already
    registered with a different set of score/adjustment/band values.
    Never carries the raw stored or requested values -- registering a
    new, corrected version under a new policy_version is always the
    resolution, never overwriting the existing row."""


class RiskPolicyActivationConflictError(Exception):
    """Raised by activate_policy() when the database's UNIQUE
    active_policy_slot constraint rejects the activation because a
    concurrent transaction activated a different policy first. The
    original IntegrityError remains available via __cause__ only."""


class RiskScoringPolicyPersistenceError(Exception):
    """Raised for an unexpected database failure during loading,
    registration, or activation. Never carries the original driver
    exception's raw text -- only a generic, safe description. The
    original exception remains available via __cause__ for internal
    diagnostics only."""


# ---- service ------------------------------------------------------------


class RiskScoringPolicyService:
    """Loads/registers/activates risk_scoring_policy rows (Phase 3B1).

    Owns every transaction boundary: RiskScoringPolicyRepository here
    only ever flushes, never commits or rolls back. load_active_policy()
    is read-only and reuses the existing Phase 3A
    app.rules.risk_rule_engine.RiskScoringPolicy dataclass's own
    __post_init__ validation -- this service never reimplements band
    coverage/gap/overlap checking itself.

    No ORM object, Session, or repository instance is ever returned by
    load_active_policy() -- only the pure, frozen Phase 3A
    RiskScoringPolicy dataclass. register_policy()/activate_policy() do
    return the ORM RiskScoringPolicyRecord (a database identity, not a
    scoring contract), which is a deliberate, narrower exception to that
    rule since those two operations are inherently about persisted
    identity (policy_id) that a Phase 3A caller never needs.
    """

    def __init__(
        self, db: Session, *, policy_repository: RiskScoringPolicyRepository | None = None
    ) -> None:
        self._db = db
        self._policies = policy_repository or RiskScoringPolicyRepository(db)

    # ---- loading --------------------------------------------------------

    def load_active_policy(self) -> RiskScoringPolicy:
        """Builds the pure Phase 3A RiskScoringPolicy from the currently
        active risk_scoring_policy row and its bands. Read-only -- never
        commits or rolls back (nothing is mutated, so there is nothing
        to release -- see docs/risk-scoring.md for why this differs from
        the locked mutation paths below).

        Any SQLAlchemyError raised by the repository reads themselves
        (get_active()/list_bands()) -- not just a Phase 3A validation
        failure on the values they returned -- is caught here too and
        converted to the same safe RiskScoringPolicyPersistenceError
        the write paths already use, so a raw driver/connection message
        (which can include a hostname or other connection detail) can
        never escape this method."""
        try:
            record = self._policies.get_active()
            if record is None:
                raise MissingActiveRiskPolicyError("no active risk scoring policy is configured")

            band_records = self._policies.list_bands(record.policy_id)

            try:
                return RiskScoringPolicy(
                    policy_version=record.policy_version,
                    score_min=record.score_min,
                    score_max=record.score_max,
                    permanent_source_adjustment=record.permanent_source_adjustment,
                    burn_permission_adjustment=record.burn_permission_adjustment,
                    risk_bands=tuple(
                        RiskBand(band.band_name, band.min_score, band.max_score)
                        for band in band_records
                    ),
                )
            except RiskScoringPolicyError as exc:
                raise InvalidStoredRiskPolicyError(
                    "the active risk scoring policy failed validation and cannot be used"
                ) from exc
        except SQLAlchemyError as exc:
            raise RiskScoringPolicyPersistenceError(
                "risk scoring policy could not be loaded due to an unexpected persistence failure"
            ) from exc

    # ---- registration -----------------------------------------------------

    def register_policy(self, policy: RiskScoringPolicy) -> RiskScoringPolicyRecord:
        """Persists `policy` (an already-validated Phase 3A
        RiskScoringPolicy) as a new, initially-inactive
        risk_scoring_policy row plus its band rows. Idempotent: a
        version already registered with identical values returns the
        existing record rather than inserting a duplicate; identical
        version with different values raises PolicyVersionConflictError.
        Commits exactly once on success."""
        try:
            existing = self._policies.get_by_version(policy.policy_version)
            if existing is not None:
                return self._require_matching_existing(existing, policy)

            record = RiskScoringPolicyRecord(
                policy_version=policy.policy_version,
                score_min=policy.score_min,
                score_max=policy.score_max,
                permanent_source_adjustment=policy.permanent_source_adjustment,
                burn_permission_adjustment=policy.burn_permission_adjustment,
                is_active=False,
            )

            try:
                # Nested (SAVEPOINT) so a concurrent registration of the
                # same policy_version -- a race between this
                # transaction's earlier get_by_version() and this
                # insert -- only undoes this attempted insert, not any
                # other pending work, matching
                # HotspotRepository.add_hotspot()'s identical dedup-race
                # pattern exactly.
                with self._db.begin_nested():
                    self._policies.add_policy(record)
                    for band in policy.risk_bands:
                        self._policies.add_band(
                            RiskScoringPolicyBandRecord(
                                policy_id=record.policy_id,
                                band_name=band.band_name,
                                min_score=band.min_score,
                                max_score=band.max_score,
                            )
                        )
            except IntegrityError:
                # Lost the race: another transaction registered this
                # exact policy_version between our select and our
                # insert. Re-select and compare -- this is not lost
                # work, it is reclassified as an idempotent duplicate or
                # a genuine conflict.
                self._db.rollback()
                existing = self._policies.get_by_version(policy.policy_version)
                if existing is None:
                    raise RiskScoringPolicyPersistenceError(
                        "policy registration conflict reported but no existing policy "
                        "was found on re-select"
                    )
                return self._require_matching_existing(existing, policy)

            self._db.commit()
            return record
        except SQLAlchemyError as exc:
            self._db.rollback()
            raise RiskScoringPolicyPersistenceError(
                "risk scoring policy registration failed unexpectedly during persistence"
            ) from exc

    def _require_matching_existing(
        self, existing: RiskScoringPolicyRecord, policy: RiskScoringPolicy
    ) -> RiskScoringPolicyRecord:
        existing_bands = self._policies.list_bands(existing.policy_id)
        if _stored_matches_policy(existing, existing_bands, policy):
            return existing
        raise PolicyVersionConflictError(
            "policy_version is already registered with a different set of values"
        )

    # ---- activation ---------------------------------------------------------

    def activate_policy(self, policy_id: int) -> RiskScoringPolicyRecord:
        """Activates the risk_scoring_policy row identified by
        policy_id, deactivating whatever policy is currently active (if
        any) first. Idempotent if the target is already active. Never
        mutates any policy value or band -- only is_active. The database
        UNIQUE active_policy_slot constraint remains the final
        race-protection layer regardless of this method's own
        SELECT ... FOR UPDATE locking (Phase 3B approved decision 8)."""
        try:
            target = self._policies.get_by_id_for_update(policy_id)
            if target is None:
                raise RiskPolicyNotFoundError("risk scoring policy not found")

            if target.is_active:
                self._db.commit()
                return target

            current_active = self._policies.get_active_for_update()
            if current_active is not None:
                # Deactivate first and flush (set_active() flushes
                # internally) so this UPDATE is its own separate
                # statement, completed before the target's activation
                # UPDATE below -- both rows can never simultaneously
                # hold active_policy_slot=1 mid-flush.
                self._policies.set_active(current_active, False)

            self._policies.set_active(target, True)
            self._db.commit()
            return target
        except RiskPolicyNotFoundError:
            self._db.rollback()
            raise
        except IntegrityError as exc:
            self._db.rollback()
            raise RiskPolicyActivationConflictError(
                "risk scoring policy activation conflicted with a concurrent change"
            ) from exc
        except SQLAlchemyError as exc:
            self._db.rollback()
            raise RiskScoringPolicyPersistenceError(
                "risk scoring policy activation failed unexpectedly during persistence"
            ) from exc


def _stored_matches_policy(
    record: RiskScoringPolicyRecord,
    band_records: list[RiskScoringPolicyBandRecord],
    policy: RiskScoringPolicy,
) -> bool:
    if (
        record.score_min != policy.score_min
        or record.score_max != policy.score_max
        or record.permanent_source_adjustment != policy.permanent_source_adjustment
        or record.burn_permission_adjustment != policy.burn_permission_adjustment
    ):
        return False

    stored_bands = tuple((band.band_name, band.min_score, band.max_score) for band in band_records)
    given_bands = tuple((band.band_name, band.min_score, band.max_score) for band in policy.risk_bands)
    return stored_bands == given_bands
