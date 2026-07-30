"""HTTP-contract tests for POST /api/ai/inference/predict and
POST /api/ai/inference/explain (Phase 5.3B1).

Every model artifact here is a synthetic, in-memory sklearn Pipeline --
never a real committed model version, never a real dataset. Auth is
satisfied by directly overriding app.api.deps.get_current_user with a
synthetic AppUser (never a real database connection, never a real
login flow) -- app.core.database.get_db is also overridden with a
trivial stub since the real get_active_ai_model dependency in the
"model artifact failure" test still resolves get_db upstream through
require_role, even though it is never actually queried on the success
path.
"""

from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.ai.feature_builder import DATASET_SCHEMA_VERSION
from app.ai.inference import INFERENCE_SCHEMA_VERSION
from app.ai.model_artifact import ARTIFACT_SCHEMA_VERSION
from app.ai.model_loader import LoadedModelArtifact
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
from app.api.endpoints.ai_inference import get_active_ai_model, get_active_ai_model_version
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.main import app
from app.models.user import AppUser

PREDICT_URL = "/api/ai/inference/predict"
EXPLAIN_URL = "/api/ai/inference/explain"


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
def _clear_overrides():
    yield
    app.dependency_overrides.clear()


@pytest.fixture()
def authenticated_client() -> TestClient:
    app.dependency_overrides[get_current_user] = _synthetic_user
    app.dependency_overrides[get_db] = _fake_get_db
    return TestClient(app)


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


def _synthetic_artifact(*, model_version: str = "synthetic-test-model", classifier=None) -> LoadedModelArtifact:
    from sklearn.pipeline import Pipeline

    X, y = _synthetic_training_matrix()
    if classifier is None:
        pipeline = build_model_pipeline()
    else:
        preprocessing = build_model_pipeline().named_steps["preprocessing"]
        pipeline = Pipeline(steps=[("preprocessing", preprocessing), ("classifier", classifier)])
    pipeline.fit(X, y)
    manifest = {
        "artifact_schema_version": ARTIFACT_SCHEMA_VERSION,
        "model_version": model_version,
        "dataset_schema_version": DATASET_SCHEMA_VERSION,
        "classifier_class_order": [str(c) for c in pipeline.classes_],
        "model_feature_columns": list(FEATURE_COLUMNS),
        "positive_class": LABEL_POSITIVE,
    }
    return LoadedModelArtifact(
        model_version=model_version,
        pipeline=pipeline,
        manifest=manifest,
        metrics={"held_out_test_metrics": {"accuracy": 0.5}},
        artifact_dir=Path("synthetic-not-a-real-path"),
    )


def _activate_synthetic_model(**kwargs) -> LoadedModelArtifact:
    artifact = _synthetic_artifact(**kwargs)
    app.dependency_overrides[get_active_ai_model] = lambda: artifact
    return artifact


# ---- 10. both routes are registered ----------------------------------------


def test_both_routes_are_registered():
    paths = {route.path for route in app.routes}
    assert PREDICT_URL in paths
    assert EXPLAIN_URL in paths


# ---- 11. both routes require existing authentication -----------------------


