"""Tests for app.ai.model_loader (Phase 5.2A; hardened by Phase 5.3A1).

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
from app.ai.feature_builder import DATASET_SCHEMA_VERSION
from app.ai.model_artifact import (
    ARTIFACT_SCHEMA_VERSION,
    InvalidModelVersionError,
    MANIFEST_FILENAME,
    METRICS_FILENAME,
    MODEL_FILENAME,
    save_model_artifact,
)
from app.ai.model_loader import (
    ArtifactIntegrityError,
    ArtifactMissingError,
    ArtifactPathError,
    load_model_artifact,
)
from app.ai.training_contract import FEATURE_COLUMNS, LABEL_NEGATIVE, LABEL_POSITIVE


@pytest.fixture()
def isolated_model_versions_root(tmp_path, monkeypatch):
    root = tmp_path / "model_versions"
    root.mkdir()
    monkeypatch.setattr(model_artifact, "MODEL_VERSIONS_ROOT", root)
    monkeypatch.setattr(model_loader, "MODEL_VERSIONS_ROOT", root)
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
    }
    manifest.update(overrides)
    return manifest


def _save_valid_artifact(model_version: str = "v1", **manifest_overrides) -> None:
    save_model_artifact(
        model_version=model_version,
        pipeline=_tiny_fitted_pipeline(),
        manifest_without_hash=_manifest_stub(model_version, **manifest_overrides),
        metrics={"held_out_test_metrics": {"accuracy": 1.0}},
    )


def _corrupt_manifest(root, version_dir_name: str, **field_overrides) -> None:
    manifest_path = root / version_dir_name / MANIFEST_FILENAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest.update(field_overrides)
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")


# ---- 1. happy path --------------------------------------------------------


def test_valid_synthetic_artifact_loads_successfully(isolated_model_versions_root):
    _save_valid_artifact("v1")
    loaded = load_model_artifact("v1")
    assert loaded.model_version == "v1"
    assert list(loaded.pipeline.classes_) == [LABEL_NEGATIVE, LABEL_POSITIVE]
    assert loaded.manifest["model_version"] == "v1"
    assert loaded.metrics == {"held_out_test_metrics": {"accuracy": 1.0}}
    assert loaded.artifact_dir.name == "v1"


def test_loaded_pipeline_can_predict(isolated_model_versions_root):
    _save_valid_artifact("v1")
    loaded = load_model_artifact("v1")
    predictions = loaded.pipeline.predict([[0.0], [1.0]])
    assert set(predictions).issubset({LABEL_NEGATIVE, LABEL_POSITIVE})


# ---- 2. invalid model-version format rejected ------------------------------


@pytest.mark.parametrize("version", ["", "V1", "-v1", "a" * 65, "with space"])
def test_invalid_model_version_format_is_rejected(isolated_model_versions_root, version):
    with pytest.raises(InvalidModelVersionError):
        load_model_artifact(version)


# ---- 3/4. traversal / symlink model-version directory rejected -----------


def test_path_traversal_via_model_version_is_rejected(isolated_model_versions_root):
    with pytest.raises(InvalidModelVersionError):
        load_model_artifact("../outside")


def test_nonexistent_model_version_is_rejected(isolated_model_versions_root):
    with pytest.raises(ArtifactPathError):
        load_model_artifact("does-not-exist")


def test_symlink_model_version_directory_escape_is_rejected(isolated_model_versions_root, tmp_path):
    outside = tmp_path / "outside_target"
    outside.mkdir()
    (outside / MANIFEST_FILENAME).write_text(json.dumps(_manifest_stub("evil")), encoding="utf-8")
    link_path = isolated_model_versions_root / "evil"
    try:
        link_path.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation is not permitted in this environment")

    with pytest.raises(ArtifactPathError):
        load_model_artifact("evil")


def test_symlink_model_version_directory_within_root_is_still_rejected(isolated_model_versions_root):
    # A model-version directory that is itself a symbolic link must be
    # rejected even when its target resolves back inside
    # MODEL_VERSIONS_ROOT (Phase 5.3A1 section E item 4).
    _save_valid_artifact("real-version")
    link_path = isolated_model_versions_root / "aliased-version"
    try:
        link_path.symlink_to(isolated_model_versions_root / "real-version", target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation is not permitted in this environment")

    with pytest.raises(ArtifactPathError):
        load_model_artifact("aliased-version")


# ---- 5. symlink artifact file rejected -------------------------------------


def test_symlink_model_joblib_file_is_rejected(isolated_model_versions_root, tmp_path):
    _save_valid_artifact("v1")
    real_model = isolated_model_versions_root / "v1" / MODEL_FILENAME
    decoy_target = tmp_path / "decoy.joblib"
    decoy_target.write_bytes(real_model.read_bytes())
    real_model.unlink()
    try:
        real_model.symlink_to(decoy_target)
    except OSError:
        pytest.skip("symlink creation is not permitted in this environment")

    with pytest.raises(ArtifactPathError):
        load_model_artifact("v1")


# ---- 6/7/8. missing required files rejected --------------------------------


def test_missing_model_joblib_is_rejected(isolated_model_versions_root):
    version_dir = isolated_model_versions_root / "v1"
    version_dir.mkdir()
    (version_dir / MANIFEST_FILENAME).write_text(json.dumps(_manifest_stub("v1")), encoding="utf-8")
    (version_dir / METRICS_FILENAME).write_text("{}", encoding="utf-8")
    with pytest.raises(ArtifactMissingError):
        load_model_artifact("v1")


def test_missing_manifest_is_rejected(isolated_model_versions_root):
    version_dir = isolated_model_versions_root / "v1"
    version_dir.mkdir()
    (version_dir / MODEL_FILENAME).write_bytes(b"not a real joblib file")
    (version_dir / METRICS_FILENAME).write_text("{}", encoding="utf-8")
    with pytest.raises(ArtifactMissingError):
        load_model_artifact("v1")


def test_missing_metrics_is_rejected(isolated_model_versions_root):
    version_dir = isolated_model_versions_root / "v1"
    version_dir.mkdir()
    (version_dir / MODEL_FILENAME).write_bytes(b"not a real joblib file")
    (version_dir / MANIFEST_FILENAME).write_text(json.dumps(_manifest_stub("v1")), encoding="utf-8")
    with pytest.raises(ArtifactMissingError):
        load_model_artifact("v1")


# ---- 9/10. malformed JSON rejected ------------------------------------------


def test_malformed_manifest_json_is_rejected(isolated_model_versions_root):
    _save_valid_artifact("v1")
    manifest_path = isolated_model_versions_root / "v1" / MANIFEST_FILENAME
    manifest_path.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(ArtifactIntegrityError):
        load_model_artifact("v1")


def test_malformed_metrics_json_is_rejected(isolated_model_versions_root):
    _save_valid_artifact("v1")
    metrics_path = isolated_model_versions_root / "v1" / METRICS_FILENAME
    metrics_path.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(ArtifactIntegrityError):
        load_model_artifact("v1")


def test_manifest_json_array_instead_of_object_is_rejected(isolated_model_versions_root):
    _save_valid_artifact("v1")
    manifest_path = isolated_model_versions_root / "v1" / MANIFEST_FILENAME
    manifest_path.write_text("[1, 2, 3]", encoding="utf-8")
    with pytest.raises(ArtifactIntegrityError):
        load_model_artifact("v1")


# ---- 11-17. manifest contract validation ------------------------------------


def test_wrong_artifact_schema_version_is_rejected(isolated_model_versions_root):
    _save_valid_artifact("v1")
    _corrupt_manifest(isolated_model_versions_root, "v1", artifact_schema_version="some_other_schema")
    with pytest.raises(ArtifactIntegrityError):
        load_model_artifact("v1")


def test_wrong_dataset_schema_version_is_rejected(isolated_model_versions_root):
    _save_valid_artifact("v1")
    _corrupt_manifest(isolated_model_versions_root, "v1", dataset_schema_version="some_other_schema")
    with pytest.raises(ArtifactIntegrityError):
        load_model_artifact("v1")


def test_wrong_manifest_model_version_is_rejected(isolated_model_versions_root):
    _save_valid_artifact("v1")
    _corrupt_manifest(isolated_model_versions_root, "v1", model_version="some-other-version")
    with pytest.raises(ArtifactIntegrityError):
        load_model_artifact("v1")


def test_wrong_model_filename_is_rejected(isolated_model_versions_root):
    _save_valid_artifact("v1")
    _corrupt_manifest(isolated_model_versions_root, "v1", model_filename="not_model.joblib")
    with pytest.raises(ArtifactIntegrityError):
        load_model_artifact("v1")


def test_wrong_metrics_filename_is_rejected(isolated_model_versions_root):
    _save_valid_artifact("v1")
    _corrupt_manifest(isolated_model_versions_root, "v1", metrics_filename="not_metrics.json")
    with pytest.raises(ArtifactIntegrityError):
        load_model_artifact("v1")


def test_wrong_feature_columns_is_rejected(isolated_model_versions_root):
    _save_valid_artifact("v1")
    _corrupt_manifest(isolated_model_versions_root, "v1", model_feature_columns=["not", "the", "real", "columns"])
    with pytest.raises(ArtifactIntegrityError):
        load_model_artifact("v1")


def test_wrong_positive_class_is_rejected(isolated_model_versions_root):
    _save_valid_artifact("v1")
    _corrupt_manifest(isolated_model_versions_root, "v1", positive_class="not_positive")
    with pytest.raises(ArtifactIntegrityError):
        load_model_artifact("v1")


def test_wrong_class_order_is_rejected(isolated_model_versions_root):
    _save_valid_artifact("v1")
    _corrupt_manifest(isolated_model_versions_root, "v1", classifier_class_order=["should_not_match", "these"])
    with pytest.raises(ArtifactIntegrityError):
        load_model_artifact("v1")


# ---- 19. model hash mismatch rejected before joblib.load -------------------


def test_model_hash_mismatch_is_rejected_before_joblib_load(isolated_model_versions_root, monkeypatch):
    _save_valid_artifact("v1")
    model_path = isolated_model_versions_root / "v1" / MODEL_FILENAME
    model_path.write_bytes(model_path.read_bytes() + b"tampered")

    calls = []
    monkeypatch.setattr(model_loader.joblib, "load", lambda path: calls.append(path) or _tiny_fitted_pipeline())

    with pytest.raises(ArtifactIntegrityError):
        load_model_artifact("v1")

    assert calls == []


def test_missing_model_sha256_field_is_rejected(isolated_model_versions_root):
    _save_valid_artifact("v1")
    manifest_path = isolated_model_versions_root / "v1" / MANIFEST_FILENAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    del manifest["model_sha256"]
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ArtifactIntegrityError):
        load_model_artifact("v1")


# ---- 20. non-Pipeline joblib object rejected --------------------------------


def test_non_pipeline_joblib_object_is_rejected(isolated_model_versions_root):
    _save_valid_artifact("v1")
    model_path = isolated_model_versions_root / "v1" / MODEL_FILENAME
    joblib.dump({"not": "a pipeline"}, model_path)

    manifest_path = isolated_model_versions_root / "v1" / MANIFEST_FILENAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["model_sha256"] = model_loader.hashlib.sha256(model_path.read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(ArtifactIntegrityError):
        load_model_artifact("v1")


# ---- 21. missing required pipeline steps rejected --------------------------


def test_pipeline_missing_required_steps_is_rejected(isolated_model_versions_root):
    lone_classifier_pipeline = Pipeline(steps=[("classifier", LogisticRegression())])
    lone_classifier_pipeline.fit([[0.0], [1.0]], [LABEL_NEGATIVE, LABEL_POSITIVE])

    model_version = "v1"
    save_model_artifact(
        model_version=model_version,
        pipeline=lone_classifier_pipeline,
        manifest_without_hash=_manifest_stub(
            model_version, classifier_class_order=[LABEL_NEGATIVE, LABEL_POSITIVE]
        ),
        metrics={},
    )

    with pytest.raises(ArtifactIntegrityError):
        load_model_artifact(model_version)


# ---- 22. no raw exception or absolute path leakage -------------------------


def test_error_messages_never_leak_an_absolute_path(isolated_model_versions_root, tmp_path):
    _save_valid_artifact("v1")
    _corrupt_manifest(isolated_model_versions_root, "v1", artifact_schema_version="bad")

    with pytest.raises(ArtifactIntegrityError) as excinfo:
        load_model_artifact("v1")

    message = str(excinfo.value)
    assert str(isolated_model_versions_root) not in message
    assert str(tmp_path) not in message
    assert "Traceback" not in message


def test_missing_artifact_error_never_leaks_an_absolute_path(isolated_model_versions_root):
    with pytest.raises(ArtifactPathError) as excinfo:
        load_model_artifact("does-not-exist")
    assert str(isolated_model_versions_root) not in str(excinfo.value)


def test_malformed_json_error_never_leaks_raw_content(isolated_model_versions_root):
    _save_valid_artifact("v1")
    manifest_path = isolated_model_versions_root / "v1" / MANIFEST_FILENAME
    manifest_path.write_text('{"secret_looking_content": "should_never_appear_in_error"}extra-garbage', encoding="utf-8")

    with pytest.raises(ArtifactIntegrityError) as excinfo:
        load_model_artifact("v1")

    assert "should_never_appear_in_error" not in str(excinfo.value)


# ---- no arbitrary external file can be loaded -------------------------------


def test_loader_only_ever_accepts_a_bare_version_string(isolated_model_versions_root, tmp_path):
    external_joblib = tmp_path / "arbitrary_external_model.joblib"
    joblib.dump(_tiny_fitted_pipeline(), external_joblib)
    with pytest.raises(InvalidModelVersionError):
        load_model_artifact(str(external_joblib))


@pytest.mark.parametrize("version", ["C:\\Windows\\System32", "/etc/passwd", "a/b", "a\\b"])
def test_path_like_model_versions_are_rejected(isolated_model_versions_root, version):
    with pytest.raises(InvalidModelVersionError):
        load_model_artifact(version)
