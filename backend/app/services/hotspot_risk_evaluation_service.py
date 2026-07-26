"""Integration service that combines monitoring-area containment,
monitoring-zone classification, area-type base score, permanent
heat-source/burn-permission facts, the active Phase 3B1 policy, and the
existing pure Phase 3A rule engine into one append-only, idempotent
hotspot_risk_evaluation row per evaluation attempt (Phase 3B2 --
Hotspot Risk Evaluation Persistence and Integration).

This module owns exactly one thing beyond orchestration: the
scope-resolution decision tree (approved Phase 3B2 rule 2), which sits
entirely *outside* app.rules.risk_rule_engine (there is no scoring
concept for a hotspot outside every monitoring area, or inside one with
no matching zone). Every other fact this service needs -- containment,
zone classification, heat-source/permission context, the active
policy, and the scoring formula itself -- is read from the existing
Phase 2.6/2.7A/2.9B/3A/3B1 services and repositories, never
reimplemented here.

No API endpoint, worker, scheduler, alert, or notification code is
implemented in this module -- see docs/risk-scoring.md's Phase 3B2
section for what remains out of scope.
"""

from dataclasses import dataclass

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.constants import (
    REASON_AMBIGUOUS_MONITORING_AREA,
    REASON_NO_MATCHING_ZONE,
    REASON_OUTSIDE_ALL_MONITORING_AREAS,
)
from app.models.hotspot_risk_evaluation import HotspotRiskEvaluation
from app.models.risk_scoring_policy import RiskScoringPolicyRecord
from app.models.satellite_hotspot import SatelliteHotspot
from app.repositories.area_type_repository import AreaTypeRepository
from app.repositories.burn_permission_repository import BurnPermissionRepository
from app.repositories.hotspot_repository import HotspotRepository
from app.repositories.hotspot_risk_evaluation_repository import (
    HotspotRiskEvaluationDuplicateError,
    HotspotRiskEvaluationRepository,
)
from app.repositories.monitoring_area_repository import MonitoringAreaRepository
from app.repositories.monitoring_zone_repository import MonitoringZoneRepository
from app.repositories.permanent_heat_source_repository import PermanentHeatSourceRepository
from app.repositories.risk_scoring_policy_repository import RiskScoringPolicyRepository
from app.rules.risk_rule_engine import (
    CONFIG_ERROR_ZONE_PRIORITY_TIE,
    EVALUATION_STATUS_CONFIGURATION_ERROR,
    HotspotRiskEvaluationInput,
    RiskEvaluationResult,
    RiskScoringPolicy,
    evaluate_hotspot_risk,
)
from app.services.geometry_service import (
    AmbiguousMonitoringAreaError,
    PreparedGeometryCache,
    get_prepared_geometry_cache,
    resolve_monitoring_area_for_point,
)
from app.services.heat_source_classification_service import (
    HeatSourceClassificationResult,
    HeatSourceClassificationService,
)
from app.services.risk_input_fingerprint import (
    HeatSourceFingerprintFact,
    RiskInputFingerprintFacts,
    compute_risk_input_fingerprint,
)
from app.services.risk_scoring_policy_service import (
    InvalidStoredRiskPolicyError,
    MissingActiveRiskPolicyError,
    RiskScoringPolicyPersistenceError as PolicyPersistenceError,
    RiskScoringPolicyService,
)
from app.services.zone_classification_service import (
    AmbiguousMonitoringZoneError,
    classify_point,
    get_zone_prepared_geometry_cache,
)

# A Phase-3B2-level status with no equivalent in app.rules.risk_rule_engine
# (which only ever produces "scored" or "configuration_error") -- a
# hotspot outside every active monitoring area, or inside one with no
# matching zone, is never handed to the Phase 3A engine at all.
EVALUATION_STATUS_OUTSIDE_MONITORING_SCOPE = "outside_monitoring_scope"

# ---- errors ---------------------------------------------------------------
#
# Every message below is a short, generic, developer-authored string --
# never a raw driver exception, a raw policy version, or an internal
# database identifier.


class MissingActiveRiskPolicyForEvaluationError(Exception):
    """Raised by evaluate_many() when no active risk_scoring_policy is
    configured, or the active one fails Phase 3A validation, or loading
    it fails unexpectedly. Raised before any evaluation row is written
    for the cycle -- approved Phase 3B2 rule 3."""


