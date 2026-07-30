"""Tests for scripts/check_model_release.py (Phase 5.3B2B1 -- Explicit AI
Model Release Review Contract).

Loads the script as a module via importlib (mirroring
tests/test_check_training_readiness.py's own established convention).
Every model artifact and release record here is synthetic, written into
a temporary, monkeypatched MODEL_VERSIONS_ROOT/MODEL_RELEASES_ROOT --
never a real committed model version, never a real release record,
never a database connection.
"""

import importlib.util
import json
import re
from pathlib import Path

import pytest
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline

import app.ai.model_artifact as model_artifact
import app.ai.model_loader as model_loader
import app.ai.model_release as model_release
from app.ai.feature_builder import DATASET_SCHEMA_VERSION
from app.ai.model_artifact import ARTIFACT_SCHEMA_VERSION, compute_sha256, save_model_artifact
from app.ai.model_release import (
    MODEL_RELEASE_SCHEMA_VERSION,
    RELEASE_STATUS_APPROVED,
    USAGE_SCOPE_READ_ONLY_INFERENCE,
)
from app.ai.training_contract import FEATURE_COLUMNS, LABEL_NEGATIVE, LABEL_POSITIVE

SCRIPT_PATH = Path(__file__).resolve().parent.parent.parent / "scripts" / "check_model_release.py"
_SYNTHETIC_DATASET_SHA256 = "a" * 64


def _code_only_source(path: Path) -> str:
    """The script's source with triple-quoted docstrings stripped, so a
    source-inspection test only ever matches actual code, never prose in
    a docstring that happens to describe what the code does NOT do."""
    source = path.read_text(encoding="utf-8")
    return re.sub(r'""".*?"""', "", source, flags=re.DOTALL)


def _load_script_module():
    spec = importlib.util.spec_from_file_location("_check_model_release_script_under_test", SCRIPT_PATH)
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
def isolated_release_root(tmp_path, monkeypatch):
    root = tmp_path / "model_releases"
    monkeypatch.setattr(model_release, "MODEL_RELEASES_ROOT", root)
    return root


def _tiny_fitted_pipeline() -> Pipeline:
    from sklearn.compose import ColumnTransformer
    from sklearn.preprocessing import StandardScaler

    preprocessing = ColumnTransformer(transformers=[("numeric", StandardScaler(), [0])])
    pipeline = Pipeline(steps=[("preprocessing", preprocessing), ("classifier", LogisticRegression())])
    pipeline.fit([[0.0], [1.0], [0.0], [1.0]], [LABEL_NEGATIVE, LABEL_POSITIVE, LABEL_NEGATIVE, LABEL_POSITIVE])
    return pipeline


def _manifest_stub(model_version: str, **overrides) -> dict:
    manifest = {
        "artifact_schema_version": ARTIFACT_SCHEMA_VERSION,
        "model_version": model_version,
        "dataset_schema_version": DATASET_SCHEMA_VERSION,
        "classifier_class_order": [LABEL_NEGATIVE, LABEL_POSITIVE],
        "model_feature_columns": list(FEATURE_COLUMNS),
        "positive_class": LABEL_POSITIVE,
        "dataset_sha256": _SYNTHETIC_DATASET_SHA256,
    }
    manifest.update(overrides)
    return manifest


def _save_valid_artifact(model_version: str = "v1", **manifest_overrides) -> Path:
    return save_model_artifact(
        model_version=model_version,
        pipeline=_tiny_fitted_pipeline(),
        manifest_without_hash=_manifest_stub(model_version, **manifest_overrides),
        metrics={"held_out_test_metrics": {"accuracy": 1.0}},
    )


def _release_payload(*, model_version: str, artifact_dir: Path, **overrides) -> dict:
    manifest_path = artifact_dir / model_artifact.MANIFEST_FILENAME
    metrics_path = artifact_dir / model_artifact.METRICS_FILENAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    payload = {
        "release_schema_version": MODEL_RELEASE_SCHEMA_VERSION,
        "release_status": RELEASE_STATUS_APPROVED,
        "usage_scope": USAGE_SCOPE_READ_ONLY_INFERENCE,
        "model_version": model_version,
        "artifact_schema_version": manifest["artifact_schema_version"],
        "dataset_schema_version": manifest["dataset_schema_version"],
        "model_sha256": manifest["model_sha256"],
        "dataset_sha256": manifest["dataset_sha256"],
        "manifest_sha256": compute_sha256(manifest_path),
        "metrics_sha256": compute_sha256(metrics_path),
        "released_at_utc": "2026-01-01T00:00:00Z",
    }
    payload.update(overrides)
    return payload


def _write_release_record(root: Path, filename_model_version: str, payload: dict) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{filename_model_version}.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _save_valid_artifact_and_release(model_version: str, release_root: Path, **release_overrides) -> Path:
    artifact_dir = _save_valid_artifact(model_version)
    payload = _release_payload(model_version=model_version, artifact_dir=artifact_dir, **release_overrides)
    _write_release_record(release_root, model_version, payload)
    return artifact_dir


# ---- 40/45. valid synthetic release exits 0 and prints RELEASE VALID -------


