"""HTTP-contract tests for GET /api/ai/inference/health (Phase 5.3B2A;
release-gated by Phase 5.3B2B2).

Every model artifact here is a synthetic, in-memory sklearn Pipeline and
every release record is a synthetic JSON file written under a
monkeypatched MODEL_RELEASES_ROOT -- never a real committed model
version, never a real release record, never a real dataset. Auth is
satisfied by directly overriding app.api.deps.get_current_user with a
synthetic AppUser (never a real database connection, never a real login
flow); Settings are overridden directly with `_env_file=None` instances
(never reading backend/.env).
"""

import json
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

import app.ai.model_artifact as model_artifact
import app.ai.model_loader as model_loader
import app.ai.model_release as model_release
from app.ai.feature_builder import DATASET_SCHEMA_VERSION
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
from app.services.ai_runtime_service import load_active_ai_model

HEALTH_URL = "/api/ai/inference/health"
_SYNTHETIC_DATASET_SHA256 = "a" * 64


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


@pytest.fixture(autouse=True)
def _clear_overrides_and_cache():
    load_active_ai_model.cache_clear()
    yield
    app.dependency_overrides.clear()
    load_active_ai_model.cache_clear()


@pytest.fixture()
def authenticated_client() -> TestClient:
    app.dependency_overrides[get_current_user] = _synthetic_user
    app.dependency_overrides[get_db] = _fake_get_db
    return TestClient(app)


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


def _override_settings(**overrides) -> None:
    app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, **overrides)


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


def _save_valid_artifact(model_version: str) -> Path:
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
    return save_model_artifact(
        model_version=model_version,
        pipeline=pipeline,
        manifest_without_hash=manifest,
        metrics={"held_out_test_metrics": {"accuracy": 0.5}},
    )


def _write_valid_release(release_root: Path, model_version: str, artifact_dir: Path, **overrides) -> Path:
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

    release_root.mkdir(parents=True, exist_ok=True)
    path = release_root / f"{model_version}.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _save_valid_artifact_and_release(release_root: Path, model_version: str, **release_overrides) -> Path:
    artifact_dir = _save_valid_artifact(model_version)
    _write_valid_release(release_root, model_version, artifact_dir, **release_overrides)
    return artifact_dir


_APPROVED_FIELDS = {
    "runtime_status",
    "enabled",
    "active_model_version",
    "model_loaded",
    "artifact_schema_version",
    "dataset_schema_version",
}


# ---- 21. route is registered -----------------------------------------------


def test_health_route_is_registered():
    paths = {route.path for route in app.routes}
    assert HEALTH_URL in paths


# ---- 22/23. requires authentication ----------------------------------------


def test_health_requires_authentication():
    client = TestClient(app)
    response = client.get(HEALTH_URL)
    assert response.status_code == 401


