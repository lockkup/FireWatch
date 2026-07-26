import ast
import dataclasses
import inspect
from pathlib import Path

import pytest

from app.rules.risk_rule_engine import (
    ALLOWED_CONFIGURATION_ERROR_CODES,
    CONFIG_ERROR_BASE_SCORE_UNAVAILABLE,
    CONFIG_ERROR_ZONE_ADJUSTMENT_UNAVAILABLE,
    CONFIG_ERROR_ZONE_PRIORITY_TIE,
    EVALUATION_STATUS_CONFIGURATION_ERROR,
    EVALUATION_STATUS_SCORED,
    REASON_BASE_AREA_TYPE_SCORE_APPLIED,
    REASON_CONFIGURATION_ERROR_UNSPECIFIED,
    REASON_CONFIRMED_NORMAL_SOURCE_ADJUSTMENT_APPLIED,
    REASON_MONITORING_ZONE_ADJUSTMENT_APPLIED,
    REASON_SCORE_CLAMPED_TO_MAXIMUM,
    REASON_SCORE_CLAMPED_TO_MINIMUM,
    REASON_VALID_BURN_PERMISSION_ADJUSTMENT_APPLIED,
    RISK_LEVEL_CRITICAL,
    RISK_LEVEL_HIGH,
    RISK_LEVEL_LOW,
    RISK_LEVEL_MEDIUM,
    RISK_LEVEL_WATCH,
    RULE_BASE_AREA_TYPE,
    RULE_MONITORING_ZONE_ADJUSTMENT,
    RULE_PERMANENT_HEAT_SOURCE_CONTEXT,
    RULE_SCORE_CLAMP,
    RULE_VALID_BURN_PERMISSION_CONTEXT,
    HotspotRiskEvaluationInput,
    InconsistentRiskEvaluationInputError,
    InvalidConfigurationErrorCodeError,
    InvalidContextIdError,
    InvalidHotspotIdError,
    InvalidMatchedZoneIdError,
    InvalidPolicyAdjustmentError,
    InvalidPolicyBandError,
    InvalidPolicyScoreRangeError,
    InvalidPolicyVersionError,
    InvalidScoreValueError,
    RiskBand,
    RiskEvaluationResult,
    RiskScoringPolicy,
    RuleContribution,
    build_phase3a_v1_policy,
    evaluate_hotspot_risk,
)

# ---- Fictional in-memory fixtures only. No database, Docker, network,
# or filesystem access anywhere in this file except the two source-scan
# tests at the bottom, which only read this repository's own already
# on-disk .py file to assert an absent import/pattern -- the same
# convention as test_zone_classification_service.py's
# test_no_strtree_usage_in_zone_classification_service().

POLICY = build_phase3a_v1_policy()


def _input(**overrides) -> HotspotRiskEvaluationInput:
    defaults = dict(
        hotspot_id=1,
        base_score=50,
        matched_zone_id=10,
        zone_adjustment=0,
        confirmed_normal_source_ids=(),
        valid_permission_ids=(),
        configuration_error_codes=(),
    )
    defaults.update(overrides)
    return HotspotRiskEvaluationInput(**defaults)