def test_predict_requires_authentication():
    client = TestClient(app)
    response = client.post(PREDICT_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": {}})
    assert response.status_code == 401


def test_explain_requires_authentication():
    client = TestClient(app)
    response = client.post(EXPLAIN_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": {}})
    assert response.status_code == 401


# ---- 12/13. default disabled state returns 503 ------------------------------


def test_default_prediction_endpoint_returns_503(authenticated_client):
    response = authenticated_client.post(
        PREDICT_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    assert response.status_code == 503
    assert response.json()["detail"] == "AI inference is not currently available."


def test_default_explanation_endpoint_returns_503(authenticated_client):
    response = authenticated_client.post(
        EXPLAIN_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    assert response.status_code == 503


# ---- 14. default state never calls load_model_artifact ---------------------


def test_default_state_never_calls_load_model_artifact(authenticated_client, monkeypatch):
    # Phase 5.3B2A: the endpoint module now loads only through the
    # cached app.services.ai_runtime_service.load_active_ai_model(),
    # never app.ai.model_loader.load_model_artifact() directly.
    import app.api.endpoints.ai_inference as endpoint_module

    calls = []
    monkeypatch.setattr(endpoint_module, "load_active_ai_model", lambda version: calls.append(version) or None)

    authenticated_client.post(
        PREDICT_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )

    assert calls == []


def test_get_active_ai_model_version_defaults_to_none():
    # Phase 5.3B2A: get_active_ai_model_version() now requires a
    # Settings argument (resolved via Depends(get_settings) in
    # production) -- called directly here with a hermetic, env-file-free
    # Settings() instance whose own defaults leave inference disabled.
    from app.core.config import Settings

    assert get_active_ai_model_version(Settings(_env_file=None)) is None


# ---- 15/16. synthetic active model allows prediction/explanation -----------


def test_synthetic_active_model_allows_prediction(authenticated_client):
    _activate_synthetic_model()
    response = authenticated_client.post(
        PREDICT_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    assert response.status_code == 200
    assert response.json()["model_version"] == "synthetic-test-model"


def test_synthetic_active_model_allows_explanation(authenticated_client):
    _activate_synthetic_model()
    response = authenticated_client.post(
        EXPLAIN_URL,
        json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features(), "top_k": 3},
    )
    assert response.status_code == 200
    assert len(response.json()["top_contributions"]) == 3


# ---- 17. client-supplied model_version is rejected --------------------------


def test_client_supplied_model_version_is_rejected(authenticated_client):
    _activate_synthetic_model()
    response = authenticated_client.post(
        PREDICT_URL,
        json={
            "inference_schema_version": INFERENCE_SCHEMA_VERSION,
            "features": _valid_features(),
            "model_version": "attacker-chosen-version",
        },
    )
    assert response.status_code == 422


# ---- 18. extra top-level request field is rejected --------------------------


def test_extra_top_level_field_is_rejected(authenticated_client):
    _activate_synthetic_model()
    response = authenticated_client.post(
        PREDICT_URL,
        json={
            "inference_schema_version": INFERENCE_SCHEMA_VERSION,
            "features": _valid_features(),
            "unexpected_field": 1,
        },
    )
    assert response.status_code == 422


# ---- 19-25. safe rejection of malformed inference contract ------------------


def test_missing_feature_is_rejected_safely(authenticated_client):
    _activate_synthetic_model()
    features = _valid_features()
    del features[NUMERIC_FEATURES[0]]
    response = authenticated_client.post(
        PREDICT_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": features}
    )
    assert response.status_code == 422
    assert "Traceback" not in response.text


def test_extra_feature_is_rejected_safely(authenticated_client):
    _activate_synthetic_model()
    features = {**_valid_features(), "totally_unexpected": "x"}
    response = authenticated_client.post(
        PREDICT_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": features}
    )
    assert response.status_code == 422


def test_forbidden_identifier_is_rejected_safely(authenticated_client):
    _activate_synthetic_model()
    features = {**_valid_features(), "verification_id": 123}
    response = authenticated_client.post(
        PREDICT_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": features}
    )
    assert response.status_code == 422


def test_invalid_numeric_value_is_rejected_safely(authenticated_client):
    _activate_synthetic_model()
    features = {**_valid_features(), NUMERIC_FEATURES[0]: "not-a-number"}
    response = authenticated_client.post(
        PREDICT_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": features}
    )
    assert response.status_code == 422


def test_invalid_boolean_value_is_rejected_safely(authenticated_client):
    _activate_synthetic_model()
    features = {**_valid_features(), BOOLEAN_FEATURES[0]: 1}
    response = authenticated_client.post(
        PREDICT_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": features}
    )
    assert response.status_code == 422


def test_invalid_threshold_is_rejected_safely(authenticated_client):
    _activate_synthetic_model()
    response = authenticated_client.post(
        PREDICT_URL,
        json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features(), "threshold": 1.5},
    )
    assert response.status_code == 422


def test_bool_threshold_is_rejected_safely(authenticated_client):
    _activate_synthetic_model()
    response = authenticated_client.post(
        PREDICT_URL,
        json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features(), "threshold": True},
    )
    assert response.status_code == 422


def test_invalid_top_k_is_rejected_safely(authenticated_client):
    _activate_synthetic_model()
    response = authenticated_client.post(
        EXPLAIN_URL,
        json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features(), "top_k": 0},
    )
    assert response.status_code == 422


def test_bool_top_k_is_rejected_safely(authenticated_client):
    _activate_synthetic_model()
    response = authenticated_client.post(
        EXPLAIN_URL,
        json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features(), "top_k": True},
    )
    assert response.status_code == 422


