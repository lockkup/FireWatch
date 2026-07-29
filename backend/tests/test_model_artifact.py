"""Tests for app.ai.model_artifact (Phase 5.2A).

Every model version created here is written under a temporary directory
(monkeypatched MODEL_VERSIONS_ROOT) -- never a real committed model
version under backend/app/ai/model_versions.
"""

import json
from pathlib import Path

import pytest
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline

import app.ai.model_artifact as model_artifact
from app.ai.model_artifact import (
    ArtifactAlreadyExistsError,
    InvalidModelVersionError,
    compute_sha256,
    save_model_artifact,
    validate_model_version,
)


@pytest.fixture()
def isolated_model_versions_root(tmp_path, monkeypatch):
    root = tmp_path / "model_versions"
    root.mkdir()
    monkeypatch.setattr(model_artifact, "MODEL_VERSIONS_ROOT", root)
    return root


def _tiny_fitted_pipeline() -> Pipeline:
    pipeline = Pipeline(steps=[("classifier", LogisticRegression())])
    pipeline.fit([[0.0], [1.0], [0.0], [1.0]], ["negative", "positive", "negative", "positive"])
    return pipeline


def _manifest_stub(model_version: str) -> dict:
    return {
        "artifact_schema_version": "firewatch_binary_model_artifact_v1",
        "model_version": model_version,
        "dataset_schema_version": "firewatch_verified_hotspot_v1",
        "classifier_class_order": ["negative", "positive"],
    }


# ---- model-version validation ----------------------------------------------


@pytest.mark.parametrize("version", ["v1", "2026-07-29-v1", "a", "a" * 64, "a.b-c_d"])
def test_valid_model_versions_are_accepted(version):
    validate_model_version(version)


@pytest.mark.parametrize(
    "version",
    ["", "V1", "-v1", "_v1", ".v1", "a" * 65, "with space", "with/slash", "with\\backslash", "../escape"],
)
def test_invalid_model_versions_are_rejected(version):
    with pytest.raises(InvalidModelVersionError):
        validate_model_version(version)


# ---- artifact creation ------------------------------------------------------


def test_save_model_artifact_creates_all_three_files(isolated_model_versions_root):
    target = save_model_artifact(
        model_version="v1",
        pipeline=_tiny_fitted_pipeline(),
        manifest_without_hash=_manifest_stub("v1"),
        metrics={"held_out_test_metrics": {"accuracy": 1.0}},
    )
    assert target == isolated_model_versions_root / "v1"
    assert (target / "model.joblib").is_file()
    assert (target / "manifest.json").is_file()
    assert (target / "metrics.json").is_file()


def test_existing_version_refuses_overwrite(isolated_model_versions_root):
    save_model_artifact(
        model_version="v1",
        pipeline=_tiny_fitted_pipeline(),
        manifest_without_hash=_manifest_stub("v1"),
        metrics={},
    )
    with pytest.raises(ArtifactAlreadyExistsError):
        save_model_artifact(
            model_version="v1",
            pipeline=_tiny_fitted_pipeline(),
            manifest_without_hash=_manifest_stub("v1"),
            metrics={},
        )


def test_existing_version_directory_is_untouched_after_a_refused_overwrite(isolated_model_versions_root):
    target = save_model_artifact(
        model_version="v1",
        pipeline=_tiny_fitted_pipeline(),
        manifest_without_hash=_manifest_stub("v1"),
        metrics={"held_out_test_metrics": {"accuracy": 1.0}},
    )
    original_manifest = (target / "manifest.json").read_text(encoding="utf-8")

    with pytest.raises(ArtifactAlreadyExistsError):
        save_model_artifact(
            model_version="v1",
            pipeline=_tiny_fitted_pipeline(),
            manifest_without_hash=_manifest_stub("v1"),
            metrics={"held_out_test_metrics": {"accuracy": 0.0}},
        )

    assert (target / "manifest.json").read_text(encoding="utf-8") == original_manifest


def test_no_temporary_directory_remains_after_success(isolated_model_versions_root):
    save_model_artifact(
        model_version="v1",
        pipeline=_tiny_fitted_pipeline(),
        manifest_without_hash=_manifest_stub("v1"),
        metrics={},
    )
    entries = list(isolated_model_versions_root.iterdir())
    assert entries == [isolated_model_versions_root / "v1"]


