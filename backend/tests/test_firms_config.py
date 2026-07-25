import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.integrations.firms.client import SUPPORTED_FIRMS_SOURCES, parse_firms_sources

# ---- Settings/config parsing tests only: no I/O, no network access, and
# construction of Settings() here never requires a real FIRMS_MAP_KEY (see
# test_firms_client.test_map_key_is_required_only_at_request_time for the
# request-time requirement itself).


def _clear_firms_env(monkeypatch):
    for name in (
        "FIRMS_MAP_KEY",
        "FIRMS_API_BASE_URL",
        "FIRMS_SOURCES",
        "FIRMS_DAY_RANGE",
        "FIRMS_TIMEOUT_SECONDS",
    ):
        monkeypatch.delenv(name, raising=False)


def test_settings_have_firms_defaults_without_a_real_key(monkeypatch):
    # Hermetic: never load backend/.env and never inherit FIRMS_* from the
    # process environment, so this test's outcome cannot depend on (or leak)
    # whatever a developer happens to have configured locally.
    _clear_firms_env(monkeypatch)
    settings = Settings(_env_file=None)

    if settings.FIRMS_MAP_KEY != "":
        pytest.fail("FIRMS_MAP_KEY default was not empty", pytrace=False)
    assert settings.FIRMS_API_BASE_URL
    assert settings.FIRMS_SOURCES
    assert settings.FIRMS_DAY_RANGE == 1
    assert settings.FIRMS_TIMEOUT_SECONDS > 0


def test_default_enabled_sources_are_the_two_noaa_satellites():
    settings = Settings()

    enabled = parse_firms_sources(settings.FIRMS_SOURCES)

    assert enabled == ("VIIRS_NOAA20_NRT", "VIIRS_NOAA21_NRT")


def test_snpp_is_supported_but_not_enabled_by_default():
    settings = Settings()
    enabled = parse_firms_sources(settings.FIRMS_SOURCES)

    assert "VIIRS_SNPP_NRT" in SUPPORTED_FIRMS_SOURCES
    assert "VIIRS_SNPP_NRT" not in enabled


def test_firms_sources_is_configurable_via_environment_style_string():
    settings = Settings(FIRMS_SOURCES="VIIRS_SNPP_NRT,VIIRS_NOAA20_NRT")

    enabled = parse_firms_sources(settings.FIRMS_SOURCES)

    assert enabled == ("VIIRS_SNPP_NRT", "VIIRS_NOAA20_NRT")


def test_parse_firms_sources_trims_whitespace_and_drops_empties():
    assert parse_firms_sources(" VIIRS_NOAA20_NRT ,  VIIRS_NOAA21_NRT ,,") == (
        "VIIRS_NOAA20_NRT",
        "VIIRS_NOAA21_NRT",
    )


def test_parse_firms_sources_handles_single_source():
    assert parse_firms_sources("VIIRS_SNPP_NRT") == ("VIIRS_SNPP_NRT",)


def test_parse_firms_sources_handles_empty_string():
    assert parse_firms_sources("") == ()


def test_firms_map_key_is_never_the_default_settings_repr_leak(monkeypatch):
    # Uses a fictional in-process sentinel -- never the developer's real
    # .env value -- to prove Settings' repr does not echo FIRMS_MAP_KEY.
    # On failure this must never print the rendered Settings object or the
    # sentinel itself, to keep the habit safe even when a real key is set.
    _clear_firms_env(monkeypatch)
    sentinel = "FIREWATCH-TEST-SENTINEL-DO-NOT-LEAK-0xDEADBEEF"

    settings = Settings(_env_file=None, FIRMS_MAP_KEY=sentinel)

    if sentinel in repr(settings):
        pytest.fail("Settings repr leaked FIRMS_MAP_KEY", pytrace=False)


# ---- HOTSPOT_FETCH_INTERVAL_MINUTES (Phase 2.8A) ---------------------------


def test_hotspot_fetch_interval_minutes_has_a_positive_default():
    settings = Settings()
    assert settings.HOTSPOT_FETCH_INTERVAL_MINUTES == 30


def test_hotspot_fetch_interval_minutes_is_configurable():
    settings = Settings(HOTSPOT_FETCH_INTERVAL_MINUTES=15)
    assert settings.HOTSPOT_FETCH_INTERVAL_MINUTES == 15


def test_hotspot_fetch_interval_minutes_rejects_zero():
    with pytest.raises(ValidationError):
        Settings(HOTSPOT_FETCH_INTERVAL_MINUTES=0)


def test_hotspot_fetch_interval_minutes_rejects_negative():
    with pytest.raises(ValidationError):
        Settings(HOTSPOT_FETCH_INTERVAL_MINUTES=-5)
