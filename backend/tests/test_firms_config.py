import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.integrations.firms.client import SUPPORTED_FIRMS_SOURCES, parse_firms_sources

# ---- Settings/config parsing tests only: no I/O, no network access, and
# construction of Settings() here never requires a real FIRMS_MAP_KEY (see
# test_firms_client.test_map_key_is_required_only_at_request_time for the
# request-time requirement itself).


def test_settings_have_firms_defaults_without_a_real_key():
    settings = Settings()

    assert settings.FIRMS_MAP_KEY == ""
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


def test_firms_map_key_is_never_the_default_settings_repr_leak():
    # Sanity check that the default (no real key configured) is exactly
    # the empty string, not some placeholder that looks like a real key.
    settings = Settings()
    assert settings.FIRMS_MAP_KEY == ""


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
