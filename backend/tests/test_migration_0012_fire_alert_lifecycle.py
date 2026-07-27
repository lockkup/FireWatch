from pathlib import Path

import pytest

# Source-text inspection for upgrade()/downgrade() (they call alembic's
# `op.*` functions, which require a live MigrationContext to execute --
# calling them here would raise, or unmocked, could attempt real DDL).
# assert_downgrade_is_safe() is a plain function with no alembic
# dependency, so it is imported and called directly below -- no
# database, MigrationContext, or Alembic op proxy is touched. Mirrors
# tests/test_migration_0005_expand_boundary_version.py's own convention.
MIGRATION_PATH = (
    Path(__file__).resolve().parent.parent
    / "migrations"
    / "versions"
    / "0012_fire_alert_lifecycle.py"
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


def test_migration_revision_points_to_fire_alert():
    source = _read_migration_source()
    assert 'revision: str = "0012_fire_alert_lifecycle"' in source
    assert 'down_revision: Union[str, None] = "0011_fire_alert"' in source


def test_migration_revision_identifier_fits_alembic_version_column():
    source = _read_migration_source()
    start = source.index('revision: str = "') + len('revision: str = "')
    end = source.index('"', start)
    revision_id = source[start:end]
    assert revision_id == "0012_fire_alert_lifecycle"
    assert len(revision_id) <= 32


def test_migration_does_not_create_or_drop_any_table():
    source = _read_migration_source()
    assert "op.create_table(" not in source
    assert "op.drop_table(" not in source


def test_migration_does_not_touch_migration_0011():
    # Never edit an older migration -- this revision's own file is the
    # only place fire_alert's lifecycle columns are ever added.
    older_migration = (
        Path(__file__).resolve().parent.parent
        / "migrations"
        / "versions"
        / "0011_fire_alert.py"
    ).read_text(encoding="utf-8")
    assert "acknowledged_at" not in older_migration
    assert "resolved_at" not in older_migration


# ---- upgrade() ----------------------------------------------------------


def test_upgrade_adds_exactly_four_columns():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert upgrade_body.count("op.add_column(") == 4
    for column_name in ("acknowledged_at", "acknowledged_by", "resolved_at", "resolved_by"):
        assert column_name in upgrade_body


def test_upgrade_creates_foreign_keys_to_app_user():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert upgrade_body.count('"app_user"') == 2
    assert "fk_fire_alert_acknowledged_by" in upgrade_body
    assert "fk_fire_alert_resolved_by" in upgrade_body
    assert '["user_id"]' in upgrade_body


def test_upgrade_creates_expected_indexes():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "ix_fire_alert_alert_status" in upgrade_body
    assert "ix_fire_alert_created_at_alert_id" in upgrade_body


def test_upgrade_creates_four_check_constraints():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert upgrade_body.count("op.create_check_constraint(") == 4
    for name in (
        "ck_fire_alert_acknowledged_pairing",
        "ck_fire_alert_resolved_pairing",
        "ck_fire_alert_status_lifecycle_consistency",
        "ck_fire_alert_resolved_after_acknowledged",
    ):
        assert name in upgrade_body


def test_upgrade_touches_only_fire_alert_table():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert '"fire_alert"' in upgrade_body
    for other_table in (
        "hotspot_risk_evaluation",
        "satellite_hotspot",
        "monitoring_zone",
        "alert_generation_worker_status",
    ):
        assert f'"{other_table}"' not in upgrade_body


# ---- downgrade() ----------------------------------------------------------


def test_downgrade_checks_for_lifecycle_data_before_dropping():
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    guard_call_index = downgrade_body.index("assert_downgrade_is_safe(")
    first_drop_index = downgrade_body.index("op.drop_constraint(")
    assert guard_call_index < first_drop_index


def test_downgrade_drops_check_constraints_before_columns():
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    last_check_drop = downgrade_body.rindex('type_="check"')
    first_column_drop = downgrade_body.index("op.drop_column(")
    assert last_check_drop < first_column_drop


def test_downgrade_drops_foreign_keys_before_columns():
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    last_fk_drop = downgrade_body.rindex('type_="foreignkey"')
    first_column_drop = downgrade_body.index("op.drop_column(")
    assert last_fk_drop < first_column_drop


def test_downgrade_drops_exactly_four_columns():
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    assert downgrade_body.count("op.drop_column(") == 4
    for column_name in ("acknowledged_at", "acknowledged_by", "resolved_at", "resolved_by"):
        assert column_name in downgrade_body


def test_downgrade_never_truncates_or_rewrites_data():
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    assert "UPDATE " not in downgrade_body.upper()
    assert "DELETE FROM" not in downgrade_body.upper()
    assert "TRUNCATE TABLE" not in downgrade_body.upper()


def test_migration_has_no_functional_guts_ess_reference():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    for body in (upgrade_body, downgrade_body):
        assert "guts-ess" not in body.lower()
        assert "guts_ess" not in body.lower()
        assert "check-in" not in body.lower()
        assert "GutsWebServer" not in body


# ---- assert_downgrade_is_safe(): a plain, alembic-free function --------


def _import_migration_module():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "migration_0012_fire_alert_lifecycle", MIGRATION_PATH
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_assert_downgrade_is_safe_allows_zero_lifecycle_rows():
    module = _import_migration_module()
    module.assert_downgrade_is_safe(0)  # must not raise


def test_assert_downgrade_is_safe_aborts_when_lifecycle_rows_exist():
    module = _import_migration_module()
    with pytest.raises(RuntimeError):
        module.assert_downgrade_is_safe(2)


def test_assert_downgrade_is_safe_error_mentions_data_loss_not_raw_data():
    module = _import_migration_module()
    with pytest.raises(RuntimeError) as exc_info:
        module.assert_downgrade_is_safe(1)
    message = str(exc_info.value)
    assert "0011_fire_alert" in message
    assert "destroy" in message.lower()
