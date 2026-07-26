"""Pure, deterministic risk-scoring engine (Phase 3A -- Risk Rule Engine
and Scoring, initial policy version "phase3a-v1").

This module is in-memory logic only. It never imports SQLAlchemy, a
database Session, a repository, an ORM model, FastAPI, an HTTP client,
a NASA FIRMS integration, or any AI/ML library, and it never performs
polygon containment, zone classification, heat-source classification,
permission-validity lookup, database configuration loading, evaluation
persistence, fire-event clustering, alert creation, or notification
delivery. It consumes already-resolved scalar facts only (see
HotspotRiskEvaluationInput below) -- resolving those facts (running
zone_classification_service.classify_point(), reading
area_type.default_risk_score, calling
heat_source_classification_service.classify()) is entirely a future
Phase 3B caller's responsibility.

Approved Phase 3A v1 formula (see docs/risk-scoring.md for the full,
approved policy write-up):

    base_score
    + zone_adjustment
    + (policy.permanent_source_adjustment once, if confirmed_normal_source_ids is non-empty)
    + (policy.burn_permission_adjustment once, if valid_permission_ids is non-empty)
    -> clamp to [policy.score_min, policy.score_max]
    -> resolve risk_level from policy.risk_bands

FRP, confidence, brightness, day/night, scan, track, satellite,
instrument, and source dataset are never read anywhere in this module
-- they are explicitly deferred (see docs/risk-scoring.md).

Never-drop rule (mirrors heat_source_classification_service.py's own
rule exactly): a hotspot whose zone/base-score/zone-adjustment facts
are unavailable or ambiguous is never dropped, never crashes
evaluation, and never has a score silently guessed or defaulted to
zero. It instead returns evaluation_status="configuration_error" with
requires_full_evaluation=True (the literal, hardcoded True on every
return path -- never a computed expression), fixed categorical reason
codes only, and no numeric score/risk level. This is enforced by
evaluate_hotspot_risk() and covered by tests.
"""

from dataclasses import dataclass

# ---- errors -----------------------------------------------------------
#
# Every message below is a short, generic, developer-authored string --
# never the raw invalid value, score, id, or configuration-error code
# passed in.


class RiskScoringPolicyError(ValueError):
    """Base class for every RiskScoringPolicy construction error."""


class InvalidPolicyVersionError(RiskScoringPolicyError):
    """policy_version is missing, not a string, or empty."""


class InvalidPolicyScoreRangeError(RiskScoringPolicyError):
    """score_min/score_max is not an integer (bool included), or
    score_min is greater than score_max."""


class InvalidPolicyAdjustmentError(RiskScoringPolicyError):
    """permanent_source_adjustment/burn_permission_adjustment is not an
    integer (bool included), or is positive -- both are reductions
    only, so a positive value is always rejected."""


class InvalidPolicyBandError(RiskScoringPolicyError):
    """risk_bands is empty, contains a non-integer/bool bound, a
    non-positive-length name, a duplicate name, or the bands as a whole
    are not contiguous and gap-free across exactly
    [score_min, score_max]."""


class RiskEvaluationInputError(ValueError):
    """Base class for every HotspotRiskEvaluationInput construction
    error."""


class InvalidHotspotIdError(RiskEvaluationInputError):
    """hotspot_id is missing, not an integer (bool included), or not
    positive."""


class InvalidMatchedZoneIdError(RiskEvaluationInputError):
    """matched_zone_id is not None and is not a positive integer (bool
    included)."""


class InvalidScoreValueError(RiskEvaluationInputError):
    """base_score/zone_adjustment is not None and is not an integer
    (bool included)."""


class InvalidContextIdError(RiskEvaluationInputError):
    """A confirmed_normal_source_ids/valid_permission_ids entry is not
    a positive integer (bool included), or the collection itself is
    not a tuple."""


class InvalidConfigurationErrorCodeError(RiskEvaluationInputError):
    """configuration_error_codes is not a tuple, or one of its entries
    is not a non-empty string."""


class InconsistentRiskEvaluationInputError(RiskEvaluationInputError):
    """base_score or zone_adjustment was supplied without a
    matched_zone_id -- the approved Phase 3A formula ties both
    exclusively to the resolved winning zone (see docs/risk-scoring.md),
    so this combination can never legitimately occur from a correct
    caller and is rejected outright rather than silently accepted."""


# ---- risk levels --------------------------------------------------------

RISK_LEVEL_LOW = "low"
RISK_LEVEL_WATCH = "watch"
RISK_LEVEL_MEDIUM = "medium"
RISK_LEVEL_HIGH = "high"
RISK_LEVEL_CRITICAL = "critical"

