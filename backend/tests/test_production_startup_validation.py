"""Tests for the production startup configuration safety gate (Phase
6.1B2 -- Production Startup Configuration Safety Gate).

Every Settings instance here is built with `_env_file=None` (never
reading backend/.env). Tests of get_settings() itself monkeypatch
app.core.config.Settings with a synthetic constructor so the real
environment file is never read even indirectly, and clear
get_settings.cache_clear() before and after every test.
"""

import importlib
import inspect
import socket
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

import app.core.config as config
from app.core.config import (
    PRODUCTION_ENVIRONMENT,
    Settings,
    UnsafeStartupConfigurationError,
    get_settings,
    validate_startup_settings,
)

_SAFE_PRODUCTION_ORIGIN = "https://app.firewatch.example.org"
_SAFE_PRODUCTION_URL = "https://app.firewatch.example.org"

MAIN_MODULE_PATH = Path(__file__).resolve().parent.parent / "app" / "main.py"


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    config.get_settings.cache_clear()
    yield
    config.get_settings.cache_clear()


def _production_safe_settings(**overrides) -> Settings:
    values = dict(
        _env_file=None,
        APP_ENV="production",
        APP_DEBUG=False,
        AUTH_COOKIE_SECURE=True,
        AUTH_COOKIE_SAMESITE="lax",
        FRONTEND_ORIGIN=_SAFE_PRODUCTION_ORIGIN,
        FRONTEND_URL=_SAFE_PRODUCTION_URL,
    )
    values.update(overrides)
    return Settings(**values)


def _install_fake_settings_constructor(monkeypatch, settings_instance: Settings):
    monkeypatch.setattr(config, "Settings", lambda: settings_instance)


# =========================================================================
# APP_ENV (items 1-10)
# =========================================================================


def test_default_development_settings_pass_validation():
    validate_startup_settings(Settings(_env_file=None))


def test_development_permits_debug_true_and_insecure_cookie_and_localhost():
    settings = Settings(
        _env_file=None,
        APP_ENV="development",
        APP_DEBUG=True,
        AUTH_COOKIE_SECURE=False,
        FRONTEND_ORIGIN="http://localhost:5174",
        FRONTEND_URL="http://localhost:5174",
    )
    validate_startup_settings(settings)


def test_development_permits_localhost_http_frontend_values_explicitly():
    settings = Settings(_env_file=None, FRONTEND_ORIGIN="http://localhost:5174", FRONTEND_URL="http://localhost:5174")
    validate_startup_settings(settings)


def test_production_safe_configuration_passes():
    validate_startup_settings(_production_safe_settings())


def test_production_matching_is_case_insensitive():
    settings = _production_safe_settings(APP_ENV="PRODUCTION")
    assert settings.APP_ENV == PRODUCTION_ENVIRONMENT
    validate_startup_settings(settings)


def test_app_env_surrounding_whitespace_is_normalized():
    settings = _production_safe_settings(APP_ENV="  production  ")
    assert settings.APP_ENV == PRODUCTION_ENVIRONMENT
    validate_startup_settings(settings)


def test_blank_app_env_rejected_safely():
    settings = Settings(_env_file=None, APP_ENV="")
    with pytest.raises(UnsafeStartupConfigurationError):
        validate_startup_settings(settings)


def test_unknown_app_env_rejected_safely():
    settings = Settings(_env_file=None, APP_ENV="production-ish")
    with pytest.raises(UnsafeStartupConfigurationError):
        validate_startup_settings(settings)


def test_raw_unknown_app_env_value_does_not_appear_in_the_error():
    sentinel = "totally-unknown-env-SENTINEL"
    settings = Settings(_env_file=None, APP_ENV=sentinel)
    with pytest.raises(UnsafeStartupConfigurationError) as excinfo:
        validate_startup_settings(settings)
    assert sentinel not in str(excinfo.value)
    assert sentinel.lower() not in str(excinfo.value)


def test_unknown_app_env_does_not_silently_bypass_the_production_gate():
    # A typo'd production-like spelling must fail the gate rather than
    # being silently treated as "not production" and passing through.
    settings = Settings(
        _env_file=None,
        APP_ENV="prod",
        APP_DEBUG=True,
        AUTH_COOKIE_SECURE=False,
        FRONTEND_ORIGIN="http://localhost:5174",
        FRONTEND_URL="http://localhost:5174",
    )
    with pytest.raises(UnsafeStartupConfigurationError):
        validate_startup_settings(settings)