def test_valid_release_exits_zero_and_prints_release_valid(
    module, isolated_model_versions_root, isolated_release_root, capsys
):
    _save_valid_artifact_and_release("v1", isolated_release_root)

    exit_code = module.main(["--model-version", "v1"])
    captured = capsys.readouterr()

    assert exit_code == 0
    assert "RELEASE VALID" in captured.out


# ---- 41. missing release exits 2 --------------------------------------------


def test_missing_release_exits_two(module, isolated_model_versions_root, isolated_release_root, capsys):
    _save_valid_artifact("v1")

    exit_code = module.main(["--model-version", "v1"])
    captured = capsys.readouterr()

    assert exit_code == 2
    assert "RELEASE VALID" not in captured.out


# ---- 42. invalid release exits 3 --------------------------------------------


def test_invalid_release_exits_three(module, isolated_model_versions_root, isolated_release_root, capsys):
    _save_valid_artifact_and_release("v1", isolated_release_root, release_status="pending")

    exit_code = module.main(["--model-version", "v1"])
    captured = capsys.readouterr()

    assert exit_code == 3
    assert "RELEASE VALID" not in captured.out


# ---- 43. invalid artifact exits 3 -------------------------------------------


def test_invalid_artifact_exits_three(module, isolated_model_versions_root, isolated_release_root, capsys):
    artifact_dir = _save_valid_artifact_and_release("v1", isolated_release_root)
    model_path = artifact_dir / model_artifact.MODEL_FILENAME
    model_path.write_bytes(model_path.read_bytes() + b"tampered")

    exit_code = module.main(["--model-version", "v1"])
    captured = capsys.readouterr()

    assert exit_code == 3
    assert "RELEASE VALID" not in captured.out


# ---- 44. invalid model version fails safely ---------------------------------


def test_invalid_model_version_fails_safely(module, isolated_model_versions_root, isolated_release_root, capsys):
    exit_code = module.main(["--model-version", "BAD VERSION"])
    captured = capsys.readouterr()

    assert exit_code == 1
    assert "RELEASE VALID" not in captured.out
    assert "Traceback" not in captured.err


def test_missing_model_version_argument_exits_nonzero(module):
    with pytest.raises(SystemExit):
        module.main([])


# ---- 46/47/48/49/50. no leakage in console output ---------------------------


def test_console_never_prints_complete_sha_or_absolute_path_or_raw_content(
    module, isolated_model_versions_root, isolated_release_root, capsys, tmp_path
):
    artifact_dir = _save_valid_artifact_and_release("v1", isolated_release_root)
    manifest = json.loads((artifact_dir / model_artifact.MANIFEST_FILENAME).read_text(encoding="utf-8"))

    module.main(["--model-version", "v1"])
    captured = capsys.readouterr()
    output = captured.out + captured.err

    assert manifest["model_sha256"] not in output
    assert manifest["dataset_sha256"] not in output
    assert str(tmp_path) not in output
    assert str(isolated_model_versions_root) not in output
    assert str(isolated_release_root) not in output
    assert "held_out_test_metrics" not in output
    assert "accuracy" not in output
    assert "coef" not in output.lower()


def test_console_never_prints_a_64_character_hex_hash(
    module, isolated_model_versions_root, isolated_release_root, capsys
):
    _save_valid_artifact_and_release("v1", isolated_release_root)

    module.main(["--model-version", "v1"])
    captured = capsys.readouterr()

    import re

    assert re.search(r"\b[0-9a-fA-F]{64}\b", captured.out) is None


# ---- 51. CLI imports no database/config/runtime/API module -----------------


def test_cli_imports_no_database_config_runtime_or_api_module():
    source = _code_only_source(SCRIPT_PATH)
    forbidden_tokens = (
        "app.core.config",
        "app.core.database",
        "app.services",
        "app.api",
        "sqlalchemy",
        "joblib",
    )
    for token in forbidden_tokens:
        assert token not in source


# ---- 52. CLI has no activation behavior -------------------------------------


def test_cli_has_no_activation_behavior():
    source = _code_only_source(SCRIPT_PATH)
    for forbidden in ("AI_INFERENCE_ENABLED", "Settings", ".activate("):
        assert forbidden not in source


# ---- 53. CLI has no writer or overwrite behavior ----------------------------


def test_cli_has_no_writer_or_overwrite_behavior():
    source = _code_only_source(SCRIPT_PATH)
    for forbidden in ("write_text(", "write_bytes(", "mkstemp(", "os.replace(", "open(", "--overwrite"):
        assert forbidden not in source


# ---- 54. no synthetic artifact or release file remains after tests ---------


def test_no_stray_files_remain_in_real_trees():
    real_release_root = model_release.MODEL_RELEASES_ROOT
    if real_release_root.exists():
        assert list(real_release_root.glob("*.json")) == []

    real_model_versions_root = model_artifact.MODEL_VERSIONS_ROOT
    if real_model_versions_root.exists():
        synthetic_names = {"v1", "v2"}
        existing_names = {p.name for p in real_model_versions_root.iterdir()}
        assert not (synthetic_names & existing_names)
