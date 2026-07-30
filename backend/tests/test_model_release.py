"""Tests for app.ai.model_release (Phase 5.3B2B1 -- Explicit AI Model
Release Review Contract).

Every model artifact here is written by app.ai.model_artifact.
save_model_artifact() into a temporary, monkeypatched
MODEL_VERSIONS_ROOT, and every release record is a synthetic JSON file
written into a temporary, monkeypatched MODEL_RELEASES_ROOT -- never a
real committed model version, never a real release record, never a
database connection, never model training.
"""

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
from app.ai.model_artifact import (
    ARTIFACT_SCHEMA_VERSION,
    InvalidModelVersionError,
    MANIFEST_FILENAME,
    METRICS_FILENAME,
    compute_sha256,
    save_model_artifact,
)
from app.ai.model_loader import ArtifactIntegrityError, ArtifactPathError
from app.ai.model_release import (
    MODEL_RELEASE_SCHEMA_VERSION,
    ModelReleaseMismatchError,
    ModelReleaseMissingError,
    ModelReleasePathError,
    ModelReleaseValidationError,
    RELEASE_STATUS_APPROVED,
    USAGE_SCOPE_READ_ONLY_INFERENCE,
    load_model_release,
    load_released_model,
)
from app.ai.training_contract import FEATURE_COLUMNS, LABEL_NEGATIVE, LABEL_POSITIVE

_SYNTHETIC_DATASET_SHA256 = "a" * 64


def _code_only_source(module) -> str:
    """The module's source with triple-quoted docstrings stripped, so a
    source-inspection test only ever matches actual code, never prose in
    a docstring that happens to describe what the code does NOT do."""
    source = Path(module.__file__).read_text(encoding="utf-8")
    return re.sub(r'""".*?"""', "", source, flags=re.DOTALL)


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
    manifest_path = artifact_dir / MANIFEST_FILENAME
    metrics_path = artifact_dir / METRICS_FILENAME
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


def _save_valid_artifact_and_release(
    model_version: str, release_root: Path, *, release_overrides: dict | None = None
) -> Path:
    artifact_dir = _save_valid_artifact(model_version)
    payload = _release_payload(model_version=model_version, artifact_dir=artifact_dir)
    payload.update(release_overrides or {})
    _write_release_record(release_root, model_version, payload)
    return artifact_dir


# ---- 1. valid synthetic approved release loads ------------------------


