"""Tests for scripts/evaluate_fire_model.py (Phase 5.2A).

Loads the script as a module via importlib (mirroring
tests/test_create_admin_script.py's own established convention). Every
model artifact is produced by app.ai.training_pipeline/model_artifact
against a synthetic CSV, written under a monkeypatched
MODEL_VERSIONS_ROOT -- never a real committed model version, never a
real FireWatch dataset, never a database connection.
"""

import csv
import importlib.util
import json
from pathlib import Path

import pytest

import app.ai.model_artifact as model_artifact
import app.ai.model_loader as model_loader
import app.ai.training_contract as training_contract
from app.ai.feature_builder import CSV_COLUMNS, DATASET_SCHEMA_VERSION
from app.ai.model_artifact import save_model_artifact
from app.ai.training_contract import LABEL_NEGATIVE, LABEL_POSITIVE, load_validated_dataset
from app.ai.training_pipeline import train_model

TRAIN_SCRIPT_PATH = (
    Path(__file__).resolve().parent.parent.parent / "scripts" / "train_fire_model.py"
)
SCRIPT_PATH = (
    Path(__file__).resolve().parent.parent.parent / "scripts" / "evaluate_fire_model.py"
)
REPO_ROOT = SCRIPT_PATH.parent.parent


def _load_script_module():
    spec = importlib.util.spec_from_file_location("_evaluate_fire_model_script_under_test", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _load_train_module():
    spec = importlib.util.spec_from_file_location("_train_helper_for_evaluate_tests", TRAIN_SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def module():
    return _load_script_module()


@pytest.fixture()
def isolated_model_versions_root(tmp_path, monkeypatch):
    root = tmp_path / "model_versions"
    root.mkdir()
    monkeypatch.setattr(model_artifact, "MODEL_VERSIONS_ROOT", root)
    monkeypatch.setattr(model_loader, "MODEL_VERSIONS_ROOT", root)
    return root


@pytest.fixture()
def isolated_dataset_repo_root(tmp_path, monkeypatch):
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


def _write_csv(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(CSV_COLUMNS)
        for row in rows:
            writer.writerow(str(row[column]) for column in CSV_COLUMNS)


def _synthetic_rows(*, hotspots: int, per_hotspot: int, start_verification_id: int = 1, provider: str = "SYNTH_PROVIDER") -> list[dict]:
    rows = []
    verification_id = start_verification_id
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
                    provider=provider,
                )
            )
            verification_id += 1
    return rows


def _train_synthetic_artifact(tmp_path, *, model_version: str = "eval-test-v1") -> Path:
    """Trains directly against app.ai.training_pipeline (not through the
    CLI) so this fixture data never needs to satisfy --dataset path
    safety -- only the *evaluation* dataset path in each test below goes
    through the real CLI and its path-safety checks."""
    csv_path = tmp_path / "training_source.csv"
    _write_csv(csv_path, _synthetic_rows(hotspots=40, per_hotspot=3))
    dataset = load_validated_dataset(csv_path)
    result = train_model(dataset, test_size=0.20, random_state=42)

    manifest = {
        "artifact_schema_version": "firewatch_binary_model_artifact_v1",
        "model_version": model_version,
        "dataset_schema_version": DATASET_SCHEMA_VERSION,
        "classifier_class_order": result.classifier_class_order,
        "model_feature_columns": list(training_contract.FEATURE_COLUMNS),
        "positive_class": training_contract.LABEL_POSITIVE,
        "dataset_sha256": dataset.dataset_sha256,
    }
    metrics = {"held_out_test_metrics": result.held_out_test_metrics}
    save_model_artifact(
        model_version=model_version, pipeline=result.pipeline, manifest_without_hash=manifest, metrics=metrics
    )
    return csv_path


# ---- happy path: independent compatible dataset -----------------------


def test_valid_artifact_and_compatible_dataset_evaluates_successfully(
    module, isolated_model_versions_root, isolated_dataset_repo_root, tmp_path, capsys
):
    _train_synthetic_artifact(tmp_path)

    eval_rows = _synthetic_rows(hotspots=15, per_hotspot=2, start_verification_id=9000)
    eval_csv = tmp_path / "separate_eval.csv"
    _write_csv(eval_csv, eval_rows)

    exit_code = module.main(["--model-version", "eval-test-v1", "--dataset", str(eval_csv)])

    assert exit_code == 0
    captured = capsys.readouterr()
    assert "Metrics:" in captured.out
    assert "separate-dataset evaluation" in captured.out


def test_model_is_never_fitted_during_evaluation(
    module, isolated_model_versions_root, isolated_dataset_repo_root, tmp_path, monkeypatch
):
    _train_synthetic_artifact(tmp_path)
    eval_csv = tmp_path / "separate_eval.csv"
    _write_csv(eval_csv, _synthetic_rows(hotspots=15, per_hotspot=2, start_verification_id=9000))

    from sklearn.pipeline import Pipeline

    original_fit = Pipeline.fit
    calls = []

    def _tracking_fit(self, *args, **kwargs):
        calls.append(True)
        return original_fit(self, *args, **kwargs)

    monkeypatch.setattr(Pipeline, "fit", _tracking_fit)

    module.main(["--model-version", "eval-test-v1", "--dataset", str(eval_csv)])

    assert calls == []


# ---- same-dataset fingerprint warning -----------------------------------


def test_same_dataset_fingerprint_triggers_warning(
    module, isolated_model_versions_root, isolated_dataset_repo_root, tmp_path, capsys
):
    training_csv = _train_synthetic_artifact(tmp_path)

    exit_code = module.main(["--model-version", "eval-test-v1", "--dataset", str(training_csv)])

    assert exit_code == 0
    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert "WARNING" in combined
    assert "SAME-DATASET" in combined
    assert "not independent validation metrics" in combined.lower()


# ---- incompatible schema / feature contract -----------------------------


def test_incompatible_dataset_schema_is_rejected(
    module, isolated_model_versions_root, isolated_dataset_repo_root, tmp_path, capsys
):
    _train_synthetic_artifact(tmp_path)

    bad_csv = tmp_path / "bad_schema.csv"
    _write_csv(bad_csv, [_row(dataset_schema_version="some_other_schema_v2")])

    exit_code = module.main(["--model-version", "eval-test-v1", "--dataset", str(bad_csv)])

    assert exit_code == 1
    captured = capsys.readouterr()
    assert "Dataset validation failed" in captured.err


def test_incompatible_feature_contract_is_rejected(
    module, isolated_model_versions_root, isolated_dataset_repo_root, tmp_path, capsys
):
    # Phase 5.3A1 hardened app.ai.model_loader.load_model_artifact() to
    # itself enforce model_feature_columns == FEATURE_COLUMNS -- a
    # tampered manifest is now rejected at load time (ArtifactIntegrityError,
    # surfaced here as "Failed to load model artifact: ..."), before
    # this CLI's own (now-redundant, still-harmless) feature-contract
    # re-check would ever run.
    _train_synthetic_artifact(tmp_path)

    manifest_path = isolated_model_versions_root / "eval-test-v1" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["model_feature_columns"] = ["some_other_feature_contract"]
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    eval_csv = tmp_path / "separate_eval.csv"
    _write_csv(eval_csv, _synthetic_rows(hotspots=15, per_hotspot=2, start_verification_id=9000))

    exit_code = module.main(["--model-version", "eval-test-v1", "--dataset", str(eval_csv)])

    assert exit_code == 1
    captured = capsys.readouterr()
    assert "Failed to load model artifact" in captured.err
    assert "model_feature_columns" in captured.err


def test_unknown_categorical_value_in_evaluation_dataset_is_handled(
    module, isolated_model_versions_root, isolated_dataset_repo_root, tmp_path, capsys
):
    _train_synthetic_artifact(tmp_path)

    eval_rows = _synthetic_rows(
        hotspots=15, per_hotspot=2, start_verification_id=9000, provider="NEVER_SEEN_AT_TRAINING_TIME"
    )
    eval_csv = tmp_path / "unseen_category.csv"
    _write_csv(eval_csv, eval_rows)

    exit_code = module.main(["--model-version", "eval-test-v1", "--dataset", str(eval_csv)])

    assert exit_code == 0
    captured = capsys.readouterr()
    assert "Metrics:" in captured.out


# ---- required arguments ---------------------------------------------------


def test_model_version_argument_is_required(module):
    with pytest.raises(SystemExit):
        module._parse_args(["--dataset", "d.csv"])


def test_dataset_argument_is_required(module):
    with pytest.raises(SystemExit):
        module._parse_args(["--model-version", "v1"])


def test_missing_model_version_is_rejected_safely(module, isolated_model_versions_root, tmp_path, capsys):
    exit_code = module.main(["--model-version", "does-not-exist", "--dataset", str(tmp_path / "x.csv")])
    assert exit_code == 1
    captured = capsys.readouterr()
    assert "Failed to load model artifact" in captured.err


# ---- safe output / no mutation / no network ---------------------------------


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


def test_script_never_writes_to_the_model_version_directory():
    source = SCRIPT_PATH.read_text(encoding="utf-8")
    for forbidden in ("save_model_artifact", "joblib.dump", "open(", ".write_text(", ".write_bytes("):
        assert forbidden not in source


def test_no_raw_data_or_credentials_are_printed(
    module, isolated_model_versions_root, isolated_dataset_repo_root, tmp_path, capsys
):
    _train_synthetic_artifact(tmp_path)
    eval_csv = tmp_path / "separate_eval.csv"
    _write_csv(eval_csv, _synthetic_rows(hotspots=15, per_hotspot=2, start_verification_id=9000))

    module.main(["--model-version", "eval-test-v1", "--dataset", str(eval_csv)])

    captured = capsys.readouterr()
    combined = captured.out + captured.err
    for forbidden in ("password", "DATABASE_URL", "mysql://", "verification_note", "review_note"):
        assert forbidden.lower() not in combined.lower()


def test_real_model_versions_directory_contains_only_the_readme():
    real_root = REPO_ROOT / "backend" / "app" / "ai" / "model_versions"
    entries = sorted(p.name for p in real_root.iterdir())
    assert entries == ["README.md"]
