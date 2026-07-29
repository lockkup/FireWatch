"""Tests for scripts/explain_fire_prediction.py (Phase 5.3A2).

Loads the script as a module via importlib (mirroring
tests/test_create_admin_script.py's own established convention). Every
model artifact is a synthetic sklearn Pipeline written under a
monkeypatched MODEL_VERSIONS_ROOT, and every inference input is a
synthetic JSON file written to tmp_path -- never a real committed model
version, never a real dataset, never a database connection.
"""

import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest

import app.ai.model_artifact as model_artifact
import app.ai.model_loader as model_loader
from app.ai.feature_builder import DATASET_SCHEMA_VERSION
from app.ai.inference import INFERENCE_SCHEMA_VERSION
from app.ai.model_artifact import ARTIFACT_SCHEMA_VERSION, save_model_artifact
from app.ai.training_contract import (
    BOOLEAN_FEATURES,
    CATEGORICAL_FEATURES,
    FEATURE_COLUMNS,
    LABEL_NEGATIVE,
    LABEL_POSITIVE,
    NUMERIC_FEATURES,
)
from app.ai.training_pipeline import build_model_pipeline

SCRIPT_PATH = (
    Path(__file__).resolve().parent.parent.parent / "scripts" / "explain_fire_prediction.py"
)
REPO_ROOT = SCRIPT_PATH.parent.parent


def _load_script_module():
    spec = importlib.util.spec_from_file_location("_explain_fire_prediction_script_under_test", SCRIPT_PATH)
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
    monkeypatch.setattr(model_loader, "MODEL_VERSIONS_ROOT", root)
    return root


@pytest.fixture()
def isolated_input_repo_root(tmp_path, monkeypatch, module):
    monkeypatch.setattr(module, "_REPO_ROOT", tmp_path)
    monkeypatch.setattr(module, "_FORBIDDEN_INPUT_PATHS", ())
    return tmp_path


def _valid_features() -> dict:
    features = {}
    for column in CATEGORICAL_FEATURES:
        features[column] = "a"
    for column in NUMERIC_FEATURES:
        features[column] = 1.0
    for column in BOOLEAN_FEATURES:
        features[column] = False
    return features