def test_failure_removes_the_temporary_directory(isolated_model_versions_root, monkeypatch):
    def _boom(*args, **kwargs):
        raise OSError("simulated joblib.dump failure")

    monkeypatch.setattr(model_artifact.joblib, "dump", _boom)

    with pytest.raises(OSError):
        save_model_artifact(
            model_version="v1",
            pipeline=_tiny_fitted_pipeline(),
            manifest_without_hash=_manifest_stub("v1"),
            metrics={},
        )

    assert list(isolated_model_versions_root.iterdir()) == []


def test_invalid_model_version_is_rejected_before_any_write(isolated_model_versions_root):
    with pytest.raises(InvalidModelVersionError):
        save_model_artifact(
            model_version="Invalid Version!",
            pipeline=_tiny_fitted_pipeline(),
            manifest_without_hash=_manifest_stub("Invalid Version!"),
            metrics={},
        )
    assert list(isolated_model_versions_root.iterdir()) == []


# ---- hashing ----------------------------------------------------------------


def test_dataset_and_model_sha256_are_correct(isolated_model_versions_root, tmp_path):
    dataset_bytes = b"header\nrow1\nrow2\n"
    dataset_path = tmp_path / "dataset.csv"
    dataset_path.write_bytes(dataset_bytes)

    import hashlib

    expected_dataset_hash = hashlib.sha256(dataset_bytes).hexdigest()
    assert compute_sha256(dataset_path) == expected_dataset_hash

    target = save_model_artifact(
        model_version="v1",
        pipeline=_tiny_fitted_pipeline(),
        manifest_without_hash=_manifest_stub("v1"),
        metrics={},
    )
    manifest = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
    expected_model_hash = compute_sha256(target / "model.joblib")
    assert manifest["model_sha256"] == expected_model_hash


# ---- no leakage in manifest/metrics -----------------------------------------


def test_manifest_contains_no_row_identifiers(isolated_model_versions_root):
    target = save_model_artifact(
        model_version="v1",
        pipeline=_tiny_fitted_pipeline(),
        manifest_without_hash=_manifest_stub("v1"),
        metrics={},
    )
    manifest_text = (target / "manifest.json").read_text(encoding="utf-8")
    for forbidden in ("verification_id", "alert_id", "hotspot_id", "review_note", "verification_note"):
        assert forbidden not in manifest_text


def test_manifest_contains_no_absolute_dataset_path(isolated_model_versions_root, tmp_path):
    manifest_input = _manifest_stub("v1")
    manifest_input["dataset_sha256"] = "abc123"
    target = save_model_artifact(
        model_version="v1",
        pipeline=_tiny_fitted_pipeline(),
        manifest_without_hash=manifest_input,
        metrics={},
    )
    manifest_text = (target / "manifest.json").read_text(encoding="utf-8")
    assert str(tmp_path) not in manifest_text
    assert "C:\\" not in manifest_text
    assert "D:\\" not in manifest_text


# ---- deterministic JSON formatting ------------------------------------------


def test_manifest_json_has_deterministic_sorted_keys(isolated_model_versions_root):
    manifest_input = dict(_manifest_stub("v1"))
    manifest_input["zzz_last"] = 1
    manifest_input["aaa_first"] = 2
    target = save_model_artifact(
        model_version="v1",
        pipeline=_tiny_fitted_pipeline(),
        manifest_without_hash=manifest_input,
        metrics={},
    )
    raw_text = (target / "manifest.json").read_text(encoding="utf-8")
    parsed = json.loads(raw_text)
    reserialized = json.dumps(parsed, sort_keys=True, indent=2) + "\n"
    assert raw_text == reserialized
    assert raw_text.endswith("\n")


def test_metrics_json_is_valid_utf8_and_newline_terminated(isolated_model_versions_root):
    target = save_model_artifact(
        model_version="v1",
        pipeline=_tiny_fitted_pipeline(),
        manifest_without_hash=_manifest_stub("v1"),
        metrics={"held_out_test_metrics": {"accuracy": 0.9}},
    )
    raw_bytes = (target / "metrics.json").read_bytes()
    assert raw_bytes.decode("utf-8")
    assert raw_bytes.endswith(b"\n")