def test_unauthenticated_request_does_not_reveal_runtime_state():
    # get_db is still overridden here (even though the user is
    # unauthenticated) because FastAPI resolves every Depends()
    # parameter of get_current_user -- including db: Session =
    # Depends(get_db) -- before get_current_user's own body ever raises
    # for the missing session cookie; get_db itself would otherwise try
    # to build a real engine from the overridden (deliberately
    # DATABASE_URL-less) Settings below.
    client = TestClient(app)
    app.dependency_overrides[get_db] = _fake_get_db
    _override_settings(AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    response = client.get(HEALTH_URL)
    assert response.status_code == 401
    assert "runtime_status" not in response.text
    assert "synthetic-v1" not in response.text


# ---- 24/25. default disabled state -----------------------------------------


def test_default_disabled_health_returns_200(authenticated_client):
    _override_settings()
    response = authenticated_client.get(HEALTH_URL)
    assert response.status_code == 200
    assert response.json()["runtime_status"] == "disabled"


def test_default_disabled_health_does_not_call_the_loader(authenticated_client, monkeypatch):
    import app.api.endpoints.ai_inference as endpoint_module

    calls = []
    monkeypatch.setattr(endpoint_module, "load_active_ai_model", lambda version: calls.append(version))
    _override_settings()

    authenticated_client.get(HEALTH_URL)

    assert calls == []


# ---- 26/27/28. ready / unavailable states ----------------------------------


def test_ready_synthetic_health_returns_200(authenticated_client, isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1")
    _override_settings(AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")

    response = authenticated_client.get(HEALTH_URL)

    assert response.status_code == 200
    body = response.json()
    assert body["runtime_status"] == "ready"
    assert body["model_loaded"] is True
    assert body["active_model_version"] == "synthetic-v1"
    assert body["artifact_schema_version"] == ARTIFACT_SCHEMA_VERSION
    assert body["dataset_schema_version"] == DATASET_SCHEMA_VERSION


def test_artifact_without_release_returns_unavailable_health(authenticated_client, isolated_model_versions_root):
    # An artifact existing on disk with no matching approved release
    # record must never be runtime-eligible (Phase 5.3B2B2 section E).
    _save_valid_artifact("synthetic-v1")
    _override_settings(AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    response = authenticated_client.get(HEALTH_URL)
    assert response.status_code == 503
    body = response.json()
    assert body["runtime_status"] == "unavailable"
    assert body["model_loaded"] is False


def test_unavailable_synthetic_health_returns_503(authenticated_client):
    _override_settings(AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="")
    response = authenticated_client.get(HEALTH_URL)
    assert response.status_code == 503


def test_unavailable_response_retains_the_structured_health_body(authenticated_client):
    _override_settings(AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="")
    response = authenticated_client.get(HEALTH_URL)
    assert response.status_code == 503
    body = response.json()
    assert set(body.keys()) == _APPROVED_FIELDS
    assert body["runtime_status"] == "unavailable"


# ---- 29/30. invalid configuration / load failure ---------------------------


def test_invalid_configuration_returns_safe_unavailable_health(authenticated_client):
    _override_settings(AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="Not Valid!!")
    response = authenticated_client.get(HEALTH_URL)
    assert response.status_code == 503
    body = response.json()
    assert body["active_model_version"] is None
    assert "Not Valid!!" not in response.text


def test_artifact_load_failure_returns_safe_unavailable_health(authenticated_client):
    _override_settings(AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="does-not-exist")
    response = authenticated_client.get(HEALTH_URL)
    assert response.status_code == 503
    body = response.json()
    assert body["active_model_version"] == "does-not-exist"
    assert body["model_loaded"] is False


# ---- 31. exactly approved fields --------------------------------------------


def test_health_response_has_exactly_approved_fields(authenticated_client):
    _override_settings()
    response = authenticated_client.get(HEALTH_URL)
    assert set(response.json().keys()) == _APPROVED_FIELDS


# ---- 32-35. no leakage ------------------------------------------------------


def test_no_paths_appear_in_health_output(authenticated_client, isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1")
    _override_settings(AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    response = authenticated_client.get(HEALTH_URL)
    assert str(isolated_model_versions_root) not in response.text
    assert str(isolated_release_root) not in response.text
    assert "D:\\" not in response.text
    assert "C:\\" not in response.text


def test_no_hashes_or_metrics_appear(authenticated_client, isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1")
    _override_settings(AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    response = authenticated_client.get(HEALTH_URL)
    assert "model_sha256" not in response.text
    assert "dataset_sha256" not in response.text
    assert "held_out_test_metrics" not in response.text
    assert "accuracy" not in response.text


def test_no_environment_details_appear(authenticated_client):
    _override_settings()
    response = authenticated_client.get(HEALTH_URL)
    assert "DATABASE_URL" not in response.text
    assert "APP_ENV" not in response.text


def test_no_database_details_appear(authenticated_client):
    _override_settings()
    response = authenticated_client.get(HEALTH_URL)
    assert "mysql://" not in response.text
    assert "firewatch_db" not in response.text


# ---- 36/37. no client model-version input -----------------------------------


def test_health_ignores_a_query_param_model_version(authenticated_client):
    _override_settings()
    response = authenticated_client.get(HEALTH_URL, params={"model_version": "attacker-chosen"})
    assert response.status_code == 200
    assert response.json()["active_model_version"] is None


def test_openapi_health_exposes_no_model_selector():
    schema = app.openapi()
    operation = schema["paths"][HEALTH_URL]["get"]
    parameters = operation.get("parameters", [])
    assert not any(p.get("name") == "model_version" for p in parameters)
    assert "requestBody" not in operation


# ---- 43-45. auth ordering, determinism, no mutation (health-specific) ------


def test_authentication_resolves_before_runtime_inspection():
    client = TestClient(app)
    app.dependency_overrides[get_db] = _fake_get_db
    _override_settings(AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    response = client.get(HEALTH_URL)
    assert response.status_code == 401


def test_repeated_health_requests_are_deterministic(authenticated_client, isolated_model_versions_root):
    _save_valid_artifact("synthetic-v1")
    _override_settings(AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")

    response_a = authenticated_client.get(HEALTH_URL)
    response_b = authenticated_client.get(HEALTH_URL)

    assert response_a.json() == response_b.json()


def test_health_endpoint_source_never_mutates_state():
    import app.api.endpoints.ai_inference as endpoint_module

    source = Path(endpoint_module.__file__).read_text(encoding="utf-8")
    for forbidden in (".commit(", ".add(", ".flush(", "INSERT ", "UPDATE ", "DELETE "):
        assert forbidden not in source