def _write_input_json(path: Path, **overrides) -> None:
    payload = {"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    payload.update(overrides)
    path.write_text(json.dumps(payload), encoding="utf-8")


def _synthetic_training_matrix(n: int = 80, *, seed: int = 0):
    rng = np.random.default_rng(seed)
    X = np.empty((n, len(FEATURE_COLUMNS)), dtype=object)
    y = []
    for i in range(n):
        row = []
        for _ in CATEGORICAL_FEATURES:
            row.append(rng.choice(["a", "b", "c"]))
        for _ in NUMERIC_FEATURES:
            row.append(float(rng.uniform(0, 100)))
        for _ in BOOLEAN_FEATURES:
            row.append(1.0 if rng.random() > 0.5 else 0.0)
        X[i, :] = row
        y.append(LABEL_POSITIVE if rng.random() > 0.5 else LABEL_NEGATIVE)
    return X, y


def _save_synthetic_artifact(model_version: str = "synthetic-test-model") -> None:
    X, y = _synthetic_training_matrix()
    pipeline = build_model_pipeline()
    pipeline.fit(X, y)
    manifest = {
        "artifact_schema_version": ARTIFACT_SCHEMA_VERSION,
        "model_version": model_version,
        "dataset_schema_version": DATASET_SCHEMA_VERSION,
        "classifier_class_order": [str(c) for c in pipeline.classes_],
        "model_feature_columns": list(FEATURE_COLUMNS),
        "positive_class": LABEL_POSITIVE,
    }
    save_model_artifact(
        model_version=model_version,
        pipeline=pipeline,
        manifest_without_hash=manifest,
        metrics={"held_out_test_metrics": {"accuracy": 0.5}},
    )


# ---- 40. valid synthetic explanation succeeds ------------------------------


def test_valid_synthetic_explanation_succeeds(
    module, isolated_model_versions_root, isolated_input_repo_root, tmp_path, capsys
):
    _save_synthetic_artifact()
    input_path = tmp_path / "input.json"
    _write_input_json(input_path)

    exit_code = module.main(["--model-version", "synthetic-test-model", "--input", str(input_path)])

    assert exit_code == 0
    captured = capsys.readouterr()
    assert "Predicted label:" in captured.out
    assert "Top contributions:" in captured.out
    assert "Omitted contribution total:" in captured.out


# ---- 41. invalid model version fails safely --------------------------------


def test_invalid_model_version_fails_safely(
    module, isolated_model_versions_root, isolated_input_repo_root, tmp_path, capsys
):
    input_path = tmp_path / "input.json"
    _write_input_json(input_path)

    exit_code = module.main(["--model-version", "does-not-exist", "--input", str(input_path)])

    assert exit_code == 1
    captured = capsys.readouterr()
    assert "Failed to load model artifact" in captured.err


# ---- 42. unsafe input path fails safely ------------------------------------


def test_unsafe_input_path_fails_safely(module, tmp_path, capsys):
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")

    exit_code = module.main(["--model-version", "synthetic-test-model", "--input", str(outside)])

    assert exit_code == 1
    captured = capsys.readouterr()
    assert "Invalid --input path" in captured.err


def test_env_file_input_path_is_rejected(module, isolated_input_repo_root, tmp_path, capsys):
    env_path = tmp_path / ".env"
    env_path.write_text("SECRET=1", encoding="utf-8")

    exit_code = module.main(["--model-version", "synthetic-test-model", "--input", str(env_path)])

    assert exit_code == 1
    captured = capsys.readouterr()
    assert "Invalid --input path" in captured.err


# ---- 43. malformed JSON fails safely ----------------------------------------


def test_malformed_json_fails_safely(module, isolated_input_repo_root, tmp_path, capsys):
    bad_path = tmp_path / "input.json"
    bad_path.write_text("{not valid json", encoding="utf-8")

    exit_code = module.main(["--model-version", "synthetic-test-model", "--input", str(bad_path)])

    assert exit_code == 1
    captured = capsys.readouterr()
    assert "could not be parsed as valid JSON" in captured.err


# ---- 44. invalid inference contract fails safely ---------------------------


def test_invalid_inference_schema_fails_safely(module, isolated_input_repo_root, tmp_path, capsys):
    input_path = tmp_path / "input.json"
    _write_input_json(input_path, inference_schema_version="some_other_schema")

    exit_code = module.main(["--model-version", "synthetic-test-model", "--input", str(input_path)])

    assert exit_code == 1
    captured = capsys.readouterr()
    assert "Invalid inference input" in captured.err


def test_invalid_feature_contract_fails_safely(module, isolated_input_repo_root, tmp_path, capsys):
    input_path = tmp_path / "input.json"
    features = _valid_features()
    del features[NUMERIC_FEATURES[0]]
    _write_input_json(input_path, features=features)

    exit_code = module.main(["--model-version", "synthetic-test-model", "--input", str(input_path)])

    assert exit_code == 1
    captured = capsys.readouterr()
    assert "Invalid inference input" in captured.err


# ---- 45. invalid threshold fails safely ------------------------------------


def test_invalid_threshold_fails_safely(
    module, isolated_model_versions_root, isolated_input_repo_root, tmp_path, capsys
):
    _save_synthetic_artifact()
    input_path = tmp_path / "input.json"
    _write_input_json(input_path)

    exit_code = module.main(
        ["--model-version", "synthetic-test-model", "--input", str(input_path), "--threshold", "1.5"]
    )

    assert exit_code == 1
    captured = capsys.readouterr()
    assert "Invalid explanation request" in captured.err


# ---- 46. invalid top_k fails safely -----------------------------------------


def test_invalid_top_k_zero_fails_safely(
    module, isolated_model_versions_root, isolated_input_repo_root, tmp_path, capsys
):
    _save_synthetic_artifact()
    input_path = tmp_path / "input.json"
    _write_input_json(input_path)

    exit_code = module.main(
        ["--model-version", "synthetic-test-model", "--input", str(input_path), "--top-k", "0"]
    )

    assert exit_code == 1
    captured = capsys.readouterr()
    assert "Invalid explanation request" in captured.err


def test_invalid_top_k_above_maximum_fails_safely(
    module, isolated_model_versions_root, isolated_input_repo_root, tmp_path, capsys
):
    _save_synthetic_artifact()
    input_path = tmp_path / "input.json"
    _write_input_json(input_path)

    exit_code = module.main(
        [
            "--model-version",
            "synthetic-test-model",
            "--input",
            str(input_path),
            "--top-k",
            str(len(FEATURE_COLUMNS) + 1),
        ]
    )

    assert exit_code == 1
    captured = capsys.readouterr()
    assert "Invalid explanation request" in captured.err


# ---- 47. unsupported classifier fails safely -------------------------------


def test_unsupported_classifier_fails_safely(
    module, isolated_model_versions_root, isolated_input_repo_root, tmp_path, capsys
):
    from sklearn.pipeline import Pipeline
    from sklearn.tree import DecisionTreeClassifier

    X, y = _synthetic_training_matrix()
    preprocessing = build_model_pipeline().named_steps["preprocessing"]
    pipeline = Pipeline(steps=[("preprocessing", preprocessing), ("classifier", DecisionTreeClassifier())])
    pipeline.fit(X, y)

    manifest = {
        "artifact_schema_version": ARTIFACT_SCHEMA_VERSION,
        "model_version": "tree-model",
        "dataset_schema_version": DATASET_SCHEMA_VERSION,
        "classifier_class_order": [str(c) for c in pipeline.classes_],
        "model_feature_columns": list(FEATURE_COLUMNS),
        "positive_class": LABEL_POSITIVE,
    }
    save_model_artifact(
        model_version="tree-model", pipeline=pipeline, manifest_without_hash=manifest, metrics={}
    )

    input_path = tmp_path / "input.json"
    _write_input_json(input_path)

    exit_code = module.main(["--model-version", "tree-model", "--input", str(input_path)])

    assert exit_code == 1
    captured = capsys.readouterr()
    assert "Unsupported model artifact" in captured.err


# ---- 48-51. safe console output ---------------------------------------------


def test_console_shows_feature_names_but_not_feature_values(
    module, isolated_model_versions_root, isolated_input_repo_root, tmp_path, capsys
):
    _save_synthetic_artifact()
    input_path = tmp_path / "input.json"
    _write_input_json(input_path, features={**_valid_features(), "provider": "UNIQUE_SENTINEL_VALUE"})

    module.main(["--model-version", "synthetic-test-model", "--input", str(input_path), "--top-k", str(len(FEATURE_COLUMNS))])

    captured = capsys.readouterr()
    assert "provider" in captured.out  # feature NAME is safe to show
    assert "UNIQUE_SENTINEL_VALUE" not in captured.out  # feature VALUE must never appear


def test_console_shows_no_encoded_category_values(
    module, isolated_model_versions_root, isolated_input_repo_root, tmp_path, capsys
):
    _save_synthetic_artifact()
    input_path = tmp_path / "input.json"
    _write_input_json(input_path)

    module.main(["--model-version", "synthetic-test-model", "--input", str(input_path), "--top-k", str(len(FEATURE_COLUMNS))])

    captured = capsys.readouterr()
    for line in captured.out.splitlines():
        if ":" in line and "(" in line:
            feature_name = line.strip().split(":")[0]
            assert feature_name in FEATURE_COLUMNS or feature_name in (
                "Model version",
                "Predicted label",
                "Positive probability",
                "Threshold",
                "Positive log odds",
                "Base log odds",
                "Omitted contribution total",
            )


def test_console_shows_no_coordinates_or_identifiers(
    module, isolated_model_versions_root, isolated_input_repo_root, tmp_path, capsys
):
    _save_synthetic_artifact()
    input_path = tmp_path / "input.json"
    _write_input_json(input_path, features={**_valid_features(), "latitude": 18.512345, "longitude": 100.512345})

    module.main(["--model-version", "synthetic-test-model", "--input", str(input_path)])

    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert "18.512345" not in combined
    assert "100.512345" not in combined
    for forbidden in ("verification_id", "alert_id", "risk_evaluation_id", "hotspot_id"):
        assert forbidden not in combined


def test_console_shows_no_absolute_paths(
    module, isolated_model_versions_root, isolated_input_repo_root, tmp_path, capsys
):
    _save_synthetic_artifact()
    input_path = tmp_path / "input.json"
    _write_input_json(input_path)

    module.main(["--model-version", "synthetic-test-model", "--input", str(input_path)])

    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert str(input_path) not in combined
    assert str(isolated_model_versions_root) not in combined


# ---- 52. raw exceptions are not printed -------------------------------------


def test_raw_exceptions_are_never_printed(
    module, isolated_model_versions_root, isolated_input_repo_root, tmp_path, capsys, monkeypatch
):
    _save_synthetic_artifact()
    input_path = tmp_path / "input.json"
    _write_input_json(input_path)

    def _boom(*args, **kwargs):
        raise RuntimeError("a raw internal detail that must never be printed")

    monkeypatch.setattr(module, "explain_fire_prediction", _boom)

    exit_code = module.main(["--model-version", "synthetic-test-model", "--input", str(input_path)])

    assert exit_code == 1
    captured = capsys.readouterr()
    assert "a raw internal detail" not in captured.err
    assert "Traceback" not in captured.err
    assert "unexpected internal error" in captured.err.lower()


# ---- 53. CLI imports no DB/config/export/readiness/training/API modules ---


def test_cli_imports_no_forbidden_modules():
    source = SCRIPT_PATH.read_text(encoding="utf-8")
    for forbidden in (
        "app.core.database",
        "app.core.config",
        "get_session_factory",
        "assert_firewatch_database",
        "training_dataset_export_service",
        "dataset_readiness",
        "train_model",
        "save_model_artifact",
        "fastapi",
    ):
        assert forbidden not in source


# ---- 54. CLI never calls fit or fit_transform ------------------------------


def test_cli_never_calls_fit_or_fit_transform():
    source = SCRIPT_PATH.read_text(encoding="utf-8")
    assert ".fit(" not in source
    assert ".fit_transform(" not in source


def test_pipeline_is_never_fitted_during_explanation(
    module, isolated_model_versions_root, isolated_input_repo_root, tmp_path, monkeypatch
):
    _save_synthetic_artifact()
    input_path = tmp_path / "input.json"
    _write_input_json(input_path)

    from sklearn.pipeline import Pipeline

    original_fit = Pipeline.fit
    calls = []

    def _tracking_fit(self, *args, **kwargs):
        calls.append(True)
        return original_fit(self, *args, **kwargs)

    monkeypatch.setattr(Pipeline, "fit", _tracking_fit)

    module.main(["--model-version", "synthetic-test-model", "--input", str(input_path)])

    assert calls == []


# ---- 55. no synthetic artifact or JSON remains after tests -----------------


def test_real_model_versions_directory_contains_only_the_readme():
    real_root = REPO_ROOT / "backend" / "app" / "ai" / "model_versions"
    entries = sorted(p.name for p in real_root.iterdir())
    assert entries == ["README.md"]


def test_real_data_training_directory_has_no_generated_artifacts():
    real_dir = REPO_ROOT / "data" / "training"
    entries = sorted(p.name for p in real_dir.iterdir())
    assert entries == [".gitkeep"]


def test_no_report_file_overwrite_flag_exists():
    source = SCRIPT_PATH.read_text(encoding="utf-8")
    assert "--overwrite" not in source
    assert "--report" not in source
