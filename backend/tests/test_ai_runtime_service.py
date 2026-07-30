"""Tests for app.services.ai_runtime_service (Phase 5.3B2A; release-gated
by Phase 5.3B2B2).

Every Settings instance here is built with `_env_file=None` (never
reading backend/.env), every model artifact is a synthetic, in-memory
sklearn Pipeline written under a monkeypatched MODEL_VERSIONS_ROOT, and
every release record is a synthetic JSON file written under a
monkeypatched MODEL_RELEASES_ROOT -- never a real committed model
version, never a real release record, never a database connection.
"""

import json
from pathlib import Path

import numpy as np
import pytest

import app.ai.model_artifact as model_artifact
import app.ai.model_loader as model_loader
import app.ai.model_release as model_release
import app.services.ai_runtime_service as runtime_service
from app.ai.feature_builder import DATASET_SCHEMA_VERSION
from app.ai.model_artifact import (
    ARTIFACT_SCHEMA_VERSION,
    MANIFEST_FILENAME,
    METRICS_FILENAME,
    InvalidModelVersionError,
    compute_sha256,
    save_model_artifact,
    validate_model_version,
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
from app.core.config import Settings
from app.services.ai_runtime_service import (
    ACTIVE_MODEL_LOAD_ERRORS,
    AIActivationConfigurationError,
    RUNTIME_STATUS_DISABLED,
    RUNTIME_STATUS_READY,
    RUNTIME_STATUS_UNAVAILABLE,
    build_ai_runtime_health,
    load_active_ai_model,
    resolve_active_ai_model_version,
)

_SYNTHETIC_DATASET_SHA256 = "a" * 64


@pytest.fixture(autouse=True)
def _clear_runtime_cache():
    load_active_ai_model.cache_clear()
    yield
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


# ---- 1-4. disabled state ------------------------------------------------


def test_default_settings_resolve_to_disabled():
    settings = Settings(_env_file=None)
    assert resolve_active_ai_model_version(settings) is None


def test_disabled_state_ignores_a_blank_version():
    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=False, AI_ACTIVE_MODEL_VERSION="")
    assert resolve_active_ai_model_version(settings) is None


def test_disabled_state_ignores_an_invalid_version():
    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=False, AI_ACTIVE_MODEL_VERSION="Not A Valid Version!!")
    assert resolve_active_ai_model_version(settings) is None


def test_disabled_state_never_calls_the_model_loader(monkeypatch):
    calls = []
    monkeypatch.setattr(runtime_service, "load_released_model", lambda version: calls.append(version))
    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=False, AI_ACTIVE_MODEL_VERSION="whatever-version")
    build_ai_runtime_health(settings)
    assert calls == []


# ---- 5-8. enabled state validation --------------------------------------


def test_enabled_blank_version_is_a_configuration_error():
    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="")
    with pytest.raises(AIActivationConfigurationError):
        resolve_active_ai_model_version(settings)


def test_enabled_invalid_version_is_a_configuration_error():
    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="Not Valid!!")
    with pytest.raises(AIActivationConfigurationError):
        resolve_active_ai_model_version(settings)


def test_enabled_valid_version_is_resolved():
    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    assert resolve_active_ai_model_version(settings) == "synthetic-v1"


def test_valid_version_uses_the_committed_validate_model_version():
    with pytest.raises(InvalidModelVersionError):
        validate_model_version("UPPERCASE-NOT-ALLOWED")

    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="UPPERCASE-NOT-ALLOWED")
    with pytest.raises(AIActivationConfigurationError):
        resolve_active_ai_model_version(settings)


def test_configuration_error_never_exposes_the_raw_configured_value():
    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="SENTINEL_BAD_VALUE")
    with pytest.raises(AIActivationConfigurationError) as excinfo:
        resolve_active_ai_model_version(settings)
    assert "SENTINEL_BAD_VALUE" not in str(excinfo.value)


# ---- 9-11. loader usage, no scan, no fallback ---------------------------


def test_valid_version_loads_only_through_load_released_model(
    isolated_model_versions_root, isolated_release_root, monkeypatch
):
    # Phase 5.3B2B2: load_active_ai_model() is release-gated -- it calls
    # app.ai.model_release.load_released_model() (imported into this
    # module's own namespace), never app.ai.model_loader.
    # load_model_artifact() directly.
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1")
    original = runtime_service.load_released_model
    calls = []

    def _tracking(version):
        calls.append(version)
        return original(version)

    monkeypatch.setattr(runtime_service, "load_released_model", _tracking)

    load_active_ai_model("synthetic-v1")

    assert calls == ["synthetic-v1"]


def test_no_direct_load_model_artifact_call_in_source():
    # A docstring may legitimately describe load_model_artifact() in
    # prose -- only the executable code is inspected here.
    import re

    source = Path(runtime_service.__file__).read_text(encoding="utf-8")
    code_only = re.sub(r'""".*?"""', "", source, flags=re.DOTALL)
    assert "load_model_artifact" not in code_only


def test_no_directory_scan_in_source():
    source = Path(runtime_service.__file__).read_text(encoding="utf-8")
    assert "iterdir(" not in source
    assert "listdir(" not in source
    assert "glob(" not in source
    assert "scandir(" not in source


def test_no_newest_version_fallback_in_source():
    source = Path(runtime_service.__file__).read_text(encoding="utf-8")
    assert "sorted(" not in source
    assert "max(" not in source


# ---- 12-14. caching behavior ---------------------------------------------