# ---- 26. model artifact failure becomes safe 503 -----------------------------


def test_model_artifact_failure_becomes_safe_503(authenticated_client):
    # Overrides only get_active_ai_model_version (not get_active_ai_model
    # itself), so the real load_model_artifact() runs against the real
    # (untouched) MODEL_VERSIONS_ROOT and fails naturally because this
    # version was never created there.
    app.dependency_overrides[get_active_ai_model_version] = lambda: "does-not-exist-anywhere"
    response = authenticated_client.post(
        PREDICT_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    assert response.status_code == 503
    assert response.json()["detail"] == "AI inference is not currently available."
    assert "Traceback" not in response.text


# ---- 27. unsupported explanation model becomes safe 503 ---------------------


def test_unsupported_explanation_model_becomes_safe_503(authenticated_client):
    from sklearn.tree import DecisionTreeClassifier

    _activate_synthetic_model(classifier=DecisionTreeClassifier())
    response = authenticated_client.post(
        EXPLAIN_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    assert response.status_code == 503
    assert response.json()["detail"] == "AI inference is not currently available."


def test_unsupported_classifier_still_allows_prediction(authenticated_client):
    # /predict has no LogisticRegression-only requirement -- only
    # /explain does (Phase 5.3A2's explainability contract).
    from sklearn.tree import DecisionTreeClassifier

    _activate_synthetic_model(classifier=DecisionTreeClassifier())
    response = authenticated_client.post(
        PREDICT_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    assert response.status_code == 200


# ---- 28. reconstruction mismatch becomes safe 503 ----------------------------


def test_reconstruction_mismatch_becomes_safe_503(authenticated_client, monkeypatch):
    import app.ai.explainability as explainability_module

    _activate_synthetic_model()
    monkeypatch.setattr(explainability_module.math, "isclose", lambda *a, **k: False)

    response = authenticated_client.post(
        EXPLAIN_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    assert response.status_code == 503
    assert "Traceback" not in response.text


# ---- 29-31. exact approved response fields -----------------------------------


def test_prediction_response_has_exactly_approved_fields(authenticated_client):
    _activate_synthetic_model()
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


def test_explanation_response_has_exactly_approved_fields(authenticated_client):
    _activate_synthetic_model()
    response = authenticated_client.post(
        EXPLAIN_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    assert set(response.json().keys()) == {
        "explanation_schema_version",
        "inference_schema_version",
        "artifact_schema_version",
        "model_version",
        "predicted_label",
        "positive_probability",
        "threshold",
        "positive_log_odds",
        "base_log_odds",
        "top_contributions",
        "omitted_contribution_total",
    }


def test_contribution_response_has_exactly_approved_fields(authenticated_client):
    _activate_synthetic_model()
    response = authenticated_client.post(
        EXPLAIN_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    for contribution in response.json()["top_contributions"]:
        assert set(contribution.keys()) == {"feature_name", "contribution", "direction"}


# ---- 32-36. no leakage in the response ---------------------------------------


def test_no_request_features_are_returned(authenticated_client):
    _activate_synthetic_model()
    response = authenticated_client.post(
        PREDICT_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    for column in FEATURE_COLUMNS:
        assert column not in response.text


def test_no_coordinates_are_returned(authenticated_client):
    _activate_synthetic_model()
    features = {**_valid_features(), "latitude": 18.512345, "longitude": 100.512345}
    response = authenticated_client.post(
        EXPLAIN_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": features}
    )
    assert "18.512345" not in response.text
    assert "100.512345" not in response.text


def test_no_category_values_are_returned(authenticated_client):
    _activate_synthetic_model()
    features = {**_valid_features(), "provider": "UNIQUE_SENTINEL_PROVIDER_VALUE"}
    response = authenticated_client.post(
        EXPLAIN_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": features}
    )
    assert "UNIQUE_SENTINEL_PROVIDER_VALUE" not in response.text


def test_no_identifiers_are_returned(authenticated_client):
    _activate_synthetic_model()
    response = authenticated_client.post(
        EXPLAIN_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    for forbidden in ("verification_id", "alert_id", "risk_evaluation_id", "hotspot_id"):
        assert forbidden not in response.text


def test_no_absolute_paths_are_returned(authenticated_client):
    _activate_synthetic_model()
    response = authenticated_client.post(
        PREDICT_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    assert "synthetic-not-a-real-path" not in response.text
    assert "D:\\" not in response.text
    assert "C:\\" not in response.text


# ---- 37. no raw exceptions are returned --------------------------------------


def test_no_raw_exceptions_are_returned(authenticated_client, monkeypatch):
    import app.api.endpoints.ai_inference as endpoint_module

    _activate_synthetic_model()

    def _boom(*args, **kwargs):
        raise RuntimeError("a raw internal detail that must never reach the client")

    monkeypatch.setattr(endpoint_module, "run_ai_prediction", _boom)

    response = authenticated_client.post(
        PREDICT_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    assert response.status_code == 500
    assert "a raw internal detail" not in response.text
    assert "Traceback" not in response.text
    assert "unexpected internal error" in response.json()["detail"].lower()


# ---- 38. no operational state or database function is called ---------------


def test_endpoint_module_never_touches_operational_or_database_state():
    # get_settings() is legitimately used from Phase 5.3B2A onward (to
    # resolve the server-configured active model version) -- it is
    # configuration access, not database/operational access, so it is
    # deliberately not in this forbidden list. get_db is still forbidden:
    # this module has no database dependency of its own.
    import app.api.endpoints.ai_inference as endpoint_module

    endpoint_source = Path(endpoint_module.__file__).read_text(encoding="utf-8")
    for forbidden in (
        "sqlalchemy",
        "Session",
        "get_db",
        "commit(",
        "flush(",
        "FireAlertRepository",
        "FireAlertVerificationRepository",
        "os.environ",
    ):
        assert forbidden not in endpoint_source


# ---- 39. repeated identical synthetic requests are deterministic ------------


def test_repeated_identical_requests_are_deterministic(authenticated_client):
    _activate_synthetic_model()
    payload = {"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}

    response_a = authenticated_client.post(PREDICT_URL, json=payload)
    response_b = authenticated_client.post(PREDICT_URL, json=payload)

    assert response_a.json() == response_b.json()


# ---- 40. OpenAPI exposes no client model-version selector -------------------


def test_openapi_exposes_no_client_model_version_selector():
    schema = app.openapi()
    for path in (PREDICT_URL, EXPLAIN_URL):
        operation = schema["paths"][path]["post"]
        request_body_ref = operation["requestBody"]["content"]["application/json"]["schema"]["$ref"]
        schema_name = request_body_ref.rsplit("/", 1)[-1]
        request_schema = schema["components"]["schemas"][schema_name]
        assert "model_version" not in request_schema.get("properties", {})
        assert request_schema.get("additionalProperties") is False


# ---- Phase 5.3B2A/5.3B2B2: settings-driven, release-gated activation -------
#
# The tests above all activate a synthetic model by overriding
# get_active_ai_model directly. The tests below instead drive activation
# through the real Settings -> resolve_active_ai_model_version() ->
# load_active_ai_model() -> load_released_model() chain (Phase 5.3B2A/
# 5.3B2B2), proving the full integration -- still entirely synthetic (a
# monkeypatched MODEL_VERSIONS_ROOT/MODEL_RELEASES_ROOT, a fitted-in-
# memory sklearn Pipeline, and a synthetic release JSON), never a real
# model_versions or model_releases directory.

_SYNTHETIC_DATASET_SHA256 = "b" * 64


@pytest.fixture()
def _isolated_model_versions_root_for_settings(tmp_path, monkeypatch):
    import app.ai.model_artifact as model_artifact
    import app.ai.model_loader as model_loader
    import app.ai.model_release as model_release
    from app.services.ai_runtime_service import load_active_ai_model

    model_versions_root = tmp_path / "model_versions"
    model_versions_root.mkdir()
    monkeypatch.setattr(model_artifact, "MODEL_VERSIONS_ROOT", model_versions_root)
    monkeypatch.setattr(model_loader, "MODEL_VERSIONS_ROOT", model_versions_root)

    release_root = tmp_path / "model_releases"
    monkeypatch.setattr(model_release, "MODEL_RELEASES_ROOT", release_root)

    load_active_ai_model.cache_clear()
    yield model_versions_root, release_root
    load_active_ai_model.cache_clear()


def _save_settings_driven_artifact_and_release(model_version: str, release_root: Path) -> None:
    import json

    from app.ai.model_artifact import (
        MANIFEST_FILENAME,
        METRICS_FILENAME,
        compute_sha256,
        save_model_artifact,
    )
    from app.ai.model_release import MODEL_RELEASE_SCHEMA_VERSION, RELEASE_STATUS_APPROVED, USAGE_SCOPE_READ_ONLY_INFERENCE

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
    artifact_dir = save_model_artifact(
        model_version=model_version,
        pipeline=pipeline,
        manifest_without_hash=manifest,
        metrics={"held_out_test_metrics": {"accuracy": 0.5}},
    )

    manifest_path = artifact_dir / MANIFEST_FILENAME
    metrics_path = artifact_dir / METRICS_FILENAME
    saved_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    release_payload = {
        "release_schema_version": MODEL_RELEASE_SCHEMA_VERSION,
        "release_status": RELEASE_STATUS_APPROVED,
        "usage_scope": USAGE_SCOPE_READ_ONLY_INFERENCE,
        "model_version": model_version,
        "artifact_schema_version": saved_manifest["artifact_schema_version"],
        "dataset_schema_version": saved_manifest["dataset_schema_version"],
        "model_sha256": saved_manifest["model_sha256"],
        "dataset_sha256": saved_manifest["dataset_sha256"],
        "manifest_sha256": compute_sha256(manifest_path),
        "metrics_sha256": compute_sha256(metrics_path),
        "released_at_utc": "2026-01-01T00:00:00Z",
    }
    release_root.mkdir(parents=True, exist_ok=True)
    (release_root / f"{model_version}.json").write_text(json.dumps(release_payload), encoding="utf-8")


def test_prediction_endpoint_remains_disabled_by_default_settings(authenticated_client):
    app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None)
    response = authenticated_client.post(
        PREDICT_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    assert response.status_code == 503


def test_explanation_endpoint_remains_disabled_by_default_settings(authenticated_client):
    app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None)
    response = authenticated_client.post(
        EXPLAIN_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    assert response.status_code == 503


def test_enabled_artifact_without_release_prediction_remains_503(
    authenticated_client, _isolated_model_versions_root_for_settings
):
    from app.ai.model_artifact import save_model_artifact

    _model_versions_root, _release_root = _isolated_model_versions_root_for_settings
    X, y = _synthetic_training_matrix()
    pipeline = build_model_pipeline()
    pipeline.fit(X, y)
    manifest = {
        "artifact_schema_version": ARTIFACT_SCHEMA_VERSION,
        "model_version": "synthetic-v1",
        "dataset_schema_version": DATASET_SCHEMA_VERSION,
        "classifier_class_order": [str(c) for c in pipeline.classes_],
        "model_feature_columns": list(FEATURE_COLUMNS),
        "positive_class": LABEL_POSITIVE,
        "dataset_sha256": _SYNTHETIC_DATASET_SHA256,
    }
    save_model_artifact(
        model_version="synthetic-v1",
        pipeline=pipeline,
        manifest_without_hash=manifest,
        metrics={"held_out_test_metrics": {"accuracy": 0.5}},
    )
    app.dependency_overrides[get_settings] = lambda: Settings(
        _env_file=None, AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1"
    )
    response = authenticated_client.post(
        PREDICT_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    assert response.status_code == 503


def test_enabled_settings_allow_prediction(authenticated_client, _isolated_model_versions_root_for_settings):
    _model_versions_root, release_root = _isolated_model_versions_root_for_settings
    _save_settings_driven_artifact_and_release("synthetic-v1", release_root)
    app.dependency_overrides[get_settings] = lambda: Settings(
        _env_file=None, AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1"
    )
    response = authenticated_client.post(
        PREDICT_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    assert response.status_code == 200
    assert response.json()["model_version"] == "synthetic-v1"


def test_enabled_settings_allow_explanation(authenticated_client, _isolated_model_versions_root_for_settings):
    _model_versions_root, release_root = _isolated_model_versions_root_for_settings
    _save_settings_driven_artifact_and_release("synthetic-v1", release_root)
    app.dependency_overrides[get_settings] = lambda: Settings(
        _env_file=None, AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1"
    )
    response = authenticated_client.post(
        EXPLAIN_URL, json={"inference_schema_version": INFERENCE_SCHEMA_VERSION, "features": _valid_features()}
    )
    assert response.status_code == 200
    assert response.json()["model_version"] == "synthetic-v1"
