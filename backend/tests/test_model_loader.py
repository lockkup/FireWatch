"""Tests for app.ai.model_loader (Phase 5.2A).

Every artifact loaded here is written by app.ai.model_artifact.
save_model_artifact() into a temporary, monkeypatched
MODEL_VERSIONS_ROOT -- never a real committed model version.
"""

import json

import joblib
import pytest
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline

import app.ai.model_artifact as model_artifact
import app.ai.model_loader as model_loader
from app.ai.model_artifact import ARTIFACT_SCHEMA_VERSION, save_model_artifact
from app.ai.feature_builder import DATASET_SCHEMA_VERSION
from app.ai.model_loader import (
    ArtifactIntegrityError,
    ArtifactMissingError,
    ArtifactPathError,
    load_model_artifact,
)
from app.ai.model_artifact import InvalidModelVersionError


@pytest.fixture()
def isolated_model_versions_root(tmp_path, monkeypatch):
    root = tmp_path / "model_versions"
    root.mkdir()
    monkeypatch.setattr(model_artifact, "MODEL_VERSIONS_ROOT", root)
    monkeypatch.setattr(model_loader, "MODEL_VERSIONS_ROOT", root)
    return root


def _tiny_fitted_pipeline() -> Pipeline:
    pipeline = Pipeline(steps=[("classifier", LogisticRegression())])
    pipeline.fit([[0.0], [1.0], [0.0], [1.0]], ["negative", "positive", "negative", "positive"])
    return pipeline


def _manifest_stub(model_version: str, **overrides) -> dict:
    manifest = {
        "artifact_schema_version": ARTIFACT_SCHEMA_VERSION,
        "model_version": model_version,
        "dataset_schema_version": DATASET_SCHEMA_VERSION,
        "classifier_class_order": ["negative", "positive"],
    }
    manifest.update(overrides)
    return manifest


def _save_valid_artifact(model_version: str = "v1") -> None:
    save_model_artifact(
        model_version=model_version,
        pipeline=_tiny_fitted_pipeline(),
        manifest_without_hash=_manifest_stub(model_version),
        metrics={"held_out_test_metrics": {"accuracy": 1.0}},
    )


# ---- happy path --------------------------------------------------------


def test_valid_artifact_loads_successfully(isolated_model_versions_root):
    _save_valid_artifact("v1")
    loaded = load_model_artifact("v1")
    assert loaded.model_version == "v1"
    assert list(loaded.pipeline.classes_) == ["negative", "positive"]
    assert loaded.manifest["model_version"] == "v1"


def test_loaded_pipeline_can_predict(isolated_model_versions_root):
    _save_valid_artifact("v1")
    loaded = load_model_artifact("v1")
    predictions = loaded.pipeline.predict([[0.0], [1.0]])
    assert set(predictions).issubset({"negative", "positive"})


# ---- path safety --------------------------------------------------------


def test_nonexistent_model_version_is_rejected(isolated_model_versions_root):
    with pytest.raises(ArtifactPathError):
        load_model_artifact("does-not-exist")


def test_path_traversal_via_model_version_is_rejected(isolated_model_versions_root):
    with pytest.raises(InvalidModelVersionError):
        load_model_artifact("../outside")


@pytest.mark.parametrize("version", ["C:\\Windows\\System32", "/etc/passwd", "a/b", "a\\b"])
def test_path_like_model_versions_are_rejected(isolated_model_versions_root, version):
    with pytest.raises(InvalidModelVersionError):
        load_model_artifact(version)


def test_symlink_escape_is_rejected(isolated_model_versions_root, tmp_path):
    outside = tmp_path / "outside_target"
    outside.mkdir()
    (outside / "manifest.json").write_text(
        json.dumps(_manifest_stub("evil")), encoding="utf-8"
    )
    link_path = isolated_model_versions_root / "evil"
    try:
        link_path.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation is not permitted in this environment")

    with pytest.raises(ArtifactPathError):
        load_model_artifact("evil")


# ---- required files ------------------------------------------------------


