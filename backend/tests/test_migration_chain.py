from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

# Uses Alembic's ScriptDirectory to inspect revision graph metadata
# (revision ids, down_revision links, heads) by reading the migration
# scripts on disk. This never connects to a database: ScriptDirectory only
# parses migrations/versions/*.py for their revision/down_revision
# identifiers -- it does not invoke env.py, open a MigrationContext, or run
# any upgrade()/downgrade() function.
BACKEND_DIR = Path(__file__).resolve().parent.parent
VERSIONS_DIR = BACKEND_DIR / "migrations" / "versions"

# alembic_version.version_num is VARCHAR(32) by default. A revision id
# longer than this causes `alembic upgrade head` to apply all DDL
# successfully and then fail while stamping alembic_version -- see the
# Phase 2.1 migration-chain correction report.
ALEMBIC_VERSION_NUM_MAX_LENGTH = 32


def _script_directory() -> ScriptDirectory:
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    return ScriptDirectory.from_config(config)


def _read(filename: str) -> str:
    return (VERSIONS_DIR / filename).read_text(encoding="utf-8")


def test_exactly_fourteen_migration_files_exist():
    migration_files = sorted(p.name for p in VERSIONS_DIR.glob("*.py"))
    assert migration_files == [
        "0001_phase1_foundation.py",
        "0002_hotspot_foundation.py",
        "0003_auth_foundation.py",
        "0004_audit_logging.py",
        "0005_expand_boundary_version.py",
        "0006_monitoring_zone.py",
        "0007_heat_source_permission.py",
        "0008_risk_scoring_policy.py",
        "0009_hotspot_risk_evaluation.py",
        "0010_risk_evaluation_worker.py",
        "0011_fire_alert.py",
        "0012_fire_alert_lifecycle.py",
        "0013_fire_alert_user_state.py",
        "0014_fire_alert_verification.py",
    ]


def test_chain_has_exactly_fourteen_revisions():
    script = _script_directory()
    revisions = list(script.walk_revisions())
    assert len(revisions) == 14


def test_chain_has_exactly_one_head():
    script = _script_directory()
    heads = script.get_heads()
    assert heads == ["0014_fire_alert_verification"]


def test_all_revision_identifiers_fit_alembic_version_column():
    script = _script_directory()
    for revision in script.walk_revisions():
        assert len(revision.revision) <= ALEMBIC_VERSION_NUM_MAX_LENGTH, revision.revision


def test_revision_0001_has_no_down_revision():
    script = _script_directory()
    revision = script.get_revision("0001_phase1_foundation")
    assert revision.down_revision is None


def test_revision_0002_points_to_revision_0001():
    script = _script_directory()
    revision = script.get_revision("0002_hotspot_foundation")
    assert revision.down_revision == "0001_phase1_foundation"


def test_revision_0003_points_to_revision_0002():
    script = _script_directory()
    revision = script.get_revision("0003_auth_foundation")
    assert revision.down_revision == "0002_hotspot_foundation"


def test_revision_0004_points_to_revision_0003():
    script = _script_directory()
    revision = script.get_revision("0004_audit_logging")
    assert revision.down_revision == "0003_auth_foundation"


def test_revision_0005_points_to_revision_0004():
    script = _script_directory()
    revision = script.get_revision("0005_expand_boundary_version")
    assert revision.down_revision == "0004_audit_logging"


def test_revision_0006_points_to_revision_0005():
    script = _script_directory()
    revision = script.get_revision("0006_monitoring_zone")
    assert revision.down_revision == "0005_expand_boundary_version"


def test_revision_0007_points_to_revision_0006():
    script = _script_directory()
    revision = script.get_revision("0007_heat_source_permission")
    assert revision.down_revision == "0006_monitoring_zone"


def test_revision_0008_points_to_revision_0007():
    script = _script_directory()
    revision = script.get_revision("0008_risk_scoring_policy")
    assert revision.down_revision == "0007_heat_source_permission"