# ---- evaluation_status values --------------------------------------------

EVALUATION_STATUS_SCORED = "scored"
EVALUATION_STATUS_CONFIGURATION_ERROR = "configuration_error"

# ---- rule_code values (RuleContribution.rule_code) -----------------------

RULE_BASE_AREA_TYPE = "base_area_type"
RULE_MONITORING_ZONE_ADJUSTMENT = "monitoring_zone_adjustment"
RULE_PERMANENT_HEAT_SOURCE_CONTEXT = "permanent_heat_source_context"
RULE_VALID_BURN_PERMISSION_CONTEXT = "valid_burn_permission_context"
RULE_SCORE_CLAMP = "score_clamp"

# ---- reason_code values ---------------------------------------------------

REASON_BASE_AREA_TYPE_SCORE_APPLIED = "base_area_type_score_applied"
REASON_MONITORING_ZONE_ADJUSTMENT_APPLIED = "monitoring_zone_adjustment_applied"
REASON_CONFIRMED_NORMAL_SOURCE_ADJUSTMENT_APPLIED = "confirmed_normal_source_adjustment_applied"
REASON_VALID_BURN_PERMISSION_ADJUSTMENT_APPLIED = "valid_burn_permission_adjustment_applied"
REASON_SCORE_CLAMPED_TO_MINIMUM = "score_clamped_to_minimum"
REASON_SCORE_CLAMPED_TO_MAXIMUM = "score_clamped_to_maximum"

# configuration_error reason codes -- CONFIG_ERROR_* doubles as the
# fixed reason code emitted for that exact condition (see
# _map_configuration_error_code() below); REASON_CONFIGURATION_ERROR_UNSPECIFIED
# is the safe fallback for any configuration_error_codes entry outside
# this fixed set, so an unrecognized caller-supplied string is never
# reflected verbatim in a result or exception (Phase 3A section H).
CONFIG_ERROR_ZONE_PRIORITY_TIE = "zone_priority_tie"
CONFIG_ERROR_BASE_SCORE_UNAVAILABLE = "base_score_unavailable"
CONFIG_ERROR_ZONE_ADJUSTMENT_UNAVAILABLE = "zone_adjustment_unavailable"
REASON_CONFIGURATION_ERROR_UNSPECIFIED = "configuration_error_unspecified"

ALLOWED_CONFIGURATION_ERROR_CODES = (
    CONFIG_ERROR_ZONE_PRIORITY_TIE,
    CONFIG_ERROR_BASE_SCORE_UNAVAILABLE,
    CONFIG_ERROR_ZONE_ADJUSTMENT_UNAVAILABLE,
)
_ALLOWED_CONFIGURATION_ERROR_CODE_SET = frozenset(ALLOWED_CONFIGURATION_ERROR_CODES)


def _map_configuration_error_code(code: str) -> str:
    return code if code in _ALLOWED_CONFIGURATION_ERROR_CODE_SET else REASON_CONFIGURATION_ERROR_UNSPECIFIED


# ---- policy contract -------------------------------------------------------


@dataclass(frozen=True)
class RiskBand:
    """One inclusive [min_score, max_score] risk-level band. Never
    constructed or validated standalone -- always validated as part of
    a RiskScoringPolicy, whose bands together must cover
    [score_min, score_max] exactly once each."""

    band_name: str
    min_score: int
    max_score: int


@dataclass(frozen=True)
class RiskScoringPolicy:
    """Immutable, versioned scoring configuration. The scoring formula
    (evaluate_hotspot_risk() below) reads every numeric parameter from
    an instance of this class -- it never contains a scattered -30,
    -20, or risk-level threshold literal of its own. A new set of
    approved values is always a new policy_version (see
    docs/risk-scoring.md); this class never mutates in place.
    """

    policy_version: str
    score_min: int
    score_max: int
    permanent_source_adjustment: int
    burn_permission_adjustment: int
    risk_bands: tuple[RiskBand, ...]

    def __post_init__(self) -> None:
        _validate_policy(self)


def _validate_policy(policy: RiskScoringPolicy) -> None:
    if not isinstance(policy.policy_version, str) or not policy.policy_version:
        raise InvalidPolicyVersionError("policy_version must be a non-empty string")

    for label, value in (("score_min", policy.score_min), ("score_max", policy.score_max)):
        if isinstance(value, bool) or not isinstance(value, int):
            raise InvalidPolicyScoreRangeError(f"{label} must be an integer")
    if policy.score_min > policy.score_max:
        raise InvalidPolicyScoreRangeError("score_min must be less than or equal to score_max")

    for label, value in (
        ("permanent_source_adjustment", policy.permanent_source_adjustment),
        ("burn_permission_adjustment", policy.burn_permission_adjustment),
    ):
        if isinstance(value, bool) or not isinstance(value, int):
            raise InvalidPolicyAdjustmentError(f"{label} must be an integer")
        if value > 0:
            raise InvalidPolicyAdjustmentError(f"{label} must not be positive")

    _validate_bands(policy.risk_bands, policy.score_min, policy.score_max)


