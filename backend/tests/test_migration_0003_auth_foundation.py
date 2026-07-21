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
    / "0003_auth_foundation.py"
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


def test_migration_revision_points_to_hotspot_foundation():
    source = _read_migration_source()
    assert 'revision: str = "0003_auth_foundation"' in source
    assert 'down_revision: Union[str, None] = "0002_hotspot_foundation"' in source


def test_migration_revision_identifier_fits_alembic_version_column():
    # alembic_version.version_num is VARCHAR(32) by default -- a longer
    # revision id causes `alembic upgrade head` to apply all DDL
    # successfully and then fail while stamping alembic_version. See the
    # Phase 2.1 migration-chain correction report.
    source = _read_migration_source()
    start = source.index('revision: str = "') + len('revision: str = "')
    end = source.index('"', start)
    revision_id = source[start:end]
    assert revision_id == "0003_auth_foundation"
    assert len(revision_id) <= 32


def test_migration_does_not_recreate_earlier_tables():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    for table_name in (
        "area_type",
        "monitoring_area",
        "hotspot_ingestion_run",
        "provider_sync_status",
        "satellite_hotspot",
    ):
        assert f'op.create_table(\n        "{table_name}"' not in upgrade_body


def test_migration_upgrade_creates_only_app_user_and_user_session():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert 'op.create_table(\n        "app_user"' in upgrade_body
    assert 'op.create_table(\n        "user_session"' in upgrade_body
    assert upgrade_body.count("op.create_table(") == 2


def test_migration_does_not_create_audit_log():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "audit_log" not in upgrade_body


def test_migration_creates_app_user_before_user_session():
    # user_session holds an FK to app_user.user_id, so the parent must be
    # created first within this revision.
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    app_user_index = upgrade_body.index('op.create_table(\n        "app_user"')
    user_session_index = upgrade_body.index('op.create_table(\n        "user_session"')
    assert app_user_index < user_session_index


def test_migration_downgrade_drops_both_new_tables():
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    assert 'op.drop_table("user_session")' in downgrade_body
    assert 'op.drop_table("app_user")' in downgrade_body


def test_migration_downgrade_drops_user_session_before_app_user():
    # user_session's FK targets app_user, so it must be dropped first --
    # otherwise MySQL/InnoDB would refuse to drop the still-referenced
    # parent table.
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    user_session_drop_index = downgrade_body.index('op.drop_table("user_session")')
    app_user_drop_index = downgrade_body.index('op.drop_table("app_user")')
    assert user_session_drop_index < app_user_drop_index


def test_migration_downgrade_preserves_earlier_tables():
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    for table_name in (
        "area_type",
        "monitoring_area",
        "hotspot_ingestion_run",
        "provider_sync_status",
        "satellite_hotspot",
    ):
        assert f'op.drop_table("{table_name}")' not in downgrade_body


def test_migration_downgrade_does_not_manually_drop_user_session_indexes():
    # MySQL's DROP TABLE removes a table's indexes (along with its FKs and
    # unique constraints) automatically. Explicitly dropping
    # ix_user_session_user_id ahead of the table previously failed under
    # MySQL 8.4 with OperationalError 1553 ("needed in a foreign key
    # constraint"), since InnoDB refuses to drop an index still backing a
    # live FK constraint -- see the Phase 2.1/2.2 migration-downgrade
    # correction reports. Isolated to the downgrade() body only, so this
    # doesn't accidentally match the (correct) index creation calls in
    # upgrade().
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    for index_name in (
        "ix_app_user_username",
        "ix_user_session_user_id",
        "ix_user_session_session_token_hash",
        "ix_user_session_expires_at",
    ):
        assert f'op.drop_index("{index_name}"' not in downgrade_body


def test_migration_downgrade_uses_only_drop_table():
    # downgrade() should be composed entirely of op.drop_table(...) calls
    # -- no op.drop_index, op.drop_column, or op.drop_constraint,
    # confirming no manual index/constraint teardown was introduced.
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    assert "op.drop_index(" not in downgrade_body
    assert "op.drop_column(" not in downgrade_body
    assert "op.drop_constraint(" not in downgrade_body


def test_migration_has_app_user_role_check():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "ck_app_user_role" in upgrade_body
    assert "role IN ('admin', 'operator', 'field_officer', 'viewer')" in upgrade_body


def test_migration_has_app_user_failed_login_count_check():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "ck_app_user_failed_login_count_non_negative" in upgrade_body
    assert "failed_login_count >= 0" in upgrade_body