def _custom_policy(**overrides) -> RiskScoringPolicy:
    defaults = dict(
        policy_version="test-policy-v1",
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
    defaults.update(overrides)
    return RiskScoringPolicy(**defaults)


# ============================================================================
# Policy validation
# ============================================================================


def test_approved_phase3a_v1_policy_values():
    policy = build_phase3a_v1_policy()
    assert policy.policy_version == "phase3a-v1"
    assert policy.score_min == 0
    assert policy.score_max == 100
    assert policy.permanent_source_adjustment == -30
    assert policy.burn_permission_adjustment == -20
    assert policy.risk_bands == (
        RiskBand(RISK_LEVEL_LOW, 0, 29),
        RiskBand(RISK_LEVEL_WATCH, 30, 49),
        RiskBand(RISK_LEVEL_MEDIUM, 50, 69),
        RiskBand(RISK_LEVEL_HIGH, 70, 84),
        RiskBand(RISK_LEVEL_CRITICAL, 85, 100),
    )


def test_policy_is_frozen():
    policy = build_phase3a_v1_policy()
    with pytest.raises(Exception):
        policy.score_min = 5  # type: ignore[misc]


def test_risk_band_is_frozen():
    band = RiskBand(RISK_LEVEL_LOW, 0, 29)
    with pytest.raises(Exception):
        band.min_score = 1  # type: ignore[misc]


@pytest.mark.parametrize(
    "field_name",
    ["score_min", "score_max", "permanent_source_adjustment", "burn_permission_adjustment"],
)
def test_policy_rejects_bool_for_numeric_fields(field_name):
    with pytest.raises((InvalidPolicyScoreRangeError, InvalidPolicyAdjustmentError)):
        _custom_policy(**{field_name: True})


def test_policy_rejects_empty_version():
    with pytest.raises(InvalidPolicyVersionError):
        _custom_policy(policy_version="")


def test_policy_rejects_non_string_version():
    with pytest.raises(InvalidPolicyVersionError):
        _custom_policy(policy_version=123)  # type: ignore[arg-type]


def test_policy_rejects_score_min_greater_than_score_max():
    with pytest.raises(InvalidPolicyScoreRangeError):
        _custom_policy(score_min=100, score_max=0)


def test_policy_rejects_positive_permanent_source_adjustment():
    with pytest.raises(InvalidPolicyAdjustmentError):
        _custom_policy(permanent_source_adjustment=30)


def test_policy_rejects_positive_burn_permission_adjustment():
    with pytest.raises(InvalidPolicyAdjustmentError):
        _custom_policy(burn_permission_adjustment=20)


def test_policy_allows_zero_adjustment():
    policy = _custom_policy(permanent_source_adjustment=0, burn_permission_adjustment=0)
    assert policy.permanent_source_adjustment == 0
    assert policy.burn_permission_adjustment == 0


def test_policy_rejects_overlapping_bands():
    with pytest.raises(InvalidPolicyBandError):
        _custom_policy(
            risk_bands=(
                RiskBand(RISK_LEVEL_LOW, 0, 30),
                RiskBand(RISK_LEVEL_WATCH, 29, 49),
                RiskBand(RISK_LEVEL_MEDIUM, 50, 69),
                RiskBand(RISK_LEVEL_HIGH, 70, 84),
                RiskBand(RISK_LEVEL_CRITICAL, 85, 100),
            )
        )


def test_policy_rejects_gap_between_bands():
    with pytest.raises(InvalidPolicyBandError):
        _custom_policy(
            risk_bands=(
                RiskBand(RISK_LEVEL_LOW, 0, 28),
                RiskBand(RISK_LEVEL_WATCH, 30, 49),
                RiskBand(RISK_LEVEL_MEDIUM, 50, 69),
                RiskBand(RISK_LEVEL_HIGH, 70, 84),
                RiskBand(RISK_LEVEL_CRITICAL, 85, 100),
            )
        )


def test_policy_rejects_incomplete_range_coverage_missing_minimum():
    with pytest.raises(InvalidPolicyBandError):
        _custom_policy(
            risk_bands=(
                RiskBand(RISK_LEVEL_LOW, 1, 29),
                RiskBand(RISK_LEVEL_WATCH, 30, 49),
                RiskBand(RISK_LEVEL_MEDIUM, 50, 69),
                RiskBand(RISK_LEVEL_HIGH, 70, 84),
                RiskBand(RISK_LEVEL_CRITICAL, 85, 100),
            )
        )


def test_policy_rejects_incomplete_range_coverage_missing_maximum():
    with pytest.raises(InvalidPolicyBandError):
        _custom_policy(
            risk_bands=(
                RiskBand(RISK_LEVEL_LOW, 0, 29),
                RiskBand(RISK_LEVEL_WATCH, 30, 49),
                RiskBand(RISK_LEVEL_MEDIUM, 50, 69),
                RiskBand(RISK_LEVEL_HIGH, 70, 84),
                RiskBand(RISK_LEVEL_CRITICAL, 85, 99),
            )
        )


def test_policy_rejects_duplicate_band_names():
    with pytest.raises(InvalidPolicyBandError):
        _custom_policy(
            risk_bands=(
                RiskBand(RISK_LEVEL_LOW, 0, 49),
                RiskBand(RISK_LEVEL_LOW, 50, 100),
            )
        )


def test_policy_rejects_empty_band_name():
    with pytest.raises(InvalidPolicyBandError):
        _custom_policy(
            risk_bands=(
                RiskBand("", 0, 49),
                RiskBand(RISK_LEVEL_HIGH, 50, 100),
            )
        )


def test_policy_rejects_empty_bands_tuple():
    with pytest.raises(InvalidPolicyBandError):
        _custom_policy(risk_bands=())


def test_custom_policy_proves_formula_reads_policy_not_hidden_literals():
    policy = _custom_policy(
        permanent_source_adjustment=-5,
        burn_permission_adjustment=-7,
        risk_bands=(
            RiskBand("only_band", 0, 100),
        ),
    )
    result = evaluate_hotspot_risk(
        _input(base_score=50, zone_adjustment=0, confirmed_normal_source_ids=(1,), valid_permission_ids=(2,)),
        policy,
    )
    assert result.final_score == 50 - 5 - 7
    assert result.risk_level == "only_band"
    assert result.policy_version == "test-policy-v1"


# ============================================================================
# Scoring
# ============================================================================


def test_base_score_only():
    result = evaluate_hotspot_risk(_input(base_score=50, zone_adjustment=0), POLICY)
    assert result.evaluation_status == EVALUATION_STATUS_SCORED
    assert result.base_score == 50
    assert result.raw_score == 50
    assert result.final_score == 50


def test_base_plus_zero_zone_adjustment_still_contributes_a_row():
    result = evaluate_hotspot_risk(_input(base_score=50, zone_adjustment=0), POLICY)
    rule_codes = [c.rule_code for c in result.contributions]
    assert rule_codes == [RULE_BASE_AREA_TYPE, RULE_MONITORING_ZONE_ADJUSTMENT]
    assert result.contributions[1].points == 0


def test_positive_zone_adjustment_applied():
    result = evaluate_hotspot_risk(_input(base_score=50, zone_adjustment=20), POLICY)
    assert result.raw_score == 70
    assert result.final_score == 70


def test_confirmed_permanent_source_applies_adjustment_once():
    result = evaluate_hotspot_risk(
        _input(base_score=50, zone_adjustment=0, confirmed_normal_source_ids=(1,)), POLICY
    )
    assert result.raw_score == 20
    assert result.final_score == 20
    source_contribs = [c for c in result.contributions if c.rule_code == RULE_PERMANENT_HEAT_SOURCE_CONTEXT]
    assert len(source_contribs) == 1
    assert source_contribs[0].points == -30


def test_multiple_confirmed_sources_still_apply_only_one_adjustment():
    result = evaluate_hotspot_risk(
        _input(base_score=50, zone_adjustment=0, confirmed_normal_source_ids=(1, 2, 3)), POLICY
    )
    source_contribs = [c for c in result.contributions if c.rule_code == RULE_PERMANENT_HEAT_SOURCE_CONTEXT]
    assert len(source_contribs) == 1
    assert result.raw_score == 20


def test_valid_permission_applies_adjustment_once():
    result = evaluate_hotspot_risk(
        _input(base_score=50, zone_adjustment=0, valid_permission_ids=(1,)), POLICY
    )
    assert result.raw_score == 30
    permit_contribs = [c for c in result.contributions if c.rule_code == RULE_VALID_BURN_PERMISSION_CONTEXT]
    assert len(permit_contribs) == 1
    assert permit_contribs[0].points == -20


def test_multiple_valid_permissions_still_apply_only_one_adjustment():
    result = evaluate_hotspot_risk(
        _input(base_score=50, zone_adjustment=0, valid_permission_ids=(1, 2)), POLICY
    )
    permit_contribs = [c for c in result.contributions if c.rule_code == RULE_VALID_BURN_PERMISSION_CONTEXT]
    assert len(permit_contribs) == 1
    assert result.raw_score == 30


def test_source_and_permission_both_apply_independently():
    result = evaluate_hotspot_risk(
        _input(
            base_score=50,
            zone_adjustment=0,
            confirmed_normal_source_ids=(1,),
            valid_permission_ids=(2,),
        ),
        POLICY,
    )
    assert result.raw_score == 50 - 30 - 20
    assert result.final_score == 0
    rule_codes = [c.rule_code for c in result.contributions]
    assert RULE_PERMANENT_HEAT_SOURCE_CONTEXT in rule_codes
    assert RULE_VALID_BURN_PERMISSION_CONTEXT in rule_codes


def test_clamp_below_zero():
    result = evaluate_hotspot_risk(
        _input(base_score=10, zone_adjustment=0, confirmed_normal_source_ids=(1,), valid_permission_ids=(2,)),
        POLICY,
    )
    assert result.raw_score == -40
    assert result.final_score == 0
    assert result.risk_level == RISK_LEVEL_LOW


def test_clamp_above_one_hundred():
    result = evaluate_hotspot_risk(_input(base_score=90, zone_adjustment=30), POLICY)
    assert result.raw_score == 120
    assert result.final_score == 100
    assert result.risk_level == RISK_LEVEL_CRITICAL


def test_clamp_contribution_exactly_reconciles_raw_to_final():
    result = evaluate_hotspot_risk(_input(base_score=90, zone_adjustment=30), POLICY)
    assert sum(c.points for c in result.contributions) == result.final_score
    clamp_contribs = [c for c in result.contributions if c.rule_code == RULE_SCORE_CLAMP]
    assert len(clamp_contribs) == 1
    assert clamp_contribs[0].points == result.final_score - result.raw_score
    assert clamp_contribs[0].reason_code == REASON_SCORE_CLAMPED_TO_MAXIMUM


def test_clamp_below_zero_contribution_reconciles_and_uses_minimum_reason():
    result = evaluate_hotspot_risk(
        _input(base_score=10, zone_adjustment=0, confirmed_normal_source_ids=(1,), valid_permission_ids=(2,)),
        POLICY,
    )
    assert sum(c.points for c in result.contributions) == result.final_score
    clamp_contribs = [c for c in result.contributions if c.rule_code == RULE_SCORE_CLAMP]
    assert len(clamp_contribs) == 1
    assert clamp_contribs[0].reason_code == REASON_SCORE_CLAMPED_TO_MINIMUM


def test_no_clamp_contribution_when_score_within_range():
    result = evaluate_hotspot_risk(_input(base_score=50, zone_adjustment=0), POLICY)
    assert all(c.rule_code != RULE_SCORE_CLAMP for c in result.contributions)
    assert result.raw_score == result.final_score


def test_contribution_ordering_is_exact_and_deterministic():
    # base 90 + zone 100 - source 30 - permission 20 = 140, still above
    # score_max=100 even after both reductions, so clamping still fires
    # alongside every other contribution -- proving the full ordering.
    result = evaluate_hotspot_risk(
        _input(
            base_score=90,
            zone_adjustment=100,
            confirmed_normal_source_ids=(1,),
            valid_permission_ids=(2,),
        ),
        POLICY,
    )
    assert result.raw_score == 140
    assert result.final_score == 100
    assert [c.rule_code for c in result.contributions] == [
        RULE_BASE_AREA_TYPE,
        RULE_MONITORING_ZONE_ADJUSTMENT,
        RULE_PERMANENT_HEAT_SOURCE_CONTEXT,
        RULE_VALID_BURN_PERMISSION_CONTEXT,
        RULE_SCORE_CLAMP,
    ]


def test_reason_code_ordering_is_exact_and_deterministic():
    result = evaluate_hotspot_risk(
        _input(
            base_score=90,
            zone_adjustment=100,
            confirmed_normal_source_ids=(1,),
            valid_permission_ids=(2,),
        ),
        POLICY,
    )
    assert result.reason_codes == (
        REASON_BASE_AREA_TYPE_SCORE_APPLIED,
        REASON_MONITORING_ZONE_ADJUSTMENT_APPLIED,
        REASON_CONFIRMED_NORMAL_SOURCE_ADJUSTMENT_APPLIED,
        REASON_VALID_BURN_PERMISSION_ADJUSTMENT_APPLIED,
        REASON_SCORE_CLAMPED_TO_MAXIMUM,
    )


def test_repeated_evaluation_produces_equal_output():
    risk_input = _input(base_score=60, zone_adjustment=10, confirmed_normal_source_ids=(1,))
    first = evaluate_hotspot_risk(risk_input, POLICY)
    second = evaluate_hotspot_risk(risk_input, POLICY)
    assert first == second


def test_source_and_permission_ids_preserved_safely():
    risk_input = _input(confirmed_normal_source_ids=(3, 1, 2), valid_permission_ids=(9,))
    result = evaluate_hotspot_risk(risk_input, POLICY)
    assert result.confirmed_normal_source_ids == (3, 1, 2)
    assert result.valid_permission_ids == (9,)


def test_result_contains_no_orm_or_sensitive_fields():
    result = evaluate_hotspot_risk(_input(), POLICY)
    field_names = set(RiskEvaluationResult.__dataclass_fields__)
    disallowed_exact_names = {
        "source_name",
        "responsible_name",
        "contact_phone",
        "raw_payload",
        "geometry_geojson",
        "session",
        "db",
        "raw_exception",
    }
    assert field_names.isdisjoint(disallowed_exact_names)

    # Every actual returned value must be a safe scalar/tuple/None --
    # never an ORM instance or other non-primitive object.
    allowed_value_types = (int, str, bool, type(None), tuple)
    for field_name in field_names:
        value = getattr(result, field_name)
        if isinstance(value, tuple):
            for item in value:
                assert isinstance(item, allowed_value_types) or dataclasses.is_dataclass(item)
        else:
            assert isinstance(value, allowed_value_types)


def test_engine_performs_no_persistence_or_mutation():
    # No db/session-shaped argument exists on evaluate_hotspot_risk at
    # all -- calling it twice with the same input/policy must never
    # change global/module state (proven by test_repeated_evaluation_produces_equal_output),
    # and neither argument type accepts a callable/mutator.
    signature = inspect.signature(evaluate_hotspot_risk)
    assert list(signature.parameters) == ["risk_input", "policy"]


def test_input_object_remains_unchanged_after_evaluation():
    risk_input = _input(base_score=60, zone_adjustment=10, confirmed_normal_source_ids=(1, 2))
    before = (
        risk_input.hotspot_id,
        risk_input.base_score,
        risk_input.matched_zone_id,
        risk_input.zone_adjustment,
        risk_input.confirmed_normal_source_ids,
        risk_input.valid_permission_ids,
        risk_input.configuration_error_codes,
    )
    evaluate_hotspot_risk(risk_input, POLICY)
    after = (
        risk_input.hotspot_id,
        risk_input.base_score,
        risk_input.matched_zone_id,
        risk_input.zone_adjustment,
        risk_input.confirmed_normal_source_ids,
        risk_input.valid_permission_ids,
        risk_input.configuration_error_codes,
    )
    assert before == after


# ============================================================================
# Risk thresholds
# ============================================================================


@pytest.mark.parametrize(
    "score,expected_level",
    [
        (0, RISK_LEVEL_LOW),
        (29, RISK_LEVEL_LOW),
        (30, RISK_LEVEL_WATCH),
        (49, RISK_LEVEL_WATCH),
        (50, RISK_LEVEL_MEDIUM),
        (69, RISK_LEVEL_MEDIUM),
        (70, RISK_LEVEL_HIGH),
        (84, RISK_LEVEL_HIGH),
        (85, RISK_LEVEL_CRITICAL),
        (100, RISK_LEVEL_CRITICAL),
    ],
)
def test_risk_level_thresholds(score, expected_level):
    result = evaluate_hotspot_risk(_input(base_score=score, zone_adjustment=0), POLICY)
    assert result.final_score == score
    assert result.risk_level == expected_level


# ============================================================================
# Never-drop / configuration errors
# ============================================================================


def test_zone_priority_tie_returns_configuration_error_not_exception():
    risk_input = _input(
        base_score=None,
        matched_zone_id=None,
        zone_adjustment=None,
        configuration_error_codes=(CONFIG_ERROR_ZONE_PRIORITY_TIE,),
    )
    result = evaluate_hotspot_risk(risk_input, POLICY)
    assert result.evaluation_status == EVALUATION_STATUS_CONFIGURATION_ERROR
    assert CONFIG_ERROR_ZONE_PRIORITY_TIE in result.reason_codes


def test_missing_base_score_returns_configuration_error():
    risk_input = _input(base_score=None, matched_zone_id=None, zone_adjustment=None)
    result = evaluate_hotspot_risk(risk_input, POLICY)
    assert result.evaluation_status == EVALUATION_STATUS_CONFIGURATION_ERROR
    assert CONFIG_ERROR_BASE_SCORE_UNAVAILABLE in result.reason_codes


def test_missing_zone_adjustment_returns_configuration_error():
    risk_input = _input(base_score=50, matched_zone_id=10, zone_adjustment=None)
    result = evaluate_hotspot_risk(risk_input, POLICY)
    assert result.evaluation_status == EVALUATION_STATUS_CONFIGURATION_ERROR
    assert CONFIG_ERROR_ZONE_ADJUSTMENT_UNAVAILABLE in result.reason_codes


def test_configuration_error_result_has_no_numeric_score_or_level():
    risk_input = _input(base_score=None, matched_zone_id=None, zone_adjustment=None)
    result = evaluate_hotspot_risk(risk_input, POLICY)
    assert result.base_score is None
    assert result.raw_score is None
    assert result.final_score is None
    assert result.risk_level is None
    assert result.contributions == ()


def test_configuration_error_result_requires_full_evaluation_true():
    risk_input = _input(base_score=None, matched_zone_id=None, zone_adjustment=None)
    result = evaluate_hotspot_risk(risk_input, POLICY)
    assert result.requires_full_evaluation is True


def test_source_or_permission_context_does_not_rescue_configuration_error():
    risk_input = _input(
        base_score=50,
        matched_zone_id=10,
        zone_adjustment=None,
        confirmed_normal_source_ids=(1,),
        valid_permission_ids=(2,),
    )
    result = evaluate_hotspot_risk(risk_input, POLICY)
    assert result.evaluation_status == EVALUATION_STATUS_CONFIGURATION_ERROR
    assert result.final_score is None
    # Facts are still preserved even though no adjustment was computed.
    assert result.confirmed_normal_source_ids == (1,)
    assert result.valid_permission_ids == (2,)


def test_unknown_configuration_error_code_not_leaked_into_result():
    risk_input = _input(
        base_score=None,
        matched_zone_id=None,
        zone_adjustment=None,
        configuration_error_codes=("some_never_approved_raw_string",),
    )
    result = evaluate_hotspot_risk(risk_input, POLICY)
    assert "some_never_approved_raw_string" not in result.reason_codes
    assert REASON_CONFIGURATION_ERROR_UNSPECIFIED in result.reason_codes


def test_unknown_configuration_error_code_not_leaked_into_exception_text():
    with pytest.raises(InvalidConfigurationErrorCodeError) as exc_info:
        _input(configuration_error_codes=(123,))  # type: ignore[arg-type]
    assert "123" not in str(exc_info.value)


@pytest.mark.parametrize("bad_value", [True, False, 0, -1, -100])
def test_bool_zero_negative_hotspot_id_rejected(bad_value):
    with pytest.raises(InvalidHotspotIdError) as exc_info:
        _input(hotspot_id=bad_value)
    assert str(bad_value) not in str(exc_info.value)


@pytest.mark.parametrize("bad_value", [True, False, 0, -1])
def test_bool_zero_negative_matched_zone_id_rejected(bad_value):
    with pytest.raises(InvalidMatchedZoneIdError) as exc_info:
        _input(matched_zone_id=bad_value, base_score=None, zone_adjustment=None)
    assert str(bad_value) not in str(exc_info.value)


@pytest.mark.parametrize("bad_value", [True, False, 0, -1])
def test_bool_zero_negative_source_id_rejected(bad_value):
    with pytest.raises(InvalidContextIdError) as exc_info:
        _input(confirmed_normal_source_ids=(bad_value,))
    assert str(bad_value) not in str(exc_info.value)


@pytest.mark.parametrize("bad_value", [True, False, 0, -1])
def test_bool_zero_negative_permission_id_rejected(bad_value):
    with pytest.raises(InvalidContextIdError) as exc_info:
        _input(valid_permission_ids=(bad_value,))
    assert str(bad_value) not in str(exc_info.value)


def test_duplicate_source_ids_cannot_multiply_adjustment():
    result = evaluate_hotspot_risk(
        _input(base_score=50, zone_adjustment=0, confirmed_normal_source_ids=(1, 1, 1, 1)), POLICY
    )
    source_contribs = [c for c in result.contributions if c.rule_code == RULE_PERMANENT_HEAT_SOURCE_CONTEXT]
    assert len(source_contribs) == 1
    assert result.raw_score == 20


def test_duplicate_permission_ids_cannot_multiply_adjustment():
    result = evaluate_hotspot_risk(
        _input(base_score=50, zone_adjustment=0, valid_permission_ids=(7, 7)), POLICY
    )
    permit_contribs = [c for c in result.contributions if c.rule_code == RULE_VALID_BURN_PERMISSION_CONTEXT]
    assert len(permit_contribs) == 1
    assert result.raw_score == 30


def test_base_score_without_matched_zone_is_rejected():
    with pytest.raises(InconsistentRiskEvaluationInputError):
        _input(base_score=50, matched_zone_id=None, zone_adjustment=None)


def test_zone_adjustment_without_matched_zone_is_rejected():
    with pytest.raises(InconsistentRiskEvaluationInputError):
        _input(base_score=None, matched_zone_id=None, zone_adjustment=5)


def test_bool_base_score_rejected():
    with pytest.raises(InvalidScoreValueError):
        _input(base_score=True)


def test_bool_zone_adjustment_rejected():
    with pytest.raises(InvalidScoreValueError):
        _input(zone_adjustment=True)


def test_non_tuple_source_ids_rejected():
    with pytest.raises(InvalidContextIdError):
        _input(confirmed_normal_source_ids=[1, 2])  # type: ignore[arg-type]


def test_non_tuple_configuration_error_codes_rejected():
    with pytest.raises(InvalidConfigurationErrorCodeError):
        _input(configuration_error_codes=["zone_priority_tie"])  # type: ignore[arg-type]


def test_allowed_configuration_error_codes_include_the_minimum_set():
    assert set(ALLOWED_CONFIGURATION_ERROR_CODES) >= {
        CONFIG_ERROR_ZONE_PRIORITY_TIE,
        CONFIG_ERROR_BASE_SCORE_UNAVAILABLE,
        CONFIG_ERROR_ZONE_ADJUSTMENT_UNAVAILABLE,
    }


def test_no_frp_or_confidence_or_brightness_or_day_night_field_in_input_contract():
    field_names = set(HotspotRiskEvaluationInput.__dataclass_fields__)
    forbidden = {
        "frp",
        "confidence_raw",
        "confidence_normalized",
        "brightness_primary",
        "brightness_secondary",
        "day_night",
        "scan",
        "track",
        "provider",
        "satellite",
        "instrument",
        "source_dataset",
    }
    assert field_names.isdisjoint(forbidden)


def test_all_result_dataclasses_are_frozen():
    for cls in (RiskScoringPolicy, RiskBand, HotspotRiskEvaluationInput, RuleContribution, RiskEvaluationResult):
        assert cls.__dataclass_params__.frozen is True


def test_requires_full_evaluation_true_on_scored_path():
    result = evaluate_hotspot_risk(_input(base_score=50, zone_adjustment=0), POLICY)
    assert result.evaluation_status == EVALUATION_STATUS_SCORED
    assert result.requires_full_evaluation is True


def test_requires_full_evaluation_true_on_configuration_error_path():
    risk_input = _input(base_score=None, matched_zone_id=None, zone_adjustment=None)
    result = evaluate_hotspot_risk(risk_input, POLICY)
    assert result.evaluation_status == EVALUATION_STATUS_CONFIGURATION_ERROR
    assert result.requires_full_evaluation is True


# ============================================================================
# Static source-scan checks (mirrors
# test_zone_classification_service.py's own convention exactly)
# ============================================================================

_ENGINE_SOURCE_PATH = (
    Path(__file__).resolve().parent.parent / "app" / "rules" / "risk_rule_engine.py"
)
_ENGINE_SOURCE = _ENGINE_SOURCE_PATH.read_text(encoding="utf-8")


def test_no_broad_except_exception_in_engine_source():
    tree = ast.parse(_ENGINE_SOURCE)
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler):
            assert not (
                isinstance(node.type, ast.Name) and node.type.id == "Exception"
            ), "risk_rule_engine.py must never catch a broad Exception"