def test_valid_synthetic_release_loads(isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release("v1", isolated_release_root)
    record = load_model_release("v1")
    assert record.release_status == RELEASE_STATUS_APPROVED
    assert record.usage_scope == USAGE_SCOPE_READ_ONLY_INFERENCE
    assert record.model_version == "v1"
    assert record.release_schema_version == MODEL_RELEASE_SCHEMA_VERSION


# ---- 2. invalid model-version format rejected --------------------------


@pytest.mark.parametrize("version", ["", "V1", "-v1", "a" * 65, "with space"])
def test_invalid_model_version_format_is_rejected(isolated_release_root, version):
    with pytest.raises(InvalidModelVersionError):
        load_model_release(version)


# ---- 3/4/5. traversal / absolute / path-like model version rejected ----


@pytest.mark.parametrize(
    "version",
    ["../outside", "/etc/passwd", "C:\\Windows\\System32", "a/b", "a\\b"],
)
def test_traversal_absolute_and_path_like_versions_are_rejected(isolated_release_root, version):
    with pytest.raises(InvalidModelVersionError):
        load_model_release(version)


# ---- 6. missing release record reported safely --------------------------


def test_missing_release_record_when_root_does_not_exist(isolated_release_root):
    with pytest.raises(ModelReleaseMissingError):
        load_model_release("does-not-exist")


def test_missing_release_record_when_file_does_not_exist(isolated_release_root):
    isolated_release_root.mkdir()
    with pytest.raises(ModelReleaseMissingError):
        load_model_release("does-not-exist")


# ---- 7. symlink release file rejected where supported --------------------


def test_symlink_release_file_is_rejected(isolated_release_root, tmp_path):
    isolated_release_root.mkdir()
    decoy_target = tmp_path / "decoy.json"
    decoy_target.write_text("{}", encoding="utf-8")
    link_path = isolated_release_root / "v1.json"
    try:
        link_path.symlink_to(decoy_target)
    except OSError:
        pytest.skip("symlink creation is not permitted in this environment")

    with pytest.raises(ModelReleasePathError):
        load_model_release("v1")


def test_symlink_release_root_is_rejected(tmp_path, monkeypatch):
    real_root = tmp_path / "real_releases"
    real_root.mkdir()
    link_root = tmp_path / "linked_releases"
    try:
        link_root.symlink_to(real_root, target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation is not permitted in this environment")

    monkeypatch.setattr(model_release, "MODEL_RELEASES_ROOT", link_root)
    with pytest.raises(ModelReleasePathError):
        load_model_release("v1")


# ---- 8. malformed JSON rejected -------------------------------------------


def test_malformed_json_is_rejected(isolated_release_root):
    isolated_release_root.mkdir()
    (isolated_release_root / "v1.json").write_text("{not valid json", encoding="utf-8")
    with pytest.raises(ModelReleaseValidationError):
        load_model_release("v1")


# ---- 9. non-object JSON rejected ------------------------------------------


def test_non_object_json_is_rejected(isolated_release_root):
    isolated_release_root.mkdir()
    (isolated_release_root / "v1.json").write_text("[1, 2, 3]", encoding="utf-8")
    with pytest.raises(ModelReleaseValidationError):
        load_model_release("v1")


# ---- 10/11. missing / extra field rejected --------------------------------


def test_missing_field_is_rejected(isolated_model_versions_root, isolated_release_root):
    artifact_dir = _save_valid_artifact("v1")
    payload = _release_payload(model_version="v1", artifact_dir=artifact_dir)
    del payload["dataset_sha256"]
    _write_release_record(isolated_release_root, "v1", payload)
    with pytest.raises(ModelReleaseValidationError):
        load_model_release("v1")


def test_extra_field_is_rejected(isolated_model_versions_root, isolated_release_root):
    artifact_dir = _save_valid_artifact("v1")
    payload = _release_payload(model_version="v1", artifact_dir=artifact_dir)
    payload["reviewer_note"] = "looks fine"
    _write_release_record(isolated_release_root, "v1", payload)
    with pytest.raises(ModelReleaseValidationError):
        load_model_release("v1")


# ---- 12. wrong release schema rejected ------------------------------------


def test_wrong_release_schema_is_rejected(isolated_model_versions_root, isolated_release_root):
    artifact_dir = _save_valid_artifact("v1")
    payload = _release_payload(
        model_version="v1", artifact_dir=artifact_dir, release_schema_version="some_other_schema"
    )
    _write_release_record(isolated_release_root, "v1", payload)
    with pytest.raises(ModelReleaseValidationError):
        load_model_release("v1")


# ---- 13. non-approved release status rejected -----------------------------


def test_non_approved_release_status_is_rejected(isolated_model_versions_root, isolated_release_root):
    artifact_dir = _save_valid_artifact("v1")
    payload = _release_payload(model_version="v1", artifact_dir=artifact_dir, release_status="pending")
    _write_release_record(isolated_release_root, "v1", payload)
    with pytest.raises(ModelReleaseValidationError):
        load_model_release("v1")


# ---- 14. wrong usage scope rejected -----------------------------------------


def test_wrong_usage_scope_is_rejected(isolated_model_versions_root, isolated_release_root):
    artifact_dir = _save_valid_artifact("v1")
    payload = _release_payload(model_version="v1", artifact_dir=artifact_dir, usage_scope="full_automation")
    _write_release_record(isolated_release_root, "v1", payload)
    with pytest.raises(ModelReleaseValidationError):
        load_model_release("v1")


# ---- 15. release model-version mismatch rejected ----------------------------


def test_release_model_version_mismatch_is_rejected(isolated_model_versions_root, isolated_release_root):
    artifact_dir = _save_valid_artifact("v1")
    payload = _release_payload(model_version="v1", artifact_dir=artifact_dir)
    payload["model_version"] = "v2"
    _write_release_record(isolated_release_root, "v1", payload)
    with pytest.raises(ModelReleaseMismatchError):
        load_model_release("v1")


# ---- 16/17/18. invalid SHA rejected -----------------------------------------


@pytest.mark.parametrize("bad_sha", ["abc", "a" * 63, "a" * 65])
def test_invalid_sha_length_is_rejected(isolated_model_versions_root, isolated_release_root, bad_sha):
    artifact_dir = _save_valid_artifact("v1")
    payload = _release_payload(model_version="v1", artifact_dir=artifact_dir, model_sha256=bad_sha)
    _write_release_record(isolated_release_root, "v1", payload)
    with pytest.raises(ModelReleaseValidationError):
        load_model_release("v1")


def test_uppercase_sha_is_rejected(isolated_model_versions_root, isolated_release_root):
    artifact_dir = _save_valid_artifact("v1")
    payload = _release_payload(model_version="v1", artifact_dir=artifact_dir, model_sha256="A" * 64)
    _write_release_record(isolated_release_root, "v1", payload)
    with pytest.raises(ModelReleaseValidationError):
        load_model_release("v1")


def test_non_hex_sha_is_rejected(isolated_model_versions_root, isolated_release_root):
    artifact_dir = _save_valid_artifact("v1")
    payload = _release_payload(model_version="v1", artifact_dir=artifact_dir, model_sha256="g" * 64)
    _write_release_record(isolated_release_root, "v1", payload)
    with pytest.raises(ModelReleaseValidationError):
        load_model_release("v1")


# ---- 19/20/21/22. timestamp validation ---------------------------------------


def test_timezone_naive_released_at_is_rejected(isolated_model_versions_root, isolated_release_root):
    artifact_dir = _save_valid_artifact("v1")
    payload = _release_payload(
        model_version="v1", artifact_dir=artifact_dir, released_at_utc="2026-01-01T00:00:00"
    )
    _write_release_record(isolated_release_root, "v1", payload)
    with pytest.raises(ModelReleaseValidationError):
        load_model_release("v1")


def test_non_utc_released_at_is_rejected(isolated_model_versions_root, isolated_release_root):
    artifact_dir = _save_valid_artifact("v1")
    payload = _release_payload(
        model_version="v1", artifact_dir=artifact_dir, released_at_utc="2026-01-01T00:00:00+07:00"
    )
    _write_release_record(isolated_release_root, "v1", payload)
    with pytest.raises(ModelReleaseValidationError):
        load_model_release("v1")


def test_valid_utc_z_timestamp_is_accepted(isolated_model_versions_root, isolated_release_root):
    artifact_dir = _save_valid_artifact("v1")
    payload = _release_payload(
        model_version="v1", artifact_dir=artifact_dir, released_at_utc="2026-01-01T00:00:00Z"
    )
    _write_release_record(isolated_release_root, "v1", payload)
    record = load_model_release("v1")
    assert record.released_at_utc == "2026-01-01T00:00:00Z"


def test_valid_utc_offset_timestamp_is_accepted(isolated_model_versions_root, isolated_release_root):
    artifact_dir = _save_valid_artifact("v1")
    payload = _release_payload(
        model_version="v1", artifact_dir=artifact_dir, released_at_utc="2026-01-01T00:00:00+00:00"
    )
    _write_release_record(isolated_release_root, "v1", payload)
    record = load_model_release("v1")
    assert record.released_at_utc == "2026-01-01T00:00:00+00:00"


# ---- 23. raw JSON and paths never leak in exceptions -----------------------


def test_malformed_json_error_never_leaks_raw_content(isolated_release_root):
    isolated_release_root.mkdir()
    (isolated_release_root / "v1.json").write_text(
        '{"secret_looking_content": "should_never_appear_in_error"}garbage', encoding="utf-8"
    )
    with pytest.raises(ModelReleaseValidationError) as excinfo:
        load_model_release("v1")
    assert "should_never_appear_in_error" not in str(excinfo.value)


def test_missing_release_error_never_leaks_a_path(isolated_release_root, tmp_path):
    with pytest.raises(ModelReleaseMissingError) as excinfo:
        load_model_release("does-not-exist")
    assert str(isolated_release_root) not in str(excinfo.value)
    assert str(tmp_path) not in str(excinfo.value)


def test_validation_error_never_leaks_a_hash(isolated_model_versions_root, isolated_release_root):
    artifact_dir = _save_valid_artifact("v1")
    payload = _release_payload(model_version="v1", artifact_dir=artifact_dir, model_sha256="g" * 64)
    _write_release_record(isolated_release_root, "v1", payload)
    with pytest.raises(ModelReleaseValidationError) as excinfo:
        load_model_release("v1")
    assert "g" * 64 not in str(excinfo.value)


# =========================================================================
# Artifact cross-validation
# =========================================================================


# ---- 24. trusted synthetic artifact and release succeed --------------------


def test_trusted_artifact_and_release_succeed(isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release("v1", isolated_release_root)
    released = load_released_model("v1")
    assert released.model_version == "v1"
    assert released.release_record.release_status == RELEASE_STATUS_APPROVED
    assert released.loaded_artifact.model_version == "v1"


# ---- 25. artifact schema mismatch rejected ----------------------------------


def test_artifact_schema_mismatch_is_rejected(isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release(
        "v1", isolated_release_root, release_overrides={"artifact_schema_version": "some_other_schema"}
    )
    with pytest.raises(ModelReleaseMismatchError):
        load_released_model("v1")


# ---- 26. dataset schema mismatch rejected -----------------------------------


def test_dataset_schema_mismatch_is_rejected(isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release(
        "v1", isolated_release_root, release_overrides={"dataset_schema_version": "some_other_schema"}
    )
    with pytest.raises(ModelReleaseMismatchError):
        load_released_model("v1")


# ---- 27. model SHA mismatch rejected -----------------------------------------


def test_model_sha_mismatch_is_rejected(isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release("v1", isolated_release_root, release_overrides={"model_sha256": "b" * 64})
    with pytest.raises(ModelReleaseMismatchError):
        load_released_model("v1")


# ---- 28. dataset SHA mismatch rejected ---------------------------------------


def test_dataset_sha_mismatch_is_rejected(isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release("v1", isolated_release_root, release_overrides={"dataset_sha256": "b" * 64})
    with pytest.raises(ModelReleaseMismatchError):
        load_released_model("v1")


# ---- 29. manifest SHA mismatch rejected --------------------------------------


def test_manifest_sha_mismatch_is_rejected(isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release("v1", isolated_release_root, release_overrides={"manifest_sha256": "c" * 64})
    with pytest.raises(ModelReleaseMismatchError):
        load_released_model("v1")


# ---- 30. metrics SHA mismatch rejected ---------------------------------------


def test_metrics_sha_mismatch_is_rejected(isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release("v1", isolated_release_root, release_overrides={"metrics_sha256": "d" * 64})
    with pytest.raises(ModelReleaseMismatchError):
        load_released_model("v1")


# ---- 31. artifact model-version mismatch rejected ----------------------------


def test_artifact_model_version_mismatch_is_rejected(isolated_model_versions_root, isolated_release_root):
    # The trusted loader itself already refuses to load an artifact whose
    # manifest.model_version does not match the requested version -- this
    # module reuses that rejection rather than duplicating it.
    _save_valid_artifact_and_release("v1", isolated_release_root)
    manifest_path = isolated_model_versions_root / "v1" / MANIFEST_FILENAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["model_version"] = "some-other-version"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(ArtifactIntegrityError):
        load_released_model("v1")


# ---- 32. artifact missing becomes safe failure -------------------------------


def test_artifact_missing_becomes_safe_failure(isolated_model_versions_root, isolated_release_root):
    artifact_dir = _save_valid_artifact("v1")
    payload = _release_payload(model_version="v1", artifact_dir=artifact_dir)
    _write_release_record(isolated_release_root, "v1", payload)

    import shutil

    shutil.rmtree(artifact_dir)

    with pytest.raises(ArtifactPathError):
        load_released_model("v1")


# ---- 33. artifact integrity failure becomes safe failure ---------------------


def test_artifact_integrity_failure_becomes_safe_failure(isolated_model_versions_root, isolated_release_root):
    artifact_dir = _save_valid_artifact_and_release("v1", isolated_release_root)
    model_path = artifact_dir / model_artifact.MODEL_FILENAME
    model_path.write_bytes(model_path.read_bytes() + b"tampered")

    with pytest.raises(ArtifactIntegrityError):
        load_released_model("v1")


# ---- 34. loader uses load_model_artifact() only ------------------------------


def test_loader_uses_load_model_artifact_only(isolated_model_versions_root, isolated_release_root, monkeypatch):
    _save_valid_artifact_and_release("v1", isolated_release_root)

    calls = []
    original = model_release.load_model_artifact

    def _spy(version):
        calls.append(version)
        return original(version)

    monkeypatch.setattr(model_release, "load_model_artifact", _spy)

    load_released_model("v1")
    assert calls == ["v1"]


# ---- 35. no direct joblib.load call exists -----------------------------------


def test_no_direct_joblib_load_call_exists():
    source = _code_only_source(model_release)
    for forbidden in ("joblib",):
        assert forbidden not in source


# ---- 36. no directory scan exists --------------------------------------------


def test_no_model_directory_scan_exists():
    source = _code_only_source(model_release)
    for forbidden in ("iterdir", "glob(", "os.walk", "scandir", "listdir"):
        assert forbidden not in source


# ---- 37. no newest-version fallback exists -----------------------------------


def test_no_newest_version_fallback_exists():
    source = _code_only_source(model_release)
    for forbidden in ("sorted(", ".sort(", "max(", "reverse=True", "latest", "newest", "fallback"):
        assert forbidden not in source


# ---- 38. no artifact or release mutation occurs ------------------------------


def test_no_artifact_or_release_mutation_occurs(isolated_model_versions_root, isolated_release_root):
    artifact_dir = _save_valid_artifact_and_release("v1", isolated_release_root)
    model_path = artifact_dir / model_artifact.MODEL_FILENAME
    manifest_path = artifact_dir / MANIFEST_FILENAME
    metrics_path = artifact_dir / METRICS_FILENAME
    release_path = isolated_release_root / "v1.json"

    before = {
        "model": model_path.read_bytes(),
        "manifest": manifest_path.read_bytes(),
        "metrics": metrics_path.read_bytes(),
        "release": release_path.read_bytes(),
    }

    load_released_model("v1")
    load_released_model("v1")

    assert model_path.read_bytes() == before["model"]
    assert manifest_path.read_bytes() == before["manifest"]
    assert metrics_path.read_bytes() == before["metrics"]
    assert release_path.read_bytes() == before["release"]
    assert list(isolated_release_root.iterdir()) == [release_path]


# ---- 39. repeated validation is deterministic --------------------------------


def test_repeated_validation_is_deterministic(isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release("v1", isolated_release_root)

    first = load_released_model("v1")
    second = load_released_model("v1")

    assert first.release_record == second.release_record
    assert first.loaded_artifact.manifest == second.loaded_artifact.manifest
    assert first.loaded_artifact.metrics == second.loaded_artifact.metrics
    assert first.model_version == second.model_version


# ---- sanity: ModelReleaseRecord is frozen ------------------------------------


def test_release_record_is_immutable(isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release("v1", isolated_release_root)
    record = load_model_release("v1")
    with pytest.raises(Exception):
        record.release_status = "tampered"


def test_no_stray_release_directory_created_in_real_tree():
    # MODEL_RELEASES_ROOT is only ever monkeypatched in these tests --
    # this confirms the real backend/app/ai/model_releases tree was
    # never touched by this test module.
    real_root = model_release.MODEL_RELEASES_ROOT
    if real_root.exists():
        assert list(real_root.glob("*.json")) == []