def test_revision_0009_points_to_revision_0008():
    script = _script_directory()
    revision = script.get_revision("0009_hotspot_risk_evaluation")
    assert revision.down_revision == "0008_risk_scoring_policy"


def test_revision_0010_points_to_revision_0009():
    script = _script_directory()
    revision = script.get_revision("0010_risk_evaluation_worker")
    assert revision.down_revision == "0009_hotspot_risk_evaluation"


def test_revision_0011_points_to_revision_0010():
    script = _script_directory()
    revision = script.get_revision("0011_fire_alert")
    assert revision.down_revision == "0010_risk_evaluation_worker"


def test_revision_0012_points_to_revision_0011():
    script = _script_directory()
    revision = script.get_revision("0012_fire_alert_lifecycle")
    assert revision.down_revision == "0011_fire_alert"


def test_revision_0013_points_to_revision_0012():
    script = _script_directory()
    revision = script.get_revision("0013_fire_alert_user_state")
    assert revision.down_revision == "0012_fire_alert_lifecycle"


def test_revision_0014_points_to_revision_0013():
    script = _script_directory()
    revision = script.get_revision("0014_fire_alert_verification")
    assert revision.down_revision == "0013_fire_alert_user_state"


def test_no_disconnected_or_branched_revisions():
    script = _script_directory()
    # A branched or disconnected chain would produce more than one head.
    assert len(script.get_heads()) == 1
    # Walking from the head must reach all fourteen revisions in order.
    ordered = [rev.revision for rev in script.walk_revisions()]
    assert ordered == [
        "0014_fire_alert_verification",
        "0013_fire_alert_user_state",
        "0012_fire_alert_lifecycle",
        "0011_fire_alert",
        "0010_risk_evaluation_worker",
        "0009_hotspot_risk_evaluation",
        "0008_risk_scoring_policy",
        "0007_heat_source_permission",
        "0006_monitoring_zone",
        "0005_expand_boundary_version",
        "0004_audit_logging",
        "0003_auth_foundation",
        "0002_hotspot_foundation",
        "0001_phase1_foundation",
    ]


