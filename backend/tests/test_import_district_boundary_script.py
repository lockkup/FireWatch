import importlib.util
import re
import tempfile
from pathlib import Path

import pytest

# ---- Two kinds of tests here:
#
# 1. Source-text inspection for anything that touches the database or
#    process exit (import_district_boundary() itself is NEVER called --
#    that would require a real DATABASE_URL and could attempt a real
#    write). This mirrors backend/tests/test_create_admin_script.py's
#    existing convention for this project's other CLI script.
#
# 2. Direct import and execution of the script's pure, alembic/DB-free
#    helper functions (_resolve_safe_geojson_path, _require_source_crs)
#    against temporary directories/files -- never the real
#    D:\FireWatch\data\boundaries directory, never a real database, no
#    network. This is the only way to genuinely verify the path-safety
#    logic (traversal, extension, size) rather than merely asserting
#    source text is present.

SCRIPT_PATH = Path(__file__).resolve().parent.parent.parent / "scripts" / "import_district_boundary.py"


def _read_script_source() -> str:
    return SCRIPT_PATH.read_text(encoding="utf-8")


def _function_body(source: str, function_name: str) -> str:
    start = source.index(f"def {function_name}(")
    rest = source[start:]
    next_def = rest.find("\ndef ", 1)
    return rest if next_def == -1 else rest[:next_def]


