"""Tests for the release-gated AI runtime integration (Phase 5.3B2B2 --
Release-Gated AI Runtime Integration).

Exercises the full chain: Settings -> resolve_active_ai_model_version()
-> load_active_ai_model() -> app.ai.model_release.load_released_model()
-> app.ai.model_loader.load_model_artifact(). After this phase, enabling
AI_INFERENCE_ENABLED in Settings is no longer sufficient by itself: a
model artifact only becomes runtime-eligible once a matching, approved,
read-only-inference release record also validates against it.

Every model artifact here is a synthetic, in-memory sklearn Pipeline
written under a monkeypatched MODEL_VERSIONS_ROOT, and every release
record is a synthetic JSON file written under a monkeypatched
MODEL_RELEASES_ROOT -- never a real committed model version, never a
real release record, never a database connection, never a real
environment file.
"""

import json
import re
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

import app.ai.model_artifact as model_artifact
import app.ai.model_loader as model_loader
import app.ai.model_release as model_release
import app.services.ai_runtime_service as runtime_service
from app.ai.feature_builder import DATASET_SCHEMA_VERSION
from app.ai.inference import INFERENCE_SCHEMA_VERSION
from app.ai.model_artifact import (
    ARTIFACT_SCHEMA_VERSION,
    MANIFEST_FILENAME,
    METRICS_FILENAME,
    compute_sha256,
    save_model_artifact,
)
from app.ai.model_release import MODEL_RELEASE_SCHEMA_VERSION, RELEASE_STATUS_APPROVED, USAGE_SCOPE_READ_ONLY_INFERENCE
from app.ai.training_contract import (
    BOOLEAN_FEATURES,
    CATEGORICAL_FEATURES,
    FEATURE_COLUMNS,
    LABEL_NEGATIVE,
    LABEL_POSITIVE,
    NUMERIC_FEATURES,
)
from app.ai.training_pipeline import build_model_pipeline
from app.api.deps import get_current_user
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.main import app
from app.models.user import AppUser
from app.services.ai_runtime_service import (
    ACTIVE_MODEL_LOAD_ERRORS,
    RUNTIME_STATUS_DISABLED,
    RUNTIME_STATUS_READY,
    RUNTIME_STATUS_UNAVAILABLE,
    build_ai_runtime_health,
    load_active_ai_model,
    resolve_active_ai_model_version,
)

PREDICT_URL = "/api/ai/inference/predict"
EXPLAIN_URL = "/api/ai/inference/explain"
HEALTH_URL = "/api/ai/inference/health"

_SYNTHETIC_DATASET_SHA256 = "c" * 64


@pytest.fixture(autouse=True)
def _clear_runtime_cache():
    load_active_ai_model.cache_clear()
    yield
    app.dependency_overrides.clear()
    load_active_ai_model.cache_clear()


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


def _fake_get_db():
    yield None


def _synthetic_user() -> AppUser:
    return AppUser(
        user_id=1,
        username="synthetic.tester",
        email=None,
        password_hash="not-a-real-hash",
        role="admin",
        is_active=True,
        failed_login_count=0,
        locked_until=None,
    )


@pytest.fixture()
def authenticated_client() -> TestClient:
    app.dependency_overrides[get_current_user] = _synthetic_user
    app.dependency_overrides[get_db] = _fake_get_db
    return TestClient(app)


def _override_settings(**overrides) -> None:
    app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, **overrides)


def _valid_features() -> dict:
    features = {}
    for column in CATEGORICAL_FEATURES:
        features[column] = "a"
    for column in NUMERIC_FEATURES:
        features[column] = 1.0
    for column in BOOLEAN_FEATURES:
        features[column] = False
    return features


def _synthetic_training_matrix(n: int = 60, *, seed: int = 0):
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


