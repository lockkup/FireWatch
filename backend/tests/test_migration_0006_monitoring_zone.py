from pathlib import Path

# Source-text inspection only. upgrade()/downgrade() call alembic's `op.*`
# functions, which require a live MigrationContext to actually execute --
# importing this module doesn't run them, but calling them here would
# raise (or, unmocked, could attempt real DDL). These tests read the
# migration file as text and never import, execute, or connect to a
# database. No Alembic upgrade/downgrade is ever invoked here.
MIGRATION_PATH = (
    Path(__file__).resolve().parent.parent
    / "migrations"
    / "versions"
    / "0006_monitoring_zone.py"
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


def test_migration_revision_points_to_expand_boundary_version():
    source = _read_migration_source()
    assert 'revision: str = "0006_monitoring_zone"' in source
    assert 'down_revision: Union[str, None] = "0005_expand_boundary_version"' in source


def test_migration_revision_identifier_fits_alembic_version_column():
    source = _read_migration_source()
    start = source.index('revision: str = "') + len('revision: str = "')
    end = source.index('"', start)
    revision_id = source[start:end]
    assert revision_id == "0006_monitoring_zone"
    assert len(revision_id) <= 32


def test_migration_does_not_recreate_earlier_tables():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    for table_name in (
        "area_type",
        "monitoring_area",
        "hotspot_ingestion_run",
        "provider_sync_status",
        "satellite_hotspot",
        "app_user",
        "user_session",
        "audit_log",
    ):
        assert f'op.create_table(\n        "{table_name}"' not in upgrade_body


def test_migration_upgrade_creates_only_monitoring_zone():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert 'op.create_table(\n        "monitoring_zone"' in upgrade_body
    assert upgrade_body.count("op.create_table(") == 1


def test_migration_does_not_alter_existing_tables():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "op.add_column(" not in upgrade_body
    assert "op.drop_column(" not in upgrade_body
    assert "op.alter_column(" not in upgrade_body


def test_migration_downgrade_drops_only_monitoring_zone():
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    assert 'op.drop_table("monitoring_zone")' in downgrade_body
    assert downgrade_body.count("op.drop_table(") == 1
    for table_name in (
        "area_type",
        "monitoring_area",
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


def test_migration_has_both_foreign_keys():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "fk_monitoring_zone_monitoring_area_id" in upgrade_body
    assert '["monitoring_area_id"]' in upgrade_body
    assert '["monitoring_area.monitoring_area_id"]' in upgrade_body
    assert "fk_monitoring_zone_area_type_id" in upgrade_body
    assert '["area_type_id"]' in upgrade_body
    assert '["area_type.area_type_id"]' in upgrade_body


def test_migration_foreign_keys_have_no_explicit_ondelete():
    # Restrictive deletion behavior consistent with soft deactivation --
    # no existing FK in this migration chain uses an explicit ondelete=
    # (default RESTRICT-like behavior); monitoring_zone follows the same
    # convention rather than CASCADE/SET NULL.
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "ondelete" not in upgrade_body


def test_migration_geometry_type_check_constraint():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "ck_monitoring_zone_geometry_type" in upgrade_body
    assert "geometry_type IN ('polygon', 'circle', 'line')" in upgrade_body


def test_migration_point_is_not_an_accepted_geometry_type():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    check_start = upgrade_body.index("ck_monitoring_zone_geometry_type")
    check_call_start = upgrade_body.rindex("sa.CheckConstraint(", 0, check_start)
    check_call_end = upgrade_body.index(")", check_start) + 1
    check_text = upgrade_body[check_call_start:check_call_end]
    assert "'point'" not in check_text


def test_migration_shape_specific_field_check_constraint():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "ck_monitoring_zone_shape_specific_fields" in upgrade_body
    assert "geometry_type = 'polygon' AND radius_meter IS NULL AND buffer_meter IS NULL" in upgrade_body
    assert "geometry_type = 'circle' AND radius_meter IS NOT NULL AND radius_meter > 0" in upgrade_body
    assert "geometry_type = 'line' AND buffer_meter IS NOT NULL AND buffer_meter > 0" in upgrade_body


def test_migration_shape_specific_check_requires_explicit_not_null_for_circle_and_line():
    # MySQL's CHECK constraints treat `radius_meter > 0` as UNKNOWN (not
    # a violation) when radius_meter IS NULL -- an explicit IS NOT NULL
    # guard is required, not redundant, or a circle/line row could omit
    # its required metric field entirely and still pass (confirmed by a
    # disposable-MySQL scratch validation during Phase 2.7A).
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "radius_meter IS NOT NULL AND radius_meter > 0" in upgrade_body
    assert "buffer_meter IS NOT NULL AND buffer_meter > 0" in upgrade_body


def test_migration_risk_score_adjustment_range_check_constraint():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "ck_monitoring_zone_risk_score_adjustment_range" in upgrade_body
    assert "risk_score_adjustment >= -100 AND risk_score_adjustment <= 100" in upgrade_body


def test_migration_center_latitude_longitude_range_check_constraints():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "ck_monitoring_zone_center_latitude_range" in upgrade_body
    assert "center_latitude >= -90 AND center_latitude <= 90" in upgrade_body
    assert "ck_monitoring_zone_center_longitude_range" in upgrade_body
    assert "center_longitude >= -180 AND center_longitude <= 180" in upgrade_body


def test_migration_geometry_geojson_and_version_are_not_null():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert 'sa.Column("geometry_geojson", sa.JSON(), nullable=False)' in upgrade_body
    assert 'sa.Column("geometry_version", sa.CHAR(length=64), nullable=False)' in upgrade_body


def test_migration_radius_and_buffer_meter_are_nullable():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert 'sa.Column("radius_meter", sa.Numeric(10, 2), nullable=True)' in upgrade_body
    assert 'sa.Column("buffer_meter", sa.Numeric(10, 2), nullable=True)' in upgrade_body


def test_migration_priority_defaults_to_zero():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert 'sa.Column("priority", sa.Integer(), nullable=False, server_default="0")' in upgrade_body


def test_migration_risk_score_adjustment_defaults_to_zero():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert (
        'sa.Column("risk_score_adjustment", sa.Integer(), nullable=False, server_default="0")'
        in upgrade_body
    )


def test_migration_includes_is_active_created_at_updated_at():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert 'sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true())' in upgrade_body
    assert (
        'sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now())'
        in upgrade_body
    )
    assert "updated_at" in upgrade_body
    assert "onupdate=sa.func.now()" in upgrade_body


def test_migration_does_not_declare_zone_name_uniqueness():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "unique=True" not in upgrade_body
    assert "UniqueConstraint" not in upgrade_body


def test_migration_creates_expected_indexes():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    for index_name in (
        "ix_monitoring_zone_monitoring_area_id",
        "ix_monitoring_zone_area_type_id",
        "ix_monitoring_zone_area_active_lookup",
    ):
        assert f'"{index_name}"' in upgrade_body
    composite_index_position = upgrade_body.index("ix_monitoring_zone_area_active_lookup")
    call_start = upgrade_body.rindex("op.create_index(", 0, composite_index_position)
    call_end = upgrade_body.index(")", composite_index_position) + 1
    call_text = upgrade_body[call_start:call_end]
    assert '"monitoring_area_id"' in call_text
    assert '"is_active"' in call_text


def test_migration_has_no_functional_guts_ess_reference():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    for body in (upgrade_body, downgrade_body):
        assert "guts-ess" not in body.lower()
        assert "guts_ess" not in body.lower()
        assert "check-in" not in body.lower()
        assert "GutsWebServer" not in body
