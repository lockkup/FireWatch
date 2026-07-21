import inspect
import re
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.core import security

# ---- Pure-function/unit tests only: no I/O, no database, no network
# access anywhere in this file.

_HEX_64_PATTERN = re.compile(r"^[0-9a-f]{64}$")


# ---- password hashing -----------------------------------------------------


def test_password_hash_and_verify_round_trip():
    password = "correct-horse-battery-staple-12"
    hashed = security.hash_password(password)

    is_valid, rehash = security.verify_password(password, hashed)

    assert is_valid is True
    assert rehash is None


def test_wrong_password_is_rejected():
    hashed = security.hash_password("correct-horse-battery-staple-12")

    is_valid, _rehash = security.verify_password("wrong-password", hashed)

    assert is_valid is False


def test_stored_hash_never_contains_the_plaintext_password():
    password = "correct-horse-battery-staple-12"
    hashed = security.hash_password(password)

    assert password not in hashed


def test_password_hash_uses_argon2():
    hashed = security.hash_password("correct-horse-battery-staple-12")

    assert hashed.startswith("$argon2")


def test_password_hash_uses_recommended_password_hash_instance():
    # PasswordHash.recommended() is used, not a hand-picked hasher list.
    source = inspect.getsource(security)
    assert "PasswordHash.recommended()" in source


def test_dummy_password_verification_runs_without_error():
    # Used for a nonexistent-username login attempt so its timing
    # resembles a real, wrong-password attempt.
    security.perform_dummy_password_verification()


def test_no_passlib_or_bcrypt_or_jwt_import_in_security_module():
    source_path = Path(security.__file__)
    source = source_path.read_text(encoding="utf-8")

    assert "passlib" not in source
    assert "import bcrypt" not in source
    assert "jwt" not in source.lower()


def test_no_passlib_installed_dependency_is_imported_anywhere_in_core_security():
    import sys

    assert "passlib" not in sys.modules


# ---- token generation and hashing ------------------------------------------


def test_generated_token_has_sufficient_entropy_and_is_url_safe():
    token = security.generate_opaque_token()

    assert len(token) >= 32
    assert re.match(r"^[A-Za-z0-9_-]+$", token)


def test_generated_tokens_are_unique():
    tokens = {security.generate_opaque_token() for _ in range(50)}

    assert len(tokens) == 50


def test_token_hash_is_64_character_lowercase_hex_digest():
    token = security.generate_opaque_token()
    digest = security.hash_token(token)

    assert _HEX_64_PATTERN.match(digest)


def test_different_tokens_produce_different_hashes():
    first = security.hash_token(security.generate_opaque_token())
    second = security.hash_token(security.generate_opaque_token())

    assert first != second


def test_hash_token_is_deterministic():
    token = security.generate_opaque_token()

    assert security.hash_token(token) == security.hash_token(token)


def test_raw_token_is_not_recoverable_from_its_hash():
    token = security.generate_opaque_token()
    digest = security.hash_token(token)

    assert token not in digest


# ---- constant-time comparison ----------------------------------------------


def test_constant_time_equals_matches_identical_strings():
    assert security.constant_time_equals("abc123", "abc123") is True


def test_constant_time_equals_rejects_different_strings():
    assert security.constant_time_equals("abc123", "abc124") is False


# ---- username normalization ------------------------------------------------


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("Officer.Somchai", "officer.somchai"),
        ("  officer.somchai  ", "officer.somchai"),
        ("OFFICER.SOMCHAI", "officer.somchai"),
        ("officer.somchai", "officer.somchai"),
    ],
)
def test_normalize_username_is_consistent(raw, expected):
    assert security.normalize_username(raw) == expected


# ---- time handling ----------------------------------------------------------


def test_now_naive_utc_has_no_tzinfo():
    value = security.now_naive_utc()

    assert value.tzinfo is None


def test_now_naive_utc_matches_real_utc_time_closely():
    before = datetime.now(timezone.utc).replace(tzinfo=None)
    value = security.now_naive_utc()
    after = datetime.now(timezone.utc).replace(tzinfo=None)

    assert before <= value <= after