class HotspotNotFoundForEvaluationError(Exception):
    """Raised by evaluate_many() when a requested hotspot_id does not
    reference an existing satellite_hotspot row."""

    def __init__(self, hotspot_id: int) -> None:
        super().__init__("hotspot not found for evaluation")
        self.hotspot_id = hotspot_id


class HotspotRiskEvaluationPersistenceError(Exception):
    """Raised for an unexpected database failure while persisting one
    evaluation. Never carries the original driver exception's raw text
    -- only a generic, safe description. The original exception remains
    available via __cause__ for internal diagnostics only."""


# ---- service ----------------------------------------------------------


@dataclass(frozen=True)
class _ScopeOutcome:
    """Internal, pre-scoring resolution of one hotspot's scope --
    either a short-circuit (never reaches app.rules.risk_rule_engine)
    or a hand-off into it."""

    monitoring_area_id: int | None
    zone_id: int | None
    zone_adjustment: int | None
    # The winning zone's own area_type_id -- None whenever zone_id is
    # None (short-circuit or zone-priority-tie outcomes never resolve a
    # winning zone, so there is no area type to look up a base_score
    # from).
    area_type_id: int | None
    heat_source_result: HeatSourceClassificationResult | None
    # None means "hand off to app.rules.risk_rule_engine" (the only
    # remaining reason to do that is a real, unambiguous matched zone --
    # a normal scored evaluation, or the FK-guaranteed-unreachable
    # defensive case where that zone's area_type row cannot be found).
    # Every other outcome (outside every area, no matching zone,
    # ambiguous area, ambiguous zone) is a short-circuit: there is no
    # scoring concept for any of them, so the engine is never invoked at
    # all -- not even with an explicit configuration_error_codes hint,
    # which would additionally (and incorrectly) tack on a spurious
    # base_score_unavailable reason code on top of the real one, since
    # base_score is always None for a short-circuit outcome.
    short_circuit_status: str | None
    short_circuit_reason_codes: tuple[str, ...]


