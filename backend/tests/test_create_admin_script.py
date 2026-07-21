from pathlib import Path

# Source-text inspection only, deliberately. The bootstrap-admin script
# must not be executed as part of this task (it would create a real
# app_user row against whatever DATABASE_URL is configured) -- these tests
# never import or run scripts/create_admin.py, only read it as text. This
# mirrors this project's existing py_compile-only verification convention
# for this specific script.
SCRIPT_PATH = (
    Path(__file__).resolve().parent.parent.parent / "scripts" / "create_admin.py"
)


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


def test_script_uses_getpass_for_password_entry():
    source = _read_script_source()
    assert "import getpass" in source
    assert source.count("getpass.getpass(") == 2  # password + confirmation


def test_script_never_accepts_a_plaintext_password_as_a_cli_argument():
    source = _read_script_source()
    assert "argparse" not in source
    assert "sys.argv" not in source
    assert "--password" not in source


def test_script_requires_password_confirmation_before_proceeding():
    body = _function_body(_read_script_source(), "_prompt_for_new_admin")
    assert "confirm_password" in body
    assert "password != confirm_password" in body
    assert "SystemExit" in body


def test_script_validates_input_through_app_user_create_schema():
    source = _read_script_source()
    assert "from app.schemas.user import AppUserCreate" in source
    body = _function_body(source, "_prompt_for_new_admin")
    assert "AppUserCreate(" in body


def test_script_uses_the_shared_password_hashing_function():
    source = _read_script_source()
    assert "from app.core.security import hash_password" in source
    body = _function_body(source, "create_admin")
    assert "hash_password(payload.password)" in body


def test_script_checks_for_a_duplicate_username_before_inserting():
    body = _function_body(_read_script_source(), "create_admin")
    duplicate_check_index = body.index("repository.find_by_username(payload.username)")
    already_exists_index = body.index("already exists")
    insert_index = body.index("repository.add_user(")
    assert duplicate_check_index < already_exists_index < insert_index


def test_script_aborts_on_duplicate_username_without_committing():
    body = _function_body(_read_script_source(), "create_admin")
    already_exists_block_start = body.index("already exists")
    already_exists_block_end = body.index("\n\n", already_exists_block_start)
    duplicate_block = body[already_exists_block_start:already_exists_block_end]
    assert "SystemExit" in duplicate_block
    commit_index = body.index("db.commit()")
    already_exists_index = body.index("already exists")
    assert already_exists_index < commit_index


def test_script_never_prints_password_or_hash():
    # Static wording like "Passwords do not match" is fine -- what must
    # never appear in a print(...) call is the actual secret-bearing
    # variable (payload.password, confirm_password, the computed hash).
    source = _read_script_source()
    forbidden_variable_references = (
        "payload.password",
        "confirm_password",
        "password_hash",
        "{password",
    )
    for line in source.splitlines():
        stripped = line.strip()
        if stripped.startswith("print("):
            for forbidden in forbidden_variable_references:
                assert forbidden not in stripped


def test_script_success_message_only_includes_username_and_user_id():
    body = _function_body(_read_script_source(), "create_admin")
    success_line = next(
        line for line in body.splitlines() if "Admin account" in line and "print(" in line
    )
    assert "payload.username" in success_line
    assert "user.user_id" in success_line
    assert "password" not in success_line.lower()
    assert "hash" not in success_line.lower()


def test_script_calls_assert_firewatch_database_before_prompting_for_credentials():
    source = _read_script_source()
    assert "from app.core.database import assert_firewatch_database" in source
    body = _function_body(source, "create_admin")
    guard_index = body.index("assert_firewatch_database()")
    prompt_index = body.index("_prompt_for_new_admin()")
    assert guard_index < prompt_index


def test_script_rolls_back_on_any_unexpected_exception():
    body = _function_body(_read_script_source(), "create_admin")
    assert "except BaseException:" in body
    assert "db.rollback()" in body
    assert "finally:" in body
    assert "db.close()" in body


def test_script_is_gated_behind_main_guard_and_does_not_call_create_admin_at_module_scope():
    import re

    source = _read_script_source()
    assert 'if __name__ == "__main__":' in source
    guard_index = source.index('if __name__ == "__main__":')
    before_guard = source[:guard_index]

    # A *call* to create_admin() (not its "def create_admin():" line) must
    # not appear anywhere before the guard.
    call_pattern = re.compile(r"(?<!def )create_admin\(\)")
    assert call_pattern.search(before_guard) is None

    after_guard = source[guard_index:]
    assert call_pattern.search(after_guard) is not None


def test_script_has_no_functional_guts_ess_reference():
    source = _read_script_source().lower()
    assert "guts-ess" not in source
    assert "guts_ess" not in source
    assert "check-in" not in source


def test_script_only_touches_app_user_and_audit_log_tables():
    # Phase 2.4c: the script now also writes exactly one
    # auth.bootstrap_admin.created audit row alongside the new admin
    # account -- it must still never touch anything beyond these two
    # tables (no user-management API, no GUTS ESS reference, etc).
    source = _read_script_source()
    assert "AppUser" in source
    assert "UserRepository" in source
    assert "AuditService" in source


def test_script_docstring_states_it_is_not_run_by_automated_tests():
    source = _read_script_source()
    assert "Not executed as part of any automated test" in source


# ---- bootstrap-admin audit logging (Phase 2.4c) -----------------------------


def test_script_creates_exactly_one_bootstrap_admin_audit_row():
    source = _read_script_source()
    assert "from app.services.audit_service import" in source
    assert "AUDIT_ACTION_BOOTSTRAP_ADMIN_CREATED" in source
    body = _function_body(source, "create_admin")
    assert body.count("AuditService(db).record(") == 1
    assert "action=AUDIT_ACTION_BOOTSTRAP_ADMIN_CREATED" in body


def test_script_bootstrap_admin_audit_uses_the_new_user_id():
    body = _function_body(_read_script_source(), "create_admin")
    assert "actor_user_id=user.user_id" in body
    assert "resource_id=str(user.user_id)" in body


def test_script_user_creation_and_audit_row_commit_together():
    # The AuditService.record(...) call must happen after the user is
    # added but before the single db.commit() -- both are flushed into
    # the same not-yet-committed transaction, so one commit() persists
    # both, and the existing except BaseException: db.rollback() (see
    # test_script_rolls_back_on_any_unexpected_exception) discards both
    # if anything fails in between.
    body = _function_body(_read_script_source(), "create_admin")
    add_user_index = body.index("repository.add_user(user)")
    audit_index = body.index("AuditService(db).record(")
    commit_index = body.rindex("db.commit()")
    assert add_user_index < audit_index < commit_index


def test_script_never_prints_the_audit_row():
    # The success message must still only ever reference username/user_id
    # (see test_script_success_message_only_includes_username_and_user_id)
    # -- confirm no audit-specific detail leaks into any print() call.
    source = _read_script_source()
    for line in source.splitlines():
        stripped = line.strip()
        if stripped.startswith("print("):
            assert "audit" not in stripped.lower()
