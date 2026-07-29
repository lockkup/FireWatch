"""Tests for scripts/train_fire_model.py (Phase 5.2A).

Loads the script as a module via importlib (mirroring
tests/test_create_admin_script.py's own established convention). Every
dataset here is a synthetic CSV written to tmp_path, and every artifact
is written under a monkeypatched MODEL_VERSIONS_ROOT -- never a real
FireWatch dataset, never a real committed model version, never a
database connection.
"""

import csv
import importlib.util
import json
from pathlib import Path

import pytest

import app.ai.model_artifact as model_artifact
import app.ai.training_contract as training_contract
from app.ai.feature_builder import CSV_COLUMNS, DATASET_SCHEMA_VERSION
from app.ai.training_contract import LABEL_NEGATIVE, LABEL_POSITIVE

SCRIPT_PATH = (
    Path(__file__).resolve().parent.parent.parent / "scripts" / "train_fire_model.py"
)
REPO_ROOT = SCRIPT_PATH.parent.parent


def _load_script_module():
    spec = importlib.util.spec_from_file_location("_train_fire_model_script_under_test", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def module():
    return _load_script_module()


@pytest.fixture()
def isolated_model_versions_root(tmp_path, monkeypatch, module):
    root = tmp_path / "model_versions"
    root.mkdir()
    monkeypatch.setattr(model_artifact, "MODEL_VERSIONS_ROOT", root)
    return root


@pytest.fixture()
def isolated_dataset_repo_root(tmp_path, monkeypatch):
    # Lets a synthetic CSV written to tmp_path pass resolve_dataset_path()'s
    # containment check without ever placing test data inside the real
    # D:\FireWatch repository (mirrors Phase 5.1's own
    # test_export_training_dataset.py convention of monkeypatching
    # _REPO_ROOT for path-safety tests).
    monkeypatch.setattr(training_contract, "_REPO_ROOT", tmp_path)
    monkeypatch.setattr(training_contract, "_FORBIDDEN_DATASET_PATHS", ())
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


def _write_synthetic_csv(path: Path, *, hotspots: int = 40, per_hotspot: int = 3) -> None:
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
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(CSV_COLUMNS)
        for row in rows:
            writer.writerow(str(row[column]) for column in CSV_COLUMNS)


# ---- required arguments ------------------------------------------------


def test_dataset_argument_is_required(module):
    with pytest.raises(SystemExit):
        module._parse_args(["--model-version", "v1"])


def test_model_version_argument_is_required(module, tmp_path):
    csv_path = tmp_path / "d.csv"
    csv_path.write_text("x", encoding="utf-8")
    with pytest.raises(SystemExit):
        module._parse_args(["--dataset", str(csv_path)])


def test_test_size_below_minimum_is_rejected(module):
    with pytest.raises(SystemExit):
        module._parse_args(["--dataset", "d.csv", "--model-version", "v1", "--test-size", "0.05"])


def test_test_size_above_maximum_is_rejected(module):
    with pytest.raises(SystemExit):
        module._parse_args(["--dataset", "d.csv", "--model-version", "v1", "--test-size", "0.5"])


def test_default_test_size_is_020(module):
    args = module._parse_args(["--dataset", "d.csv", "--model-version", "v1"])
    assert args.test_size == 0.20


def test_cli_has_no_dataset_size_override_flags():
    # No --allow-small-dataset / --skip-quality-checks / --force-train /
    # --overwrite anywhere -- production defaults can never be weakened
    # from the CLI (Phase 5.2A section J/M).
    source = SCRIPT_PATH.read_text(encoding="utf-8")
    for forbidden in ("--allow-small-dataset", "--skip-quality-checks", "--force-train", "--overwrite"):
        assert forbidden not in source


# ---- path safety --------------------------------------------------------


def test_dataset_outside_the_repository_is_rejected(module, tmp_path, capsys):
    outside = tmp_path / "outside.csv"
    outside.write_text("not a real dataset", encoding="utf-8")
    exit_code = module.main(["--dataset", str(outside), "--model-version", "v1"])
    assert exit_code == 1
    captured = capsys.readouterr()
    assert "Invalid --dataset path" in captured.err


# ---- quality gate failure -----------------------------------------------


def test_quality_gate_failure_is_safe_and_writes_no_artifact(
    module, isolated_model_versions_root, isolated_dataset_repo_root, tmp_path, capsys
):
    csv_path = tmp_path / "too_small.csv"
    _write_synthetic_csv(csv_path, hotspots=5, per_hotspot=2)

    exit_code = module.main(["--dataset", str(csv_path), "--model-version", "v1"])

    assert exit_code == 1
    captured = capsys.readouterr()
    assert "training-readiness gates" in captured.err
    assert "verification_id" not in captured.err
    assert list(isolated_model_versions_root.iterdir()) == []


# ---- successful synthetic training ---------------------------------------


def test_successful_synthetic_training_writes_artifact(
    module, isolated_model_versions_root, isolated_dataset_repo_root, tmp_path, capsys
):
    csv_path = tmp_path / "training.csv"
    _write_synthetic_csv(csv_path)

    exit_code = module.main(["--dataset", str(csv_path), "--model-version", "smoke-v1"])

    assert exit_code == 0
    version_dir = isolated_model_versions_root / "smoke-v1"
    assert (version_dir / "model.joblib").is_file()
    assert (version_dir / "manifest.json").is_file()
    assert (version_dir / "metrics.json").is_file()

    captured = capsys.readouterr()
    assert "Model version: smoke-v1" in captured.out
    assert "Total rows" in captured.out


def test_manifest_content_matches_the_dataset(
    module, isolated_model_versions_root, isolated_dataset_repo_root, tmp_path
):
    csv_path = tmp_path / "training.csv"
    _write_synthetic_csv(csv_path)
    module.main(["--dataset", str(csv_path), "--model-version", "smoke-v1"])

    manifest = json.loads((isolated_model_versions_root / "smoke-v1" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["total_rows"] == 120
    assert manifest["positive_rows"] == 60
    assert manifest["negative_rows"] == 60
    assert manifest["distinct_hotspot_groups"] == 40
    assert manifest["model_version"] == "smoke-v1"
    assert manifest["dataset_schema_version"] == DATASET_SCHEMA_VERSION


# ---- safe output only -----------------------------------------------------


def test_no_raw_data_credentials_or_coefficients_are_printed(
    module, isolated_model_versions_root, isolated_dataset_repo_root, tmp_path, capsys
):
    csv_path = tmp_path / "training.csv"
    _write_synthetic_csv(csv_path)
    module.main(["--dataset", str(csv_path), "--model-version", "smoke-v1"])

    captured = capsys.readouterr()
    combined = captured.out + captured.err
    for forbidden in ("password", "DATABASE_URL", "mysql://", "coef_", "verification_note", "review_note"):
        assert forbidden.lower() not in combined.lower()


def test_no_database_or_environment_access_in_script_source():
    source = SCRIPT_PATH.read_text(encoding="utf-8")
    for forbidden in (
        "app.core.database",
        "get_session_factory",
        "assert_firewatch_database",
        "os.environ",
        "training_dataset_export_service",
        "TrainingDatasetRepository",
    ):
        assert forbidden not in source


def test_real_model_versions_directory_contains_only_the_readme():
    # Guards against any test in this suite accidentally writing into
    # the real (non-monkeypatched) backend/app/ai/model_versions/ --
    # every other test here isolates MODEL_VERSIONS_ROOT to tmp_path.
    real_root = REPO_ROOT / "backend" / "app" / "ai" / "model_versions"
    entries = sorted(p.name for p in real_root.iterdir())
    assert entries == ["README.md"]
