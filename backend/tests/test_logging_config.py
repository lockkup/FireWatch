import importlib
import logging
import sys

from app.core.logging_config import configure_logging

# ---- Logging-policy tests only: no I/O, no database, no network access
# anywhere in this file.


def _reset_httpx_logger_levels() -> None:
    logging.getLogger("httpx").setLevel(logging.NOTSET)
    logging.getLogger("httpcore").setLevel(logging.NOTSET)


def test_importing_firms_client_does_not_alter_httpx_or_httpcore_levels():
    # The FIRMS client used to raise these loggers' thresholds as an
    # import-time side effect. That was removed -- importing (or
    # reimporting) app.integrations.firms.client must never, by itself,
    # change shared httpx/httpcore logger configuration.
    _reset_httpx_logger_levels()

    module_name = "app.integrations.firms.client"
    sys.modules.pop(module_name, None)
    importlib.import_module(module_name)

    assert logging.getLogger("httpx").level == logging.NOTSET
    assert logging.getLogger("httpcore").level == logging.NOTSET


def test_importing_firms_package_does_not_alter_httpx_or_httpcore_levels():
    _reset_httpx_logger_levels()

    for module_name in ("app.integrations.firms", "app.integrations.firms.client"):
        sys.modules.pop(module_name, None)
    importlib.import_module("app.integrations.firms")

    assert logging.getLogger("httpx").level == logging.NOTSET
    assert logging.getLogger("httpcore").level == logging.NOTSET


def test_configure_logging_applies_documented_app_wide_levels():
    _reset_httpx_logger_levels()

    configure_logging()

    assert logging.getLogger("httpx").level == logging.WARNING
    assert logging.getLogger("httpcore").level == logging.WARNING


def test_configure_logging_does_not_suppress_warning_and_error_logs(caplog):
    # Only per-request INFO/DEBUG noise is meant to be silenced -- WARNING
    # and above from httpx/httpcore (e.g. a real connection problem) must
    # still be visible after configure_logging() is applied.
    configure_logging()

    with caplog.at_level(logging.WARNING):
        logging.getLogger("httpx").warning("simulated connection warning")
        logging.getLogger("httpcore").error("simulated connection error")

    assert "simulated connection warning" in caplog.text
    assert "simulated connection error" in caplog.text


def test_configure_logging_still_suppresses_httpx_info_request_logs(caplog):
    configure_logging()

    with caplog.at_level(logging.DEBUG):
        logging.getLogger("httpx").info("HTTP Request: GET https://example.test/secret-key/x")

    assert "secret-key" not in caplog.text