def _import_script_module():
    spec = importlib.util.spec_from_file_location(
        "import_district_boundary_script", SCRIPT_PATH
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---- source-text inspection -------------------------------------------------


def test_script_file_exists_at_repository_root():
    assert SCRIPT_PATH.is_file()
    assert SCRIPT_PATH.parent.name == "scripts"


def test_script_never_accepts_a_database_url_or_password_as_a_cli_argument():
    source = _read_script_source()
    assert "--database-url" not in source
    assert "--password" not in source
    assert "--db-url" not in source


def test_script_requires_four_named_arguments():
    source = _read_script_source()
    for flag in ("--monitoring-area-id", "--geojson", "--source", "--source-crs"):
        assert flag in source


def test_script_is_gated_behind_main_guard_and_does_not_call_entrypoint_at_module_scope():
    source = _read_script_source()
    assert 'if __name__ == "__main__":' in source
    guard_index = source.index('if __name__ == "__main__":')
    before_guard = source[:guard_index]

    call_pattern = re.compile(r"(?<!def )import_district_boundary\(\)")
    assert call_pattern.search(before_guard) is None

    after_guard = source[guard_index:]
    assert call_pattern.search(after_guard) is not None


def test_script_calls_assert_firewatch_database_before_any_session_factory_use():
    source = _read_script_source()
    assert "from app.core.database import assert_firewatch_database" in source
    body = _function_body(source, "import_district_boundary")
    guard_index = body.index("assert_firewatch_database()")
    session_factory_index = body.index("get_session_factory()")
    assert guard_index < session_factory_index


def test_script_calls_assert_firewatch_database_before_reading_source_crs_is_not_required_but_before_write():
    # The safety guard must run before get_session_factory()/db writes --
    # it may run after path/CRS/JSON validation (those are pure, DB-free
    # checks), which is exactly what this project's create_admin.py does
    # too (validates input, then guards, then touches the database).
    source = _read_script_source()
    body = _function_body(source, "import_district_boundary")
    guard_index = body.index("assert_firewatch_database()")
    db_close_index = body.index("db.close()")
    assert guard_index < db_close_index


def test_script_never_prints_raw_geojson_or_credentials():
    source = _read_script_source()
    forbidden_variable_references = ("geojson_text", "geojson[", "geojson}", "password", "DATABASE_URL")
    for line in source.splitlines():
        stripped = line.strip()
        if stripped.startswith("print("):
            for forbidden in forbidden_variable_references:
                assert forbidden not in stripped, f"unsafe print(): {stripped!r}"


def test_script_success_message_only_includes_safe_summary_fields():
    source = _read_script_source()
    body = _function_body(source, "import_district_boundary")
    success_print_start = body.index('print(\n        "Boundary imported')
    success_print_end = body.index(")", success_print_start) + 1
    success_print = body[success_print_start:success_print_end]
    assert "result.monitoring_area_id" in success_print
    assert "result.boundary_source" in success_print
    assert "result.boundary_version" in success_print
    assert "geojson" not in success_print.lower()


def test_script_docstring_states_it_is_not_run_by_automated_tests():
    source = _read_script_source()
    assert "Not executed as part of any automated test" in source


def test_script_has_no_functional_guts_ess_reference():
    source = _read_script_source().lower()
    assert "guts-ess" not in source
    assert "guts_ess" not in source
    assert "check-in" not in source


def test_script_source_crs_constant_is_epsg_4326():
    source = _read_script_source()
    assert '_REQUIRED_SOURCE_CRS = "EPSG:4326"' in source


def test_script_default_max_file_size_is_reasonable():
    source = _read_script_source()
    assert "_MAX_FILE_SIZE_BYTES = 5 * 1024 * 1024" in source


def test_script_only_uses_utf8_for_reading():
    source = _read_script_source()
    assert 'encoding="utf-8"' in source


# ---- functional path-safety tests (pure helper functions only) -------------


@pytest.fixture()
def module():
    return _import_script_module()


@pytest.fixture()
def sandbox_dir(tmp_path):
    allowed = tmp_path / "boundaries"
    allowed.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    return allowed, outside


def test_require_source_crs_accepts_epsg_4326(module):
    module._require_source_crs("EPSG:4326")  # must not raise


def test_require_source_crs_rejects_anything_else(module):
    with pytest.raises(SystemExit):
        module._require_source_crs("EPSG:3857")


def test_valid_geojson_file_inside_allowed_dir_is_accepted(module, sandbox_dir):
    allowed, _outside = sandbox_dir
    target = allowed / "boundary.geojson"
    target.write_text('{"type": "Polygon", "coordinates": []}', encoding="utf-8")

    resolved = module._resolve_safe_geojson_path("boundary.geojson", allowed_dir=allowed)

    assert resolved == target.resolve()


def test_path_traversal_outside_allowed_dir_rejected(module, sandbox_dir):
    allowed, outside = sandbox_dir
    escape_target = outside / "secret.geojson"
    escape_target.write_text("{}", encoding="utf-8")

    with pytest.raises(module.BoundaryImportScriptError):
        module._resolve_safe_geojson_path("../outside/secret.geojson", allowed_dir=allowed)


def test_absolute_path_outside_allowed_dir_rejected(module, sandbox_dir):
    allowed, outside = sandbox_dir
    escape_target = outside / "secret.geojson"
    escape_target.write_text("{}", encoding="utf-8")

    with pytest.raises(module.BoundaryImportScriptError):
        module._resolve_safe_geojson_path(str(escape_target), allowed_dir=allowed)


def test_symlink_escape_outside_allowed_dir_rejected(module, sandbox_dir):
    allowed, outside = sandbox_dir
    real_target = outside / "secret.geojson"
    real_target.write_text("{}", encoding="utf-8")
    symlink_path = allowed / "innocent.geojson"

    try:
        symlink_path.symlink_to(real_target)
    except OSError:
        pytest.skip("creating symlinks is not permitted in this environment")

    with pytest.raises(module.BoundaryImportScriptError):
        module._resolve_safe_geojson_path("innocent.geojson", allowed_dir=allowed)


def test_nonexistent_path_rejected(module, sandbox_dir):
    allowed, _outside = sandbox_dir

    with pytest.raises(module.BoundaryImportScriptError):
        module._resolve_safe_geojson_path("missing.geojson", allowed_dir=allowed)


def test_unsupported_extension_rejected(module, sandbox_dir):
    allowed, _outside = sandbox_dir
    target = allowed / "boundary.txt"
    target.write_text("{}", encoding="utf-8")

    with pytest.raises(module.BoundaryImportScriptError):
        module._resolve_safe_geojson_path("boundary.txt", allowed_dir=allowed)


def test_json_extension_is_also_accepted(module, sandbox_dir):
    allowed, _outside = sandbox_dir
    target = allowed / "boundary.json"
    target.write_text('{"type": "Polygon", "coordinates": []}', encoding="utf-8")

    resolved = module._resolve_safe_geojson_path("boundary.json", allowed_dir=allowed)

    assert resolved == target.resolve()


def test_oversized_file_rejected(module, sandbox_dir):
    allowed, _outside = sandbox_dir
    target = allowed / "big.geojson"
    target.write_text("x" * 100, encoding="utf-8")

    with pytest.raises(module.BoundaryImportScriptError):
        module._resolve_safe_geojson_path("big.geojson", allowed_dir=allowed, max_size_bytes=10)


def test_directory_given_instead_of_file_rejected(module, sandbox_dir):
    allowed, _outside = sandbox_dir
    (allowed / "a_directory.geojson").mkdir()

    with pytest.raises(module.BoundaryImportScriptError):
        module._resolve_safe_geojson_path("a_directory.geojson", allowed_dir=allowed)


def test_production_default_allowed_dir_is_data_boundaries(module):
    assert module._ALLOWED_BOUNDARIES_DIR.name == "boundaries"
    assert module._ALLOWED_BOUNDARIES_DIR.parent.name == "data"


def test_importing_the_script_module_performs_no_database_or_network_access(module):
    # Importing must only define constants/functions -- no assertion
    # beyond "import succeeded without touching a real database" is
    # meaningful here, since a real DB/network attempt would raise given
    # this test environment has no live FireWatch database configured
    # for it. The absence of any exception from _import_script_module()
    # (used by every test above via the `module` fixture) is the proof.
    assert hasattr(module, "import_district_boundary")
