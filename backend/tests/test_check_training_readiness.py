"""Tests for scripts/check_training_readiness.py (Phase 5.2B1).

Loads the script as a module via importlib (mirroring
tests/test_create_admin_script.py's own established convention). Every
dataset here is a synthetic CSV written to tmp_path (with
app.ai.training_contract._REPO_ROOT monkeypatched so it resolves safely
without ever placing test data inside the real D:\\FireWatch repository)
-- never a real FireWatch dataset, never a database connection, never
model training or a model artifact.
"""

import csv
import importlib.util
import json
from pathlib import Path

import pytest

import app.ai.training_contract as training_contract
from app.ai.feature_builder import CSV_COLUMNS, DATASET_SCHEMA_VERSION
from app.ai.training_contract import LABEL_NEGATIVE, LABEL_POSITIVE

SCRIPT_PATH = (
    Path(__file__).resolve().parent.parent.parent / "scripts" / "check_training_readiness.py"
)
REPO_ROOT = SCRIPT_PATH.parent.parent


def _load_script_module():
    spec = importlib.util.spec_from_file_location(
        "_check_training_readiness_script_under_test", SCRIPT_PATH
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def module():
    return _load_script_module()


@pytest.fixture()
def isolated_dataset_repo_root(tmp_path, monkeypatch, module):
    monkeypatch.setattr(training_contract, "_REPO_ROOT", tmp_path)
    monkeypatch.setattr(training_contract, "_FORBIDDEN_DATASET_PATHS", ())
    monkeypatch.setattr(module, "_REPO_ROOT", tmp_path)
    monkeypatch.setattr(module, "_FORBIDDEN_REPORT_PATHS", ())
    return tmp_path


def _row(**overrides) -> dict:
    defaults = dict(
        dataset_schema_version=DATASET_SCHEMA_VERSION,
        verification_id=1,
        alert_id=1,
        risk_evaluation_id=1,
        hotspot_id=1,
        training_label=LABEL_POSITIVE,
        provider="SYNTH_PROVIDER",
        source_dataset="SYNTH_DATASET",
        satellite="SYNTH-SAT",
        instrument="SYNTH-INSTR",
        latitude="18.500000",
        longitude="100.500000",
        detected_at_utc="2026-03-15T06:30:00",
        detected_hour_utc=6,
        detected_month=3,
        confidence_normalized=80,
        frp="12.34",
        brightness_primary="330.50",
        brightness_secondary="290.10",
        day_night="D",
        scan="1.200",
        track="1.100",
        monitoring_area_id=1,
        zone_id=1,
        has_valid_burn_permission="false",
        has_confirmed_normal_source="false",
    )
    defaults.update(overrides)
    return defaults


def _write_csv(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(CSV_COLUMNS)
        for row in rows:
            writer.writerow(str(row[column]) for column in CSV_COLUMNS)


def _ready_rows(*, hotspots: int = 40, per_hotspot: int = 3) -> list[dict]:
    rows = []
    verification_id = 1
    for hotspot_id in range(1, hotspots + 1):
        label = LABEL_POSITIVE if hotspot_id % 2 == 0 else LABEL_NEGATIVE
        for k in range(per_hotspot):
            rows.append(
                _row(
                    verification_id=verification_id,
                    alert_id=verification_id,
                    risk_evaluation_id=verification_id,
                    hotspot_id=hotspot_id,
                    training_label=label,
                    detected_hour_utc=(hotspot_id + k) % 24,
                    monitoring_area_id=1 + hotspot_id % 3,
                    zone_id=1 + hotspot_id % 5,
                )
            )
            verification_id += 1
    return rows


# ---- required arguments -------------------------------------------------


def test_dataset_argument_is_required(module):
    with pytest.raises(SystemExit):
        module._parse_args([])


def test_report_argument_is_optional(module):
    args = module._parse_args(["--dataset", "d.csv"])
    assert args.report is None


def test_no_dangerous_override_flags_exist(module):
    args = module._parse_args(["--dataset", "d.csv"])
    known_options = set(vars(args).keys())
    assert known_options == {"dataset", "report"}
    for forbidden in ("force", "allow_small_dataset", "skip_validation", "ignore_conflicts", "overwrite"):
        assert forbidden not in known_options


# ---- exit codes ----------------------------------------------------------


def test_ready_dataset_exits_zero(module, isolated_dataset_repo_root, tmp_path, capsys):
    csv_path = tmp_path / "ready.csv"
    _write_csv(csv_path, _ready_rows())

    exit_code = module.main(["--dataset", str(csv_path)])

    assert exit_code == 0
    captured = capsys.readouterr()
    assert "READY" in captured.out


def test_valid_but_not_ready_dataset_exits_two(module, isolated_dataset_repo_root, tmp_path, capsys):
    csv_path = tmp_path / "too_small.csv"
    _write_csv(csv_path, _ready_rows(hotspots=10, per_hotspot=2))

    exit_code = module.main(["--dataset", str(csv_path)])

    assert exit_code == 2
    captured = capsys.readouterr()
    assert "NOT READY" in captured.out


def test_invalid_dataset_contract_exits_three(module, isolated_dataset_repo_root, tmp_path, capsys):
    csv_path = tmp_path / "bad.csv"
    _write_csv(csv_path, [_row(training_label="inconclusive")])

    exit_code = module.main(["--dataset", str(csv_path)])

    assert exit_code == 3
    captured = capsys.readouterr()
    assert "invalid dataset contract" in captured.err.lower()


def test_unsafe_dataset_path_exits_three(module, tmp_path, capsys):
    outside = tmp_path / "outside.csv"
    outside.write_text("not a real dataset", encoding="utf-8")

    exit_code = module.main(["--dataset", str(outside)])

    assert exit_code == 3
    captured = capsys.readouterr()
    assert "Invalid --dataset path" in captured.err


# ---- report path safety ---------------------------------------------------


def test_report_path_traversal_is_rejected(module, isolated_dataset_repo_root, tmp_path, capsys):
    csv_path = tmp_path / "ready.csv"
    _write_csv(csv_path, _ready_rows())

    exit_code = module.main(["--dataset", str(csv_path), "--report", "../escape.json"])

    assert exit_code == 3
    captured = capsys.readouterr()
    assert "Invalid --report path" in captured.err


def test_report_non_json_extension_is_rejected(module, isolated_dataset_repo_root, tmp_path, capsys):
    csv_path = tmp_path / "ready.csv"
    _write_csv(csv_path, _ready_rows())

    exit_code = module.main(["--dataset", str(csv_path), "--report", str(tmp_path / "report.txt")])

    assert exit_code == 3
    captured = capsys.readouterr()
    assert "Invalid --report path" in captured.err


def test_report_env_file_path_is_rejected(module, isolated_dataset_repo_root, tmp_path, capsys):
    csv_path = tmp_path / "ready.csv"
    _write_csv(csv_path, _ready_rows())

    exit_code = module.main(["--dataset", str(csv_path), "--report", str(tmp_path / ".env")])

    assert exit_code == 3
    captured = capsys.readouterr()
    assert "Invalid --report path" in captured.err


def test_existing_report_refuses_overwrite(module, isolated_dataset_repo_root, tmp_path, capsys):
    csv_path = tmp_path / "ready.csv"
    _write_csv(csv_path, _ready_rows())
    report_path = tmp_path / "report.json"
    report_path.write_text('{"pre-existing": true}', encoding="utf-8")

    exit_code = module.main(["--dataset", str(csv_path), "--report", str(report_path)])

    assert exit_code == 3
    assert report_path.read_text(encoding="utf-8") == '{"pre-existing": true}'


def test_backend_env_dataset_path_is_rejected_without_being_read(module, capsys):
    exit_code = module.main(["--dataset", "backend/.env"])
    assert exit_code == 3
    captured = capsys.readouterr()
    assert "Invalid --dataset path" in captured.err


# ---- atomic report write --------------------------------------------------


def test_report_is_written_atomically(module, isolated_dataset_repo_root, tmp_path):
    csv_path = tmp_path / "ready.csv"
    _write_csv(csv_path, _ready_rows())
    report_path = tmp_path / "report.json"

    exit_code = module.main(["--dataset", str(csv_path), "--report", str(report_path)])

    assert exit_code == 0
    assert report_path.is_file()
    parsed = json.loads(report_path.read_text(encoding="utf-8"))
    assert parsed["ready"] is True
    # No temporary file left behind.
    assert sorted(p.name for p in tmp_path.iterdir()) == ["ready.csv", "report.json"]


def test_report_json_has_deterministic_sorted_keys(module, isolated_dataset_repo_root, tmp_path):
    csv_path = tmp_path / "ready.csv"
    _write_csv(csv_path, _ready_rows())
    report_path = tmp_path / "report.json"

    module.main(["--dataset", str(csv_path), "--report", str(report_path)])

    raw_text = report_path.read_text(encoding="utf-8")
    parsed = json.loads(raw_text)
    reserialized = json.dumps(parsed, sort_keys=True, indent=2) + "\n"
    assert raw_text == reserialized


def test_temporary_report_removed_on_write_failure(module, isolated_dataset_repo_root, tmp_path, monkeypatch):
    csv_path = tmp_path / "ready.csv"
    _write_csv(csv_path, _ready_rows())
    report_path = tmp_path / "report.json"

    def _boom(*args, **kwargs):
        raise OSError("simulated disk failure")

    monkeypatch.setattr(module.os, "replace", _boom)

    exit_code = module.main(["--dataset", str(csv_path), "--report", str(report_path)])

    assert exit_code == 1
    assert not report_path.exists()
    assert list(tmp_path.iterdir()) == [csv_path]


# ---- safe console output ---------------------------------------------------


def test_safe_aggregate_console_output_only(module, isolated_dataset_repo_root, tmp_path, capsys):
    csv_path = tmp_path / "ready.csv"
    _write_csv(csv_path, _ready_rows())

    module.main(["--dataset", str(csv_path)])

    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert "Total rows" in combined
    assert "Dataset SHA-256" in combined
    for forbidden in ("SYNTH_PROVIDER", "SYNTH-SAT", "18.5", "100.5", "password", "DATABASE_URL", "mysql://"):
        assert forbidden not in combined


def test_no_rows_or_identifiers_printed(module, isolated_dataset_repo_root, tmp_path, capsys):
    csv_path = tmp_path / "ready.csv"
    _write_csv(csv_path, _ready_rows())

    module.main(["--dataset", str(csv_path)])

    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert "verification_id" not in combined
    assert "hotspot_id" not in combined


def test_no_absolute_dataset_path_printed(module, isolated_dataset_repo_root, tmp_path, capsys):
    csv_path = tmp_path / "ready.csv"
    _write_csv(csv_path, _ready_rows())

    module.main(["--dataset", str(csv_path)])

    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert str(csv_path) not in combined


# ---- no database / environment / training / artifact ----------------------


def test_no_database_or_environment_access_in_script_source():
    source = SCRIPT_PATH.read_text(encoding="utf-8")
    for forbidden in (
        "app.core.database",
        "get_session_factory",
        "assert_firewatch_database",
        "os.environ",
        "training_dataset_export_service",
    ):
        assert forbidden not in source


def test_no_model_training_or_artifact_creation_in_script_source():
    source = SCRIPT_PATH.read_text(encoding="utf-8")
    for forbidden in (
        "train_model",
        "save_model_artifact",
        "joblib",
        "LogisticRegression",
        "build_model_pipeline",
    ):
        assert forbidden not in source


def test_real_model_versions_directory_contains_only_the_readme():
    real_root = REPO_ROOT / "backend" / "app" / "ai" / "model_versions"
    entries = sorted(p.name for p in real_root.iterdir())
    assert entries == ["README.md"]


def test_real_data_training_directory_has_no_generated_artifacts():
    real_dir = REPO_ROOT / "data" / "training"
    entries = sorted(p.name for p in real_dir.iterdir())
    assert entries == [".gitkeep"]