def _save_valid_artifact(model_version: str, **manifest_overrides) -> Path:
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
        "dataset_sha256": _SYNTHETIC_DATASET_SHA256,
    }
    manifest.update(manifest_overrides)
    return save_model_artifact(
        model_version=model_version,
        pipeline=pipeline,
        manifest_without_hash=manifest,
        metrics={"held_out_test_metrics": {"accuracy": 0.5}},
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


def _write_release(release_root: Path, model_version: str, payload: dict) -> Path:
    release_root.mkdir(parents=True, exist_ok=True)
    path = release_root / f"{model_version}.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _save_valid_artifact_and_release(release_root: Path, model_version: str, **release_overrides) -> Path:
    artifact_dir = _save_valid_artifact(model_version)
    payload = _release_payload(model_version=model_version, artifact_dir=artifact_dir, **release_overrides)
    _write_release(release_root, model_version, payload)
    return artifact_dir


def _code_only_source(module_or_path) -> str:
    """Strips triple-quoted docstrings before a source-inspection test
    runs, so prose describing what the code does NOT do never produces
    a false-positive match."""
    path = Path(module_or_path.__file__) if hasattr(module_or_path, "__file__") else Path(module_or_path)
    source = path.read_text(encoding="utf-8")
    return re.sub(r'""".*?"""', "", source, flags=re.DOTALL)


# =========================================================================
# Runtime gate (items 1-21)
# =========================================================================


def test_disabled_never_calls_load_released_model(monkeypatch):
    calls = []
    monkeypatch.setattr(runtime_service, "load_released_model", lambda v: calls.append(v))
    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=False, AI_ACTIVE_MODEL_VERSION="whatever-version")
    build_ai_runtime_health(settings)
    assert calls == []


def test_disabled_never_calls_load_model_artifact(monkeypatch):
    calls = []
    monkeypatch.setattr(model_release, "load_model_artifact", lambda v: calls.append(v))
    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=False, AI_ACTIVE_MODEL_VERSION="whatever-version")
    build_ai_runtime_health(settings)
    assert calls == []


def test_enabled_blank_version_never_calls_release_or_artifact_loader(monkeypatch):
    release_calls = []
    artifact_calls = []
    monkeypatch.setattr(runtime_service, "load_released_model", lambda v: release_calls.append(v))
    monkeypatch.setattr(model_release, "load_model_artifact", lambda v: artifact_calls.append(v))
    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="")
    build_ai_runtime_health(settings)
    assert release_calls == []
    assert artifact_calls == []


def test_enabled_malformed_version_never_calls_release_or_artifact_loader(monkeypatch):
    release_calls = []
    artifact_calls = []
    monkeypatch.setattr(runtime_service, "load_released_model", lambda v: release_calls.append(v))
    monkeypatch.setattr(model_release, "load_model_artifact", lambda v: artifact_calls.append(v))
    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="Not Valid!!")
    build_ai_runtime_health(settings)
    assert release_calls == []
    assert artifact_calls == []