# ---- truncation ---------------------------------------------------------------


def test_truncate_safely_bounds_a_long_value():
    result = security.truncate_safely("x" * 500, 255)

    assert len(result) == 255


def test_truncate_safely_passes_through_none():
    assert security.truncate_safely(None, 255) is None


def test_truncate_safely_leaves_a_short_value_unchanged():
    assert security.truncate_safely("short", 255) == "short"


# ---- CSRF validation -------------------------------------------------------


def test_validate_csrf_accepts_matching_cookie_header_and_hash():
    raw_token = security.generate_opaque_token()
    expected_hash = security.hash_token(raw_token)

    security.validate_csrf(
        cookie_value=raw_token, header_value=raw_token, expected_hash=expected_hash
    )  # must not raise


def test_validate_csrf_rejects_missing_cookie():
    raw_token = security.generate_opaque_token()

    with pytest.raises(security.CsrfValidationError):
        security.validate_csrf(
            cookie_value=None, header_value=raw_token, expected_hash=security.hash_token(raw_token)
        )


def test_validate_csrf_rejects_missing_header():
    raw_token = security.generate_opaque_token()

    with pytest.raises(security.CsrfValidationError):
        security.validate_csrf(
            cookie_value=raw_token, header_value=None, expected_hash=security.hash_token(raw_token)
        )


def test_validate_csrf_rejects_mismatched_cookie_and_header():
    cookie_token = security.generate_opaque_token()
    header_token = security.generate_opaque_token()

    with pytest.raises(security.CsrfValidationError):
        security.validate_csrf(
            cookie_value=cookie_token,
            header_value=header_token,
            expected_hash=security.hash_token(cookie_token),
        )


def test_validate_csrf_rejects_hash_mismatch_against_stored_session():
    raw_token = security.generate_opaque_token()
    unrelated_hash = security.hash_token(security.generate_opaque_token())

    with pytest.raises(security.CsrfValidationError):
        security.validate_csrf(
            cookie_value=raw_token, header_value=raw_token, expected_hash=unrelated_hash
        )


def test_csrf_error_message_is_generic():
    assert "csrf" in security.GENERIC_CSRF_FAILURE_MESSAGE.lower()
    # Must not describe *which* check failed.
    assert "cookie" not in security.GENERIC_CSRF_FAILURE_MESSAGE.lower()
    assert "header" not in security.GENERIC_CSRF_FAILURE_MESSAGE.lower()


# ---- cookie configuration helpers -------------------------------------------


def test_session_cookie_kwargs_are_httponly_and_use_configured_values():
    from app.core.config import Settings

    settings = Settings(
        AUTH_SESSION_COOKIE_NAME="firewatch_session",
        AUTH_COOKIE_SECURE=True,
        AUTH_COOKIE_SAMESITE="strict",
    )

    kwargs = security.session_cookie_kwargs(settings, max_age_seconds=43200)

    assert kwargs["key"] == "firewatch_session"
    assert kwargs["httponly"] is True
    assert kwargs["secure"] is True
    assert kwargs["samesite"] == "strict"
    assert kwargs["path"] == "/"
    assert kwargs["max_age"] == 43200


def test_csrf_cookie_kwargs_are_not_httponly_so_javascript_can_read_them():
    from app.core.config import Settings

    settings = Settings(AUTH_CSRF_COOKIE_NAME="firewatch_csrf")

    kwargs = security.csrf_cookie_kwargs(settings, max_age_seconds=43200)

    assert kwargs["key"] == "firewatch_csrf"
    assert kwargs["httponly"] is False


# ---- secret hygiene ----------------------------------------------------------


def test_generic_auth_failure_message_does_not_reveal_account_state():
    message = security.GENERIC_AUTH_FAILURE_MESSAGE.lower()

    for forbidden in ("locked", "inactive", "disabled", "not found", "does not exist"):
        assert forbidden not in message
