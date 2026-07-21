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
    / "0001_phase1_foundation.py"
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


def test_migration_revision_has_no_down_revision():
    source = _read_migration_source()
    assert 'revision: str = "0001_phase1_foundation"' in source
    assert "down_revision: Union[str, None] = None" in source


def test_migration_upgrade_creates_area_type_before_monitoring_area():
    # monitoring_area has no FK to area_type at this phase, but the
    # required creation order is area_type first regardless.
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    area_type_index = upgrade_body.index('op.create_table(\n        "area_type"')
    monitoring_area_index = upgrade_body.index('op.create_table(\n        "monitoring_area"')
    assert area_type_index < monitoring_area_index


def test_migration_downgrade_drops_monitoring_area_before_area_type():
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    monitoring_area_index = downgrade_body.index('op.drop_table("monitoring_area")')
    area_type_index = downgrade_body.index('op.drop_table("area_type")')
    assert monitoring_area_index < area_type_index


def test_migration_monitoring_area_excludes_phase_2_1_boundary_columns():
    # boundary_source/boundary_version belong to revision 0002 -- this
    # revision reproduces the Phase 1 schema exactly, before those columns
    # existed.
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    monitoring_area_start = upgrade_body.index('op.create_table(\n        "monitoring_area"')
    monitoring_area_call = upgrade_body[monitoring_area_start:]
    closing_paren = monitoring_area_call.index("\n    )\n")
    monitoring_area_call = monitoring_area_call[: closing_paren + len("\n    )\n")]

    assert "boundary_source" not in monitoring_area_call
    assert "boundary_version" not in monitoring_area_call


def test_migration_area_type_has_documented_columns():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    for column in (
        '"area_type_id"',
        '"type_code"',
        '"type_name"',
        '"description"',
        '"map_color"',
        '"default_risk_score"',
        '"default_alert_action"',
        '"is_active"',
        '"created_at"',
        '"updated_at"',
    ):
        assert column in upgrade_body


def test_migration_monitoring_area_has_documented_columns():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    for column in (
        '"monitoring_area_id"',
        '"area_code"',
        '"area_name"',
        '"province_name"',
        '"district_name"',
        '"boundary_geojson"',
        '"buffer_meter"',
        '"is_active"',
        '"created_at"',
        '"updated_at"',
    ):
        assert column in upgrade_body


def test_migration_has_no_foreign_keys():
    # Neither area_type nor monitoring_area is documented with a foreign
    # key at this phase (README.md section 15).
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "ForeignKeyConstraint" not in upgrade_body
    assert "ForeignKey(" not in upgrade_body


def test_migration_has_no_check_constraints():
    # No CheckConstraint is documented for area_type or monitoring_area at
    # this phase -- range validation for buffer_meter/default_risk_score is
    # Pydantic-schema-level only, not a DB-level CHECK.
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "CheckConstraint" not in upgrade_body


def test_migration_unique_columns_match_models():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert 'sa.Column("type_code", sa.String(length=50), nullable=False, unique=True)' in upgrade_body
    assert 'sa.Column("area_code", sa.String(length=50), nullable=False, unique=True)' in upgrade_body
