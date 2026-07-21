import pytest

from app.core.config import Settings
from app.core.constants import REQUIRED_DATABASE_NAME
from app.core.database import (
    UnsafeDatabaseTargetError,
    assert_firewatch_database,
    get_engine,
)

VALID_URL = "mysql+pymysql://firewatch_app:super-secret-pw@127.0.0.1:3306/firewatch_db"


def _settings(database_name: str, database_url: str) -> Settings:
    return Settings(DATABASE_NAME=database_name, DATABASE_URL=database_url)


def test_accepts_valid_database_name_and_url():
    settings = _settings(REQUIRED_DATABASE_NAME, VALID_URL)

    assert_firewatch_database(settings)  # must not raise


def test_rejects_incorrect_database_name():
    settings = _settings("guts_ess_db", VALID_URL)

    with pytest.raises(UnsafeDatabaseTargetError) as excinfo:
        assert_firewatch_database(settings)

    message = str(excinfo.value)
    assert "guts_ess_db" in message
    assert REQUIRED_DATABASE_NAME in message
    assert "super-secret-pw" not in message


def test_rejects_incorrect_database_name_in_url():
    settings = _settings(
        REQUIRED_DATABASE_NAME,
        "mysql+pymysql://firewatch_app:super-secret-pw@127.0.0.1:3306/other_db",
    )

    with pytest.raises(UnsafeDatabaseTargetError) as excinfo:
        assert_firewatch_database(settings)

    message = str(excinfo.value)
    assert "other_db" in message
    assert "super-secret-pw" not in message


def test_rejects_mismatch_between_database_name_and_url():
    settings = _settings(
        REQUIRED_DATABASE_NAME,
        "mysql+pymysql://firewatch_app:super-secret-pw@127.0.0.1:3306/guts_ess_db",
    )

    with pytest.raises(UnsafeDatabaseTargetError) as excinfo:
        assert_firewatch_database(settings)

    message = str(excinfo.value)
    assert REQUIRED_DATABASE_NAME in message
    assert "guts_ess_db" in message
    assert "super-secret-pw" not in message


def test_rejects_missing_database_url():
    settings = _settings(REQUIRED_DATABASE_NAME, "")

    with pytest.raises(UnsafeDatabaseTargetError) as excinfo:
        assert_firewatch_database(settings)

    assert "DATABASE_URL is missing" in str(excinfo.value)


def test_rejects_malformed_database_url():
    settings = _settings(REQUIRED_DATABASE_NAME, "not-a-valid-url")

    with pytest.raises(UnsafeDatabaseTargetError) as excinfo:
        assert_firewatch_database(settings)

    message = str(excinfo.value)
    assert "malformed" in message
    assert "not-a-valid-url" not in message


def test_rejects_database_url_without_a_database_name():
    settings = _settings(
        REQUIRED_DATABASE_NAME,
        "mysql+pymysql://firewatch_app:super-secret-pw@127.0.0.1:3306",
    )

    with pytest.raises(UnsafeDatabaseTargetError) as excinfo:
        assert_firewatch_database(settings)

    assert "does not specify a database name" in str(excinfo.value)


def test_get_engine_rejects_unsafe_target_before_engine_creation():
    settings = _settings("guts_ess_db", VALID_URL)

    with pytest.raises(UnsafeDatabaseTargetError):
        get_engine(settings)
