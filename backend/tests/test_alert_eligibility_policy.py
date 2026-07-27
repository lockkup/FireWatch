from app.services.alert_eligibility_policy import (
    ALERT_ELIGIBILITY_POLICY_VERSION,
    RiskEvaluationEligibilityInput,
    evaluate_alert_eligibility,
)

# ---- Pure policy tests only: no database, no ORM, no network anywhere
# in this file -- evaluate_alert_eligibility() is a plain function of
# its RiskEvaluationEligibilityInput argument.


def test_policy_version_is_exact_immutable_string():
    assert ALERT_ELIGIBILITY_POLICY_VERSION == "phase3c-v1"


def test_high_risk_level_creates_high_severity_alert():
    result = evaluate_alert_eligibility(
        RiskEvaluationEligibilityInput(evaluation_status="scored", risk_level="high", final_score=70)
    )
    assert result.outcome == "eligible"
    assert result.severity == "high"
    assert result.policy_version == "phase3c-v1"


def test_critical_risk_level_creates_critical_severity_alert():
    result = evaluate_alert_eligibility(
        RiskEvaluationEligibilityInput(
            evaluation_status="scored", risk_level="critical", final_score=95
        )
    )
    assert result.outcome == "eligible"
    assert result.severity == "critical"


def test_low_risk_level_is_not_eligible():
    result = evaluate_alert_eligibility(
        RiskEvaluationEligibilityInput(evaluation_status="scored", risk_level="low", final_score=5)
    )
    assert result.outcome == "not_eligible"
    assert result.severity is None


def test_watch_risk_level_is_not_eligible():
    result = evaluate_alert_eligibility(
        RiskEvaluationEligibilityInput(evaluation_status="scored", risk_level="watch", final_score=20)
    )
    assert result.outcome == "not_eligible"
    assert result.severity is None


def test_medium_risk_level_is_not_eligible():
    result = evaluate_alert_eligibility(
        RiskEvaluationEligibilityInput(
            evaluation_status="scored", risk_level="medium", final_score=45
        )
    )
    assert result.outcome == "not_eligible"
    assert result.severity is None


def test_outside_monitoring_scope_status_is_not_eligible():
    result = evaluate_alert_eligibility(
        RiskEvaluationEligibilityInput(
            evaluation_status="outside_monitoring_scope", risk_level=None, final_score=None
        )
    )
    assert result.outcome == "not_eligible"
    assert result.severity is None


def test_configuration_error_status_is_not_eligible():
    result = evaluate_alert_eligibility(
        RiskEvaluationEligibilityInput(
            evaluation_status="configuration_error", risk_level=None, final_score=None
        )
    )
    assert result.outcome == "not_eligible"
    assert result.severity is None


def test_scored_status_missing_final_score_is_not_eligible():
    # Defensive only -- ck_hotspot_risk_evaluation_status_field_consistency
    # guarantees this never happens for a real "scored" row, but this
    # policy must never trust that invariant silently.
    result = evaluate_alert_eligibility(
        RiskEvaluationEligibilityInput(evaluation_status="scored", risk_level="high", final_score=None)
    )
    assert result.outcome == "not_eligible"


def test_scored_status_missing_risk_level_is_not_eligible():
    result = evaluate_alert_eligibility(
        RiskEvaluationEligibilityInput(evaluation_status="scored", risk_level=None, final_score=80)
    )
    assert result.outcome == "not_eligible"


def test_unknown_future_risk_level_is_not_eligible():
    # No FRP, confidence, brightness, satellite, provider, time-of-day,
    # or hotspot-count threshold is ever invented here -- an unrecognized
    # risk_level simply falls through to not_eligible.
    result = evaluate_alert_eligibility(
        RiskEvaluationEligibilityInput(
            evaluation_status="scored", risk_level="extreme", final_score=99
        )
    )
    assert result.outcome == "not_eligible"


def test_determinism_same_input_same_output():
    input_value = RiskEvaluationEligibilityInput(
        evaluation_status="scored", risk_level="critical", final_score=90
    )
    first = evaluate_alert_eligibility(input_value)
    second = evaluate_alert_eligibility(input_value)
    assert first == second


def test_module_has_no_database_or_network_dependency():
    from pathlib import Path

    source = (
        Path(__file__).resolve().parent.parent
        / "app"
        / "services"
        / "alert_eligibility_policy.py"
    ).read_text(encoding="utf-8")
    import_lines = "\n".join(
        line for line in source.splitlines() if line.strip().startswith(("import ", "from "))
    ).lower()
    forbidden = ("sqlalchemy", "requests", "httpx", "socket")
    for token in forbidden:
        assert token not in import_lines