def test_no_table_is_created_twice_across_the_chain():
    phase1_source = _read("0001_phase1_foundation.py")
    phase2_source = _read("0002_hotspot_foundation.py")
    phase3_source = _read("0003_auth_foundation.py")
    phase4_source = _read("0004_audit_logging.py")

    for table_name in ("area_type", "monitoring_area"):
        create_call = f'op.create_table(\n        "{table_name}"'
        assert phase1_source.count(create_call) == 1
        assert create_call not in phase2_source
        assert create_call not in phase3_source
        assert create_call not in phase4_source

    for table_name in ("hotspot_ingestion_run", "provider_sync_status", "satellite_hotspot"):
        create_call = f'op.create_table(\n        "{table_name}"'
        assert create_call not in phase1_source
        assert phase2_source.count(create_call) == 1
        assert create_call not in phase3_source
        assert create_call not in phase4_source

    for table_name in ("app_user", "user_session"):
        create_call = f'op.create_table(\n        "{table_name}"'
        assert create_call not in phase1_source
        assert create_call not in phase2_source
        assert phase3_source.count(create_call) == 1
        assert create_call not in phase4_source

    phase5_source = _read("0005_expand_boundary_version.py")
    phase6_source = _read("0006_monitoring_zone.py")

    create_call = 'op.create_table(\n        "audit_log"'
    assert create_call not in phase1_source
    assert create_call not in phase2_source
    assert create_call not in phase3_source
    assert phase4_source.count(create_call) == 1
    assert create_call not in phase5_source
    assert create_call not in phase6_source

    assert "op.create_table(" not in phase5_source

    create_call = 'op.create_table(\n        "monitoring_zone"'
    assert create_call not in phase1_source
    assert create_call not in phase2_source
    assert create_call not in phase3_source
    assert create_call not in phase4_source
    assert create_call not in phase5_source
    assert phase6_source.count(create_call) == 1

    phase7_source = _read("0007_heat_source_permission.py")

    for table_name in ("permanent_heat_source", "burn_permission"):
        create_call = f'op.create_table(\n        "{table_name}"'
        assert create_call not in phase1_source
        assert create_call not in phase2_source
        assert create_call not in phase3_source
        assert create_call not in phase4_source
        assert create_call not in phase5_source
        assert create_call not in phase6_source
        assert phase7_source.count(create_call) == 1

    phase8_source = _read("0008_risk_scoring_policy.py")
    phase9_source = _read("0009_hotspot_risk_evaluation.py")

    for table_name in ("risk_scoring_policy", "risk_scoring_policy_band"):
        create_call = f'op.create_table(\n        "{table_name}"'
        assert create_call not in phase1_source
        assert create_call not in phase2_source
        assert create_call not in phase3_source
        assert create_call not in phase4_source
        assert create_call not in phase5_source
        assert create_call not in phase6_source
        assert create_call not in phase7_source
        assert phase8_source.count(create_call) == 1
        assert create_call not in phase9_source

    create_call = 'op.create_table(\n        "hotspot_risk_evaluation"'
    assert create_call not in phase1_source
    assert create_call not in phase2_source
    assert create_call not in phase3_source
    assert create_call not in phase4_source
    assert create_call not in phase5_source
    assert create_call not in phase6_source
    assert create_call not in phase7_source
    assert create_call not in phase8_source
    assert phase9_source.count(create_call) == 1

    phase10_source = _read("0010_risk_evaluation_worker.py")
    create_call = 'op.create_table(\n        "risk_evaluation_worker_status"'
    assert create_call not in phase1_source
    assert create_call not in phase2_source
    assert create_call not in phase3_source
    assert create_call not in phase4_source
    assert create_call not in phase5_source
    assert create_call not in phase6_source
    assert create_call not in phase7_source
    assert create_call not in phase8_source
    assert create_call not in phase9_source
    assert phase10_source.count(create_call) == 1

    phase11_source = _read("0011_fire_alert.py")
    for table_name in ("fire_alert", "alert_generation_worker_status"):
        create_call = f'op.create_table(\n        "{table_name}"'
        assert create_call not in phase1_source
        assert create_call not in phase2_source
        assert create_call not in phase3_source
        assert create_call not in phase4_source
        assert create_call not in phase5_source
        assert create_call not in phase6_source
        assert create_call not in phase7_source
        assert create_call not in phase8_source
        assert create_call not in phase9_source
        assert create_call not in phase10_source
        assert phase11_source.count(create_call) == 1


def test_phase9_migration_creates_only_hotspot_risk_evaluation():
    phase9_source = _read("0009_hotspot_risk_evaluation.py")
    upgrade_start = phase9_source.index("def upgrade() -> None:")
    downgrade_start = phase9_source.index("def downgrade() -> None:")
    upgrade_body = phase9_source[upgrade_start:downgrade_start]
    assert upgrade_body.count("op.create_table(") == 1
    assert 'op.create_table(\n        "hotspot_risk_evaluation"' in upgrade_body
    assert "op.add_column(" not in upgrade_body
    assert "op.drop_column(" not in upgrade_body
    assert "op.alter_column(" not in upgrade_body


def test_phase10_migration_creates_only_risk_evaluation_worker_status():
    phase10_source = _read("0010_risk_evaluation_worker.py")
    upgrade_start = phase10_source.index("def upgrade() -> None:")
    downgrade_start = phase10_source.index("def downgrade() -> None:")
    upgrade_body = phase10_source[upgrade_start:downgrade_start]
    assert upgrade_body.count("op.create_table(") == 1
    assert 'op.create_table(\n        "risk_evaluation_worker_status"' in upgrade_body
    assert "op.add_column(" not in upgrade_body
    assert "op.drop_column(" not in upgrade_body
    assert "op.alter_column(" not in upgrade_body
    assert 'op.create_table(\n        "provider_sync_status"' not in upgrade_body