def test_engine_source_has_no_import_statements_beyond_dataclasses():
    # Stronger than a raw substring scan (which would false-positive on
    # this module's own docstring prose explaining what it does NOT
    # import) -- this walks the actual AST and asserts the complete set
    # of real import statements is exactly {"dataclasses"}, proving no
    # database/ORM/API/network import of any kind exists in the code
    # itself.
    tree = ast.parse(_ENGINE_SOURCE)
    imported_modules = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_modules.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            imported_modules.add(node.module)
    assert imported_modules == {"dataclasses"}


# ============================================================================
# Strict adversarial review (Phase 3A review pass) -- every test below
# formalizes a defect-hunting probe run interactively during the review;
# none of them found a production defect, so risk_rule_engine.py is
# unchanged by this review. These tests exist to make every probed
# invariant a permanent, enforced regression instead of a one-off manual
# check.
# ============================================================================


# ---- C: runtime frozen/immutability proof for every dataclass, not just
# a static __dataclass_params__.frozen inspection -----------------------


def test_hotspot_risk_evaluation_input_raises_on_runtime_mutation():
    risk_input = _input()
    with pytest.raises(dataclasses.FrozenInstanceError):
        risk_input.hotspot_id = 999  # type: ignore[misc]


def test_rule_contribution_raises_on_runtime_mutation():
    contribution = RuleContribution(RULE_BASE_AREA_TYPE, 1, REASON_BASE_AREA_TYPE_SCORE_APPLIED)
    with pytest.raises(dataclasses.FrozenInstanceError):
        contribution.points = 999  # type: ignore[misc]