# =========================================================================
# APP_DEBUG and cookie security (items 11-18)
# =========================================================================


def test_production_app_debug_true_rejected():
    with pytest.raises(UnsafeStartupConfigurationError):
        validate_startup_settings(_production_safe_settings(APP_DEBUG=True))


def test_production_app_debug_false_accepted():
    validate_startup_settings(_production_safe_settings(APP_DEBUG=False))


def test_production_auth_cookie_secure_false_rejected():
    with pytest.raises(UnsafeStartupConfigurationError):
        validate_startup_settings(_production_safe_settings(AUTH_COOKIE_SECURE=False))


def test_production_auth_cookie_secure_true_accepted():
    validate_startup_settings(_production_safe_settings(AUTH_COOKIE_SECURE=True))


def test_production_rejects_disabled_login_rate_limiter():
    # Phase 6.1B3 -- Bounded Login Rate Limiting extends the same
    # production startup gate: production may not disable the limiter.
    with pytest.raises(UnsafeStartupConfigurationError):
        validate_startup_settings(_production_safe_settings(AUTH_LOGIN_RATE_LIMIT_ENABLED=False))


def test_production_accepts_enabled_login_rate_limiter():
    validate_startup_settings(_production_safe_settings(AUTH_LOGIN_RATE_LIMIT_ENABLED=True))


def test_development_permits_explicit_login_rate_limiter_disable():
    settings = Settings(_env_file=None, APP_ENV="development", AUTH_LOGIN_RATE_LIMIT_ENABLED=False)
    validate_startup_settings(settings)


def test_error_identifies_app_debug_without_exposing_unrelated_values():
    settings = _production_safe_settings(APP_DEBUG=True)
    with pytest.raises(UnsafeStartupConfigurationError) as excinfo:
        validate_startup_settings(settings)
    message = str(excinfo.value)
    assert "APP_DEBUG" in message
    assert "AUTH_COOKIE_SECURE" not in message
    assert _SAFE_PRODUCTION_ORIGIN not in message


def test_error_identifies_auth_cookie_secure_without_exposing_unrelated_values():
    settings = _production_safe_settings(AUTH_COOKIE_SECURE=False)
    with pytest.raises(UnsafeStartupConfigurationError) as excinfo:
        validate_startup_settings(settings)
    message = str(excinfo.value)
    assert "AUTH_COOKIE_SECURE" in message
    assert "APP_DEBUG" not in message


def test_samesite_none_with_secure_false_still_rejected_at_construction():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, AUTH_COOKIE_SAMESITE="none", AUTH_COOKIE_SECURE=False)


def test_samesite_none_with_secure_true_remains_accepted():
    settings = Settings(_env_file=None, AUTH_COOKIE_SAMESITE="none", AUTH_COOKIE_SECURE=True)
    assert settings.AUTH_COOKIE_SAMESITE == "none"
    validate_startup_settings(settings)  # AUTH_COOKIE_SAMESITE is unaffected by this phase's gate


# =========================================================================
# FRONTEND_ORIGIN (items 19-38)
# =========================================================================


def test_valid_production_https_origin_accepted():
    validate_startup_settings(_production_safe_settings(FRONTEND_ORIGIN=_SAFE_PRODUCTION_ORIGIN))


def test_frontend_origin_with_trailing_root_slash_accepted():
    validate_startup_settings(_production_safe_settings(FRONTEND_ORIGIN=_SAFE_PRODUCTION_ORIGIN + "/"))


def test_frontend_origin_with_explicit_https_port_accepted():
    validate_startup_settings(_production_safe_settings(FRONTEND_ORIGIN="https://app.firewatch.example.org:8443"))


@pytest.mark.parametrize(
    "bad_origin",
    [
        "http://app.firewatch.example.org",  # HTTP not HTTPS
        "",  # blank
        "https://*.firewatch.example.org",  # wildcard
        "https://a.firewatch.example.org,https://b.firewatch.example.org",  # comma-separated
        "https://a.firewatch.example.org https://b.firewatch.example.org",  # whitespace-separated
        "https:///path-only",  # missing hostname
        "https://user@app.firewatch.example.org",  # username
        "https://user:pass@app.firewatch.example.org",  # password
        "https://app.firewatch.example.org?x=1",  # query
        "https://app.firewatch.example.org#frag",  # fragment
        "https://app.firewatch.example.org/base",  # non-root path
        "https://localhost",  # localhost
        "https://sub.localhost",  # localhost subdomain
        "https://127.0.0.1",  # loopback IPv4
        "https://0.0.0.0",  # unspecified
        "https://[::1]",  # loopback IPv6
        "https://127.10.20.30",  # another loopback IPv4 in 127.0.0.0/8
    ],
)
def test_unsafe_frontend_origin_is_rejected(bad_origin):
    with pytest.raises(UnsafeStartupConfigurationError):
        validate_startup_settings(_production_safe_settings(FRONTEND_ORIGIN=bad_origin))


