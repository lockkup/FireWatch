from pathlib import Path

# Source-text inspection only. upgrade()/downgrade() call alembic's `op.*`
# functions, which require a live MigrationContext to actually execute --
# importing this module doesn't run them, but calling them here would
# raise (or, unmocked, could attempt real DDL). These tests read the
# migration file as text and never import, execute, or connect to a
# database.
MIGRATION_PATH = (
    Path(__file__).resolve().parent.parent
    / "migrations"
    / "versions"
    / "0002_hotspot_foundation.py"
)


def _read_migration_source() -> str:
    return MIGRATION_PATH.read_text(encoding="utf-8")


def _function_body(source: str, function_name: str) -> str:
    """Slice out one top-level function's source text (from its `def` line
    up to the next top-level `def`, or end of file)."""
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


def test_migration_revision_points_to_phase1_foundation():
    source = _read_migration_source()
    assert 'revision: str = "0002_hotspot_foundation"' in source
    assert 'down_revision: Union[str, None] = "0001_phase1_foundation"' in source


def test_migration_revision_identifier_fits_alembic_version_column():
    # alembic_version.version_num is VARCHAR(32) by default -- a longer
    # revision id causes `alembic upgrade head` to apply all DDL
    # successfully and then fail while stamping alembic_version. See the
    # Phase 2.1 migration-chain correction report.
    source = _read_migration_source()
    start = source.index('revision: str = "') + len('revision: str = "')
    end = source.index('"', start)
    revision_id = source[start:end]
    assert revision_id == "0002_hotspot_foundation"
    assert len(revision_id) <= 32


def test_migration_does_not_recreate_phase1_tables():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert 'op.create_table(\n        "area_type"' not in upgrade_body
    assert 'op.create_table(\n        "monitoring_area"' not in upgrade_body


def test_migration_upgrade_creates_all_three_new_tables():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert 'op.create_table(\n        "hotspot_ingestion_run"' in upgrade_body
    assert 'op.create_table(\n        "provider_sync_status"' in upgrade_body
    assert 'op.create_table(\n        "satellite_hotspot"' in upgrade_body


def test_migration_creates_hotspot_ingestion_run_before_satellite_hotspot():
    # satellite_hotspot holds an FK to hotspot_ingestion_run.run_id, so the
    # parent must be created first within this revision.
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    ingestion_run_index = upgrade_body.index('op.create_table(\n        "hotspot_ingestion_run"')
    satellite_hotspot_index = upgrade_body.index('op.create_table(\n        "satellite_hotspot"')
    assert ingestion_run_index < satellite_hotspot_index


def test_migration_downgrade_drops_all_three_new_tables():
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    assert 'op.drop_table("hotspot_ingestion_run")' in downgrade_body
    assert 'op.drop_table("provider_sync_status")' in downgrade_body
    assert 'op.drop_table("satellite_hotspot")' in downgrade_body


def test_migration_downgrade_preserves_phase1_tables():
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    assert 'op.drop_table("area_type")' not in downgrade_body
    assert 'op.drop_table("monitoring_area")' not in downgrade_body


def test_migration_upgrade_adds_monitoring_area_boundary_columns():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert '"monitoring_area", sa.Column("boundary_source"' in upgrade_body
    assert '"monitoring_area", sa.Column("boundary_version"' in upgrade_body


def test_migration_downgrade_removes_monitoring_area_boundary_columns():
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    assert 'op.drop_column("monitoring_area", "boundary_version")' in downgrade_body
    assert 'op.drop_column("monitoring_area", "boundary_source")' in downgrade_body


def test_migration_downgrade_drops_satellite_hotspot_before_its_parent_tables():
    # satellite_hotspot holds FKs to both monitoring_area and
    # hotspot_ingestion_run, so it must be dropped first -- otherwise
    # MySQL/InnoDB would refuse to drop the still-referenced parent
    # tables, and the boundary columns couldn't be removed from
    # monitoring_area while satellite_hotspot's FK into it still exists.
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    satellite_hotspot_drop_index = downgrade_body.index('op.drop_table("satellite_hotspot")')
    provider_sync_status_drop_index = downgrade_body.index(
        'op.drop_table("provider_sync_status")'
    )
    ingestion_run_drop_index = downgrade_body.index('op.drop_table("hotspot_ingestion_run")')
    boundary_version_drop_index = downgrade_body.index(
        'op.drop_column("monitoring_area", "boundary_version")'
    )
    boundary_source_drop_index = downgrade_body.index(
        'op.drop_column("monitoring_area", "boundary_source")'
    )

    assert satellite_hotspot_drop_index < provider_sync_status_drop_index
    assert provider_sync_status_drop_index < ingestion_run_drop_index
    assert ingestion_run_drop_index < boundary_version_drop_index
    assert boundary_version_drop_index < boundary_source_drop_index