def test_risk_evaluation_result_raises_on_runtime_mutation():
    result = evaluate_hotspot_risk(_input(base_score=50, zone_adjustment=0), POLICY)
    with pytest.raises(dataclasses.FrozenInstanceError):
        result.final_score = 0  # type: ignore[misc]


def test_policy_raises_on_runtime_mutation():
    with pytest.raises(dataclasses.FrozenInstanceError):
        POLICY.score_min = 5  # type: ignore[misc]


def test_risk_band_raises_on_runtime_mutation():
    band = RiskBand(RISK_LEVEL_LOW, 0, 29)
    with pytest.raises(dataclasses.FrozenInstanceError):
        band.min_score = 1  # type: ignore[misc]


# ---- C: bands must be supplied already sorted -- no silent normalization ----


def test_scrambled_band_order_is_rejected_not_silently_sorted():
    with pytest.raises(InvalidPolicyBandError):
        _custom_policy(
            risk_bands=(
                RiskBand(RISK_LEVEL_WATCH, 30, 49),
                RiskBand(RISK_LEVEL_LOW, 0, 29),
                RiskBand(RISK_LEVEL_MEDIUM, 50, 69),
                RiskBand(RISK_LEVEL_HIGH, 70, 84),
                RiskBand(RISK_LEVEL_CRITICAL, 85, 100),
            )
        )


