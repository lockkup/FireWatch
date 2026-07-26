from datetime import datetime
from decimal import Decimal

from app.services.risk_input_fingerprint import (
    HeatSourceFingerprintFact,
    RiskInputFingerprintFacts,
    compute_risk_input_fingerprint,
)

_BANDS = (("low", 0, 29), ("watch", 30, 49), ("medium", 50, 69), ("high", 70, 84), ("critical", 85, 100))


def _facts(**overrides) -> RiskInputFingerprintFacts:
    defaults = dict(
        hotspot_id=1,
        dedup_fingerprint="a" * 64,
        latitude=Decimal("18.700000"),
        longitude=Decimal("99.000000"),
        detected_at_utc=datetime(2026, 7, 26, 8, 30, 0),
        frp=Decimal("12.30"),
        policy_id=1,
        policy_version="phase3a-v1",
        policy_score_min=0,
        policy_score_max=100,
        policy_permanent_source_adjustment=-30,
        policy_burn_permission_adjustment=-20,
        policy_risk_bands=_BANDS,
        evaluation_status="scored",
        monitoring_area_id=1,
        zone_id=1,
        base_score=40,
        zone_adjustment=5,
        heat_source_facts=(),
        confirmed_normal_source_ids=(),
        valid_permission_ids=(),
        requires_full_evaluation=True,
        reason_codes=("base_area_type_score_applied",),
    )
    defaults.update(overrides)
    return RiskInputFingerprintFacts(**defaults)


def test_returns_64_character_lowercase_hex_digest():
    digest = compute_risk_input_fingerprint(_facts())
    assert len(digest) == 64
    assert digest == digest.lower()
    int(digest, 16)  # raises ValueError if not valid hex


def test_deterministic_for_identical_facts():
    first = compute_risk_input_fingerprint(_facts())
    second = compute_risk_input_fingerprint(_facts())
    assert first == second


def test_changed_hotspot_id_changes_fingerprint():
    base = compute_risk_input_fingerprint(_facts())
    changed = compute_risk_input_fingerprint(_facts(hotspot_id=2))
    assert base != changed


def test_changed_policy_id_changes_fingerprint():
    base = compute_risk_input_fingerprint(_facts())
    changed = compute_risk_input_fingerprint(_facts(policy_id=2))
    assert base != changed


def test_changed_policy_version_changes_fingerprint():
    base = compute_risk_input_fingerprint(_facts())
    changed = compute_risk_input_fingerprint(_facts(policy_version="phase3a-v2"))
    assert base != changed


def test_changed_policy_bands_changes_fingerprint():
    base = compute_risk_input_fingerprint(_facts())
    changed_bands = (("low", 0, 39), ("critical", 40, 100))
    changed = compute_risk_input_fingerprint(_facts(policy_risk_bands=changed_bands))
    assert base != changed


def test_changed_evaluation_status_changes_fingerprint():
    base = compute_risk_input_fingerprint(_facts())
    changed = compute_risk_input_fingerprint(
        _facts(
            evaluation_status="outside_monitoring_scope",
            base_score=None,
            zone_adjustment=None,
            zone_id=None,
            reason_codes=("no_matching_zone",),
        )
    )
    assert base != changed


def test_changed_monitoring_area_id_changes_fingerprint():
    base = compute_risk_input_fingerprint(_facts())
    changed = compute_risk_input_fingerprint(_facts(monitoring_area_id=2))
    assert base != changed


def test_changed_zone_id_changes_fingerprint():
    base = compute_risk_input_fingerprint(_facts())
    changed = compute_risk_input_fingerprint(_facts(zone_id=2))
    assert base != changed


def test_changed_base_score_changes_fingerprint():
    base = compute_risk_input_fingerprint(_facts())
    changed = compute_risk_input_fingerprint(_facts(base_score=41))
    assert base != changed


def test_changed_zone_adjustment_changes_fingerprint():
    base = compute_risk_input_fingerprint(_facts())
    changed = compute_risk_input_fingerprint(_facts(zone_adjustment=6))
    assert base != changed


def test_changed_confirmed_normal_source_ids_changes_fingerprint():
    base = compute_risk_input_fingerprint(_facts())
    changed = compute_risk_input_fingerprint(_facts(confirmed_normal_source_ids=(5,)))
    assert base != changed


def test_changed_valid_permission_ids_changes_fingerprint():
    base = compute_risk_input_fingerprint(_facts())
    changed = compute_risk_input_fingerprint(_facts(valid_permission_ids=(9,)))
    assert base != changed


def test_source_id_order_does_not_change_fingerprint():
    # confirmed_normal_source_ids is a set of matches, not an ordered
    # sequence with meaning -- {1, 2} must fingerprint identically
    # regardless of which order the caller happened to build the tuple
    # in.
    first = compute_risk_input_fingerprint(_facts(confirmed_normal_source_ids=(1, 2)))
    second = compute_risk_input_fingerprint(_facts(confirmed_normal_source_ids=(2, 1)))
    assert first == second