def test_missing_manifest_is_rejected(isolated_model_versions_root):
    version_dir = isolated_model_versions_root / "v1"
    version_dir.mkdir()
    (version_dir / "model.joblib").write_bytes(b"not a real joblib file")
    with pytest.raises(ArtifactMissingError):
        load_model_artifact("v1")


def test_missing_model_file_is_rejected(isolated_model_versions_root):
    version_dir = isolated_model_versions_root / "v1"
    version_dir.mkdir()
    (version_dir / "manifest.json").write_text(json.dumps(_manifest_stub("v1")), encoding="utf-8")
    with pytest.raises(ArtifactMissingError):
        load_model_artifact("v1")


# ---- schema validation -----------------------------------------------------


def test_wrong_artifact_schema_version_is_rejected(isolated_model_versions_root):
    _save_valid_artifact("v1")
    manifest_path = isolated_model_versions_root / "v1" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["artifact_schema_version"] = "some_other_artifact_schema"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(ArtifactIntegrityError):
        load_model_artifact("v1")


def test_wrong_dataset_schema_version_is_rejected(isolated_model_versions_root):
    _save_valid_artifact("v1")
    manifest_path = isolated_model_versions_root / "v1" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["dataset_schema_version"] = "some_other_dataset_schema"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(ArtifactIntegrityError):
        load_model_artifact("v1")


def test_manifest_model_version_mismatch_is_rejected(isolated_model_versions_root):
    _save_valid_artifact("v1")
    manifest_path = isolated_model_versions_root / "v1" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["model_version"] = "some-other-version"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(ArtifactIntegrityError):
        load_model_artifact("v1")


# ---- integrity hash verification (before joblib.load) -----------------------


def test_model_hash_mismatch_is_rejected_before_joblib_load(isolated_model_versions_root, monkeypatch):
    _save_valid_artifact("v1")
    model_path = isolated_model_versions_root / "v1" / "model.joblib"
    model_path.write_bytes(model_path.read_bytes() + b"tampered")

    calls = []
    monkeypatch.setattr(model_loader.joblib, "load", lambda path: calls.append(path) or _tiny_fitted_pipeline())

    with pytest.raises(ArtifactIntegrityError):
        load_model_artifact("v1")

    assert calls == []


def test_missing_model_sha256_field_is_rejected(isolated_model_versions_root):
    _save_valid_artifact("v1")
    manifest_path = isolated_model_versions_root / "v1" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    del manifest["model_sha256"]
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(ArtifactIntegrityError):
        load_model_artifact("v1")


# ---- classifier class validation --------------------------------------------


def test_unexpected_classifier_classes_are_rejected(isolated_model_versions_root):
    # Save a valid artifact, then corrupt only the manifest's recorded
    # class order (post-hash) so the hash check still passes but the
    # classifier-class check must independently catch the mismatch.
    pipeline = _tiny_fitted_pipeline()
    manifest_input = _manifest_stub("v1")
    manifest_input["classifier_class_order"] = ["should_not_match", "these_classes"]
    target = save_model_artifact(
        model_version="v1",
        pipeline=pipeline,
        manifest_without_hash=manifest_input,
        metrics={},
    )
    # The hash in the manifest was computed from the real model.joblib,
    # so it still matches -- only classifier_class_order is wrong.
    manifest = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["classifier_class_order"] == ["should_not_match", "these_classes"]

    with pytest.raises(ArtifactIntegrityError):
        load_model_artifact("v1")


# ---- no arbitrary external file can be loaded -------------------------------


def test_loader_only_ever_accepts_a_bare_version_string(isolated_model_versions_root, tmp_path):
    # There is no way to pass an arbitrary external .joblib path to
    # load_model_artifact() at all -- it only accepts a model_version
    # string validated by a slash-free regex.
    external_joblib = tmp_path / "arbitrary_external_model.joblib"
    joblib.dump(_tiny_fitted_pipeline(), external_joblib)
    with pytest.raises(InvalidModelVersionError):
        load_model_artifact(str(external_joblib))
