"""Pure, immutable, versioned Phase 3C alert-eligibility policy
(phase3c-v1) -- Fire Alert Generation and Persistence.

This module is the single source of truth for "does this already-scored
hotspot_risk_evaluation row create a fire_alert, and with what
severity". It is deliberately pure and deterministic: no database
session, no network call, no clock, no import of any repository or ORM
model anywhere in this file. Given the same
RiskEvaluationEligibilityInput, evaluate_alert_eligibility() always
returns the same EligibilityResult.

Eligibility rules (approved Phase 3C policy, exhaustive):

- evaluation_status must be exactly "scored" -- "outside_monitoring_scope"
  and "configuration_error" never create a fire alert.
- final_score and risk_level must both be present (always true together
  for a "scored" row, per hotspot_risk_evaluation's own
  ck_hotspot_risk_evaluation_status_field_consistency CHECK constraint;
  checked here anyway so this policy never trusts that invariant
  silently).
- risk_level "high" creates severity "high"; risk_level "critical"
  creates severity "critical".
- Every other risk_level (e.g. "low", "watch", "medium") is not
  eligible -- no alert is created.
- requires_full_evaluation is never inspected here at all -- it must
  never suppress or remove an otherwise-eligible alert (approved Phase
  3C rule).

No FRP, confidence, brightness, satellite, provider, time-of-day, or
hotspot-count threshold is invented anywhere in this module -- eligibility
is a pure function of evaluation_status/risk_level/final_score only.
"""

from dataclasses import dataclass
from typing import Literal

# This exact literal is this policy's own immutable version identity --
# every fire_alert row this phase creates snapshots it into
# generation_policy_version, so a later policy revision never silently
# reinterprets an already-created alert.
ALERT_ELIGIBILITY_POLICY_VERSION = "phase3c-v1"

EligibilityOutcome = Literal["eligible", "not_eligible"]

# The only two risk levels that ever create a fire alert, and the exact
# severity each produces -- a 1:1 mapping, never a computed/derived
# value. Every other risk_level (including a future band name this
# policy has never seen) falls through to "not_eligible".
_SEVERITY_BY_ELIGIBLE_RISK_LEVEL: dict[str, str] = {
    "high": "high",
    "critical": "critical",
}


@dataclass(frozen=True)
class RiskEvaluationEligibilityInput:
    """The minimal, already-safe subset of one hotspot_risk_evaluation
    row's fields this policy needs -- never the ORM row itself, so this
    module never gains an implicit database/ORM dependency."""

    evaluation_status: str
    risk_level: str | None
    final_score: int | None


@dataclass(frozen=True)
class EligibilityResult:
    outcome: EligibilityOutcome
    severity: str | None
    policy_version: str = ALERT_ELIGIBILITY_POLICY_VERSION


def evaluate_alert_eligibility(
    evaluation: RiskEvaluationEligibilityInput,
) -> EligibilityResult:
    if evaluation.evaluation_status != "scored":
        return EligibilityResult(outcome="not_eligible", severity=None)

    if evaluation.final_score is None or evaluation.risk_level is None:
        return EligibilityResult(outcome="not_eligible", severity=None)

    severity = _SEVERITY_BY_ELIGIBLE_RISK_LEVEL.get(evaluation.risk_level)
    if severity is None:
        return EligibilityResult(outcome="not_eligible", severity=None)

    return EligibilityResult(outcome="eligible", severity=severity)