def _validate_bands(bands: tuple[RiskBand, ...], score_min: int, score_max: int) -> None:
    if not isinstance(bands, tuple) or not bands:
        raise InvalidPolicyBandError("risk_bands must be a non-empty tuple")

    seen_names: set[str] = set()
    for band in bands:
        if not isinstance(band.band_name, str) or not band.band_name:
            raise InvalidPolicyBandError("every band_name must be a non-empty string")
        if band.band_name in seen_names:
            raise InvalidPolicyBandError("band_name values must be unique")
        seen_names.add(band.band_name)

        for label, value in (("min_score", band.min_score), ("max_score", band.max_score)):
            if isinstance(value, bool) or not isinstance(value, int):
                raise InvalidPolicyBandError(f"band {label} must be an integer")
        if band.min_score > band.max_score:
            raise InvalidPolicyBandError("a band's min_score must be less than or equal to its max_score")

    if bands[0].min_score != score_min:
        raise InvalidPolicyBandError("the first band must start exactly at score_min")
    if bands[-1].max_score != score_max:
        raise InvalidPolicyBandError("the last band must end exactly at score_max")

    for previous, current in zip(bands, bands[1:]):
        if current.min_score != previous.max_score + 1:
            raise InvalidPolicyBandError(
                "bands must be contiguous, ascending, and non-overlapping with no gap"
            )


PHASE_3A_V1_POLICY_VERSION = "phase3a-v1"


def build_phase3a_v1_policy() -> RiskScoringPolicy:
    """Builder/factory for the one approved Phase 3A initial policy.
    See docs/risk-scoring.md -- these exact values (-30, -20, and the
    five risk-level bands) are the approved "phase3a-v1" parameters,
    not a universal scientific formula. A future policy change is
    always a new policy_version built by a new/updated factory, never
    an in-place mutation of this one."""
    return RiskScoringPolicy(
        policy_version=PHASE_3A_V1_POLICY_VERSION,
        score_min=0,
        score_max=100,
        permanent_source_adjustment=-30,
        burn_permission_adjustment=-20,
        risk_bands=(
            RiskBand(RISK_LEVEL_LOW, 0, 29),
            RiskBand(RISK_LEVEL_WATCH, 30, 49),
            RiskBand(RISK_LEVEL_MEDIUM, 50, 69),
            RiskBand(RISK_LEVEL_HIGH, 70, 84),
            RiskBand(RISK_LEVEL_CRITICAL, 85, 100),
        ),
    )


# ---- input contract ---------------------------------------------------------


@dataclass(frozen=True)
class HotspotRiskEvaluationInput:
    """Pure, ORM-free, already-resolved scalar facts for one persisted
    hotspot evaluation. No ORM object, Session, repository, service
    dependency, geometry object, personal information, source name,
    responsible-person/phone field, raw exception text, or FIRMS
    key/URL/raw CSV is ever a field here -- IDs and safe scalars only.

    base_score/zone_adjustment are tied exclusively to matched_zone_id
    (see InconsistentRiskEvaluationInputError): the approved formula
    (docs/risk-scoring.md) always sources base_score from the resolved
    winning zone's area type, so a non-None base_score or
    zone_adjustment without a matched_zone_id is rejected as a
    structurally invalid input rather than silently accepted.

    Any of the three fields may independently be None/empty to
    represent "not yet resolved" or "not applicable" -- see
    evaluate_hotspot_risk()'s configuration_error branch for exactly
    how missing base_score/zone_adjustment is handled without ever
    crashing or silently substituting zero.
    """

    hotspot_id: int
    base_score: int | None
    matched_zone_id: int | None
    zone_adjustment: int | None
    confirmed_normal_source_ids: tuple[int, ...] = ()
    valid_permission_ids: tuple[int, ...] = ()
    configuration_error_codes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _validate_hotspot_id(self.hotspot_id)
        _validate_optional_zone_id(self.matched_zone_id)
        _validate_optional_score(self.base_score, label="base_score")
        _validate_optional_score(self.zone_adjustment, label="zone_adjustment")
        _validate_id_tuple(self.confirmed_normal_source_ids, label="confirmed_normal_source_ids")
        _validate_id_tuple(self.valid_permission_ids, label="valid_permission_ids")
        _validate_configuration_error_codes(self.configuration_error_codes)
        if self.matched_zone_id is None and (self.base_score is not None or self.zone_adjustment is not None):
            raise InconsistentRiskEvaluationInputError(
                "base_score and zone_adjustment must not be supplied without a matched_zone_id"
            )


