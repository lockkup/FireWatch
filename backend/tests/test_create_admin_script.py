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


def test_script_never_prints_the_raw_validation_error_object():
    # A bare `print(exc)` (or str(exc)/repr(exc)/exc.errors()) on a
    # pydantic ValidationError includes each rejected field's raw
    # input_value -- for the password field that would print the
    # submitted plaintext password to the terminal. Only the fixed,
    # non-interpolated safe message may be printed here.
    body = _function_body(_read_script_source(), "_prompt_for_new_admin")
    assert "print(exc" not in body
    assert "str(exc)" not in body
    assert "repr(exc)" not in body
    assert "exc.errors(" not in body
    assert "traceback" not in body.lower()
    assert "Invalid admin account input. Check the username and password requirements." in body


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


# ---- redaction behavior of the pure input-validation helper (Phase 4D1) ----
#
# Everything below actually loads scripts/create_admin.py as a module (via
# importlib, not `python scripts/create_admin.py`) and calls only
# `_prompt_for_new_admin()` with input()/getpass.getpass() monkeypatched to
# fictional sentinel values. This is still consistent with the script's own
# documented contract ("does not run anything on import -- only when
# executed directly") and with
# test_script_docstring_states_it_is_not_run_by_automated_tests above:
# `_prompt_for_new_admin()` never opens a database connection, calls
# assert_firewatch_database(), or touches app_user/audit_log -- only
# `create_admin()` does that, and `create_admin()` is never called or
# imported-and-executed here. All values below are fictional test
# sentinels, never a real or previously-displayed credential.

import importlib.util  # noqa: E402

import pytest  # noqa: E402

_SENTINEL_USERNAME = "sentinel_admin_4d1"
_SENTINEL_SHORT_PASSWORD = "Sh0rt-Sntl!"  # 11 chars: one under the 12-char minimum, fictional
_SENTINEL_VALID_PASSWORD = "Sentinel-Valid-Passphrase-4d1!"  # fictional, >=12 chars
_SENTINEL_MISMATCH_A = "Sentinel-Mismatch-Alpha-4d1!"
_SENTINEL_MISMATCH_B = "Sentinel-Mismatch-Bravo-4d1!"

_SAFE_VALIDATION_MESSAGE = "Invalid admin account input. Check the username and password requirements."


def _load_script_module():
    spec = importlib.util.spec_from_file_location("_create_admin_script_under_test", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _run_prompt(monkeypatch, module, *, username: str, password: str, confirm_password: str):
    monkeypatch.setattr("builtins.input", lambda _prompt: username)
    responses = iter([password, confirm_password])
    monkeypatch.setattr(module.getpass, "getpass", lambda _prompt: next(responses))
    return module._prompt_for_new_admin()


def test_short_fictional_password_is_rejected(monkeypatch):
    module = _load_script_module()
    with pytest.raises(SystemExit) as excinfo:
        _run_prompt(
            monkeypatch,
            module,
            username=_SENTINEL_USERNAME,
            password=_SENTINEL_SHORT_PASSWORD,
            confirm_password=_SENTINEL_SHORT_PASSWORD,
        )
    assert excinfo.value.code == 1


def test_short_password_output_contains_only_the_safe_fixed_message(monkeypatch, capsys):
    module = _load_script_module()
    with pytest.raises(SystemExit):
        _run_prompt(
            monkeypatch,
            module,
            username=_SENTINEL_USERNAME,
            password=_SENTINEL_SHORT_PASSWORD,
            confirm_password=_SENTINEL_SHORT_PASSWORD,
        )
    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert _SAFE_VALIDATION_MESSAGE in combined


def test_short_password_never_appears_in_captured_output(monkeypatch, capsys):
    module = _load_script_module()
    with pytest.raises(SystemExit):
        _run_prompt(
            monkeypatch,
            module,
            username=_SENTINEL_USERNAME,
            password=_SENTINEL_SHORT_PASSWORD,
            confirm_password=_SENTINEL_SHORT_PASSWORD,
        )
    combined = "".join(capsys.readouterr())
    assert _SENTINEL_SHORT_PASSWORD not in combined


def test_short_password_output_has_no_validation_error_internals(monkeypatch, capsys):
    module = _load_script_module()
    with pytest.raises(SystemExit):
        _run_prompt(
            monkeypatch,
            module,
            username=_SENTINEL_USERNAME,
            password=_SENTINEL_SHORT_PASSWORD,
            confirm_password=_SENTINEL_SHORT_PASSWORD,
        )
    combined = "".join(capsys.readouterr())
    assert "input_value" not in combined
    assert "ValidationError" not in combined
    assert "Traceback" not in combined
    assert "pydantic" not in combined.lower()


def test_password_mismatch_is_still_safely_rejected(monkeypatch):
    module = _load_script_module()
    with pytest.raises(SystemExit) as excinfo:
        _run_prompt(
            monkeypatch,
            module,
            username=_SENTINEL_USERNAME,
            password=_SENTINEL_MISMATCH_A,
            confirm_password=_SENTINEL_MISMATCH_B,
        )
    assert excinfo.value.code == 1


def test_password_mismatch_output_contains_neither_entered_password(monkeypatch, capsys):
    module = _load_script_module()
    with pytest.raises(SystemExit):
        _run_prompt(
            monkeypatch,
            module,
            username=_SENTINEL_USERNAME,
            password=_SENTINEL_MISMATCH_A,
            confirm_password=_SENTINEL_MISMATCH_B,
        )
    combined = "".join(capsys.readouterr())
    assert _SENTINEL_MISMATCH_A not in combined
    assert _SENTINEL_MISMATCH_B not in combined
    assert "Passwords do not match" in combined


def test_valid_fictional_input_still_reaches_the_account_creation_payload(monkeypatch, capsys):
    module = _load_script_module()
    payload = _run_prompt(
        monkeypatch,
        module,
        username=_SENTINEL_USERNAME,
        password=_SENTINEL_VALID_PASSWORD,
        confirm_password=_SENTINEL_VALID_PASSWORD,
    )
    assert payload.username == _SENTINEL_USERNAME
    assert payload.role == "admin"
    combined = "".join(capsys.readouterr())
    assert _SENTINEL_VALID_PASSWORD not in combined