def test_single_band_extending_below_score_min_is_rejected():
    with pytest.raises(InvalidPolicyBandError):
        _custom_policy(score_min=0, score_max=100, risk_bands=(RiskBand("only", -10, 100),))


def test_single_band_extending_above_score_max_is_rejected():
    with pytest.raises(InvalidPolicyBandError):
        _custom_policy(score_min=0, score_max=100, risk_bands=(RiskBand("only", 0, 110),))


# ---- D: input-contract adversarial type rejection --------------------------


@pytest.mark.parametrize("bad_hotspot_id", [1.0, "1", None, 1 + 2j])
def test_hotspot_id_rejects_non_integer_types(bad_hotspot_id):
    with pytest.raises(InvalidHotspotIdError):
        _input(hotspot_id=bad_hotspot_id)


@pytest.mark.parametrize("bad_zone_id", [1.0, "1", 1 + 2j])
def test_matched_zone_id_rejects_non_integer_types(bad_zone_id):
    with pytest.raises(InvalidMatchedZoneIdError):
        _input(matched_zone_id=bad_zone_id, base_score=None, zone_adjustment=None)


@pytest.mark.parametrize("bad_score", [50.0, "50", 1 + 2j])
def test_base_score_rejects_non_integer_types(bad_score):
    with pytest.raises(InvalidScoreValueError):
        _input(base_score=bad_score)


