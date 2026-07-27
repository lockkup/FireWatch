import pytest
from pydantic import ValidationError

from app.core.config import Settings

# ---- Settings/config parsing tests only: no I/O, no network access, no
# real backend/.env read (each Settings() call below either passes
# explicit values or relies on hermetic _env_file=None + a cleared
# process environment), matching tests/test_risk_evaluation_config.py's
# own established convention.


def _clear_alert_generation_env(monkeypatch):
    for name in ("ALERT_GENERATION_INTERVAL_MINUTES", "ALERT_GENERATION_BATCH_SIZE"):
        monkeypatch.delenv(name, raising=False)


def test_settings_have_alert_generation_defaults(monkeypatch):
    _clear_alert_generation_env(monkeypatch)
    settings = Settings(_env_file=None)
    assert settings.ALERT_GENERATION_INTERVAL_MINUTES == 60
    assert settings.ALERT_GENERATION_BATCH_SIZE == 200


def test_alert_generation_interval_minutes_overridable():
    settings = Settings(ALERT_GENERATION_INTERVAL_MINUTES=15)
    assert settings.ALERT_GENERATION_INTERVAL_MINUTES == 15


def test_alert_generation_interval_minutes_zero_rejected():
    with pytest.raises(ValidationError):
        Settings(ALERT_GENERATION_INTERVAL_MINUTES=0)


def test_alert_generation_interval_minutes_negative_rejected():
    with pytest.raises(ValidationError):
        Settings(ALERT_GENERATION_INTERVAL_MINUTES=-5)


def test_alert_generation_batch_size_overridable():
    settings = Settings(ALERT_GENERATION_BATCH_SIZE=50)
    assert settings.ALERT_GENERATION_BATCH_SIZE == 50


def test_alert_generation_batch_size_zero_rejected():
    with pytest.raises(ValidationError):
        Settings(ALERT_GENERATION_BATCH_SIZE=0)


def test_alert_generation_batch_size_negative_rejected():
    with pytest.raises(ValidationError):
        Settings(ALERT_GENERATION_BATCH_SIZE=-1)


def test_alert_generation_interval_deliberately_separate_from_risk_evaluation_interval():
    settings = Settings(ALERT_GENERATION_INTERVAL_MINUTES=15, RISK_EVALUATION_INTERVAL_MINUTES=45)
    assert settings.ALERT_GENERATION_INTERVAL_MINUTES == 15
    assert settings.RISK_EVALUATION_INTERVAL_MINUTES == 45
