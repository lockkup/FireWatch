from pathlib import Path

# Source-text inspection only, deliberately -- mirrors
# tests/test_create_admin_script.py's established convention exactly.
# The seed script must not be executed as part of this task (it would
# register/activate a real risk_scoring_policy row against whatever
# DATABASE_URL is configured) -- these tests never import or run
# scripts/seed_risk_scoring_policy.py, only read it (and a few other
# files, to prove it is never referenced elsewhere) as text.
SCRIPT_PATH = (
    Path(__file__).resolve().parent.parent.parent / "scripts" / "seed_risk_scoring_policy.py"
)
REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def _read_script_source() -> str:
    return SCRIPT_PATH.read_text(encoding="utf-8")


def _function_body(source: str, function_name: str) -> str:
    start = source.index(f"def {function_name}(")
    rest = source[start:]
    next_def = rest.find("\ndef ", 1)
    return rest if next_def == -1 else rest[:next_def]


def test_script_file_exists_at_repository_root():
    assert SCRIPT_PATH.is_file()
    assert SCRIPT_PATH.parent.name == "scripts"


# ---- 53. uses the phase3a-v1 builder ---------------------------------------


def test_script_uses_phase3a_v1_builder():
    source = _read_script_source()
    assert "from app.rules.risk_rule_engine import build_phase3a_v1_policy" in source
    body = _function_body(source, "seed_risk_scoring_policy")
    assert "policy = build_phase3a_v1_policy()" in body


# ---- 54. uses the database-safety guard, before touching the database -----


def test_script_calls_assert_firewatch_database_before_any_session():
    source = _read_script_source()
    assert "from app.core.database import" in source
    assert "assert_firewatch_database" in source
    body = _function_body(source, "seed_risk_scoring_policy")
    guard_index = body.index("assert_firewatch_database()")
    session_index = body.index("get_session_factory()")
    assert guard_index < session_index


def test_script_uses_get_session_factory_not_a_hardcoded_engine():
    source = _read_script_source()
    assert "get_session_factory" in source
    assert "create_engine" not in source


# ---- 55/57. registers unconditionally, then activates when nothing is active ----


def test_script_registers_before_checking_active_state():
    body = _function_body(_read_script_source(), "seed_risk_scoring_policy")
    register_index = body.index("service.register_policy(policy)")
    active_check_index = body.index("repository.get_active()")
    assert register_index < active_check_index


def test_script_activates_when_nothing_is_active():
    body = _function_body(_read_script_source(), "seed_risk_scoring_policy")
    # The "nothing active yet" path is reached only after both
    # conflict-branches (different active policy; already active) have
    # already returned -- so by the time service.activate_policy(...) is
    # called unconditionally in the remaining code path, active is
    # guaranteed to be None.
    assert "if active is not None and active.policy_id != record.policy_id:" in body
    assert "if active is not None and active.policy_id == record.policy_id:" in body
    activate_call_index = body.index("service.activate_policy(record.policy_id)")
    second_branch_index = body.index("if active is not None and active.policy_id == record.policy_id:")
    assert second_branch_index < activate_call_index
    assert "registered and activated" in body


# ---- 56. already-active phase3a-v1 is a no-op success ----------------------


def test_script_already_active_branch_is_success_noop():
    body = _function_body(_read_script_source(), "seed_risk_scoring_policy")
    branch_start = body.index("if active is not None and active.policy_id == record.policy_id:")
    branch_end = body.index("\n\n", branch_start)
    branch_text = body[branch_start:branch_end]
    assert "already active; nothing to do" in branch_text
    assert "return _EXIT_SUCCESS" in branch_text
    assert "service.activate_policy(" not in branch_text
    assert "register_policy(" not in branch_text


# ---- 58. a different active policy is never switched -----------------------


def test_script_different_active_policy_never_switches():
    body = _function_body(_read_script_source(), "seed_risk_scoring_policy")
    branch_start = body.index("if active is not None and active.policy_id != record.policy_id:")
    branch_end = body.index("\n\n", branch_start)
    branch_text = body[branch_start:branch_end]
    assert "already active; refusing to" in branch_text
    assert "deactivate it or activate phase3a-v1 automatically" in branch_text
    assert "return _EXIT_CONFIGURATION_CONFLICT" in branch_text
    assert "activate_policy(" not in branch_text
    assert "set_active(" not in branch_text


# ---- 59. a conflicting stored phase3a-v1 never overwrites ------------------


def test_script_version_conflict_stops_before_activation_logic():
    body = _function_body(_read_script_source(), "seed_risk_scoring_policy")
    except_index = body.index("except PolicyVersionConflictError:")
    return_index = body.index("return _EXIT_CONFIGURATION_CONFLICT", except_index)
    active_check_index = body.index("repository.get_active()")
    assert except_index < return_index < active_check_index
    assert "refusing to overwrite" in body


def test_script_never_calls_a_general_purpose_update_on_policy_values():
    source = _read_script_source()
    assert "apply_changes" not in source
    assert ".score_min =" not in source
    assert ".score_max =" not in source


# ---- 60/61. deterministic exit codes ---------------------------------------