def test_frontend_origin_rejection_never_leaks_the_raw_value():
    sentinel = "https://user:SECRET-PASSWORD@app.firewatch.example.org"
    with pytest.raises(UnsafeStartupConfigurationError) as excinfo:
        validate_startup_settings(_production_safe_settings(FRONTEND_ORIGIN=sentinel))
    message = str(excinfo.value)
    assert "SECRET-PASSWORD" not in message
    assert sentinel not in message


def test_no_dns_lookup_occurs_during_frontend_origin_validation(monkeypatch):
    def _boom(*args, **kwargs):
        raise AssertionError("DNS lookup must never occur during startup validation")

    monkeypatch.setattr(socket, "getaddrinfo", _boom)
    monkeypatch.setattr(socket, "gethostbyname", _boom)

    validate_startup_settings(_production_safe_settings())


# =========================================================================
# FRONTEND_URL (items 39-49)
# =========================================================================


def test_valid_production_https_url_accepted():
    validate_startup_settings(_production_safe_settings(FRONTEND_URL=_SAFE_PRODUCTION_URL))


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://app.firewatch.example.org",  # HTTP not HTTPS
        "",  # blank
        "https:///path-only",  # missing hostname
        "https://user:pass@app.firewatch.example.org",  # credential-bearing
        "https://localhost",  # localhost
        "https://127.0.0.1",  # IPv4 loopback
        "https://[::1]",  # IPv6 loopback
        "https://*.firewatch.example.org",  # wildcard hostname
        "https://app.firewatch.example.org#frag",  # fragment
    ],
)
def test_unsafe_frontend_url_is_rejected(bad_url):
    with pytest.raises(UnsafeStartupConfigurationError):
        validate_startup_settings(_production_safe_settings(FRONTEND_URL=bad_url))


def test_frontend_url_with_a_deployment_base_path_is_accepted():
    # Unlike FRONTEND_ORIGIN (root-only), no committed usage of
    # FRONTEND_URL requires a root-only path, so a legitimate deployment
    # base path remains allowed here.
    validate_startup_settings(
        _production_safe_settings(FRONTEND_URL="https://app.firewatch.example.org/deployment/base")
    )


def test_frontend_url_with_query_string_rejected():
    with pytest.raises(UnsafeStartupConfigurationError):
        validate_startup_settings(_production_safe_settings(FRONTEND_URL=_SAFE_PRODUCTION_URL + "?x=1"))


def test_frontend_url_rejection_never_leaks_the_raw_value():
    sentinel = "https://user:SECRET-PASSWORD@app.firewatch.example.org"
    with pytest.raises(UnsafeStartupConfigurationError) as excinfo:
        validate_startup_settings(_production_safe_settings(FRONTEND_URL=sentinel))
    message = str(excinfo.value)
    assert "SECRET-PASSWORD" not in message
    assert sentinel not in message


# =========================================================================
# get_settings() integration (items 50-60)
# =========================================================================


def test_get_settings_calls_validate_startup_settings(monkeypatch):
    calls = []
    original = config.validate_startup_settings

    def _spy(settings):
        calls.append(settings)
        return original(settings)

    monkeypatch.setattr(config, "validate_startup_settings", _spy)
    fake_settings = Settings(_env_file=None)
    _install_fake_settings_constructor(monkeypatch, fake_settings)

    result = config.get_settings()

    assert len(calls) == 1
    assert result is fake_settings


def test_valid_synthetic_settings_is_returned(monkeypatch):
    fake_settings = Settings(_env_file=None)
    _install_fake_settings_constructor(monkeypatch, fake_settings)

    assert config.get_settings() is fake_settings


