from pathlib import Path

MIGRATION_PATH = (
    Path(__file__).resolve().parent.parent
    / "migrations"
    / "versions"
    / "0013_fire_alert_user_state.py"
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


def test_migration_revision_points_to_fire_alert_lifecycle():
    source = _read_migration_source()
    assert 'revision: str = "0013_fire_alert_user_state"' in source
    assert 'down_revision: Union[str, None] = "0012_fire_alert_lifecycle"' in source


def test_migration_revision_identifier_fits_alembic_version_column():
    source = _read_migration_source()
    start = source.index('revision: str = "') + len('revision: str = "')
    end = source.index('"', start)
    revision_id = source[start:end]
    assert revision_id == "0013_fire_alert_user_state"
    assert len(revision_id) <= 32


def test_upgrade_creates_exactly_one_table():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert upgrade_body.count("op.create_table(") == 1
    assert 'op.create_table(\n        "fire_alert_user_state"' in upgrade_body


def test_upgrade_declares_expected_columns():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    for column_name in ("user_id", "last_seen_alert_id", "last_seen_at", "created_at", "updated_at"):
        assert column_name in upgrade_body


def test_upgrade_declares_two_foreign_keys_with_no_ondelete():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert upgrade_body.count("sa.ForeignKeyConstraint(") == 2
    assert "app_user.user_id" in upgrade_body or '"app_user"' in upgrade_body
    assert "fire_alert.alert_id" in upgrade_body or '"fire_alert"' in upgrade_body
    assert "ondelete" not in upgrade_body


def test_upgrade_does_not_touch_fire_alert_or_any_earlier_table():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "op.add_column(" not in upgrade_body
    assert "op.drop_column(" not in upgrade_body
    assert "op.alter_column(" not in upgrade_body
    for other_table in ("monitoring_zone", "hotspot_risk_evaluation", "satellite_hotspot", "app_user"):
        assert f'op.create_table(\n        "{other_table}"' not in upgrade_body


def test_downgrade_drops_exactly_one_table():
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    assert downgrade_body.count("op.drop_table(") == 1
    assert 'op.drop_table("fire_alert_user_state")' in downgrade_body


def test_downgrade_never_touches_fire_alert():
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    assert "fire_alert_user_state" in downgrade_body
    assert 'drop_table("fire_alert")' not in downgrade_body


def test_migration_does_not_edit_0012_or_any_earlier_migration():
    for filename in ("0012_fire_alert_lifecycle.py", "0011_fire_alert.py"):
        source = (
            Path(__file__).resolve().parent.parent / "migrations" / "versions" / filename
        ).read_text(encoding="utf-8")
        assert "fire_alert_user_state" not in source


def test_migration_has_no_functional_guts_ess_reference():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    for body in (upgrade_body, downgrade_body):
        assert "guts-ess" not in body.lower()
        assert "guts_ess" not in body.lower()
        assert "check-in" not in body.lower()
        assert "GutsWebServer" not in body


def test_migration_has_no_alert_delivery_or_credential_columns():
    # Checked against the DDL body only -- the docstring's prose
    # legitimately discusses (in order to disclaim) tokens/credentials.
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    forbidden_substrings = (
        "phone",
        "email",
        "token",
        "password",
        "secret",
        "webhook",
        "line_",
        "smtp",
        "destination",
    )
    for forbidden in forbidden_substrings:
        assert forbidden not in upgrade_body.lower()