def test_script_defines_exactly_three_exit_code_constants():
    source = _read_script_source()
    assert "_EXIT_SUCCESS = 0" in source
    assert "_EXIT_OPERATIONAL_FAILURE = 1" in source
    assert "_EXIT_CONFIGURATION_CONFLICT = 2" in source


def _next_return_statement(body: str, after_index: int) -> str:
    return_index = body.index("return _EXIT_", after_index)
    line_end = body.index("\n", return_index)
    return body[return_index:line_end]


def test_script_persistence_errors_map_to_operational_failure_exit_code():
    body = _function_body(_read_script_source(), "seed_risk_scoring_policy")
    persistence_except_positions = [
        i
        for i in range(len(body))
        if body.startswith("except RiskScoringPolicyPersistenceError:", i)
    ]
    assert len(persistence_except_positions) == 2
    for start in persistence_except_positions:
        assert "_EXIT_OPERATIONAL_FAILURE" in _next_return_statement(body, start)


def test_script_configuration_conflicts_map_to_configuration_conflict_exit_code():
    body = _function_body(_read_script_source(), "seed_risk_scoring_policy")
    assert "except UnsafeDatabaseTargetError" in _read_script_source()
    assert "except PolicyVersionConflictError:" in body
    assert "except RiskPolicyActivationConflictError:" in body
    # Each of these three conflict branches must resolve to exit code 2.
    for marker in (
        "except UnsafeDatabaseTargetError as exc:",
        "except PolicyVersionConflictError:",
        "except RiskPolicyActivationConflictError:",
    ):
        start = body.index(marker)
        assert "_EXIT_CONFIGURATION_CONFLICT" in _next_return_statement(body, start)


def test_script_unexpected_exception_maps_to_operational_failure():
    body = _function_body(_read_script_source(), "seed_risk_scoring_policy")
    assert "except Exception as exc:" in body
    start = body.index("except Exception as exc:")
    assert "_EXIT_OPERATIONAL_FAILURE" in _next_return_statement(body, start)


# ---- 62. no credential/DB URL/raw exception output --------------------------


def test_script_never_prints_str_of_the_generic_exception():
    body = _function_body(_read_script_source(), "seed_risk_scoring_policy")
    start = body.index("except Exception as exc:")
    end = body.index("\n\n", start)
    segment_lines = body[start:end].splitlines()
    code_lines = [line for line in segment_lines if not line.strip().startswith("#")]
    code_only = "\n".join(code_lines)
    assert "str(exc)" not in code_only
    assert "type(exc).__name__" in code_only


def test_script_never_references_database_url_password_or_env_directly():
    source = _read_script_source()
    forbidden = ("DATABASE_URL", "password", "PASSWORD", ".env", "getenv", "os.environ")
    for line in source.splitlines():
        stripped = line.strip()
        if stripped.startswith("print("):
            for forbidden_token in forbidden:
                assert forbidden_token not in stripped


def test_script_docstring_documents_what_is_never_printed():
    source = _read_script_source()
    assert "never prints DATABASE_URL" in source


# ---- 63. no import-time execution -------------------------------------------


def test_script_is_gated_behind_main_guard_and_does_not_call_seed_function_at_module_scope():
    import re

    source = _read_script_source()
    assert 'if __name__ == "__main__":' in source
    guard_index = source.index('if __name__ == "__main__":')
    before_guard = source[:guard_index]

    call_pattern = re.compile(r"(?<!def )seed_risk_scoring_policy\(\)")
    assert call_pattern.search(before_guard) is None

    after_guard = source[guard_index:]
    assert call_pattern.search(after_guard) is not None


def test_script_uses_sys_exit_with_the_function_return_value():
    source = _read_script_source()
    guard_index = source.index('if __name__ == "__main__":')
    after_guard = source[guard_index:]
    assert "sys.exit(seed_risk_scoring_policy())" in after_guard


def test_script_docstring_states_it_is_not_run_by_automated_tests():
    source = _read_script_source()
    assert "Not executed as part of any automated test" in source


# ---- 64. never auto-seeded from migration/startup/worker -------------------


def test_migration_0008_upgrade_never_calls_the_seed_script_or_inserts_phase3a_v1():
    # The migration's own docstring legitimately *discusses* the seed
    # script and "phase3a-v1" in prose (explaining why no row is
    # inserted here) -- only the executable upgrade() body must never
    # reference either.
    migration_path = (
        REPO_ROOT / "backend" / "migrations" / "versions" / "0008_risk_scoring_policy.py"
    )
    source = migration_path.read_text(encoding="utf-8")
    upgrade_start = source.index("def upgrade() -> None:")
    downgrade_start = source.index("def downgrade() -> None:")
    upgrade_body = source[upgrade_start:downgrade_start]
    assert "seed_risk_scoring_policy" not in upgrade_body
    assert "phase3a-v1" not in upgrade_body


def test_no_application_file_imports_the_seed_script():
    app_dir = REPO_ROOT / "backend" / "app"
    offenders = []
    for path in app_dir.rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        if "seed_risk_scoring_policy" in path.read_text(encoding="utf-8"):
            offenders.append(str(path))
    assert offenders == []


def test_script_has_no_functional_guts_ess_reference():
    source = _read_script_source().lower()
    assert "guts-ess" not in source
    assert "guts_ess" not in source
    assert "check-in" not in source