class HotspotRiskEvaluationService:
    """Evaluates a batch of already-persisted satellite_hotspot rows
    against the currently active risk_scoring_policy, writing exactly
    one append-only hotspot_risk_evaluation row per distinct
    (hotspot, policy, canonical-input) identity.

    Owns every transaction boundary: every repository this service
    calls only ever flushes, never commits or rolls back (approved
    Phase 3B2 rule 8). All dependencies are constructor-injected with
    production defaults, matching this project's existing
    constructor-injection convention (e.g. HeatSourceClassificationService
    itself)."""

    def __init__(
        self,
        db: Session,
        *,
        hotspot_repository: HotspotRepository | None = None,
        evaluation_repository: HotspotRiskEvaluationRepository | None = None,
        monitoring_area_repository: MonitoringAreaRepository | None = None,
        monitoring_zone_repository: MonitoringZoneRepository | None = None,
        area_type_repository: AreaTypeRepository | None = None,
        policy_repository: RiskScoringPolicyRepository | None = None,
        policy_service: RiskScoringPolicyService | None = None,
        heat_source_classification_service: HeatSourceClassificationService | None = None,
        area_geometry_cache: PreparedGeometryCache | None = None,
        zone_geometry_cache: PreparedGeometryCache | None = None,
    ) -> None:
        self._db = db
        self._hotspots = hotspot_repository or HotspotRepository(db)
        self._evaluations = evaluation_repository or HotspotRiskEvaluationRepository(db)
        self._monitoring_areas = monitoring_area_repository or MonitoringAreaRepository(db)
        self._monitoring_zones = monitoring_zone_repository or MonitoringZoneRepository(db)
        self._area_types = area_type_repository or AreaTypeRepository(db)
        self._policies = policy_repository or RiskScoringPolicyRepository(db)
        self._policy_service = policy_service or RiskScoringPolicyService(
            db, policy_repository=self._policies
        )
        self._heat_source_classifier = heat_source_classification_service or HeatSourceClassificationService(
            permanent_heat_source_repository=PermanentHeatSourceRepository(db),
            burn_permission_repository=BurnPermissionRepository(db),
        )
        self._area_cache = area_geometry_cache or get_prepared_geometry_cache()
        self._zone_cache = zone_geometry_cache or get_zone_prepared_geometry_cache()

    # ---- public entry point ---------------------------------------------

    def evaluate_many(
        self,
        hotspot_ids: list[int],
        *,
        policy_snapshot: tuple[RiskScoringPolicyRecord, RiskScoringPolicy] | None = None,
    ) -> list[HotspotRiskEvaluation]:
        """Evaluates every hotspot_id in `hotspot_ids`, in order.

        Exactly one active risk_scoring_policy is loaded once for the
        whole call -- never once per hotspot (approved Phase 3B2 rule
        3). A missing, invalid, or unloadable active policy raises
        immediately, before any evaluation row for this cycle is
        written; a hardcoded fallback policy is never substituted.

        `policy_snapshot`, if supplied, is an already-loaded
        `(RiskScoringPolicyRecord, RiskScoringPolicy)` pair (see
        `load_active_policy_snapshot()` below) that this call reuses
        as-is instead of loading its own -- the smallest additive
        change needed for a Phase 3B3 cycle orchestrator to load the
        active policy exactly once per claimed cycle and reuse that
        same snapshot across every batch/evaluate_many() call in that
        cycle, never once per batch or per hotspot (approved Phase 3B3
        architecture decision 5). Omitting it preserves this method's
        original Phase 3B2 behavior exactly (loads its own snapshot
        internally, once per call)."""
        if policy_snapshot is None:
            policy_record, policy = self._load_active_policy_once()
        else:
            policy_record, policy = policy_snapshot

        results: list[HotspotRiskEvaluation] = []
        for hotspot_id in hotspot_ids:
            hotspot = self._hotspots.get_by_id(hotspot_id)
            if hotspot is None:
                raise HotspotNotFoundForEvaluationError(hotspot_id)
            results.append(self._evaluate_one(hotspot, policy_record=policy_record, policy=policy))
        return results

    def load_active_policy_snapshot(self):
        """Public wrapper around the same active-policy load
        `evaluate_many()` performs internally -- exposed so a Phase 3B3
        cycle orchestrator can load the policy exactly once per claimed
        cycle and pass the identical snapshot into every subsequent
        `evaluate_many(..., policy_snapshot=...)` call in that cycle.
        Raises the same `MissingActiveRiskPolicyForEvaluationError` as
        `evaluate_many()` for a missing/invalid/unloadable active
        policy."""
        return self._load_active_policy_once()

    def _load_active_policy_once(self):
        try:
            policy = self._policy_service.load_active_policy()
            policy_record = self._policies.get_active()
        except (MissingActiveRiskPolicyError, InvalidStoredRiskPolicyError, PolicyPersistenceError) as exc:
            raise MissingActiveRiskPolicyForEvaluationError(
                "the active risk scoring policy could not be loaded for evaluation"
            ) from exc
        except SQLAlchemyError as exc:
            raise MissingActiveRiskPolicyForEvaluationError(
                "the active risk scoring policy could not be loaded for evaluation"
            ) from exc

        if policy_record is None:
            # Extremely narrow race: the policy was active when
            # load_active_policy() read it above but was deactivated by
            # a concurrent transaction before this second read. Treated
            # exactly like "no active policy" -- never silently
            # snapshots a policy identity that is no longer active.
            raise MissingActiveRiskPolicyForEvaluationError(
                "no active risk scoring policy is configured"
            )
        return policy_record, policy

    # ---- per-hotspot evaluation -------------------------------------------

    def _evaluate_one(
        self, hotspot: SatelliteHotspot, *, policy_record, policy: RiskScoringPolicy
    ) -> HotspotRiskEvaluation:
        try:
            candidate = self._build_candidate(hotspot, policy_record=policy_record, policy=policy)
            return self._persist(candidate)
        except SQLAlchemyError as exc:
            self._db.rollback()
            raise HotspotRiskEvaluationPersistenceError(
                "hotspot risk evaluation could not be persisted due to an unexpected persistence failure"
            ) from exc

    def _build_candidate(
        self, hotspot: SatelliteHotspot, *, policy_record, policy: RiskScoringPolicy
    ) -> HotspotRiskEvaluation:
        latitude = float(hotspot.latitude)
        longitude = float(hotspot.longitude)

        outcome = self._resolve_scope(hotspot, latitude=latitude, longitude=longitude)

        if outcome.short_circuit_status is not None:
            return self._row(
                hotspot,
                policy_record=policy_record,
                policy=policy,
                evaluation_status=outcome.short_circuit_status,
                monitoring_area_id=outcome.monitoring_area_id,
                zone_id=outcome.zone_id,
                base_score=None,
                zone_adjustment=None,
                raw_score=None,
                final_score=None,
                risk_level=None,
                contributions=[],
                reason_codes=list(outcome.short_circuit_reason_codes),
                confirmed_normal_source_ids=(),
                valid_permission_ids=(),
                heat_source_result=None,
            )

        area_type = (
            self._area_types.get_by_id(outcome.area_type_id)
            if outcome.area_type_id is not None
            else None
        )
        risk_input = HotspotRiskEvaluationInput(
            hotspot_id=hotspot.hotspot_id,
            base_score=area_type.default_risk_score if area_type is not None else None,
            matched_zone_id=outcome.zone_id,
            zone_adjustment=outcome.zone_adjustment,
            confirmed_normal_source_ids=(
                outcome.heat_source_result.confirmed_normal_source_ids
                if outcome.heat_source_result is not None
                else ()
            ),
            valid_permission_ids=(
                outcome.heat_source_result.valid_permission_ids
                if outcome.heat_source_result is not None
                else ()
            ),
        )
        result = evaluate_hotspot_risk(risk_input, policy)

        return self._row_from_engine_result(
            hotspot,
            policy_record=policy_record,
            policy=policy,
            result=result,
            monitoring_area_id=outcome.monitoring_area_id,
            zone_id=outcome.zone_id,
            zone_adjustment=outcome.zone_adjustment,
            heat_source_result=outcome.heat_source_result,
        )

    def _resolve_scope(
        self, hotspot: SatelliteHotspot, *, latitude: float, longitude: float
    ) -> "_ScopeOutcome":
        monitoring_areas = self._monitoring_areas.list_active_with_boundary()
        try:
            containment = resolve_monitoring_area_for_point(
                longitude=longitude,
                latitude=latitude,
                monitoring_areas=monitoring_areas,
                cache=self._area_cache,
            )
        except AmbiguousMonitoringAreaError:
            return _ScopeOutcome(
                monitoring_area_id=None,
                zone_id=None,
                zone_adjustment=None,
                area_type_id=None,
                heat_source_result=None,
                short_circuit_status=EVALUATION_STATUS_CONFIGURATION_ERROR,
                short_circuit_reason_codes=(REASON_AMBIGUOUS_MONITORING_AREA,),
            )

        if not containment.is_within_monitoring_scope:
            return _ScopeOutcome(
                monitoring_area_id=None,
                zone_id=None,
                zone_adjustment=None,
                area_type_id=None,
                heat_source_result=None,
                short_circuit_status=EVALUATION_STATUS_OUTSIDE_MONITORING_SCOPE,
                short_circuit_reason_codes=(REASON_OUTSIDE_ALL_MONITORING_AREAS,),
            )

        monitoring_area_id = containment.monitoring_area_id
        zones = self._monitoring_zones.list_active_for_monitoring_area(monitoring_area_id)
        try:
            zone_result = classify_point(
                longitude=longitude,
                latitude=latitude,
                monitoring_area_id=monitoring_area_id,
                zones=zones,
                cache=self._zone_cache,
            )
        except AmbiguousMonitoringZoneError:
            # A short-circuit, exactly like the ambiguous-monitoring-area
            # and outside-scope cases above -- there is no matched zone
            # to score at all, so app.rules.risk_rule_engine is never
            # invoked (routing this through the engine's own
            # configuration_error_codes mechanism would also tack on a
            # spurious base_score_unavailable reason code, since
            # base_score is always None here too). Reuses the engine's
            # own, already-approved CONFIG_ERROR_ZONE_PRIORITY_TIE /
            # "zone_priority_tie" string constant for the reason code
            # itself, instead of inventing a second, competing name for
            # the same condition.
            return _ScopeOutcome(
                monitoring_area_id=monitoring_area_id,
                zone_id=None,
                zone_adjustment=None,
                area_type_id=None,
                heat_source_result=None,
                short_circuit_status=EVALUATION_STATUS_CONFIGURATION_ERROR,
                short_circuit_reason_codes=(CONFIG_ERROR_ZONE_PRIORITY_TIE,),
            )

        if not zone_result.matched:
            return _ScopeOutcome(
                monitoring_area_id=monitoring_area_id,
                zone_id=None,
                zone_adjustment=None,
                area_type_id=None,
                heat_source_result=None,
                short_circuit_status=EVALUATION_STATUS_OUTSIDE_MONITORING_SCOPE,
                short_circuit_reason_codes=(REASON_NO_MATCHING_ZONE,),
            )

        heat_source_result = self._heat_source_classifier.classify(
            zone_id=zone_result.zone_id,
            latitude=latitude,
            longitude=longitude,
            detected_at_utc=hotspot.detected_at_utc,
            frp=float(hotspot.frp) if hotspot.frp is not None else None,
        )

        return _ScopeOutcome(
            monitoring_area_id=monitoring_area_id,
            zone_id=zone_result.zone_id,
            zone_adjustment=zone_result.risk_score_adjustment,
            area_type_id=zone_result.area_type_id,
            heat_source_result=heat_source_result,
            short_circuit_status=None,
            short_circuit_reason_codes=(),
        )

    # ---- row construction ---------------------------------------------

    def _row_from_engine_result(
        self,
        hotspot: SatelliteHotspot,
        *,
        policy_record,
        policy: RiskScoringPolicy,
        result: RiskEvaluationResult,
        monitoring_area_id: int | None,
        zone_id: int | None,
        zone_adjustment: int | None,
        heat_source_result: HeatSourceClassificationResult | None,
    ) -> HotspotRiskEvaluation:
        # zone_id/monitoring_area_id/zone_adjustment are already-resolved
        # real facts (or already None, for the zone-priority-tie
        # hand-off) regardless of whether `result` ends up scored or a
        # configuration_error -- passed through unconditionally rather
        # than nulled out for a non-scored status, which would discard
        # a real known fact (e.g. "this configuration_error nonetheless
        # matched zone 7") in favor of a guess. The
        # ck_hotspot_risk_evaluation_status_field_consistency CHECK only
        # requires the score-related fields themselves (base_score
        # through risk_level) to be NULL for a non-scored row -- it
        # never constrains zone_id/monitoring_area_id.
        return self._row(
            hotspot,
            policy_record=policy_record,
            policy=policy,
            evaluation_status=result.evaluation_status,
            monitoring_area_id=monitoring_area_id,
            zone_id=zone_id,
            base_score=result.base_score,
            zone_adjustment=zone_adjustment,
            raw_score=result.raw_score,
            final_score=result.final_score,
            risk_level=result.risk_level,
            contributions=[
                {"rule_code": c.rule_code, "points": c.points, "reason_code": c.reason_code}
                for c in result.contributions
            ],
            reason_codes=list(result.reason_codes),
            confirmed_normal_source_ids=result.confirmed_normal_source_ids,
            valid_permission_ids=result.valid_permission_ids,
            heat_source_result=heat_source_result,
        )

    def _row(
        self,
        hotspot: SatelliteHotspot,
        *,
        policy_record,
        policy: RiskScoringPolicy,
        evaluation_status: str,
        monitoring_area_id: int | None,
        zone_id: int | None,
        base_score: int | None,
        zone_adjustment: int | None,
        raw_score: int | None,
        final_score: int | None,
        risk_level: str | None,
        contributions: list,
        reason_codes: list,
        confirmed_normal_source_ids: tuple,
        valid_permission_ids: tuple,
        heat_source_result: HeatSourceClassificationResult | None,
    ) -> HotspotRiskEvaluation:
        facts = RiskInputFingerprintFacts(
            hotspot_id=hotspot.hotspot_id,
            dedup_fingerprint=hotspot.dedup_fingerprint,
            latitude=hotspot.latitude,
            longitude=hotspot.longitude,
            detected_at_utc=hotspot.detected_at_utc,
            frp=hotspot.frp,
            policy_id=policy_record.policy_id,
            policy_version=policy.policy_version,
            policy_score_min=policy.score_min,
            policy_score_max=policy.score_max,
            policy_permanent_source_adjustment=policy.permanent_source_adjustment,
            policy_burn_permission_adjustment=policy.burn_permission_adjustment,
            policy_risk_bands=tuple(
                (band.band_name, band.min_score, band.max_score) for band in policy.risk_bands
            ),
            evaluation_status=evaluation_status,
            monitoring_area_id=monitoring_area_id,
            zone_id=zone_id,
            base_score=base_score,
            zone_adjustment=zone_adjustment,
            heat_source_facts=self._heat_source_facts(heat_source_result),
            confirmed_normal_source_ids=tuple(confirmed_normal_source_ids),
            valid_permission_ids=tuple(valid_permission_ids),
            requires_full_evaluation=True,
            reason_codes=tuple(reason_codes),
        )
        input_fingerprint = compute_risk_input_fingerprint(facts)

        return HotspotRiskEvaluation(
            hotspot_id=hotspot.hotspot_id,
            policy_id=policy_record.policy_id,
            policy_version=policy.policy_version,
            input_fingerprint=input_fingerprint,
            evaluation_status=evaluation_status,
            monitoring_area_id=monitoring_area_id,
            zone_id=zone_id,
            base_score=base_score,
            zone_adjustment=zone_adjustment,
            raw_score=raw_score,
            final_score=final_score,
            risk_level=risk_level,
            contributions=contributions,
            reason_codes=list(reason_codes),
            confirmed_normal_source_ids=list(confirmed_normal_source_ids),
            valid_permission_ids=list(valid_permission_ids),
            requires_full_evaluation=True,
        )

    @staticmethod
    def _heat_source_facts(
        heat_source_result: HeatSourceClassificationResult | None,
    ) -> tuple[HeatSourceFingerprintFact, ...]:
        if heat_source_result is None:
            return ()
        return tuple(
            HeatSourceFingerprintFact(
                source_id=evaluation.source_id,
                within_footprint=evaluation.within_footprint,
                time_status=evaluation.time_status,
                frp_status=evaluation.frp_status,
            )
            for evaluation in heat_source_result.source_evaluations
        )

    # ---- persistence (idempotent, race-safe) -------------------------------

    def _persist(self, candidate: HotspotRiskEvaluation) -> HotspotRiskEvaluation:
        existing = self._evaluations.find_by_unique_identity(
            candidate.hotspot_id, candidate.policy_id, candidate.input_fingerprint
        )
        if existing is not None:
            # Nothing new to persist -- still commits (a harmless no-op
            # on an unmodified session) so every success path commits
            # exactly once, per approved Phase 3B2 rule 8.
            self._db.commit()
            return existing

        try:
            inserted = self._evaluations.add(candidate)
        except HotspotRiskEvaluationDuplicateError:
            # The clean case: the repository's own nested SAVEPOINT
            # already isolated the failed insert -- the outer
            # transaction needs no rollback of its own.
            winner = self._evaluations.find_by_unique_identity(
                candidate.hotspot_id, candidate.policy_id, candidate.input_fingerprint
            )
            if winner is None:
                self._db.rollback()
                raise HotspotRiskEvaluationPersistenceError(
                    "hotspot risk evaluation identity conflict reported but no existing "
                    "row was found on re-select"
                )
            self._db.commit()
            return winner
        except SQLAlchemyError as exc:
            # A concurrent insert race on the same unique identity does
            # not always surface as a clean duplicate-key IntegrityError
            # -- InnoDB may instead resolve it as a deadlock
            # (OperationalError) when neither competing row already
            # exists at read time. Roll back fully (unlike the clean
            # case above, a deadlock can leave the outer transaction
            # itself unusable) and re-check by the exact unique identity
            # before concluding this was a genuine, unrelated failure --
            # approved Phase 3B2 rule 7 requires the loser to safely
            # recover and return the winner, not just the narrower
            # duplicate-key manifestation of the same race.
            self._db.rollback()
            winner = self._evaluations.find_by_unique_identity(
                candidate.hotspot_id, candidate.policy_id, candidate.input_fingerprint
            )
            if winner is not None:
                self._db.commit()
                return winner
            raise HotspotRiskEvaluationPersistenceError(
                "hotspot risk evaluation could not be persisted due to an unexpected persistence failure"
            ) from exc

        self._db.commit()
        return inserted
