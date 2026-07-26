import pytest
from pydantic import ValidationError

from app.core.config import Settings

# ---- Settings/config parsing tests only: no I/O, no network access, no
# real backend/.env read (each Settings() call below either passes
# explicit values or relies on hermetic _env_file=None + a cleared
# process environment), matching tests/test_firms_config.py's own
# established convention.


def _clear_risk_evaluation_env(monkeypatch):
    for name in ("RISK_EVALUATION_INTERVAL_MINUTES", "RISK_EVALUATION_BATCH_SIZE"):
        monkeypatch.delenv(name, raising=False)


def test_settings_have_risk_evaluation_defaults(monkeypatch):
    _clear_risk_evaluation_env(monkeypatch)
    settings = Settings(_env_file=None)
    assert settings.RISK_EVALUATION_INTERVAL_MINUTES == 60
    assert settings.RISK_EVALUATION_BATCH_SIZE == 200


def test_risk_evaluation_interval_minutes_overridable():
    settings = Settings(RISK_EVALUATION_INTERVAL_MINUTES=15)
    assert settings.RISK_EVALUATION_INTERVAL_MINUTES == 15


def test_risk_evaluation_interval_minutes_zero_rejected():
    with pytest.raises(ValidationError):
        Settings(RISK_EVALUATION_INTERVAL_MINUTES=0)


def test_risk_evaluation_interval_minutes_negative_rejected():
    with pytest.raises(ValidationError):
        Settings(RISK_EVALUATION_INTERVAL_MINUTES=-5)


def test_risk_evaluation_batch_size_overridable():
    settings = Settings(RISK_EVALUATION_BATCH_SIZE=50)
    assert settings.RISK_EVALUATION_BATCH_SIZE == 50


def test_risk_evaluation_batch_size_zero_rejected():
    with pytest.raises(ValidationError):
        Settings(RISK_EVALUATION_BATCH_SIZE=0)


def test_risk_evaluation_batch_size_negative_rejected():
    with pytest.raises(ValidationError):
        Settings(RISK_EVALUATION_BATCH_SIZE=-1)


def test_risk_evaluation_interval_deliberately_separate_from_hotspot_fetch_interval():
    settings = Settings(RISK_EVALUATION_INTERVAL_MINUTES=15, HOTSPOT_FETCH_INTERVAL_MINUTES=30)
    assert settings.RISK_EVALUATION_INTERVAL_MINUTES == 15
    assert settings.HOTSPOT_FETCH_INTERVAL_MINUTES == 30
