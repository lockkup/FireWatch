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
    / "0004_audit_logging.py"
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


def test_migration_revision_points_to_auth_foundation():
    source = _read_migration_source()
    assert 'revision: str = "0004_audit_logging"' in source
    assert 'down_revision: Union[str, None] = "0003_auth_foundation"' in source


def test_migration_revision_identifier_fits_alembic_version_column():
    # alembic_version.version_num is VARCHAR(32) by default -- a longer
    # revision id causes `alembic upgrade head` to apply all DDL
    # successfully and then fail while stamping alembic_version. See the
    # Phase 2.1 migration-chain correction report.
    source = _read_migration_source()
    start = source.index('revision: str = "') + len('revision: str = "')
    end = source.index('"', start)
    revision_id = source[start:end]
    assert revision_id == "0004_audit_logging"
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
    ):
        assert f'op.create_table(\n        "{table_name}"' not in upgrade_body


def test_migration_upgrade_creates_only_audit_log():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert 'op.create_table(\n        "audit_log"' in upgrade_body
    assert upgrade_body.count("op.create_table(") == 1


def test_migration_does_not_alter_existing_tables():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "op.add_column(" not in upgrade_body
    assert "op.drop_column(" not in upgrade_body
    assert "op.alter_column(" not in upgrade_body


def test_migration_downgrade_drops_only_audit_log():
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    assert 'op.drop_table("audit_log")' in downgrade_body
    assert downgrade_body.count("op.drop_table(") == 1
    for table_name in (
        "area_type",
        "monitoring_area",
        "hotspot_ingestion_run",
        "provider_sync_status",
        "satellite_hotspot",
        "app_user",
        "user_session",
    ):
        assert f'op.drop_table("{table_name}")' not in downgrade_body


def test_migration_downgrade_does_not_manually_drop_indexes():
    # MySQL's DROP TABLE removes a table's indexes (along with its FKs and
    # CHECK constraints) automatically -- see the Phase 2.1/2.2/2.4a
    # migration-downgrade correction reports for why explicitly dropping
    # an FK-backed index ahead of its table can fail under MySQL 8.4.
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    for index_name in (
        "ix_audit_log_request_id",
        "ix_audit_log_created_at",
        "ix_audit_log_resource_type_resource_id",
    ):
        assert f'op.drop_index("{index_name}"' not in downgrade_body


def test_migration_downgrade_uses_only_drop_table():
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    assert "op.drop_index(" not in downgrade_body
    assert "op.drop_column(" not in downgrade_body
    assert "op.drop_constraint(" not in downgrade_body


def test_migration_has_result_check_constraint():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "ck_audit_log_result" in upgrade_body
    assert "result IN ('success', 'failure')" in upgrade_body


def test_migration_foreign_key_to_app_user_matches_model():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "fk_audit_log_actor_user_id" in upgrade_body
    assert '["actor_user_id"]' in upgrade_body
    assert '["app_user.user_id"]' in upgrade_body


def test_migration_actor_user_id_is_nullable():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert 'sa.Column("actor_user_id", sa.Integer(), nullable=True)' in upgrade_body


def test_migration_uses_json_and_datetime_types():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert 'sa.Column("metadata_json", sa.JSON(), nullable=True)' in upgrade_body
    assert (
        'sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now())'
        in upgrade_body
    )


def test_migration_creates_all_three_indexes():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    for index_name in (
        "ix_audit_log_request_id",
        "ix_audit_log_created_at",
        "ix_audit_log_resource_type_resource_id",
    ):
        assert f'"{index_name}"' in upgrade_body


def test_migration_composite_index_covers_resource_type_and_resource_id():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    composite_index_position = upgrade_body.index("ix_audit_log_resource_type_resource_id")
    call_start = upgrade_body.rindex("op.create_index(", 0, composite_index_position)
    call_end = upgrade_body.index(")", composite_index_position) + 1
    call_text = upgrade_body[call_start:call_end]
    assert '"resource_type"' in call_text
    assert '"resource_id"' in call_text


def test_migration_does_not_declare_any_unique_index():
    # No column on audit_log requires uniqueness -- unlike app_user.username
    # or user_session.session_token_hash in earlier revisions, nothing
    # here should ever combine an inline unique=True with a separate
    # index (the redundant-index pattern corrected in Phase 2.4a).
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "unique=True" not in upgrade_body
    assert "unique=" not in upgrade_body


def test_migration_has_no_functional_guts_ess_reference():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    for body in (upgrade_body, downgrade_body):
        assert "guts-ess" not in body.lower()
        assert "guts_ess" not in body.lower()
        assert "check-in" not in body.lower()
        assert "GutsWebServer" not in body