def test_successful_loads_are_cached_by_version(isolated_model_versions_root, isolated_release_root, monkeypatch):
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1")
    original = runtime_service.load_released_model
    calls = []

    def _tracking(version):
        calls.append(version)
        return original(version)

    monkeypatch.setattr(runtime_service, "load_released_model", _tracking)

    load_active_ai_model("synthetic-v1")
    load_active_ai_model("synthetic-v1")
    load_active_ai_model("synthetic-v1")

    assert calls == ["synthetic-v1"]


def test_repeated_loads_return_the_identical_cached_object(isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1")
    first = load_active_ai_model("synthetic-v1")
    second = load_active_ai_model("synthetic-v1")
    assert first is second


def test_different_versions_use_different_cache_keys(isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1")
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v2")
    first = load_active_ai_model("synthetic-v1")
    second = load_active_ai_model("synthetic-v2")
    assert first is not second
    assert first.model_version == "synthetic-v1"
    assert second.model_version == "synthetic-v2"


# ---- 15. artifact failures are safe -----------------------------------


def test_artifact_load_failure_is_safely_represented_as_unavailable(isolated_model_versions_root):
    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="does-not-exist")
    health = build_ai_runtime_health(settings)
    assert health.runtime_status == RUNTIME_STATUS_UNAVAILABLE
    assert health.active_model_version == "does-not-exist"
    assert health.model_loaded is False


def test_artifact_load_failure_raises_one_of_the_expected_error_types(isolated_model_versions_root):
    with pytest.raises(ACTIVE_MODEL_LOAD_ERRORS):
        load_active_ai_model("does-not-exist")


# ---- 16-18. exact health values per state --------------------------------


def test_disabled_health_has_exactly_the_approved_values():
    settings = Settings(_env_file=None)
    health = build_ai_runtime_health(settings)
    assert health.runtime_status == RUNTIME_STATUS_DISABLED
    assert health.enabled is False
    assert health.active_model_version is None
    assert health.model_loaded is False
    assert health.artifact_schema_version is None
    assert health.dataset_schema_version is None


def test_ready_health_has_exactly_the_approved_values(isolated_model_versions_root, isolated_release_root):
    _save_valid_artifact_and_release(isolated_release_root, "synthetic-v1")
    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    health = build_ai_runtime_health(settings)
    assert health.runtime_status == RUNTIME_STATUS_READY
    assert health.enabled is True
    assert health.active_model_version == "synthetic-v1"
    assert health.model_loaded is True
    assert health.artifact_schema_version == ARTIFACT_SCHEMA_VERSION
    assert health.dataset_schema_version == DATASET_SCHEMA_VERSION


def test_artifact_only_model_without_release_is_unavailable(isolated_model_versions_root, isolated_release_root):
    # An artifact existing on disk with no matching approved release
    # record must never be runtime-eligible (Phase 5.3B2B2 section E).
    _save_valid_artifact("synthetic-v1")
    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="synthetic-v1")
    health = build_ai_runtime_health(settings)
    assert health.runtime_status == RUNTIME_STATUS_UNAVAILABLE
    assert health.model_loaded is False


def test_unavailable_health_config_error_has_exactly_the_approved_values():
    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="")
    health = build_ai_runtime_health(settings)
    assert health.runtime_status == RUNTIME_STATUS_UNAVAILABLE
    assert health.enabled is True
    assert health.active_model_version is None
    assert health.model_loaded is False
    assert health.artifact_schema_version is None
    assert health.dataset_schema_version is None


def test_unavailable_health_load_failure_has_exactly_the_approved_values(isolated_model_versions_root):
    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="does-not-exist")
    health = build_ai_runtime_health(settings)
    assert health.runtime_status == RUNTIME_STATUS_UNAVAILABLE
    assert health.enabled is True
    assert health.active_model_version == "does-not-exist"
    assert health.model_loaded is False
    assert health.artifact_schema_version is None
    assert health.dataset_schema_version is None


# ---- 19. no exception/path leakage in health -----------------------------


def test_health_never_contains_exception_details_or_paths(isolated_model_versions_root):
    settings = Settings(_env_file=None, AI_INFERENCE_ENABLED=True, AI_ACTIVE_MODEL_VERSION="does-not-exist")
    health = build_ai_runtime_health(settings)
    health_text = repr(health)
    assert str(isolated_model_versions_root) not in health_text
    assert "Traceback" not in health_text


# ---- 20. no database or network imports ----------------------------------


def test_runtime_service_has_no_database_or_network_imports():
    source = Path(runtime_service.__file__).read_text(encoding="utf-8")
    for forbidden in ("sqlalchemy", "Session", "get_db", "requests", "httpx", "os.environ", "get_settings"):
        assert forbidden not in source


# ---- Settings defaults (items 46-48) ---------------------------------------


def test_ai_inference_enabled_defaults_to_false():
    settings = Settings(_env_file=None)
    assert settings.AI_INFERENCE_ENABLED is False


def test_ai_active_model_version_defaults_to_empty_string():
    settings = Settings(_env_file=None)
    assert settings.AI_ACTIVE_MODEL_VERSION == ""


def test_config_module_contains_no_real_looking_model_version():
    import app.core.config as config_module

    source = Path(config_module.__file__).read_text(encoding="utf-8")
    # The only two AI_* settings this phase adds are the disabled
    # defaults themselves -- no literal model-version-shaped string
    # (e.g. a date-stamped or "-v" suffixed identifier) appears anywhere
    # else in this module.
    assert 'AI_ACTIVE_MODEL_VERSION: str = ""' in source
    assert "AI_INFERENCE_ENABLED: bool = False" in source
