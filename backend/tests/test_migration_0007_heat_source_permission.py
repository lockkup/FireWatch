from pathlib import Path

# Source-text inspection only, matching test_migration_0006_monitoring_zone.py's
# established convention -- upgrade()/downgrade() call alembic's `op.*`
# functions, which require a live MigrationContext to actually execute.
# These tests read the migration file as text and never import, execute,
# or connect to a database. No Alembic upgrade/downgrade is ever invoked
# here.
MIGRATION_PATH = (
    Path(__file__).resolve().parent.parent
    / "migrations"
    / "versions"
    / "0007_heat_source_permission.py"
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


def test_migration_revision_points_to_monitoring_zone():
    source = _read_migration_source()
    assert 'revision: str = "0007_heat_source_permission"' in source
    assert 'down_revision: Union[str, None] = "0006_monitoring_zone"' in source


def test_migration_revision_identifier_fits_alembic_version_column():
    source = _read_migration_source()
    start = source.index('revision: str = "') + len('revision: str = "')
    end = source.index('"', start)
    revision_id = source[start:end]
    assert revision_id == "0007_heat_source_permission"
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
    ):
        assert f'op.create_table(\n        "{table_name}"' not in upgrade_body


def test_migration_upgrade_creates_exactly_two_tables():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert 'op.create_table(\n        "permanent_heat_source"' in upgrade_body
    assert 'op.create_table(\n        "burn_permission"' in upgrade_body
    assert upgrade_body.count("op.create_table(") == 2


def test_migration_does_not_alter_existing_tables():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "op.add_column(" not in upgrade_body
    assert "op.drop_column(" not in upgrade_body
    assert "op.alter_column(" not in upgrade_body


def test_migration_downgrade_drops_burn_permission_before_permanent_heat_source():
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    assert downgrade_body.count("op.drop_table(") == 2
    burn_permission_pos = downgrade_body.index('op.drop_table("burn_permission")')
    permanent_heat_source_pos = downgrade_body.index('op.drop_table("permanent_heat_source")')
    assert burn_permission_pos < permanent_heat_source_pos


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
    ):
        assert f'op.drop_table("{table_name}")' not in downgrade_body


def test_migration_downgrade_uses_only_drop_table():
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    assert "op.drop_index(" not in downgrade_body
    assert "op.drop_column(" not in downgrade_body
    assert "op.drop_constraint(" not in downgrade_body
    assert "op.alter_column(" not in downgrade_body


def test_migration_foreign_keys_target_monitoring_zone():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "fk_permanent_heat_source_zone_id" in upgrade_body
    assert "fk_burn_permission_zone_id" in upgrade_body
    assert upgrade_body.count('["monitoring_zone.zone_id"]') == 2
    assert upgrade_body.count('["zone_id"]') == 2


def test_migration_foreign_keys_have_no_explicit_ondelete():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "ondelete" not in upgrade_body


def test_migration_permanent_heat_source_required_columns_present():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    for column_snippet in (
        'sa.Column("source_id", sa.Integer(), primary_key=True, autoincrement=True)',
        'sa.Column("zone_id", sa.Integer(), nullable=False)',
        'sa.Column("source_name", sa.String(length=150), nullable=False)',
        'sa.Column("source_type", sa.String(length=30), nullable=False)',
        "sa.Column(\"latitude\", sa.Numeric(9, 6), nullable=False)",
        "sa.Column(\"longitude\", sa.Numeric(9, 6), nullable=False)",
        "sa.Column(\"radius_meter\", sa.Numeric(10, 2), nullable=False)",
        'sa.Column("normal_start_time", sa.Time(), nullable=True)',
        'sa.Column("normal_end_time", sa.Time(), nullable=True)',
        "sa.Column(\"normal_frp_min\", sa.Numeric(8, 2), nullable=True)",
        "sa.Column(\"normal_frp_max\", sa.Numeric(8, 2), nullable=True)",
        'sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true())',
    ):
        assert column_snippet in upgrade_body


def test_migration_burn_permission_required_columns_present():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    for column_snippet in (
        'sa.Column("permission_id", sa.Integer(), primary_key=True, autoincrement=True)',
        'sa.Column("zone_id", sa.Integer(), nullable=False)',
        'sa.Column("approval_reference", sa.String(length=100), nullable=False)',
        'sa.Column("permission_type", sa.String(length=50), nullable=False)',
        'sa.Column("start_datetime", sa.DateTime(), nullable=False)',
        'sa.Column("end_datetime", sa.DateTime(), nullable=False)',
        'sa.Column("responsible_name", sa.String(length=150), nullable=False)',
        'sa.Column("contact_phone", sa.String(length=20), nullable=True)',
        'sa.Column(\n            "permission_status", sa.String(length=20), nullable=False, '
        'server_default="pending"\n        )',
    ):
        assert column_snippet in upgrade_body