def test_phase11_migration_creates_only_fire_alert_and_alert_generation_worker_status():
    phase11_source = _read("0011_fire_alert.py")
    upgrade_start = phase11_source.index("def upgrade() -> None:")
    downgrade_start = phase11_source.index("def downgrade() -> None:")
    upgrade_body = phase11_source[upgrade_start:downgrade_start]
    assert upgrade_body.count("op.create_table(") == 2
    assert 'op.create_table(\n        "fire_alert"' in upgrade_body
    assert 'op.create_table(\n        "alert_generation_worker_status"' in upgrade_body
    assert "op.add_column(" not in upgrade_body
    assert "op.drop_column(" not in upgrade_body
    assert "op.alter_column(" not in upgrade_body
    assert 'op.create_table(\n        "risk_evaluation_worker_status"' not in upgrade_body


def test_phase12_migration_creates_no_table_only_alters_fire_alert():
    phase12_source = _read("0012_fire_alert_lifecycle.py")
    upgrade_start = phase12_source.index("def upgrade() -> None:")
    downgrade_start = phase12_source.index("def downgrade() -> None:")
    upgrade_body = phase12_source[upgrade_start:downgrade_start]
    assert "op.create_table(" not in upgrade_body
    assert "op.drop_table(" not in upgrade_body
    assert upgrade_body.count("op.add_column(") == 4


def test_phase11_migration_file_is_unchanged_by_phase12():
    # 0011_fire_alert.py must never be edited by a later revision -- only
    # 0012_fire_alert_lifecycle.py may add the lifecycle columns.
    phase11_source = _read("0011_fire_alert.py")
    assert "acknowledged_at" not in phase11_source
    assert "acknowledged_by" not in phase11_source
    assert "resolved_at" not in phase11_source
    assert "resolved_by" not in phase11_source


def test_phase13_migration_creates_only_fire_alert_user_state():
    phase13_source = _read("0013_fire_alert_user_state.py")
    upgrade_start = phase13_source.index("def upgrade() -> None:")
    downgrade_start = phase13_source.index("def downgrade() -> None:")
    upgrade_body = phase13_source[upgrade_start:downgrade_start]
    assert upgrade_body.count("op.create_table(") == 1
    assert 'op.create_table(\n        "fire_alert_user_state"' in upgrade_body
    assert "op.add_column(" not in upgrade_body
    assert "op.drop_column(" not in upgrade_body
    assert "op.alter_column(" not in upgrade_body


def test_phase11_and_phase12_migration_files_are_unchanged_by_phase13():
    # Neither fire_alert's own creation (0011) nor its lifecycle-field
    # addition (0012) is ever edited by this later revision.
    phase11_source = _read("0011_fire_alert.py")
    phase12_source = _read("0012_fire_alert_lifecycle.py")
    assert "fire_alert_user_state" not in phase11_source
    assert "fire_alert_user_state" not in phase12_source


def test_phase14_migration_creates_only_fire_alert_verification():
    phase14_source = _read("0014_fire_alert_verification.py")
    upgrade_start = phase14_source.index("def upgrade() -> None:")
    downgrade_start = phase14_source.index("def downgrade() -> None:")
    upgrade_body = phase14_source[upgrade_start:downgrade_start]
    assert upgrade_body.count("op.create_table(") == 1
    assert 'op.create_table(\n        "fire_alert_verification"' in upgrade_body
    assert "op.add_column(" not in upgrade_body
    assert "op.drop_column(" not in upgrade_body
    assert "op.alter_column(" not in upgrade_body


