from pathlib import Path

# Source-text inspection only, matching test_migration_0010_risk_evaluation_worker.py's
# established convention -- upgrade()/downgrade() call alembic's `op.*`
# functions, which require a live MigrationContext to actually execute.
# These tests read the migration file as text and never import, execute,
# or connect to a database.
MIGRATION_PATH = (
    Path(__file__).resolve().parent.parent / "migrations" / "versions" / "0011_fire_alert.py"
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


def test_migration_revision_points_to_risk_evaluation_worker():
    source = _read_migration_source()
    assert 'revision: str = "0011_fire_alert"' in source
    assert 'down_revision: Union[str, None] = "0010_risk_evaluation_worker"' in source


def test_migration_revision_identifier_fits_alembic_version_column():
    source = _read_migration_source()
    start = source.index('revision: str = "') + len('revision: str = "')
    end = source.index('"', start)
    revision_id = source[start:end]
    assert revision_id == "0011_fire_alert"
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
        "hotspot_risk_evaluation",
        "risk_evaluation_worker_status",
    ):
        assert f'op.create_table(\n        "{table_name}"' not in upgrade_body


def test_migration_upgrade_creates_exactly_two_tables():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert 'op.create_table(\n        "fire_alert",' in upgrade_body
    assert 'op.create_table(\n        "alert_generation_worker_status",' in upgrade_body
    assert upgrade_body.count("op.create_table(") == 2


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


def test_migration_fire_alert_primary_key():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert '"alert_id", sa.Integer(), primary_key=True, autoincrement=True' in upgrade_body


def test_migration_fire_alert_unique_risk_evaluation_id():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert (
        'sa.UniqueConstraint("risk_evaluation_id", name="uq_fire_alert_risk_evaluation_id")'
        in upgrade_body
    )


def test_migration_fire_alert_foreign_keys_present():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert 'name="fk_fire_alert_risk_evaluation_id"' in upgrade_body
    assert 'name="fk_fire_alert_hotspot_id"' in upgrade_body
    assert 'name="fk_fire_alert_monitoring_area_id"' in upgrade_body
    assert 'name="fk_fire_alert_zone_id"' in upgrade_body
    assert upgrade_body.count("sa.ForeignKeyConstraint(") == 4


def test_migration_fire_alert_check_constraints_present():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "ck_fire_alert_type_values" in upgrade_body
    assert "'fire_risk'" in upgrade_body
    assert "ck_fire_alert_severity_values" in upgrade_body
    assert "'high', 'critical'" in upgrade_body
    assert "ck_fire_alert_status_values" in upgrade_body
    assert "'open', 'acknowledged', 'resolved'" in upgrade_body
    assert "ck_fire_alert_risk_score_range" in upgrade_body
    assert "risk_score >= 0 AND risk_score <= 100" in upgrade_body


def test_migration_fire_alert_indexes_present():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert 'op.create_index("ix_fire_alert_hotspot_id", "fire_alert", ["hotspot_id"])' in upgrade_body
    assert (
        'op.create_index("ix_fire_alert_monitoring_area_id", "fire_alert", ["monitoring_area_id"])'
        in upgrade_body
    )
    assert 'op.create_index("ix_fire_alert_zone_id", "fire_alert", ["zone_id"])' in upgrade_body


def test_migration_alert_generation_worker_status_worker_name_is_primary_key_string_column():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert '"worker_name", sa.String(length=50), primary_key=True' in upgrade_body


def test_migration_alert_generation_worker_status_last_status_check_present():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "ck_alert_generation_worker_status_last_status_values" in upgrade_body
    assert "'never_run', 'success', 'partial_failure', 'failed'" in upgrade_body


def test_migration_alert_generation_worker_status_consecutive_failures_check_present():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "ck_alert_generation_worker_status_failures_non_negative" in upgrade_body
    assert "consecutive_failures >= 0" in upgrade_body


def test_migration_alert_generation_worker_status_has_no_foreign_key():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    # fire_alert legitimately has 4 ForeignKeyConstraint(...) calls --
    # alert_generation_worker_status must add none of its own.
    assert upgrade_body.count("sa.ForeignKeyConstraint(") == 4


def test_migration_never_mentions_provider_sync_status_or_risk_evaluation_worker_status_table_creation():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert 'op.create_table(\n        "provider_sync_status"' not in upgrade_body
    assert 'op.create_table(\n        "risk_evaluation_worker_status"' not in upgrade_body


def test_migration_downgrade_drops_only_the_two_new_tables():
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    assert downgrade_body.count("op.drop_table(") == 2
    assert 'op.drop_table("fire_alert")' in downgrade_body
    assert 'op.drop_table("alert_generation_worker_status")' in downgrade_body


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
        "hotspot_risk_evaluation",
        "risk_evaluation_worker_status",
    ):
        assert f'op.drop_table("{table_name}")' not in downgrade_body


def test_migration_downgrade_uses_only_drop_table():
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    assert "op.drop_index(" not in downgrade_body
    assert "op.drop_column(" not in downgrade_body
    assert "op.drop_constraint(" not in downgrade_body
    assert "op.alter_column(" not in downgrade_body


def test_migration_does_not_import_app_constants():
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


def test_existing_migrations_0001_through_0010_are_unmodified():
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
        "0009_hotspot_risk_evaluation.py": 'down_revision: Union[str, None] = "0008_risk_scoring_policy"',
        "0010_risk_evaluation_worker.py": 'down_revision: Union[str, None] = "0009_hotspot_risk_evaluation"',
    }
    for filename, marker in expected_head_markers.items():
        source = (versions_dir / filename).read_text(encoding="utf-8")
        assert marker in source