def test_migration_burn_permission_has_no_is_active_or_geometry_columns():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    burn_permission_start = upgrade_body.index('op.create_table(\n        "burn_permission"')
    burn_permission_call_end = upgrade_body.index("\n    )\n", burn_permission_start)
    burn_permission_text = upgrade_body[burn_permission_start:burn_permission_call_end]
    assert "is_active" not in burn_permission_text
    assert "geometry" not in burn_permission_text.lower()


def test_migration_created_at_updated_at_present_on_both_tables():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert upgrade_body.count('server_default=sa.func.now()') >= 4
    assert upgrade_body.count("onupdate=sa.func.now()") == 2


def test_migration_permanent_heat_source_check_constraints_present():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "ck_permanent_heat_source_latitude_range" in upgrade_body
    assert "latitude >= -90 AND latitude <= 90" in upgrade_body
    assert "ck_permanent_heat_source_longitude_range" in upgrade_body
    assert "longitude >= -180 AND longitude <= 180" in upgrade_body
    assert "ck_permanent_heat_source_radius_meter_positive" in upgrade_body
    assert "radius_meter > 0" in upgrade_body
    assert "ck_permanent_heat_source_source_type" in upgrade_body
    assert "source_type IN ('factory', 'incinerator', 'waste_site', " in upgrade_body
    assert "'regular_burn_point', 'other')" in upgrade_body
    assert "ck_permanent_heat_source_normal_time_paired" in upgrade_body
    assert "(normal_start_time IS NULL AND normal_end_time IS NULL)" in upgrade_body
    assert (
        "OR (normal_start_time IS NOT NULL AND normal_end_time IS NOT NULL)" in upgrade_body
    )
    assert "ck_permanent_heat_source_normal_frp_paired" in upgrade_body
    assert "(normal_frp_min IS NULL AND normal_frp_max IS NULL)" in upgrade_body
    assert "OR (normal_frp_min IS NOT NULL AND normal_frp_max IS NOT NULL)" in upgrade_body
    assert "ck_permanent_heat_source_normal_frp_range" in upgrade_body
    assert "normal_frp_min IS NULL" in upgrade_body
    assert "OR (normal_frp_min >= 0 AND normal_frp_max >= normal_frp_min)" in upgrade_body


def test_migration_does_not_require_normal_start_before_end():
    # Approved decision: an overnight operating window (e.g. 22:00-04:00)
    # can cross midnight, so no CHECK ties normal_start_time < normal_end_time.
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "normal_start_time <" not in upgrade_body
    assert "normal_start_time <=" not in upgrade_body


def test_migration_burn_permission_check_constraints_present():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "ck_burn_permission_status" in upgrade_body
    assert "permission_status IN ('pending', 'approved', 'revoked', 'cancelled')" in upgrade_body
    assert "ck_burn_permission_datetime_range" in upgrade_body
    assert "start_datetime < end_datetime" in upgrade_body


def test_migration_burn_permission_status_check_excludes_future_and_expired():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    check_start = upgrade_body.index("ck_burn_permission_status")
    check_call_start = upgrade_body.rindex("sa.CheckConstraint(", 0, check_start)
    check_call_end = upgrade_body.index(")", check_start) + 1
    check_text = upgrade_body[check_call_start:check_call_end]
    assert "future" not in check_text
    assert "expired" not in check_text


def test_migration_does_not_declare_uniqueness():
    # Approved decisions: overlapping sources and overlapping permits are
    # both allowed; approval_reference is not globally unique.
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "unique=True" not in upgrade_body
    assert "UniqueConstraint" not in upgrade_body


def test_migration_creates_expected_indexes():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert '"ix_permanent_heat_source_zone_active_lookup"' in upgrade_body
    assert '"ix_burn_permission_zone_status_datetime_lookup"' in upgrade_body
    assert upgrade_body.count("op.create_index(") == 2

    phs_index_pos = upgrade_body.index("ix_permanent_heat_source_zone_active_lookup")
    phs_call_start = upgrade_body.rindex("op.create_index(", 0, phs_index_pos)
    phs_call_end = upgrade_body.index(")", phs_index_pos) + 1
    phs_call_text = upgrade_body[phs_call_start:phs_call_end]
    assert '"zone_id", "is_active"' in phs_call_text

    bp_index_pos = upgrade_body.index("ix_burn_permission_zone_status_datetime_lookup")
    bp_call_start = upgrade_body.rindex("op.create_index(", 0, bp_index_pos)
    bp_call_end = upgrade_body.index(")", bp_index_pos) + 1
    bp_call_text = upgrade_body[bp_call_start:bp_call_end]
    assert '"zone_id", "permission_status", "start_datetime", "end_datetime"' in bp_call_text


def test_migration_does_not_import_app_constants():
    # This project's convention: a historical migration must never depend
    # on a mutable application constant (see 0006_monitoring_zone.py,
    # which hardcodes every literal). 0007 must do the same. Checked as
    # actual import statement lines (start of line), not merely absence
    # of the substring "app." anywhere -- the module docstring itself
    # discusses this convention in prose and legitimately contains
    # "app.core.constants" as text.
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