@pytest.mark.parametrize("bad_adjustment", [1.5, "1", 1 + 2j])
def test_zone_adjustment_rejects_non_integer_types(bad_adjustment):
    with pytest.raises(InvalidScoreValueError):
        _input(zone_adjustment=bad_adjustment)


@pytest.mark.parametrize("bad_id", [None, 1.5, "1", {"a": 1}, object()])
def test_source_id_entries_reject_non_integer_types(bad_id):
    with pytest.raises(InvalidContextIdError):
        _input(confirmed_normal_source_ids=(bad_id,))


@pytest.mark.parametrize("bad_id", [None, 1.5, "1", {"a": 1}, object()])
def test_permission_id_entries_reject_non_integer_types(bad_id):
    with pytest.raises(InvalidContextIdError):
        _input(valid_permission_ids=(bad_id,))


@pytest.mark.parametrize("container", [[1, 2], {1, 2}, {1: 2}])
def test_source_ids_reject_non_tuple_containers(container):
    with pytest.raises(InvalidContextIdError):
        _input(confirmed_normal_source_ids=container)


@pytest.mark.parametrize("container", [[1, 2], {1, 2}, {1: 2}])
def test_permission_ids_reject_non_tuple_containers(container):
    with pytest.raises(InvalidContextIdError):
        _input(valid_permission_ids=container)


@pytest.mark.parametrize(
    "container",
    [["zone_priority_tie"], {"zone_priority_tie"}, {"zone_priority_tie": True}],
)
def test_configuration_error_codes_reject_non_tuple_containers(container):
    with pytest.raises(InvalidConfigurationErrorCodeError):
        _input(configuration_error_codes=container)


