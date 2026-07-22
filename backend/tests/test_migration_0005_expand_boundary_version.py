from pathlib import Path

import pytest

# Source-text inspection for upgrade()/downgrade() (they call alembic's
# `op.*` functions, which require a live MigrationContext to execute --
# calling them here would raise, or unmocked, could attempt real DDL).
# assert_downgrade_is_safe() is a plain function with no alembic
# dependency, so it is imported and called directly below -- no
# database, MigrationContext, or Alembic op proxy is touched.
MIGRATION_PATH = (
    Path(__file__).resolve().parent.parent
    / "migrations"
    / "versions"
    / "0005_expand_boundary_version.py"
)


def _read_migration_source() -> str:
    return MIGRATION_PATH.read_text(encoding="utf-8")


def _function_body(source: str, function_name: str) -> str:
    start = source.index(f"def {function_name}(")
    rest = source[start:]
    next_def = rest.find("\ndef ", 1)
    return rest if next_def == -1 else rest[:next_def]


def test_migration_file_exists():
    assert MIGRATION_PATH.is_file()


def test_migration_defines_upgrade_and_downgrade():
    source = _read_migration_source()
    assert "def upgrade() -> None:" in source
    assert "def downgrade() -> None:" in source


def test_migration_revision_points_to_audit_logging():
    source = _read_migration_source()
    assert 'revision: str = "0005_expand_boundary_version"' in source
    assert 'down_revision: Union[str, None] = "0004_audit_logging"' in source


def test_migration_revision_identifier_fits_alembic_version_column():
    # alembic_version.version_num is VARCHAR(32) by default -- a longer
    # revision id causes `alembic upgrade head` to apply all DDL
    # successfully and then fail while stamping alembic_version.
    source = _read_migration_source()
    start = source.index('revision: str = "') + len('revision: str = "')
    end = source.index('"', start)
    revision_id = source[start:end]
    assert revision_id == "0005_expand_boundary_version"
    assert len(revision_id) <= 32


def test_migration_does_not_create_or_drop_any_table():
    source = _read_migration_source()
    assert "op.create_table(" not in source
    assert "op.drop_table(" not in source


def test_migration_upgrade_alters_only_boundary_version():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert upgrade_body.count("op.alter_column(") == 1
    assert '"monitoring_area",\n        "boundary_version"' in upgrade_body


def test_migration_upgrade_widens_from_50_to_64():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "existing_type=sa.String(length=50)" in upgrade_body
    assert "type_=sa.String(length=64)" in upgrade_body
    assert "existing_nullable=True" in upgrade_body


def test_migration_upgrade_does_not_add_or_drop_columns():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "op.add_column(" not in upgrade_body
    assert "op.drop_column(" not in upgrade_body


def test_migration_upgrade_touches_no_other_column():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    for column_name in (
        "boundary_geojson",
        "boundary_source",
        "area_code",
        "area_name",
        "buffer_meter",
        "is_active",
    ):
        assert column_name not in upgrade_body


def test_migration_downgrade_shrinks_from_64_to_50():
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    assert downgrade_body.count("op.alter_column(") == 1
    assert "existing_type=sa.String(length=64)" in downgrade_body
    assert "type_=sa.String(length=50)" in downgrade_body


def test_migration_downgrade_checks_for_oversized_data_before_altering():
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    guard_call_index = downgrade_body.index("assert_downgrade_is_safe(")
    alter_call_index = downgrade_body.index("op.alter_column(")
    assert guard_call_index < alter_call_index


def test_migration_downgrade_never_truncates_or_rewrites_data():
    # Checks for SQL statements that would rewrite data, not the English
    # word "truncate" (which legitimately appears in the guard's comment
    # and error message describing what it prevents).
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    assert "UPDATE " not in downgrade_body.upper()
    assert "DELETE FROM" not in downgrade_body.upper()
    assert "TRUNCATE TABLE" not in downgrade_body.upper()
    assert "SUBSTRING" not in downgrade_body.upper()


def test_migration_has_no_functional_guts_ess_reference():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    for body in (upgrade_body, downgrade_body):
        assert "guts-ess" not in body.lower()
        assert "guts_ess" not in body.lower()
        assert "check-in" not in body.lower()
        assert "GutsWebServer" not in body


# ---- assert_downgrade_is_safe(): a plain, alembic-free function, so it
# can be imported and called directly without a live database or
# MigrationContext.


def _import_migration_module():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "migration_0005_expand_boundary_version", MIGRATION_PATH
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_assert_downgrade_is_safe_allows_zero_oversized_rows():
    module = _import_migration_module()
    module.assert_downgrade_is_safe(0)  # must not raise


def test_assert_downgrade_is_safe_aborts_when_oversized_rows_exist():
    module = _import_migration_module()
    with pytest.raises(RuntimeError):
        module.assert_downgrade_is_safe(3)


def test_assert_downgrade_is_safe_error_mentions_data_loss_not_raw_data():
    module = _import_migration_module()
    with pytest.raises(RuntimeError) as exc_info:
        module.assert_downgrade_is_safe(1)
    message = str(exc_info.value)
    assert "50" in message
    assert "truncate" in message.lower()
