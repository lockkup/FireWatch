from pathlib import Path

MIGRATION_PATH = (
    Path(__file__).resolve().parent.parent
    / "migrations"
    / "versions"
    / "0014_fire_alert_verification.py"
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


def test_migration_revision_points_to_fire_alert_user_state():
    source = _read_migration_source()
    assert 'revision: str = "0014_fire_alert_verification"' in source
    assert 'down_revision: Union[str, None] = "0013_fire_alert_user_state"' in source


def test_migration_revision_identifier_fits_alembic_version_column():
    source = _read_migration_source()
    start = source.index('revision: str = "') + len('revision: str = "')
    end = source.index('"', start)
    revision_id = source[start:end]
    assert revision_id == "0014_fire_alert_verification"
    assert len(revision_id) <= 32


def test_upgrade_creates_exactly_one_table():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert upgrade_body.count("op.create_table(") == 1
    assert 'op.create_table(\n        "fire_alert_verification"' in upgrade_body
    assert "op.add_column(" not in upgrade_body
    assert "op.drop_column(" not in upgrade_body
    assert "op.alter_column(" not in upgrade_body


def test_upgrade_declares_expected_columns():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    for column_name in (
        "verification_id",
        "alert_id",
        "outcome",
        "observation_method",
        "observed_at_utc",
        "verification_note",
        "review_status",
        "submitted_by",
        "submitted_at",
        "reviewed_by",
        "reviewed_at",
        "review_note",
        "created_at",
        "updated_at",
    ):
        assert column_name in upgrade_body


def test_upgrade_declares_three_foreign_keys():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert upgrade_body.count("sa.ForeignKeyConstraint(") == 3
    assert '["alert_id"], ["fire_alert.alert_id"]' in upgrade_body
    assert '["submitted_by"], ["app_user.user_id"]' in upgrade_body
    assert '["reviewed_by"], ["app_user.user_id"]' in upgrade_body


def test_upgrade_has_no_unique_constraint_on_alert_id():
    # Many verification rows may exist for the same alert_id over time
    # (rejected rows are preserved, and a new submission is allowed
    # afterward) -- there must be no UNIQUE constraint on alert_id,
    # unlike fire_alert.risk_evaluation_id.
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "sa.UniqueConstraint(" not in upgrade_body


def test_upgrade_declares_five_check_constraints():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert upgrade_body.count("sa.CheckConstraint(") == 5
    for constraint_name in (
        "ck_fire_alert_verification_outcome_values",
        "ck_fire_alert_verification_observation_method_values",
        "ck_fire_alert_verification_review_status_values",
        "ck_fire_alert_verification_review_status_consistency",
        "ck_fire_alert_verification_reviewed_after_submitted",
    ):
        assert constraint_name in upgrade_body


def test_upgrade_declares_four_indexes():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert upgrade_body.count("op.create_index(") == 4
    for index_name in (
        "ix_fire_alert_verification_alert_id",
        "ix_fire_alert_verification_review_status",
        "ix_fire_alert_verification_submitted_by",
        "ix_fire_alert_verification_submitted_at_verification_id",
    ):
        assert index_name in upgrade_body


def test_review_status_defaults_to_pending_review():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert 'server_default="pending_review"' in upgrade_body


def test_downgrade_drops_only_fire_alert_verification():
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    assert downgrade_body.count("op.drop_table(") == 1
    assert 'op.drop_table("fire_alert_verification")' in downgrade_body


def test_migration_never_touches_fire_alert_status_or_hotspot_tables():
    source = _read_migration_source()
    upgrade_body = _function_body(source, "upgrade")
    assert "alert_status" not in upgrade_body
    assert "hotspot_risk_evaluation" not in upgrade_body
    assert "satellite_hotspot" not in upgrade_body


def test_no_photo_ai_or_geolocation_columns_in_migration():
    # Scans only the upgrade() column-declaration body -- the module
    # docstring legitimately *mentions* these terms in prose explaining
    # they are deliberately excluded from this table.
    upgrade_body = _function_body(_read_migration_source(), "upgrade").lower()
    forbidden_markers = ("photo", "image", "file_path", "camera", "geolocation")
    for marker in forbidden_markers:
        assert marker not in upgrade_body
