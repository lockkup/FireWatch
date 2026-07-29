"""Tests for scripts/export_training_dataset.py (Phase 5.1).

Loads the script as a module via importlib (mirroring
tests/test_create_admin_script.py's own established convention) and
exercises resolve_output_path()/_parse_args()/main() directly with
assert_firewatch_database, get_session_factory, and
export_training_dataset all monkeypatched -- no real database
connection, no real dataset export, and no external network call is
ever made by this test file.
"""

import importlib.util
from dataclasses import dataclass
from pathlib import Path

import pytest

SCRIPT_PATH = (
    Path(__file__).resolve().parent.parent.parent / "scripts" / "export_training_dataset.py"
)
REPO_ROOT = SCRIPT_PATH.parent.parent


def _load_script_module():
    spec = importlib.util.spec_from_file_location("_export_training_dataset_script_under_test", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def module():
    return _load_script_module()


def test_script_file_exists_at_repository_root():
    assert SCRIPT_PATH.is_file()
    assert SCRIPT_PATH.parent.name == "scripts"


# ---- resolve_output_path: output-path safety -------------------------------


def test_relative_output_path_resolves_inside_the_repository(module):
    resolved = module.resolve_output_path("data/training/firewatch_verified_hotspot_v1.csv")
    assert resolved == (REPO_ROOT / "data" / "training" / "firewatch_verified_hotspot_v1.csv").resolve()


def test_non_csv_extension_is_rejected(module):
    with pytest.raises(module.OutputPathError):
        module.resolve_output_path("data/training/out.txt")


def test_backend_env_cannot_be_selected_as_output(module):
    with pytest.raises(module.OutputPathError):
        module.resolve_output_path("backend/.env")


def test_frontend_env_cannot_be_selected_as_output(module):
    with pytest.raises(module.OutputPathError):
        module.resolve_output_path("frontend/.env")


def test_any_dotenv_named_file_is_rejected(module):
    with pytest.raises(module.OutputPathError):
        module.resolve_output_path("data/training/.env")


def test_parent_traversal_escaping_the_repository_is_rejected(module):
    with pytest.raises(module.OutputPathError):
        module.resolve_output_path("../outside.csv")


def test_absolute_path_outside_the_repository_is_rejected(module, tmp_path):
    outside = tmp_path / "outside.csv"
    with pytest.raises(module.OutputPathError):
        module.resolve_output_path(str(outside))


def test_absolute_path_inside_the_repository_is_accepted(module):
    inside = REPO_ROOT / "data" / "training" / "sample.csv"
    resolved = module.resolve_output_path(str(inside))
    assert resolved == inside.resolve()


# ---- _parse_args: required --output, --limit bounds -------------------------------


def test_output_is_required(module):
    with pytest.raises(SystemExit):
        module._parse_args([])


def test_limit_zero_is_rejected(module):
    with pytest.raises(SystemExit):
        module._parse_args(["--output", "data/training/out.csv", "--limit", "0"])


def test_negative_limit_is_rejected(module):
    with pytest.raises(SystemExit):
        module._parse_args(["--output", "data/training/out.csv", "--limit", "-1"])


def test_limit_above_the_safe_maximum_is_rejected(module):
    with pytest.raises(SystemExit):
        module._parse_args(["--output", "data/training/out.csv", "--limit", str(module._MAX_LIMIT + 1)])


def test_limit_at_the_safe_maximum_is_accepted(module):
    args = module._parse_args(["--output", "data/training/out.csv", "--limit", str(module._MAX_LIMIT)])
    assert args.limit == module._MAX_LIMIT


def test_overwrite_defaults_to_false(module):
    args = module._parse_args(["--output", "data/training/out.csv"])
    assert args.overwrite is False


def test_overwrite_flag_is_only_true_when_explicitly_supplied(module):
    args = module._parse_args(["--output", "data/training/out.csv", "--overwrite"])
    assert args.overwrite is True


# ---- main(): overwrite protection, exit codes, safe output -------------------------------


@dataclass(frozen=True)
class _FakeResult:
    exported_rows: int
    output_path: Path


def _stub_db_layer(monkeypatch, module, *, export_result=None, export_exception=None):
    monkeypatch.setattr(module, "assert_firewatch_database", lambda: None)

    class _FakeSession:
        def close(self):
            pass

    monkeypatch.setattr(module, "get_session_factory", lambda: (lambda: _FakeSession()))

    def _fake_export(db, *, output_path, limit=None):
        if export_exception is not None:
            raise export_exception
        return export_result

    monkeypatch.setattr(module, "export_training_dataset", _fake_export)


def test_main_refuses_to_overwrite_an_existing_file_by_default(module, tmp_path, monkeypatch, capsys):
    output = tmp_path / "out.csv"
    output.write_text("existing", encoding="utf-8")
    monkeypatch.setattr(module, "_REPO_ROOT", tmp_path)
    monkeypatch.setattr(module, "_FORBIDDEN_OUTPUT_PATHS", ())

    exit_code = module.main(["--output", str(output)])

    assert exit_code == 1
    captured = capsys.readouterr()
    assert "already exists" in captured.err
    assert output.read_text(encoding="utf-8") == "existing"


def test_main_succeeds_with_explicit_overwrite(module, tmp_path, monkeypatch, capsys):
    output = tmp_path / "out.csv"
    output.write_text("existing", encoding="utf-8")
    monkeypatch.setattr(module, "_REPO_ROOT", tmp_path)
    monkeypatch.setattr(module, "_FORBIDDEN_OUTPUT_PATHS", ())
    _stub_db_layer(monkeypatch, module, export_result=_FakeResult(exported_rows=3, output_path=output))

    exit_code = module.main(["--output", str(output), "--overwrite"])

    assert exit_code == 0
    captured = capsys.readouterr()
    assert "Exported 3 row(s)" in captured.out
    assert str(output) in captured.out


def test_main_succeeds_when_output_does_not_yet_exist(module, tmp_path, monkeypatch, capsys):
    output = tmp_path / "new.csv"
    monkeypatch.setattr(module, "_REPO_ROOT", tmp_path)
    monkeypatch.setattr(module, "_FORBIDDEN_OUTPUT_PATHS", ())
    _stub_db_layer(monkeypatch, module, export_result=_FakeResult(exported_rows=0, output_path=output))

    exit_code = module.main(["--output", str(output)])

    assert exit_code == 0
    captured = capsys.readouterr()
    assert "Exported 0 row(s)" in captured.out


def test_main_returns_1_and_prints_a_safe_message_on_invalid_output_path(module, capsys):
    exit_code = module.main(["--output", "data/training/out.txt"])
    assert exit_code == 1
    captured = capsys.readouterr()
    assert "Invalid --output path" in captured.err


def test_main_returns_1_on_lineage_error_without_raw_database_details(module, tmp_path, monkeypatch, capsys):
    output = tmp_path / "new.csv"
    monkeypatch.setattr(module, "_REPO_ROOT", tmp_path)
    monkeypatch.setattr(module, "_FORBIDDEN_OUTPUT_PATHS", ())
    _stub_db_layer(
        monkeypatch,
        module,
        export_exception=module.TrainingDatasetLineageError(2),
    )

    exit_code = module.main(["--output", str(output)])

    assert exit_code == 1
    captured = capsys.readouterr()
    assert "Export aborted" in captured.err
    assert "2 verification row(s)" in captured.err
    assert not output.exists()


def test_main_never_prints_a_raw_unexpected_exception(module, tmp_path, monkeypatch, capsys):
    output = tmp_path / "new.csv"
    monkeypatch.setattr(module, "_REPO_ROOT", tmp_path)
    monkeypatch.setattr(module, "_FORBIDDEN_OUTPUT_PATHS", ())
    _stub_db_layer(
        monkeypatch,
        module,
        export_exception=RuntimeError("mysql://user:hunter2@localhost/firewatch_db raw driver detail"),
    )

    exit_code = module.main(["--output", str(output)])

    assert exit_code == 1
    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert "hunter2" not in combined
    assert "mysql://" not in combined
    assert "unexpected error" in combined.lower()


def test_main_no_row_data_credentials_or_db_url_ever_printed(module, tmp_path, monkeypatch, capsys):
    output = tmp_path / "new.csv"
    monkeypatch.setattr(module, "_REPO_ROOT", tmp_path)
    monkeypatch.setattr(module, "_FORBIDDEN_OUTPUT_PATHS", ())
    _stub_db_layer(monkeypatch, module, export_result=_FakeResult(exported_rows=5, output_path=output))

    module.main(["--output", str(output)])

    captured = capsys.readouterr()
    combined = captured.out + captured.err
    for forbidden in ("password", "DATABASE_URL", "mysql://", "verification_note", "review_note"):
        assert forbidden.lower() not in combined.lower()


# ---- source-text checks -------------------------------------------------------------


def test_script_docstring_states_it_is_not_run_by_automated_tests():
    source = SCRIPT_PATH.read_text(encoding="utf-8")
    assert "Not executed as part of any automated test" in source


def test_script_is_gated_behind_main_guard():
    source = SCRIPT_PATH.read_text(encoding="utf-8")
    assert 'if __name__ == "__main__":' in source
    assert "raise SystemExit(main())" in source


def test_script_never_uses_add_all_or_a_broad_git_command():
    source = SCRIPT_PATH.read_text(encoding="utf-8")
    assert "subprocess" not in source
    assert "os.system" not in source