def test_valid_settings_is_cached_and_repeated_call_returns_identical_object(monkeypatch):
    fake_settings = Settings(_env_file=None)
    _install_fake_settings_constructor(monkeypatch, fake_settings)

    first = config.get_settings()
    second = config.get_settings()

    assert first is second is fake_settings
    assert config.get_settings.cache_info().currsize == 1


def test_invalid_settings_raises_unsafe_startup_configuration_error(monkeypatch):
    def _fake_constructor():
        return _production_safe_settings(APP_DEBUG=True)

    monkeypatch.setattr(config, "Settings", _fake_constructor)

    with pytest.raises(UnsafeStartupConfigurationError):
        config.get_settings()


def test_invalid_settings_is_not_cached_and_retry_reruns_construction(monkeypatch):
    construction_calls = []

    def _fake_constructor():
        construction_calls.append(True)
        return _production_safe_settings(APP_DEBUG=True)

    monkeypatch.setattr(config, "Settings", _fake_constructor)

    with pytest.raises(UnsafeStartupConfigurationError):
        config.get_settings()
    assert config.get_settings.cache_info().currsize == 0
    assert len(construction_calls) == 1

    with pytest.raises(UnsafeStartupConfigurationError):
        config.get_settings()
    assert len(construction_calls) == 2


def test_get_settings_does_not_swallow_the_startup_error(monkeypatch):
    def _fake_constructor():
        return _production_safe_settings(AUTH_COOKIE_SECURE=False)

    monkeypatch.setattr(config, "Settings", _fake_constructor)

    with pytest.raises(UnsafeStartupConfigurationError):
        config.get_settings()


def test_get_settings_public_signature_and_cache_wrapper_unchanged():
    assert list(inspect.signature(get_settings).parameters) == []
    assert hasattr(get_settings, "cache_clear")
    assert hasattr(get_settings, "cache_info")


# =========================================================================
# Application startup boundary (items 61-66)
# =========================================================================


def test_main_module_still_obtains_settings_before_fastapi_construction():
    source = MAIN_MODULE_PATH.read_text(encoding="utf-8")
    settings_index = source.index("get_settings()")
    fastapi_index = source.index("FastAPI(")
    assert settings_index < fastapi_index


def test_unsafe_get_settings_failure_prevents_fastapi_construction(monkeypatch):
    def _raise_unsafe():
        raise UnsafeStartupConfigurationError("synthetic startup failure for test")

    monkeypatch.setattr(config, "get_settings", _raise_unsafe)

    original_main_module = sys.modules.pop("app.main", None)
    try:
        with pytest.raises(UnsafeStartupConfigurationError):
            importlib.import_module("app.main")
    finally:
        sys.modules.pop("app.main", None)
        if original_main_module is not None:
            sys.modules["app.main"] = original_main_module


def test_no_database_or_network_access_during_validation(monkeypatch):
    def _boom(*args, **kwargs):
        raise AssertionError("no database or network call may occur during startup validation")

    monkeypatch.setattr(socket, "socket", _boom)

    validate_startup_settings(_production_safe_settings())
    validate_startup_settings(Settings(_env_file=None))


def test_no_secret_or_complete_url_appears_in_any_raised_message():
    checks = [
        _production_safe_settings(APP_DEBUG=True),
        _production_safe_settings(AUTH_COOKIE_SECURE=False),
        _production_safe_settings(FRONTEND_ORIGIN="https://user:hunter2@app.firewatch.example.org"),
        _production_safe_settings(FRONTEND_URL="https://user:hunter2@app.firewatch.example.org"),
    ]
    for settings in checks:
        with pytest.raises(UnsafeStartupConfigurationError) as excinfo:
            validate_startup_settings(settings)
        assert "hunter2" not in str(excinfo.value)


# =========================================================================
# Scope (items 67-74)
# =========================================================================


def test_ai_inference_enabled_still_defaults_to_false():
    assert Settings(_env_file=None).AI_INFERENCE_ENABLED is False


def test_no_production_release_json_exists():
    import app.ai.model_release as model_release

    real_release_root = model_release.MODEL_RELEASES_ROOT
    if real_release_root.exists():
        assert list(real_release_root.glob("*.json")) == []


def test_validate_startup_settings_never_mutates_the_settings_object():
    settings = _production_safe_settings()
    before = settings.model_dump()
    try:
        validate_startup_settings(_production_safe_settings(APP_DEBUG=True))
    except UnsafeStartupConfigurationError:
        pass
    validate_startup_settings(settings)
    assert settings.model_dump() == before