def test_permission_id_order_does_not_change_fingerprint():
    first = compute_risk_input_fingerprint(_facts(valid_permission_ids=(3, 7)))
    second = compute_risk_input_fingerprint(_facts(valid_permission_ids=(7, 3)))
    assert first == second


def test_changed_heat_source_facts_changes_fingerprint():
    base = compute_risk_input_fingerprint(_facts())
    changed = compute_risk_input_fingerprint(
        _facts(
            heat_source_facts=(
                HeatSourceFingerprintFact(
                    source_id=1, within_footprint=True, time_status="inside", frp_status="inside"
                ),
            )
        )
    )
    assert base != changed


def test_heat_source_fact_order_does_not_change_fingerprint():
    fact_a = HeatSourceFingerprintFact(
        source_id=1, within_footprint=True, time_status="inside", frp_status="inside"
    )
    fact_b = HeatSourceFingerprintFact(
        source_id=2, within_footprint=False, time_status="not_configured", frp_status="not_configured"
    )
    first = compute_risk_input_fingerprint(_facts(heat_source_facts=(fact_a, fact_b)))
    second = compute_risk_input_fingerprint(_facts(heat_source_facts=(fact_b, fact_a)))
    assert first == second


def test_heat_source_fact_time_or_frp_status_change_changes_fingerprint_even_if_not_confirmed():
    # A fact can change (e.g. a source's time_status flips) without
    # changing confirmed_normal_source_ids -- the fingerprint must still
    # be sensitive to it, since a future auditor may care about the
    # underlying classification detail even when the derived score
    # happens to land the same.
    fact_outside = HeatSourceFingerprintFact(
        source_id=1, within_footprint=True, time_status="outside", frp_status="inside"
    )
    fact_inside = HeatSourceFingerprintFact(
        source_id=1, within_footprint=True, time_status="inside", frp_status="inside"
    )
    first = compute_risk_input_fingerprint(_facts(heat_source_facts=(fact_outside,)))
    second = compute_risk_input_fingerprint(_facts(heat_source_facts=(fact_inside,)))
    assert first != second


def test_changed_frp_changes_fingerprint():
    base = compute_risk_input_fingerprint(_facts(frp=Decimal("10.00")))
    changed = compute_risk_input_fingerprint(_facts(frp=Decimal("10.01")))
    assert base != changed


def test_frp_none_differs_from_any_numeric_value():
    with_frp = compute_risk_input_fingerprint(_facts(frp=Decimal("0.00")))
    without_frp = compute_risk_input_fingerprint(_facts(frp=None))
    assert with_frp != without_frp


def test_frp_quantization_is_stable_across_equivalent_decimals():
    # Decimal("10.1") and Decimal("10.10") are mathematically equal but
    # not identical Decimal instances -- both must quantize to the same
    # 2-decimal-place representation and therefore the same fingerprint.
    first = compute_risk_input_fingerprint(_facts(frp=Decimal("10.1")))
    second = compute_risk_input_fingerprint(_facts(frp=Decimal("10.10")))
    assert first == second


def test_coordinate_quantization_is_stable_across_equivalent_decimals():
    first = compute_risk_input_fingerprint(_facts(latitude=Decimal("18.7")))
    second = compute_risk_input_fingerprint(_facts(latitude=Decimal("18.700000")))
    assert first == second


def test_changed_coordinate_changes_fingerprint():
    base = compute_risk_input_fingerprint(_facts())
    changed = compute_risk_input_fingerprint(_facts(longitude=Decimal("99.000001")))
    assert base != changed


def test_changed_detected_at_utc_changes_fingerprint():
    base = compute_risk_input_fingerprint(_facts())
    changed = compute_risk_input_fingerprint(
        _facts(detected_at_utc=datetime(2026, 7, 26, 8, 31, 0))
    )
    assert base != changed


def test_changed_dedup_fingerprint_changes_fingerprint():
    base = compute_risk_input_fingerprint(_facts())
    changed = compute_risk_input_fingerprint(_facts(dedup_fingerprint="b" * 64))
    assert base != changed


def test_changed_requires_full_evaluation_changes_fingerprint():
    # requires_full_evaluation is always True in production, but the
    # fingerprint function itself is pure and must still be sensitive to
    # every declared field.
    base = compute_risk_input_fingerprint(_facts(requires_full_evaluation=True))
    changed = compute_risk_input_fingerprint(_facts(requires_full_evaluation=False))
    assert base != changed


def test_changed_reason_codes_changes_fingerprint():
    base = compute_risk_input_fingerprint(_facts())
    changed = compute_risk_input_fingerprint(_facts(reason_codes=("score_clamped_to_maximum",)))
    assert base != changed


def test_reason_code_order_does_not_change_fingerprint():
    first = compute_risk_input_fingerprint(_facts(reason_codes=("a_code", "b_code")))
    second = compute_risk_input_fingerprint(_facts(reason_codes=("b_code", "a_code")))
    assert first == second


def test_pure_function_never_mutates_input():
    facts = _facts()
    before = facts
    compute_risk_input_fingerprint(facts)
    assert facts == before