def test_migration_user_session_uses_char64_hashes_or_string64():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert 'sa.Column("session_token_hash", sa.String(length=64), nullable=False)' in upgrade_body
    assert 'sa.Column("csrf_token_hash", sa.String(length=64), nullable=False)' in upgrade_body


# ---- exactly one index per unique column (no redundant duplicate index) ----
#
# app_user.username and user_session.session_token_hash must each end up
# with exactly one index in the real MySQL table: a single named unique
# index created via op.create_index(..., unique=True). Previously, an
# inline unique=True on the sa.Column *plus* a separate op.create_index()
# call for the same column produced two indexes on MySQL (one implicit
# unique index from the inline constraint, one redundant named index) --
# see the Phase 2.4a security-review correction report. These tests fail
# if that regresses in either direction: the inline flag coming back, or
# the named index losing its unique=True.


def test_migration_username_column_has_no_inline_unique_flag():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert 'sa.Column("username", sa.String(length=50), nullable=False)' in upgrade_body
    assert 'sa.Column("username", sa.String(length=50), nullable=False, unique=True)' not in upgrade_body


def test_migration_session_token_hash_column_has_no_inline_unique_flag():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert 'sa.Column("session_token_hash", sa.String(length=64), nullable=False)' in upgrade_body
    assert (
        'sa.Column("session_token_hash", sa.String(length=64), nullable=False, unique=True)'
        not in upgrade_body
    )


def test_migration_username_index_is_a_single_named_unique_index():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert 'op.create_index("ix_app_user_username", "app_user", ["username"], unique=True)' in upgrade_body


def test_migration_session_token_hash_index_is_a_single_named_unique_index():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    index_name_position = upgrade_body.index('"ix_user_session_session_token_hash"')
    call_start = upgrade_body.rindex("op.create_index(", 0, index_name_position)
    call_end = upgrade_body.index(")", index_name_position) + 1
    call_text = upgrade_body[call_start:call_end]
    assert "unique=True" in call_text


def test_migration_does_not_create_two_indexes_for_the_same_unique_column():
    # Belt-and-suspenders regression guard, independent of the exact
    # source formatting used above: for each of these columns, "unique"
    # must appear exactly once in upgrade() in connection with that
    # column -- either as the column's own inline flag or as the
    # create_index() call's keyword, never both.
    upgrade_body = _function_body(_read_migration_source(), "upgrade")

    username_column_line = next(
        line for line in upgrade_body.splitlines() if '"username"' in line and "sa.Column(" in line
    )
    assert "unique" not in username_column_line
    username_index_block_start = upgrade_body.index("ix_app_user_username")
    username_index_block_end = upgrade_body.index(")", username_index_block_start) + 1
    assert upgrade_body[username_index_block_start:username_index_block_end].count("unique=True") == 1

    session_token_hash_column_line = next(
        line
        for line in upgrade_body.splitlines()
        if '"session_token_hash"' in line and "sa.Column(" in line
    )
    assert "unique" not in session_token_hash_column_line
    session_token_hash_index_block_start = upgrade_body.index("ix_user_session_session_token_hash")
    session_token_hash_index_block_end = (
        upgrade_body.index(")", session_token_hash_index_block_start) + 1
    )
    assert (
        upgrade_body[session_token_hash_index_block_start:session_token_hash_index_block_end].count(
            "unique=True"
        )
        == 1
    )


def test_migration_foreign_key_name_matches_model():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    assert "fk_user_session_user_id" in upgrade_body


def test_migration_upgrade_still_creates_all_indexes():
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    for index_name in (
        "ix_app_user_username",
        "ix_user_session_user_id",
        "ix_user_session_session_token_hash",
        "ix_user_session_expires_at",
    ):
        assert f'"{index_name}"' in upgrade_body


def test_migration_has_no_functional_guts_ess_reference():
    # The migration's own docstring names "GUTS ESS" by way of explaining
    # this table's *isolation* from it (mirroring the same documentation
    # style used in app/models/user.py) -- that mention is intentional and
    # not a violation. What must never appear is an actual functional
    # reference: a GUTS ESS filesystem path, connection string, or table
    # name used anywhere in upgrade()/downgrade().
    upgrade_body = _function_body(_read_migration_source(), "upgrade")
    downgrade_body = _function_body(_read_migration_source(), "downgrade")
    for body in (upgrade_body, downgrade_body):
        assert "guts-ess" not in body.lower()
        assert "guts_ess" not in body.lower()
        assert "check-in" not in body.lower()
        assert "GutsWebServer" not in body