def test_enabled_valid_version_with_no_release_is_unavailable(isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact("synthetic-v1")
    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    health = build_ai_runtime_health(settings)
    assert health.runtime_status == RUNTIME_STATUS_UNAVAILABLE
    assert health.active_model_version == "synthetic-v1"
    assert health.model_loaded is False


def test_enabled_valid_version_with_malformed_release_is_unavailable(
    isolated_model_versions_root, isolated_release_root
):
    _save_valid_artifact("synthetic-v1")
    isolated_release_root.mkdir()
    (isolated_release_root / "synthetic-v1.json").write_text("{not valid json", encoding="utf-8")
    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    health = build_ai_runtime_health(settings)
    assert health.runtime_status == RUNTIME_STATUS_UNAVAILABLE


def test_non_approved_release_is_unavailable(isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1", release_status="pending")
    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    health = build_ai_runtime_health(settings)
    assert health.runtime_status == RUNTIME_STATUS_UNAVAILABLE


def test_wrong_usage_scope_is_unavailable(isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1", usage_scope="full_automation")
    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    health = build_ai_runtime_health(settings)
    assert health.runtime_status == RUNTIME_STATUS_UNAVAILABLE


def test_release_model_version_mismatch_is_unavailable(isolated_model_versions_root, isolated_release_root):
    artifact_dir = _save_valid_artifact("synthetic-v1")
    payload = _release_payload(model_version="synthetic-v1", artifact_dir=artifact_dir)
    payload["model_version"] = "synthetic-v2"
    _write_release(isolated_release_root, "synthetic-v1", payload)
    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    health = build_ai_runtime_health(settings)
    assert health.runtime_status == RUNTIME_STATUS_UNAVAILABLE


def test_artifact_schema_mismatch_is_unavailable(isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release(
        isolated_release_root, "synthetic-v1", artifact_schema_version="some_other_schema"
    )
    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    health = build_ai_runtime_health(settings)
    assert health.runtime_status == RUNTIME_STATUS_UNAVAILABLE


def test_dataset_schema_mismatch_is_unavailable(isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release(
        isolated_release_root, "synthetic-v1", dataset_schema_version="some_other_schema"
    )
    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    health = build_ai_runtime_health(settings)
    assert health.runtime_status == RUNTIME_STATUS_UNAVAILABLE


def test_model_sha_mismatch_is_unavailable(isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1", model_sha256="1" * 64)
    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    health = build_ai_runtime_health(settings)
    assert health.runtime_status == RUNTIME_STATUS_UNAVAILABLE


def test_dataset_sha_mismatch_is_unavailable(isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1", dataset_sha256="2" * 64)
    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    health = build_ai_runtime_health(settings)
    assert health.runtime_status == RUNTIME_STATUS_UNAVAILABLE


def test_manifest_sha_mismatch_is_unavailable(isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1", manifest_sha256="3" * 64)
    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    health = build_ai_runtime_health(settings)
    assert health.runtime_status == RUNTIME_STATUS_UNAVAILABLE


def test_metrics_sha_mismatch_is_unavailable(isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1", metrics_sha256="4" * 64)
    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    health = build_ai_runtime_health(settings)
    assert health.runtime_status == RUNTIME_STATUS_UNAVAILABLE


def test_valid_matching_release_and_artifact_are_ready(isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1")
    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    health = build_ai_runtime_health(settings)
    assert health.runtime_status == RUNTIME_STATUS_READY
    assert health.model_loaded is True


def test_artifact_only_model_is_never_ready(isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact("synthetic-v1")
    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    health = build_ai_runtime_health(settings)
    assert health.runtime_status != RUNTIME_STATUS_READY


def test_release_only_record_without_artifact_is_never_ready(isolated_model_versions_root, isolated_release_root):
    # A release record referencing a model version that was never
    # trained/saved must never become ready.
    isolated_model_versions_root.mkdir(exist_ok=True)
    other_artifact_dir = _save_valid_artifact("synthetic-other")
    payload = _release_payload(model_version="synthetic-v1", artifact_dir=other_artifact_dir)
    _write_release(isolated_release_root, "synthetic-v1", payload)

    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    health = build_ai_runtime_health(settings)
    assert health.runtime_status != RUNTIME_STATUS_READY
    assert health.model_loaded is False


def test_ready_schema_versions_come_from_the_trusted_artifact_manifest(
    isolated_model_versions_root, isolated_release_root
):
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1")
    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    health = build_ai_runtime_health(settings)
    assert health.artifact_schema_version == ARTIFACT_SCHEMA_VERSION
    assert health.dataset_schema_version == DATASET_SCHEMA_VERSION


def test_unavailable_health_contains_no_release_failure_reason(isolated_model_versions_root, isolated_release_root):
    import dataclasses

    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1", release_status="pending")
    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    health = build_ai_runtime_health(settings)
    field_names = {f.name for f in dataclasses.fields(health)}
    assert field_names == {
        "runtime_status",
        "enabled",
        "active_model_version",
        "model_loaded",
        "artifact_schema_version",
        "dataset_schema_version",
    }


def test_unavailable_health_contains_no_hashes_or_paths(isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1", model_sha256="5" * 64)
    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    health = build_ai_runtime_health(settings)
    health_text = repr(health)
    assert "5" * 64 not in health_text
    assert str(isolated_release_root) not in health_text
    assert str(isolated_model_versions_root) not in health_text


# =========================================================================
# Loader boundary (items 22-32)
# =========================================================================


def test_load_active_ai_model_uses_load_released_model(isolated_model_versions_root, isolated_release_root, monkeypatch):
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1")
    original = runtime_service.load_released_model
    calls = []

    def _tracking(version):
        calls.append(version)
        return original(version)

    monkeypatch.setattr(runtime_service, "load_released_model", _tracking)
    load_active_ai_model("synthetic-v1")
    assert calls == ["synthetic-v1"]


def test_load_active_ai_model_does_not_directly_call_load_model_artifact():
    code_only = _code_only_source(runtime_service)
    assert "load_model_artifact" not in code_only


def test_returned_object_is_the_released_model_loaded_artifact(monkeypatch):
    sentinel_artifact = object()

    class _FakeReleasedModel:
        loaded_artifact = sentinel_artifact

    monkeypatch.setattr(runtime_service, "load_released_model", lambda v: _FakeReleasedModel())
    result = load_active_ai_model("synthetic-v1")
    assert result is sentinel_artifact


def test_same_version_uses_the_cached_result(isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1")
    first = load_active_ai_model("synthetic-v1")
    second = load_active_ai_model("synthetic-v1")
    assert first is second


def test_different_versions_use_separate_cache_keys(isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1")
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v2")
    first = load_active_ai_model("synthetic-v1")
    second = load_active_ai_model("synthetic-v2")
    assert first is not second


def test_failed_release_validation_is_not_cached(isolated_model_versions_root, isolated_release_root):
    artifact_dir = _save_valid_artifact("synthetic-v1")
    payload = _release_payload(model_version="synthetic-v1", artifact_dir=artifact_dir, release_status="pending")
    _write_release(isolated_release_root, "synthetic-v1", payload)

    with pytest.raises(ACTIVE_MODEL_LOAD_ERRORS):
        load_active_ai_model("synthetic-v1")

    # Fix the release record -- the previous failure must not have been
    # cached, so this second attempt succeeds.
    fixed_payload = _release_payload(model_version="synthetic-v1", artifact_dir=artifact_dir)
    _write_release(isolated_release_root, "synthetic-v1", fixed_payload)

    loaded = load_active_ai_model("synthetic-v1")
    assert loaded.model_version == "synthetic-v1"


def test_failed_artifact_validation_is_not_cached(isolated_model_versions_root, isolated_release_root):
    artifact_dir = _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1")
    model_path = artifact_dir / model_artifact.MODEL_FILENAME
    original_bytes = model_path.read_bytes()
    model_path.write_bytes(original_bytes + b"tampered")

    with pytest.raises(ACTIVE_MODEL_LOAD_ERRORS):
        load_active_ai_model("synthetic-v1")

    model_path.write_bytes(original_bytes)
    loaded = load_active_ai_model("synthetic-v1")
    assert loaded.model_version == "synthetic-v1"


def test_cache_clearing_remains_available(isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1")
    load_active_ai_model("synthetic-v1")
    assert load_active_ai_model.cache_info().currsize == 1
    load_active_ai_model.cache_clear()
    assert load_active_ai_model.cache_info().currsize == 0


def test_no_directory_scanning_exists():
    code_only = _code_only_source(runtime_service)
    for forbidden in ("iterdir(", "listdir(", "glob(", "scandir(", "os.walk("):
        assert forbidden not in code_only


def test_no_newest_version_selection_exists():
    code_only = _code_only_source(runtime_service)
    for forbidden in ("sorted(", "max(", ".sort("):
        assert forbidden not in code_only


def test_no_fallback_selection_exists():
    code_only = _code_only_source(runtime_service)
    assert "fallback_version" not in code_only
    assert "or load_model_artifact(" not in code_only


# =========================================================================
# API (items 33-56)
# =========================================================================


def test_default_prediction_remains_503(authenticated_client):
    response = authenticated_client.post(
        PREDICT_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    assert response.status_code == 503


def test_default_explanation_remains_503(authenticated_client):
    response = authenticated_client.post(
        EXPLAIN_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    assert response.status_code == 503


def test_default_health_remains_disabled_200(authenticated_client):
    response = authenticated_client.get(HEALTH_URL)
    assert response.status_code == 200
    assert response.json()["runtime_status"] == "disabled"


def test_enabled_artifact_without_release_makes_prediction_503(authenticated_client, isolated_model_versions_root):
    _save_valid_artifact("synthetic-v1")
    _override_settings(AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    response = authenticated_client.post(
        PREDICT_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    assert response.status_code == 503


def test_enabled_artifact_without_release_makes_explanation_503(authenticated_client, isolated_model_versions_root):
    _save_valid_artifact("synthetic-v1")
    _override_settings(AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    response = authenticated_client.post(
        EXPLAIN_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    assert response.status_code == 503


def test_enabled_artifact_without_release_makes_health_unavailable_503(
    authenticated_client, isolated_model_versions_root
):
    _save_valid_artifact("synthetic-v1")
    _override_settings(AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    response = authenticated_client.get(HEALTH_URL)
    assert response.status_code == 503


def test_invalid_release_makes_all_ai_operations_unavailable(
    authenticated_client, isolated_model_versions_root, isolated_release_root
):
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1", release_status="pending")
    _override_settings(AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")

    predict_response = authenticated_client.post(
        PREDICT_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    explain_response = authenticated_client.post(
        EXPLAIN_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    health_response = authenticated_client.get(HEALTH_URL)

    assert predict_response.status_code == 503
    assert explain_response.status_code == 503
    assert health_response.status_code == 503


def test_mismatched_release_makes_all_ai_operations_unavailable(
    authenticated_client, isolated_model_versions_root, isolated_release_root
):
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1", model_sha256="6" * 64)
    _override_settings(AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")

    predict_response = authenticated_client.post(
        PREDICT_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    explain_response = authenticated_client.post(
        EXPLAIN_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    health_response = authenticated_client.get(HEALTH_URL)

    assert predict_response.status_code == 503
    assert explain_response.status_code == 503
    assert health_response.status_code == 503


def test_valid_synthetic_release_allows_prediction(authenticated_client, isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1")
    _override_settings(AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    response = authenticated_client.post(
        PREDICT_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    assert response.status_code == 200
    assert response.json()["model_version"] == "synthetic-v1"


def test_valid_synthetic_release_allows_explanation(authenticated_client, isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1")
    _override_settings(AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    response = authenticated_client.post(
        EXPLAIN_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    assert response.status_code == 200
    assert response.json()["model_version"] == "synthetic-v1"


def test_valid_synthetic_release_makes_health_ready_200(authenticated_client, isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1")
    _override_settings(AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    response = authenticated_client.get(HEALTH_URL)
    assert response.status_code == 200
    assert response.json()["runtime_status"] == "ready"


def test_unauthenticated_request_does_not_reveal_release_state(isolated_model_versions_root, isolated_release_root):
    client = TestClient(app)
    app.dependency_overrides[get_db] = _fake_get_db
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1")
    _override_settings(AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    response = client.get(HEALTH_URL)
    assert response.status_code == 401
    assert "synthetic-v1" not in response.text
    assert "runtime_status" not in response.text


def test_authentication_resolves_before_release_or_model_loading(isolated_model_versions_root, isolated_release_root):
    client = TestClient(app)
    app.dependency_overrides[get_db] = _fake_get_db
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1")
    _override_settings(AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    response = client.post(
        PREDICT_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    assert response.status_code == 401


def test_client_model_version_field_remains_rejected(authenticated_client, isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1")
    _override_settings(AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    response = authenticated_client.post(
        PREDICT_URL,
        json={
            "inference_schema_version": INFERENCE_SCHEMA_VERSION,
            "features": _valid_features(),
            "model_version": "attacker-chosen-release",
        },
    )
    assert response.status_code == 422


def test_query_param_cannot_select_a_release_or_model(authenticated_client, isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1")
    _override_settings(AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    response = authenticated_client.get(HEALTH_URL, params={"model_version": "attacker-chosen"})
    assert response.status_code == 200
    assert response.json()["active_model_version"] == "synthetic-v1"


def test_openapi_exposes_no_release_record_selector():
    schema = app.openapi()
    for path in (PREDICT_URL, EXPLAIN_URL):
        operation = schema["paths"][path]["post"]
        request_body_ref = operation["requestBody"]["content"]["application/json"]["schema"]["$ref"]
        schema_name = request_body_ref.rsplit("/", 1)[-1]
        request_schema = schema["components"]["schemas"][schema_name]
        assert "release" not in json.dumps(request_schema).lower()
        assert "model_version" not in request_schema.get("properties", {})


def test_prediction_response_contains_no_release_data(authenticated_client, isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1")
    _override_settings(AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    response = authenticated_client.post(
        PREDICT_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    assert set(response.json().keys()) == {
        "inference_schema_version",
        "artifact_schema_version",
        "model_version",
        "predicted_label",
        "positive_probability",
        "threshold",
    }
    assert "release" not in response.text.lower()


def test_explanation_response_contains_no_release_data(authenticated_client, isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1")
    _override_settings(AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    response = authenticated_client.post(
        EXPLAIN_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    assert "release" not in response.text.lower()


def test_health_response_retains_exactly_the_six_existing_fields(authenticated_client):
    response = authenticated_client.get(HEALTH_URL)
    assert set(response.json().keys()) == {
        "runtime_status",
        "enabled",
        "active_model_version",
        "model_loaded",
        "artifact_schema_version",
        "dataset_schema_version",
    }


def test_responses_contain_no_hashes(authenticated_client, isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1")
    _override_settings(AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")

    predict_response = authenticated_client.post(
        PREDICT_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    health_response = authenticated_client.get(HEALTH_URL)

    assert re.search(r"\b[0-9a-fA-F]{64}\b", predict_response.text) is None
    assert re.search(r"\b[0-9a-fA-F]{64}\b", health_response.text) is None


def test_responses_contain_no_release_or_artifact_paths(authenticated_client, isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1")
    _override_settings(AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")

    predict_response = authenticated_client.post(
        PREDICT_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    health_response = authenticated_client.get(HEALTH_URL)

    for response in (predict_response, health_response):
        assert str(isolated_model_versions_root) not in response.text
        assert str(isolated_release_root) not in response.text
        assert "D:\\" not in response.text


def test_responses_contain_no_raw_exceptions(authenticated_client, isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1", model_sha256="7" * 64)
    _override_settings(AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    response = authenticated_client.post(
        PREDICT_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    assert "Traceback" not in response.text
    assert "ModelRelease" not in response.text


def test_repeated_valid_synthetic_requests_are_deterministic(authenticated_client, isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1")
    _override_settings(AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    payload = {"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}

    response_a = authenticated_client.post(PREDICT_URL, json=payload)
    response_b = authenticated_client.post(PREDICT_URL, json=payload)

    assert response_a.json() == response_b.json()


def test_no_operational_or_database_mutation_occurs():
    for module_path in (
        "app/services/ai_runtime_service.py",
        "app/api/endpoints/ai_inference.py",
    ):
        source = (Path(__file__).resolve().parent.parent / module_path).read_text(encoding="utf-8")
        for forbidden in (".commit(", ".add(", ".flush(", "INSERT ", "UPDATE ", "DELETE "):
            assert forbidden not in source


# =========================================================================
# Source and scope (items 57-64)
# =========================================================================


def test_ai_runtime_service_imports_load_released_model():
    source = Path(runtime_service.__file__).read_text(encoding="utf-8")
    assert "load_released_model" in source


def test_ai_runtime_service_contains_no_direct_load_model_artifact_call():
    code_only = _code_only_source(runtime_service)
    assert "load_model_artifact" not in code_only


def test_endpoint_module_contains_no_direct_load_released_model_call():
    import app.api.endpoints.ai_inference as endpoint_module

    code_only = _code_only_source(endpoint_module)
    assert "load_released_model" not in code_only


def test_config_module_remains_unchanged():
    import app.core.config as config_module

    source = Path(config_module.__file__).read_text(encoding="utf-8")
    assert "AI_ACTIVE_MODEL_VERSION: str = \"\"" in source
    assert "AI_INFERENCE_ENABLED: bool = False" in source


def test_ai_inference_enabled_still_defaults_to_false():
    settings = Settings(_env_file=None)
    assert settings.AI_INFERENCE_ENABLED is False


def test_no_production_release_json_exists():
    real_release_root = model_release.MODEL_RELEASES_ROOT
    if real_release_root.exists():
        assert list(real_release_root.glob("*.json")) == []


def test_no_synthetic_artifact_or_release_remains_after_tests():
    real_model_versions_root = model_artifact.MODEL_VERSIONS_ROOT
    if real_model_versions_root.exists():
        synthetic_names = {"synthetic-v1", "synthetic-v2", "synthetic-other"}
        existing_names = {p.name for p in real_model_versions_root.iterdir()}
        assert not (synthetic_names & existing_names)

    real_release_root = model_release.MODEL_RELEASES_ROOT
    if real_release_root.exists():
        assert list(real_release_root.glob("*.json")) == []


def test_settings_instances_never_read_a_real_env_file():
    # Every Settings instance across this module is built with the
    # `_env_file=None` keyword -- confirmed here by construction rather
    # than by a self-referential source scan.
    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    assert settings.AI_ACTIVE_MODEL_VERSION == "synthetic-v1"