def test_unsorted_and_duplicate_ids_are_accepted_and_preserved_verbatim():
    # No ordering or uniqueness requirement exists for these ID tuples --
    # only that a duplicate cannot multiply an adjustment (already
    # covered separately). Preserving caller order/duplicates verbatim
    # is itself the correct, safe behavior.
    risk_input = _input(confirmed_normal_source_ids=(5, 1, 5, 3), valid_permission_ids=(9, 2, 9))
    result = evaluate_hotspot_risk(risk_input, POLICY)
    assert result.confirmed_normal_source_ids == (5, 1, 5, 3)
    assert result.valid_permission_ids == (9, 2, 9)


def test_duplicate_configuration_error_codes_collapse_to_one_reason():
    risk_input = _input(
        base_score=None,
        matched_zone_id=None,
        zone_adjustment=None,
        configuration_error_codes=(
            CONFIG_ERROR_ZONE_PRIORITY_TIE,
            CONFIG_ERROR_ZONE_PRIORITY_TIE,
            CONFIG_ERROR_ZONE_PRIORITY_TIE,
        ),
    )
    result = evaluate_hotspot_risk(risk_input, POLICY)
    assert result.reason_codes.count(CONFIG_ERROR_ZONE_PRIORITY_TIE) == 1


# ---- E: cross-field consistency -- no contradictory state may ever
# produce a normal scored result ---------------------------------------


def test_matched_zone_none_with_base_score_present_is_rejected_at_construction():
    with pytest.raises(InconsistentRiskEvaluationInputError):
        _input(base_score=50, matched_zone_id=None, zone_adjustment=None)


def test_matched_zone_present_but_base_score_none_is_configuration_error():
    result = evaluate_hotspot_risk(
        _input(base_score=None, matched_zone_id=10, zone_adjustment=5), POLICY
    )
    assert result.evaluation_status == EVALUATION_STATUS_CONFIGURATION_ERROR
    assert result.final_score is None


def test_matched_zone_present_but_zone_adjustment_none_is_configuration_error():
    result = evaluate_hotspot_risk(
        _input(base_score=50, matched_zone_id=10, zone_adjustment=None), POLICY
    )
    assert result.evaluation_status == EVALUATION_STATUS_CONFIGURATION_ERROR
    assert result.final_score is None


def test_out_of_range_base_score_is_safely_clamped_never_crashes():
    # base_score is trusted, already-resolved caller data (see
    # docs/risk-scoring.md) -- Phase 3A does not re-validate the
    # area_type.default_risk_score [0, 100] DB-level CHECK constraint,
    # since that belongs to a different, separately-tested layer. Any
    # out-of-range value is still handled safely: it is never silently
    # treated as in-range, and the final clamp step (with its own
    # transparent score_clamp reason code) absorbs it exactly the same
    # way it absorbs an in-range raw_score that overflows after
    # adjustments.
    result = evaluate_hotspot_risk(
        _input(base_score=10_000, matched_zone_id=1, zone_adjustment=0), POLICY
    )
    assert result.evaluation_status == EVALUATION_STATUS_SCORED
    assert result.final_score == 100
    assert REASON_SCORE_CLAMPED_TO_MAXIMUM in result.reason_codes


def test_out_of_range_zone_adjustment_is_safely_clamped_never_crashes():
    # monitoring_zone.risk_score_adjustment's own DB-level CHECK
    # constraint bounds it to [-100, 100] (app/core/constants.py
    # ZONE_RISK_SCORE_ADJUSTMENT_MIN/MAX) -- note this is a signed
    # -100..100 range, not 0..100. Phase 3A does not re-enforce that
    # model-level bound either; the same safe clamp behavior applies.
    result = evaluate_hotspot_risk(
        _input(base_score=50, matched_zone_id=1, zone_adjustment=-10_000), POLICY
    )
    assert result.evaluation_status == EVALUATION_STATUS_SCORED
    assert result.final_score == 0
    assert REASON_SCORE_CLAMPED_TO_MINIMUM in result.reason_codes


def test_negative_zone_adjustment_is_a_legitimate_score_reduction():
    # A firebreak-style zone with a negative risk_score_adjustment is an
    # explicitly approved, normal case (README.md section 23) -- it must
    # never be rejected or treated as an error.
    result = evaluate_hotspot_risk(
        _input(base_score=50, matched_zone_id=1, zone_adjustment=-10), POLICY
    )
    assert result.evaluation_status == EVALUATION_STATUS_SCORED
    assert result.final_score == 40


def test_configuration_error_codes_override_fully_populated_scores():
    risk_input = _input(
        base_score=50,
        matched_zone_id=10,
        zone_adjustment=0,
        configuration_error_codes=(CONFIG_ERROR_ZONE_PRIORITY_TIE,),
    )
    result = evaluate_hotspot_risk(risk_input, POLICY)
    assert result.evaluation_status == EVALUATION_STATUS_CONFIGURATION_ERROR
    assert result.final_score is None
    assert result.raw_score is None


def test_zone_priority_tie_with_matched_zone_id_present_never_scores():
    # A caller could (incorrectly) attach a "guessed" zone_id alongside
    # a reported tie -- base_score/zone_adjustment must still be None
    # per the InconsistentRiskEvaluationInputError invariant, and the
    # explicit tie code must still force configuration_error.
    risk_input = _input(
        base_score=None,
        matched_zone_id=7,
        zone_adjustment=None,
        configuration_error_codes=(CONFIG_ERROR_ZONE_PRIORITY_TIE,),
    )
    result = evaluate_hotspot_risk(risk_input, POLICY)
    assert result.evaluation_status == EVALUATION_STATUS_CONFIGURATION_ERROR
    assert result.matched_zone_id == 7
    assert result.final_score is None


def test_base_score_unavailable_code_with_base_score_populated_never_leaks_value():
    risk_input = _input(
        base_score=50,
        matched_zone_id=10,
        zone_adjustment=0,
        configuration_error_codes=(CONFIG_ERROR_BASE_SCORE_UNAVAILABLE,),
    )
    result = evaluate_hotspot_risk(risk_input, POLICY)
    assert result.evaluation_status == EVALUATION_STATUS_CONFIGURATION_ERROR
    assert result.base_score is None


