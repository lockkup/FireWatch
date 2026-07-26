"""Deterministic identity fingerprint for one hotspot-risk-evaluation
attempt (Phase 3B2 -- Hotspot Risk Evaluation Persistence and
Integration).

Pure, in-memory, ORM-free logic only -- no database, no Session, no
repository, no service dependency. Reuses
app.services.hotspot_dedup.quantize_coordinate/quantize_measurement_2dp
for latitude/longitude/frp normalization (the exact same Numeric(9,6)/
Numeric(8,2) precision satellite_hotspot already stores them at) rather
than reimplementing decimal quantization a second time.

compute_risk_input_fingerprint() folds in every fact capable of
changing a persisted hotspot_risk_evaluation row (approved Phase 3B2
rule 6): immutable hotspot identity and relevant detection inputs, the
snapshotted policy's identity and immutable scoring values/bands, scope
status, selected area/zone ids, base score/zone adjustment, heat-source
evaluation facts, confirmed-normal source ids, valid permission ids,
and requires_full_evaluation. Combined with
hotspot_risk_evaluation's UNIQUE (hotspot_id, policy_id,
input_fingerprint) constraint, re-evaluating the same hotspot with
identical canonical inputs always resolves to the existing row rather
than inserting a duplicate; a changed policy or a changed classification
input always produces a different digest and therefore a new row.

No ORM object, Session, memory address, raw exception text, secret,
URL, or personal-contact field is ever a field of
RiskInputFingerprintFacts or included in the fingerprint payload -- IDs
and safe scalars/categorical codes only, matching
app.rules.risk_rule_engine.RiskEvaluationResult's own guarantee.
"""

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from app.services.hotspot_dedup import quantize_coordinate, quantize_measurement_2dp


@dataclass(frozen=True)
class HeatSourceFingerprintFact:
    """One permanent_heat_source row's evaluation facts against this
    hotspot, reduced to exactly the scalars capable of changing a
    persisted evaluation -- never a raw HeatSourceEvaluation dataclass
    or ORM object."""

    source_id: int
    within_footprint: bool
    time_status: str
    frp_status: str


@dataclass(frozen=True)
class RiskInputFingerprintFacts:
    """Every already-resolved fact this fingerprint is built from."""

    hotspot_id: int
    dedup_fingerprint: str
    latitude: Decimal
    longitude: Decimal
    detected_at_utc: datetime  # naive UTC, matching satellite_hotspot's own convention
    frp: Decimal | None
    policy_id: int
    policy_version: str
    policy_score_min: int
    policy_score_max: int
    policy_permanent_source_adjustment: int
    policy_burn_permission_adjustment: int
    policy_risk_bands: tuple[tuple[str, int, int], ...]
    evaluation_status: str
    monitoring_area_id: int | None
    zone_id: int | None
    base_score: int | None
    zone_adjustment: int | None
    heat_source_facts: tuple[HeatSourceFingerprintFact, ...]
    confirmed_normal_source_ids: tuple[int, ...]
    valid_permission_ids: tuple[int, ...]
    requires_full_evaluation: bool
    reason_codes: tuple[str, ...]


def _canonical_coordinate(value: Decimal) -> str:
    return f"{quantize_coordinate(value):.6f}"


def _canonical_frp(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return f"{quantize_measurement_2dp(value):.2f}"


def compute_risk_input_fingerprint(facts: RiskInputFingerprintFacts) -> str:
    """64-character lowercase SHA-256 hex digest over `facts`, serialized
    deterministically (sorted keys, compact separators, every tuple/set
    normalized to a sorted list first) so key-order/collection-order
    differences in how the caller assembled `facts` never change the
    digest for otherwise-identical facts."""
    payload = {
        "hotspot_id": facts.hotspot_id,
        "dedup_fingerprint": facts.dedup_fingerprint,
        "latitude": _canonical_coordinate(facts.latitude),
        "longitude": _canonical_coordinate(facts.longitude),
        "detected_at_utc": facts.detected_at_utc.isoformat(),
        "frp": _canonical_frp(facts.frp),
        "policy_id": facts.policy_id,
        "policy_version": facts.policy_version,
        "policy_score_min": facts.policy_score_min,
        "policy_score_max": facts.policy_score_max,
        "policy_permanent_source_adjustment": facts.policy_permanent_source_adjustment,
        "policy_burn_permission_adjustment": facts.policy_burn_permission_adjustment,
        "policy_risk_bands": [list(band) for band in facts.policy_risk_bands],
        "evaluation_status": facts.evaluation_status,
        "monitoring_area_id": facts.monitoring_area_id,
        "zone_id": facts.zone_id,
        "base_score": facts.base_score,
        "zone_adjustment": facts.zone_adjustment,
        "heat_source_facts": [
            [fact.source_id, fact.within_footprint, fact.time_status, fact.frp_status]
            for fact in sorted(facts.heat_source_facts, key=lambda fact: fact.source_id)
        ],
        "confirmed_normal_source_ids": sorted(facts.confirmed_normal_source_ids),
        "valid_permission_ids": sorted(facts.valid_permission_ids),
        "requires_full_evaluation": facts.requires_full_evaluation,
        "reason_codes": sorted(facts.reason_codes),
    }
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()
