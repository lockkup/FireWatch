from pathlib import Path

# Source-text inspection only, matching test_migration_0007_heat_source_permission.py's
# established convention -- upgrade()/downgrade() call alembic's `op.*`
# functions, which require a live MigrationContext to actually execute.
# These tests read the migration file as text and never import, execute,
# or connect to a database. No Alembic upgrade/downgrade is ever invoked
# here.
MIGRATION_PATH = (
    Path(__file__).resolve().parent.parent
    / "migrations"
    / "versions"
    / "0008_risk_scoring_policy.py"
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


def test_migration_revision_points_to_heat_source_permission():
    source = _read_migration_source()
    assert 'revision: str = "0008_risk_scoring_policy"' in source
    assert 'down_revision: Union[str, None] = "0007_heat_source_permission"' in source


def test_migration_revision_identifier_fits_alembic_version_column():
    source = _read_migration_source()
    start = source.index('revision: str = "') + len('revision: str = "')
    end = source.index('"', start)
    revision_id = source[start:end]
    assert revision_id == "0008_risk_scoring_policy"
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
    ):
        assert f'op.create_table(\n        "{table_name}"' not in upgrade_body


def test_migration_upgrade_creates_exactly_the_two_policy_tables():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert 'op.create_table(\n        "risk_scoring_policy",' in upgrade_body
    assert 'op.create_table(\n        "risk_scoring_policy_band",' in upgrade_body
    assert upgrade_body.count("op.create_table(") == 2


def test_migration_does_not_create_hotspot_risk_evaluation_or_other_future_tables():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    for table_name in (
        "hotspot_risk_evaluation",
        "fire_event",
        "fire_alert",
        "fire_verification",
        "ai_analysis_result",
    ):
        assert table_name not in upgrade_body


def test_migration_does_not_seed_or_insert_any_row():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "op.bulk_insert(" not in upgrade_body
    assert "op.execute(" not in upgrade_body
    assert "phase3a-v1" not in upgrade_body
    assert "INSERT INTO" not in upgrade_body.upper()


def test_migration_does_not_alter_existing_tables():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "op.add_column(" not in upgrade_body
    assert "op.drop_column(" not in upgrade_body
    assert "op.alter_column(" not in upgrade_body


def test_migration_active_policy_slot_generated_expression_present():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert (
        'sa.Computed("CASE WHEN is_active = 1 THEN 1 ELSE NULL END", persisted=True)'
        in upgrade_body
    )
    assert '"active_policy_slot"' in upgrade_body
    assert "sa.SmallInteger()" in upgrade_body


def test_migration_policy_version_is_unique():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert (
        'sa.UniqueConstraint("policy_version", name="uq_risk_scoring_policy_version")'
        in upgrade_body
    )


def test_migration_active_policy_slot_is_unique():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert (
        'sa.UniqueConstraint("active_policy_slot", name="uq_risk_scoring_policy_active_slot")'
        in upgrade_body
    )


def test_migration_score_range_check_present():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "ck_risk_scoring_policy_score_range" in upgrade_body
    assert "score_min <= score_max" in upgrade_body


def test_migration_non_positive_adjustment_checks_present():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "ck_risk_scoring_policy_permanent_source_adjustment_non_positive" in upgrade_body
    assert "permanent_source_adjustment <= 0" in upgrade_body
    assert "ck_risk_scoring_policy_burn_permission_adjustment_non_positive" in upgrade_body
    assert "burn_permission_adjustment <= 0" in upgrade_body


def test_migration_band_score_range_check_present():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "ck_risk_scoring_policy_band_score_range" in upgrade_body
    assert "min_score <= max_score" in upgrade_body


def test_migration_band_name_unique_per_policy():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert (
        'sa.UniqueConstraint(\n            "policy_id", "band_name", '
        'name="uq_risk_scoring_policy_band_policy_band_name"\n        )' in upgrade_body
    )


def test_migration_band_foreign_key_targets_risk_scoring_policy():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "fk_risk_scoring_policy_band_policy_id" in upgrade_body
    assert '["risk_scoring_policy.policy_id"]' in upgrade_body
    assert '["policy_id"]' in upgrade_body


def test_migration_foreign_keys_have_no_explicit_ondelete():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "ondelete" not in upgrade_body


def test_migration_creates_expected_band_lookup_index():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert upgrade_body.count("op.create_index(") == 1
    assert '"ix_risk_scoring_policy_band_policy_min_max_lookup"' in upgrade_body
    index_pos = upgrade_body.index("ix_risk_scoring_policy_band_policy_min_max_lookup")
    call_start = upgrade_body.rindex("op.create_index(", 0, index_pos)
    call_end = upgrade_body.index(")", index_pos) + 1
    call_text = upgrade_body[call_start:call_end]
    assert '"policy_id", "min_score", "max_score"' in call_text


def test_migration_has_no_redundant_is_active_index():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    # The only op.create_index() call in this migration is the band
    # lookup index asserted above -- there is no separate index call for
    # is_active anywhere.
    assert upgrade_body.count("op.create_index(") == 1


def test_migration_created_at_present_on_both_tables_no_updated_at():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert upgrade_body.count('server_default=sa.func.now()') == 2
    assert "updated_at" not in upgrade_body
    assert "onupdate" not in upgrade_body


def test_migration_downgrade_drops_band_before_policy():
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    assert downgrade_body.count("op.drop_table(") == 2
    band_pos = downgrade_body.index('op.drop_table("risk_scoring_policy_band")')
    policy_pos = downgrade_body.index('op.drop_table("risk_scoring_policy")')
    assert band_pos < policy_pos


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
    # on a mutable application constant (see 0007_heat_source_permission.py).
    # Checked as actual import statement lines (start of line), not merely
    # absence of the substring "app." anywhere.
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


def test_existing_migrations_0001_through_0007_are_unmodified():
    # Byte-for-byte presence of a few load-bearing, previously-verified
    # markers from each earlier migration -- a full content diff isn't
    # available at test time, but any accidental edit to identifiers this
    # specific would be caught. Combined with test_migration_chain.py's
    # own broader chain-integrity assertions (which this file's addition
    # to migrations/versions/ must not break), this documents the intent
    # explicitly at the 0008 level too.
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
    }
    for filename, marker in expected_head_markers.items():
        source = (versions_dir / filename).read_text(encoding="utf-8")
        assert marker in source
