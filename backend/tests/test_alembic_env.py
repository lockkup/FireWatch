from pathlib import Path

# Source-text inspection only. env.py executes assert_firewatch_database()
# and (in online mode) attempts a real connection as soon as it is
# imported/run -- see migrations/env.py and its docstring comments -- so
# these tests read the file as text instead of importing or running it.
# No database connection is made anywhere in this file.
ENV_PATH = Path(__file__).resolve().parent.parent / "migrations" / "env.py"


def _read_env_source() -> str:
    return ENV_PATH.read_text(encoding="utf-8")


def test_env_file_exists():
    assert ENV_PATH.is_file()


def test_env_uses_existing_settings_object():
    source = _read_env_source()
    assert "from app.core.config import get_settings" in source
    assert "get_settings()" in source


def test_env_calls_database_safety_validation_before_url_is_set():
    source = _read_env_source()
    assert "from app.core.database import Base, assert_firewatch_database" in source

    safety_call_index = source.index("assert_firewatch_database(")
    url_set_index = source.index('config.set_main_option("sqlalchemy.url"')
    assert safety_call_index < url_set_index


def test_env_does_not_hardcode_a_database_url():
    source = _read_env_source()
    assert "mysql+pymysql://" not in source
    assert 'config.set_main_option("sqlalchemy.url", _settings.DATABASE_URL)' in source


def test_env_never_prints_or_logs_settings_or_url():
    # env.py's only logging-related call is fileConfig(...), which wires up
    # alembic.ini's static logger sections -- it never emits the URL or
    # settings object itself. No print()/logger.*()/logging.*() call exists
    # anywhere in the file.
    source = _read_env_source()
    assert "print(" not in source
    assert "logger." not in source
    assert "logging.info(" not in source
    assert "logging.debug(" not in source
    assert "logging.warning(" not in source


def test_env_imports_models_before_capturing_metadata():
    source = _read_env_source()
    models_import_index = source.index("import app.models")
    metadata_capture_index = source.index("target_metadata = Base.metadata")
    assert models_import_index < metadata_capture_index


def test_env_enables_compare_type_in_both_configure_calls():
    # Phase 2.1 correction: both context.configure() calls (offline and
    # online) must explicitly opt in to column type comparison.
    source = _read_env_source()
    assert source.count("compare_type=True") == 2


def test_env_does_not_enable_render_as_batch():
    # render_as_batch is a SQLite-only workaround and must not be used for
    # this project's MySQL backend.
    source = _read_env_source()
    assert "render_as_batch" not in source


def test_env_defines_both_offline_and_online_migration_functions():
    source = _read_env_source()
    assert "def run_migrations_offline() -> None:" in source
    assert "def run_migrations_online() -> None:" in source