def test_zone_adjustment_unavailable_code_with_zone_adjustment_populated_never_scores():
    risk_input = _input(
        base_score=50,
        matched_zone_id=10,
        zone_adjustment=0,
        configuration_error_codes=(CONFIG_ERROR_ZONE_ADJUSTMENT_UNAVAILABLE,),
    )
    result = evaluate_hotspot_risk(risk_input, POLICY)
    assert result.evaluation_status == EVALUATION_STATUS_CONFIGURATION_ERROR
    assert result.final_score is None


def test_multiple_distinct_configuration_error_codes_are_all_preserved():
    risk_input = _input(
        base_score=None,
        matched_zone_id=None,
        zone_adjustment=None,
        configuration_error_codes=(CONFIG_ERROR_ZONE_PRIORITY_TIE, CONFIG_ERROR_BASE_SCORE_UNAVAILABLE),
    )
    result = evaluate_hotspot_risk(risk_input, POLICY)
    assert CONFIG_ERROR_ZONE_PRIORITY_TIE in result.reason_codes
    assert CONFIG_ERROR_BASE_SCORE_UNAVAILABLE in result.reason_codes


def test_no_matched_zone_and_no_explicit_code_still_reports_configuration_error():
    risk_input = _input(base_score=None, matched_zone_id=None, zone_adjustment=None)
    result = evaluate_hotspot_risk(risk_input, POLICY)
    assert result.evaluation_status == EVALUATION_STATUS_CONFIGURATION_ERROR
    assert CONFIG_ERROR_BASE_SCORE_UNAVAILABLE in result.reason_codes


# ---- F: very large integers / strict int typing -----------------------


def test_very_large_positive_integers_do_not_crash_and_clamp_correctly():
    result = evaluate_hotspot_risk(
        _input(base_score=10**30, matched_zone_id=1, zone_adjustment=10**30), POLICY
    )
    assert result.evaluation_status == EVALUATION_STATUS_SCORED
    assert result.final_score == 100
    assert result.risk_level == RISK_LEVEL_CRITICAL


def test_very_large_negative_integers_do_not_crash_and_clamp_correctly():
    result = evaluate_hotspot_risk(
        _input(base_score=-(10**30), matched_zone_id=1, zone_adjustment=-(10**30)), POLICY
    )
    assert result.evaluation_status == EVALUATION_STATUS_SCORED
    assert result.final_score == 0
    assert result.risk_level == RISK_LEVEL_LOW


def test_result_numeric_fields_are_strictly_int_never_float():
    result = evaluate_hotspot_risk(_input(base_score=50, zone_adjustment=7), POLICY)
    assert type(result.final_score) is int
    assert type(result.raw_score) is int
    assert type(result.base_score) is int
    for contribution in result.contributions:
        assert type(contribution.points) is int


# ---- H: recursive primitive-only result proof --------------------------

_SAFE_LEAF_TYPES = (int, str, bool, type(None))


def _assert_only_safe_primitives(value, *, path="result"):
    """Recursively asserts `value` is built entirely from safe leaves
    (int/str/bool/None), tuples, or the two known-safe Phase 3A result
    dataclasses (RuleContribution/RiskEvaluationResult) -- never a
    list, set, dict, or any other object (ORM instance included)."""
    if isinstance(value, _SAFE_LEAF_TYPES):
        return
    if isinstance(value, tuple):
        for index, item in enumerate(value):
            _assert_only_safe_primitives(item, path=f"{path}[{index}]")
        return
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        assert dataclasses.fields(value), f"unexpected empty dataclass at {path}"
        for field_def in dataclasses.fields(value):
            _assert_only_safe_primitives(getattr(value, field_def.name), path=f"{path}.{field_def.name}")
        return
    raise AssertionError(f"unsafe, non-primitive value at {path}: {type(value)!r}")


def test_recursive_primitive_only_result_scored_path():
    result = evaluate_hotspot_risk(
        _input(
            base_score=90,
            zone_adjustment=100,
            confirmed_normal_source_ids=(1, 2),
            valid_permission_ids=(3,),
        ),
        POLICY,
    )
    _assert_only_safe_primitives(result)


def test_recursive_primitive_only_result_configuration_error_path():
    result = evaluate_hotspot_risk(
        _input(base_score=None, matched_zone_id=None, zone_adjustment=None), POLICY
    )
    _assert_only_safe_primitives(result)


def test_no_mutable_nested_containers_reachable_from_result():
    result = evaluate_hotspot_risk(
        _input(confirmed_normal_source_ids=(1,), valid_permission_ids=(2,)), POLICY
    )
    for field_def in dataclasses.fields(result):
        value = getattr(result, field_def.name)
        assert not isinstance(value, (list, set, dict))
        if isinstance(value, tuple):
            for item in value:
                assert not isinstance(item, (list, set, dict))


# ---- F: exact contribution reconciliation, generalized -----------------


@pytest.mark.parametrize(
    "base_score,zone_adjustment,sources,permissions",
    [
        (50, 0, (), ()),
        (0, 0, (), ()),
        (100, 0, (), ()),
        (50, 20, (1,), ()),
        (50, -20, (), (1,)),
        (50, 0, (1, 2, 3), (4, 5)),
        (90, 100, (1,), (2,)),
        (10, 0, (1,), (2,)),
    ],
)
def test_contribution_sum_always_equals_final_score(base_score, zone_adjustment, sources, permissions):
    risk_input = _input(
        base_score=base_score,
        zone_adjustment=zone_adjustment,
        confirmed_normal_source_ids=sources,
        valid_permission_ids=permissions,
    )
    result = evaluate_hotspot_risk(risk_input, POLICY)
    assert sum(c.points for c in result.contributions) == result.final_score
