from pathlib import Path

# Source-text inspection only, matching test_migration_0008_risk_scoring_policy.py's
# established convention -- upgrade()/downgrade() call alembic's `op.*`
# functions, which require a live MigrationContext to actually execute.
# These tests read the migration file as text and never import, execute,
# or connect to a database. No Alembic upgrade/downgrade is ever invoked
# here.
MIGRATION_PATH = (
    Path(__file__).resolve().parent.parent
    / "migrations"
    / "versions"
    / "0009_hotspot_risk_evaluation.py"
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


def test_migration_revision_points_to_risk_scoring_policy():
    source = _read_migration_source()
    assert 'revision: str = "0009_hotspot_risk_evaluation"' in source
    assert 'down_revision: Union[str, None] = "0008_risk_scoring_policy"' in source


def test_migration_revision_identifier_fits_alembic_version_column():
    source = _read_migration_source()
    start = source.index('revision: str = "') + len('revision: str = "')
    end = source.index('"', start)
    revision_id = source[start:end]
    assert revision_id == "0009_hotspot_risk_evaluation"
    assert len(revision_id) <= 32


def test_migration_does_not_recreate_earlier_tables():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    for table_name in (
        "area_type",
        "monitoring_area",
        "monitoring_zone",
        "hotspot_ingestion_run",
        "provider_sync_status",
        "satellite_hotspot",
        "app_user",
        "user_session",
        "audit_log",
        "permanent_heat_source",
        "burn_permission",
        "risk_scoring_policy",
        "risk_scoring_policy_band",
    ):
        assert f'op.create_table(\n        "{table_name}"' not in upgrade_body


def test_migration_upgrade_creates_exactly_one_table():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert 'op.create_table(\n        "hotspot_risk_evaluation",' in upgrade_body
    assert upgrade_body.count("op.create_table(") == 1


def test_migration_does_not_create_future_tables():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    for table_name in ("fire_event", "fire_alert", "fire_verification", "ai_analysis_result"):
        assert table_name not in upgrade_body


def test_migration_does_not_seed_or_insert_any_row():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "op.bulk_insert(" not in upgrade_body
    assert "op.execute(" not in upgrade_body
    assert "INSERT INTO" not in upgrade_body.upper()


def test_migration_does_not_alter_existing_tables():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "op.add_column(" not in upgrade_body
    assert "op.drop_column(" not in upgrade_body
    assert "op.alter_column(" not in upgrade_body


def test_migration_input_fingerprint_is_fixed_length_char():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert '"input_fingerprint", sa.CHAR(64)' in upgrade_body


def test_migration_unique_identity_constraint_present():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert (
        'sa.UniqueConstraint(\n            "hotspot_id",\n            "policy_id",\n            '
        '"input_fingerprint",\n            name="uq_hotspot_risk_evaluation_identity",\n        )'
        in upgrade_body
    )


def test_migration_status_values_check_present():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "ck_hotspot_risk_evaluation_status_values" in upgrade_body
    assert "'scored', 'outside_monitoring_scope', 'configuration_error'" in upgrade_body


def test_migration_status_field_consistency_check_present():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "ck_hotspot_risk_evaluation_status_field_consistency" in upgrade_body
    assert "evaluation_status = 'scored'" in upgrade_body


def test_migration_zone_requires_area_check_present():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "ck_hotspot_risk_evaluation_zone_requires_area" in upgrade_body


def test_migration_requires_full_evaluation_true_check_present():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "ck_hotspot_risk_evaluation_requires_full_evaluation_true" in upgrade_body
    assert "requires_full_evaluation = 1" in upgrade_body


def test_migration_four_foreign_keys_present():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert upgrade_body.count("sa.ForeignKeyConstraint(") == 4
    assert "fk_hotspot_risk_evaluation_hotspot_id" in upgrade_body
    assert "fk_hotspot_risk_evaluation_policy_id" in upgrade_body
    assert "fk_hotspot_risk_evaluation_monitoring_area_id" in upgrade_body
    assert "fk_hotspot_risk_evaluation_zone_id" in upgrade_body
    assert '["satellite_hotspot.hotspot_id"]' in upgrade_body
    assert '["risk_scoring_policy.policy_id"]' in upgrade_body
    assert '["monitoring_area.monitoring_area_id"]' in upgrade_body
    assert '["monitoring_zone.zone_id"]' in upgrade_body


def test_migration_foreign_keys_have_no_explicit_ondelete():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "ondelete" not in upgrade_body


def test_migration_creates_exactly_three_indexes():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert upgrade_body.count("op.create_index(") == 3
    for index_name in (
        "ix_hotspot_risk_evaluation_policy_id",
        "ix_hotspot_risk_evaluation_monitoring_area_id",
        "ix_hotspot_risk_evaluation_zone_id",
    ):
        assert f'"{index_name}"' in upgrade_body


def test_migration_has_no_redundant_hotspot_id_index():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert '"ix_hotspot_risk_evaluation_hotspot_id"' not in upgrade_body


def test_migration_created_at_present_no_updated_at():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert upgrade_body.count("server_default=sa.func.now()") == 1
    assert "updated_at" not in upgrade_body
    assert "onupdate" not in upgrade_body


def test_migration_downgrade_drops_only_this_table():
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    assert downgrade_body.count("op.drop_table(") == 1
    assert 'op.drop_table("hotspot_risk_evaluation")' in downgrade_body


def test_migration_downgrade_does_not_drop_earlier_tables():
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    for table_name in (
        "area_type",
        "monitoring_area",
        "monitoring_zone",
        "hotspot_ingestion_run",
        "provider_sync_status",
        "satellite_hotspot",
        "app_user",
        "user_session",
        "audit_log",
        "permanent_heat_source",
        "burn_permission",
        "risk_scoring_policy",
        "risk_scoring_policy_band",
    ):
        assert f'op.drop_table("{table_name}")' not in downgrade_body


def test_migration_downgrade_uses_only_drop_table():
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    assert "op.drop_index(" not in downgrade_body
    assert "op.drop_column(" not in downgrade_body
    assert "op.drop_constraint(" not in downgrade_body
    assert "op.alter_column(" not in downgrade_body


def test_migration_does_not_import_app_constants():
    # This project's convention: a historical migration must never depend
    # on a mutable application constant (see 0007/0008).
    source = _read_migration_source()
    assert "\nfrom app." not in source
    assert "\nimport app." not in source


def test_migration_has_no_functional_guts_ess_reference():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    for body in (upgrade_body, downgrade_body):
        assert "guts-ess" not in body.lower()
        assert "guts_ess" not in body.lower()
        assert "check-in" not in body.lower()
        assert "GutsWebServer" not in body


def test_existing_migrations_0001_through_0008_are_unmodified():
    versions_dir = MIGRATION_PATH.parent
    expected_head_markers = {
        "0001_phase1_foundation.py": 'revision: str = "0001_phase1_foundation"',
        "0002_hotspot_foundation.py": 'down_revision: Union[str, None] = "0001_phase1_foundation"',
        "0003_auth_foundation.py": 'down_revision: Union[str, None] = "0002_hotspot_foundation"',
        "0004_audit_logging.py": 'down_revision: Union[str, None] = "0003_auth_foundation"',
        "0005_expand_boundary_version.py": (
            'down_revision: Union[str, None] = "0004_audit_logging"'
        ),
        "0006_monitoring_zone.py": (
            'down_revision: Union[str, None] = "0005_expand_boundary_version"'
        ),
        "0007_heat_source_permission.py": 'down_revision: Union[str, None] = "0006_monitoring_zone"',
        "0008_risk_scoring_policy.py": 'down_revision: Union[str, None] = "0007_heat_source_permission"',
    }
    for filename, marker in expected_head_markers.items():
        source = (versions_dir / filename).read_text(encoding="utf-8")
        assert marker in source