def test_migration_downgrade_does_not_manually_drop_satellite_hotspot_indexes():
    # MySQL's DROP TABLE removes a table's indexes (along with its FKs,
    # unique constraints, and CHECK constraints) automatically. Explicitly
    # dropping ix_satellite_hotspot_ingestion_run_id ahead of the table
    # previously failed under MySQL 8.4 with OperationalError 1553
    # ("needed in a foreign key constraint"), since InnoDB refuses to drop
    # an index still backing a live FK constraint -- see the Phase 2.1
    # migration-downgrade correction report. Isolated to the downgrade()
    # body only, so this doesn't accidentally match the (correct) index
    # creation calls in upgrade().
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    for index_name in (
        "ix_satellite_hotspot_scope_detected_at",
        "ix_satellite_hotspot_ingestion_run_id",
        "ix_satellite_hotspot_monitoring_area_id",
        "ix_satellite_hotspot_provider_source_dataset",
        "ix_satellite_hotspot_detected_at_utc",
    ):
        assert f'op.drop_index("{index_name}"' not in downgrade_body


def test_migration_downgrade_does_not_manually_drop_hotspot_ingestion_run_index():
    # ix_hotspot_ingestion_run_provider_started_at is removed automatically
    # by op.drop_table("hotspot_ingestion_run"); no separate op.drop_index
    # call for it should exist in downgrade().
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    assert 'op.drop_index("ix_hotspot_ingestion_run_provider_started_at"' not in downgrade_body


def test_migration_downgrade_uses_only_drop_table_and_drop_column():
    # downgrade() should be composed entirely of op.drop_table(...) and
    # op.drop_column(...) calls -- no op.drop_index or op.drop_constraint,
    # confirming no manual index/constraint teardown was reintroduced.
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    assert "op.drop_index(" not in downgrade_body
    assert "op.drop_constraint(" not in downgrade_body


def test_migration_uses_char_for_dedup_fingerprint():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert 'sa.Column("dedup_fingerprint", sa.CHAR(length=64), nullable=False)' in upgrade_body
    assert "sa.String(length=64)" not in upgrade_body


def test_migration_has_provider_sync_status_consecutive_failures_check():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "ck_provider_sync_status_consecutive_failures_non_negative" in upgrade_body
    assert "consecutive_failures >= 0" in upgrade_body


def test_migration_has_satellite_hotspot_day_night_check():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "ck_satellite_hotspot_day_night_values" in upgrade_body
    assert "day_night IS NULL OR day_night IN ('D', 'N')" in upgrade_body


def test_migration_has_satellite_hotspot_latitude_range_check():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "ck_satellite_hotspot_latitude_range" in upgrade_body
    assert "latitude >= -90 AND latitude <= 90" in upgrade_body


def test_migration_has_satellite_hotspot_longitude_range_check():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "ck_satellite_hotspot_longitude_range" in upgrade_body
    assert "longitude >= -180 AND longitude <= 180" in upgrade_body


def test_migration_has_satellite_hotspot_confidence_normalized_range_check():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "ck_satellite_hotspot_confidence_normalized_range" in upgrade_body
    assert (
        "confidence_normalized IS NULL OR confidence_normalized BETWEEN 0 AND 100"
        in upgrade_body
    )


def test_migration_foreign_key_names_match_models():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "fk_hotspot_ingestion_run_monitoring_area_id" in upgrade_body
    assert "fk_satellite_hotspot_monitoring_area_id" in upgrade_body
    assert "fk_satellite_hotspot_ingestion_run_id" in upgrade_body


def test_migration_upgrade_still_creates_all_indexes():
    # Confirms upgrade() was left unchanged by the downgrade correction:
    # every index it creates must still be present.
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    for index_name in (
        "ix_hotspot_ingestion_run_provider_started_at",
        "ix_satellite_hotspot_detected_at_utc",
        "ix_satellite_hotspot_provider_source_dataset",
        "ix_satellite_hotspot_monitoring_area_id",
        "ix_satellite_hotspot_ingestion_run_id",
        "ix_satellite_hotspot_scope_detected_at",
    ):
        assert f'op.create_index(\n        "{index_name}"' in upgrade_body


def test_migration_dedup_fingerprint_unique_constraint_is_singular():
    # Exactly one UniqueConstraint for dedup_fingerprint, and no separate
    # non-unique Index() also targeting it.
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert upgrade_body.count("uq_satellite_hotspot_dedup_fingerprint") == 1
    assert 'Index("ix_satellite_hotspot_dedup_fingerprint"' not in upgrade_body