def test_phase11_through_phase13_migration_files_are_unchanged_by_phase14():
    # fire_alert's own creation (0011), its lifecycle-field addition
    # (0012), and fire_alert_user_state's creation (0013) are all left
    # completely untouched by this later revision.
    phase11_source = _read("0011_fire_alert.py")
    phase12_source = _read("0012_fire_alert_lifecycle.py")
    phase13_source = _read("0013_fire_alert_user_state.py")
    assert "fire_alert_verification" not in phase11_source
    assert "fire_alert_verification" not in phase12_source
    assert "fire_alert_verification" not in phase13_source


def test_phase3_migration_does_not_create_audit_log():
    phase3_source = _read("0003_auth_foundation.py")
    upgrade_start = phase3_source.index("def upgrade() -> None:")
    downgrade_start = phase3_source.index("def downgrade() -> None:")
    upgrade_body = phase3_source[upgrade_start:downgrade_start]
    assert "audit_log" not in upgrade_body


def test_phase4_migration_creates_only_audit_log():
    phase4_source = _read("0004_audit_logging.py")
    upgrade_start = phase4_source.index("def upgrade() -> None:")
    downgrade_start = phase4_source.index("def downgrade() -> None:")
    upgrade_body = phase4_source[upgrade_start:downgrade_start]
    assert upgrade_body.count("op.create_table(") == 1
    assert 'op.create_table(\n        "audit_log"' in upgrade_body


def test_phase1_migration_creates_only_area_type_and_monitoring_area():
    phase1_source = _read("0001_phase1_foundation.py")
    assert phase1_source.count("op.create_table(") == 2


def test_phase6_migration_creates_only_monitoring_zone():
    phase6_source = _read("0006_monitoring_zone.py")
    upgrade_start = phase6_source.index("def upgrade() -> None:")
    downgrade_start = phase6_source.index("def downgrade() -> None:")
    upgrade_body = phase6_source[upgrade_start:downgrade_start]
    assert upgrade_body.count("op.create_table(") == 1
    assert 'op.create_table(\n        "monitoring_zone"' in upgrade_body


def test_phase7_migration_creates_only_heat_source_and_permission_tables():
    phase7_source = _read("0007_heat_source_permission.py")
    upgrade_start = phase7_source.index("def upgrade() -> None:")
    downgrade_start = phase7_source.index("def downgrade() -> None:")
    upgrade_body = phase7_source[upgrade_start:downgrade_start]
    assert upgrade_body.count("op.create_table(") == 2
    assert 'op.create_table(\n        "permanent_heat_source"' in upgrade_body
    assert 'op.create_table(\n        "burn_permission"' in upgrade_body
    # No existing table (including monitoring_zone) is altered.
    assert "op.add_column(" not in upgrade_body
    assert "op.drop_column(" not in upgrade_body
    assert "op.alter_column(" not in upgrade_body


def test_phase6_migration_file_is_unchanged_by_phase7():
    # 0006_monitoring_zone.py's own geometry_type CHECK constraint must
    # remain exactly ('polygon', 'circle', 'line') -- approved Phase 2.9A
    # decision explicitly forbids adding 'point' or touching this file.
    phase6_source = _read("0006_monitoring_zone.py")
    assert "geometry_type IN ('polygon', 'circle', 'line')" in phase6_source
    assert "'point'" not in phase6_source


def test_no_occurrence_of_old_revision_identifier_remains():
    # The old, too-long identifier must not linger anywhere under backend/
    # (migration files, tests, or comments). Built via concatenation so
    # this check file itself doesn't contain the literal string it is
    # searching for.
    backend_dir = BACKEND_DIR
    old_identifier = "0002_hotspot_ingestion" + "_foundation"
    offenders = []
    for path in backend_dir.rglob("*.py"):
        if "venv" in path.parts or "__pycache__" in path.parts:
            continue
        if old_identifier in path.read_text(encoding="utf-8"):
            offenders.append(str(path))
    assert offenders == []