def _validate_hotspot_id(value: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise InvalidHotspotIdError("hotspot_id must be a positive integer")


def _validate_optional_zone_id(value: int | None) -> None:
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise InvalidMatchedZoneIdError("matched_zone_id must be a positive integer or None")


def _validate_optional_score(value: int | None, *, label: str) -> None:
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidScoreValueError(f"{label} must be an integer or None")


def _validate_id_tuple(values: tuple[int, ...], *, label: str) -> None:
    if not isinstance(values, tuple):
        raise InvalidContextIdError(f"{label} must be a tuple")
    for item in values:
        if isinstance(item, bool) or not isinstance(item, int) or item <= 0:
            raise InvalidContextIdError(f"{label} entries must be positive integers")


def _validate_configuration_error_codes(values: tuple[str, ...]) -> None:
    if not isinstance(values, tuple):
        raise InvalidConfigurationErrorCodeError("configuration_error_codes must be a tuple")
    for item in values:
        if not isinstance(item, str) or not item:
            raise InvalidConfigurationErrorCodeError(
                "configuration_error_codes entries must be non-empty strings"
            )


# ---- output contract ---------------------------------------------------------


@dataclass(frozen=True)
class RuleContribution:
    """One signed contribution to raw_score. points is always exactly
    reconciled by evaluate_hotspot_risk() -- summing every
    RuleContribution.points in a RiskEvaluationResult.contributions
    always equals final_score exactly, including any score_clamp
    correction."""

    rule_code: str
    points: int
    reason_code: str


@dataclass(frozen=True)
class RiskEvaluationResult:
    """Overall Phase 3A result for one hotspot. No field here is or
    ever contains an ORM object, raw exception text, a name, geometry,
    personal data, a raw input payload, or a secret -- IDs and safe
    scalars/categorical codes only. requires_full_evaluation is always
    the literal True -- see this module's docstring for the never-drop
    rule this enforces."""

    hotspot_id: int
    evaluation_status: str
    policy_version: str
    base_score: int | None
    raw_score: int | None
    contributions: tuple[RuleContribution, ...]
    final_score: int | None
    risk_level: str | None
    reason_codes: tuple[str, ...]
    matched_zone_id: int | None
    confirmed_normal_source_ids: tuple[int, ...]
    valid_permission_ids: tuple[int, ...]
    requires_full_evaluation: bool


# ---- scoring ------------------------------------------------------------


def _resolve_risk_level(score: int, policy: RiskScoringPolicy) -> str:
    for band in policy.risk_bands:
        if band.min_score <= score <= band.max_score:
            return band.band_name
    # Unreachable: _validate_bands() guarantees policy.risk_bands covers
    # [policy.score_min, policy.score_max] with no gap, and score is
    # always clamped into that exact range before this is called.
    raise RiskScoringPolicyError("final_score is outside every configured risk band")


def _resolve_configuration_error(
    risk_input: HotspotRiskEvaluationInput,
) -> tuple[bool, list[str]]:
    """Returns (is_configuration_error, reason_codes). Never raises for
    a legitimate missing-configuration data state -- only
    HotspotRiskEvaluationInput's own construction validates input
    *shape*; this function only inspects already-valid field values."""
    reason_codes: list[str] = []
    is_configuration_error = False

    for code in risk_input.configuration_error_codes:
        mapped = _map_configuration_error_code(code)
        if mapped not in reason_codes:
            reason_codes.append(mapped)
        is_configuration_error = True

    if risk_input.base_score is None:
        is_configuration_error = True
        if CONFIG_ERROR_BASE_SCORE_UNAVAILABLE not in reason_codes:
            reason_codes.append(CONFIG_ERROR_BASE_SCORE_UNAVAILABLE)

    if risk_input.matched_zone_id is not None and risk_input.zone_adjustment is None:
        is_configuration_error = True
        if CONFIG_ERROR_ZONE_ADJUSTMENT_UNAVAILABLE not in reason_codes:
            reason_codes.append(CONFIG_ERROR_ZONE_ADJUSTMENT_UNAVAILABLE)

    return is_configuration_error, reason_codes


def evaluate_hotspot_risk(
    risk_input: HotspotRiskEvaluationInput, policy: RiskScoringPolicy
) -> RiskEvaluationResult:
    """The Phase 3A pure scoring function. No database, no mutation of
    `risk_input`/`policy`, no persistence, no alerting -- a plain,
    referentially transparent function of its two arguments. Repeated
    calls with equal inputs always produce an equal result.

    See this module's docstring for the exact formula and the
    never-drop configuration_error branch below.
    """
    is_configuration_error, reason_codes = _resolve_configuration_error(risk_input)

    if is_configuration_error:
        return RiskEvaluationResult(
            hotspot_id=risk_input.hotspot_id,
            evaluation_status=EVALUATION_STATUS_CONFIGURATION_ERROR,
            policy_version=policy.policy_version,
            base_score=None,
            raw_score=None,
            contributions=(),
            final_score=None,
            risk_level=None,
            reason_codes=tuple(reason_codes),
            matched_zone_id=risk_input.matched_zone_id,
            confirmed_normal_source_ids=risk_input.confirmed_normal_source_ids,
            valid_permission_ids=risk_input.valid_permission_ids,
            requires_full_evaluation=True,
        )

    # From here, HotspotRiskEvaluationInput's own construction-time
    # invariant (matched_zone_id is None requires base_score is None,
    # which routes above via CONFIG_ERROR_BASE_SCORE_UNAVAILABLE) plus
    # the CONFIG_ERROR_ZONE_ADJUSTMENT_UNAVAILABLE check above together
    # guarantee base_score and zone_adjustment are both real integers.
    base_score = risk_input.base_score
    zone_adjustment = risk_input.zone_adjustment
    assert base_score is not None and zone_adjustment is not None  # narrows type for the reader

    contributions: list[RuleContribution] = []
    scored_reason_codes: list[str] = []

    contributions.append(
        RuleContribution(RULE_BASE_AREA_TYPE, base_score, REASON_BASE_AREA_TYPE_SCORE_APPLIED)
    )
    scored_reason_codes.append(REASON_BASE_AREA_TYPE_SCORE_APPLIED)
    running_total = base_score

    contributions.append(
        RuleContribution(
            RULE_MONITORING_ZONE_ADJUSTMENT, zone_adjustment, REASON_MONITORING_ZONE_ADJUSTMENT_APPLIED
        )
    )
    scored_reason_codes.append(REASON_MONITORING_ZONE_ADJUSTMENT_APPLIED)
    running_total += zone_adjustment

    if risk_input.confirmed_normal_source_ids:
        adjustment = policy.permanent_source_adjustment
        contributions.append(
            RuleContribution(
                RULE_PERMANENT_HEAT_SOURCE_CONTEXT,
                adjustment,
                REASON_CONFIRMED_NORMAL_SOURCE_ADJUSTMENT_APPLIED,
            )
        )
        scored_reason_codes.append(REASON_CONFIRMED_NORMAL_SOURCE_ADJUSTMENT_APPLIED)
        running_total += adjustment

    if risk_input.valid_permission_ids:
        adjustment = policy.burn_permission_adjustment
        contributions.append(
            RuleContribution(
                RULE_VALID_BURN_PERMISSION_CONTEXT,
                adjustment,
                REASON_VALID_BURN_PERMISSION_ADJUSTMENT_APPLIED,
            )
        )
        scored_reason_codes.append(REASON_VALID_BURN_PERMISSION_ADJUSTMENT_APPLIED)
        running_total += adjustment

    raw_score = running_total
    final_score = max(policy.score_min, min(policy.score_max, raw_score))

    if final_score != raw_score:
        clamp_reason = (
            REASON_SCORE_CLAMPED_TO_MINIMUM if final_score == policy.score_min else REASON_SCORE_CLAMPED_TO_MAXIMUM
        )
        contributions.append(RuleContribution(RULE_SCORE_CLAMP, final_score - raw_score, clamp_reason))
        scored_reason_codes.append(clamp_reason)

    risk_level = _resolve_risk_level(final_score, policy)

    return RiskEvaluationResult(
        hotspot_id=risk_input.hotspot_id,
        evaluation_status=EVALUATION_STATUS_SCORED,
        policy_version=policy.policy_version,
        base_score=base_score,
        raw_score=raw_score,
        contributions=tuple(contributions),
        final_score=final_score,
        risk_level=risk_level,
        reason_codes=tuple(scored_reason_codes),
        matched_zone_id=risk_input.matched_zone_id,
        confirmed_normal_source_ids=risk_input.confirmed_normal_source_ids,
        valid_permission_ids=risk_input.valid_permission_ids,
        requires_full_evaluation=True,
    )
