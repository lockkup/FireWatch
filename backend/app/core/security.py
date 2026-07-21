import hashlib
import hmac
import secrets
from datetime import datetime, timezone

from pwdlib import PasswordHash

from app.core.config import Settings

# ---- exceptions -------------------------------------------------------
#
# Every message here is deliberately generic. None of them ever reveal
# whether a username exists, which specific check failed, or any raw
# database-driver text -- see auth_service.py, which never passes a raw
# driver exception's text into any message constructed here.


class AuthenticationError(Exception):
    """Generic authentication failure. Used for every rejection case
    (nonexistent username, wrong password, inactive account, locked
    account, missing/unknown/expired/revoked session) -- callers must
    never vary the message or status code based on which case occurred."""


class CsrfValidationError(Exception):
    """Raised when CSRF cookie/header validation fails for a
    state-changing authenticated request."""


class AuthPersistenceError(Exception):
    """Raised for an unexpected database failure during an authentication
    operation. Never carries the original driver exception's raw text --
    only a generic, safe description. The original exception remains
    available via __cause__ for internal diagnostics only, never for
    display to a caller."""


GENERIC_AUTH_FAILURE_MESSAGE = "Invalid username or password."
GENERIC_CSRF_FAILURE_MESSAGE = "CSRF validation failed."
GENERIC_ROLE_FAILURE_MESSAGE = "You do not have permission to perform this action."

# ---- password hashing ---------------------------------------------------

_password_hasher = PasswordHash.recommended()

# A fixed, non-secret dummy password/hash pair computed once at import
# time. Verifying against it when a login's username doesn't exist makes
# a nonexistent-username attempt take approximately the same time as a
# real-username-wrong-password attempt, reducing (not eliminating)
# username enumeration via response-timing differences.
_DUMMY_PASSWORD = "dummy-password-used-only-for-timing-never-a-real-account"
_DUMMY_PASSWORD_HASH = _password_hasher.hash(_DUMMY_PASSWORD)


def hash_password(password: str) -> str:
    return _password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> tuple[bool, str | None]:
    """Returns (is_valid, new_hash_if_rehash_needed). new_hash is None
    unless pwdlib determines the stored hash should be upgraded (e.g. its
    parameters no longer match PasswordHash.recommended())."""
    return _password_hasher.verify_and_update(password, password_hash)


def perform_dummy_password_verification() -> None:
    """See _DUMMY_PASSWORD_HASH above -- call this in place of
    verify_password() when no matching user account was found."""
    _password_hasher.verify(_DUMMY_PASSWORD, _DUMMY_PASSWORD_HASH)


# ---- username normalization ----------------------------------------------


def normalize_username(username: str) -> str:
    """Consistent normalization applied both at account creation and at
    every login lookup, so the same human-intended username always
    resolves to the same stored value."""
    return username.strip().lower()


# ---- time handling --------------------------------------------------------


def now_naive_utc() -> datetime:
    """Matches the existing app-wide convention (see
    app/services/hotspot_import_service.py) of storing naive UTC
    datetimes -- the DateTime columns here have no timezone type."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ---- opaque token generation and hashing ---------------------------------

_TOKEN_ENTROPY_BYTES = 32  # 256 bits


def generate_opaque_token() -> str:
    """A cryptographically secure, URL-safe random token with 256 bits of
    entropy. Used for both session and CSRF tokens. Never persisted in
    this raw form -- only hash_token()'s output is ever stored."""
    return secrets.token_urlsafe(_TOKEN_ENTROPY_BYTES)


def hash_token(raw_token: str) -> str:
    """A SHA-256 hex digest (64 lowercase hex characters) of a raw opaque
    token. A session/CSRF token is already a high-entropy random value
    (unlike a human password), so a fast cryptographic hash is
    appropriate here -- slow password hashing would be unnecessary."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def constant_time_equals(a: str, b: str) -> bool:
    """Timing-safe string comparison for anything security-sensitive
    (CSRF token/header matching, token-hash matching)."""
    return hmac.compare_digest(a, b)


def truncate_safely(value: str | None, max_length: int) -> str | None:
    """Bounds a value (e.g. a User-Agent header) to a column's maximum
    length before it is ever persisted."""
    if value is None:
        return None
    return value[:max_length]


# ---- CSRF validation --------------------------------------------------------


def validate_csrf(*, cookie_value: str | None, header_value: str | None, expected_hash: str) -> None:
    """Validates the double-submit CSRF cookie/header pair against the
    hash stored for the current session. Raises CsrfValidationError on any
    missing value or mismatch -- never returns a partial/best-effort
    result."""
    if not cookie_value or not header_value:
        raise CsrfValidationError(GENERIC_CSRF_FAILURE_MESSAGE)
    if not constant_time_equals(cookie_value, header_value):
        raise CsrfValidationError(GENERIC_CSRF_FAILURE_MESSAGE)
    if not constant_time_equals(hash_token(cookie_value), expected_hash):
        raise CsrfValidationError(GENERIC_CSRF_FAILURE_MESSAGE)


# ---- cookie configuration helpers ------------------------------------------


def session_cookie_kwargs(settings: Settings, *, max_age_seconds: int) -> dict:
    return dict(
        key=settings.AUTH_SESSION_COOKIE_NAME,
        httponly=True,
        secure=settings.AUTH_COOKIE_SECURE,
        samesite=settings.AUTH_COOKIE_SAMESITE,
        path="/",
        max_age=max_age_seconds,
    )


def csrf_cookie_kwargs(settings: Settings, *, max_age_seconds: int) -> dict:
    # httponly=False is deliberate: a future frontend (Phase 2.10) must be
    # able to read this cookie's value in JavaScript to echo it back as
    # the X-CSRF-Token header on state-changing requests.
    return dict(
        key=settings.AUTH_CSRF_COOKIE_NAME,
        httponly=False,
        secure=settings.AUTH_COOKIE_SECURE,
        samesite=settings.AUTH_COOKIE_SAMESITE,
        path="/",
        max_age=max_age_seconds,
    )


def session_cookie_delete_kwargs(settings: Settings) -> dict:
    """Attributes for Response.delete_cookie() matching the session
    cookie's set_cookie() attributes exactly (name, path, secure,
    samesite, httponly) -- Response.delete_cookie() takes no max_age/value
    arguments, so this is a distinct helper rather than reusing
    session_cookie_kwargs()'s dict directly. Kept consistent with how the
    cookie was set so logout reliably clears it under any
    AUTH_COOKIE_SECURE/AUTH_COOKIE_SAMESITE configuration, not just the
    development defaults."""
    return dict(
        key=settings.AUTH_SESSION_COOKIE_NAME,
        path="/",
        secure=settings.AUTH_COOKIE_SECURE,
        samesite=settings.AUTH_COOKIE_SAMESITE,
        httponly=True,
    )


def csrf_cookie_delete_kwargs(settings: Settings) -> dict:
    """Attributes for Response.delete_cookie() matching the CSRF cookie's
    set_cookie() attributes exactly. See session_cookie_delete_kwargs()."""
    return dict(
        key=settings.AUTH_CSRF_COOKIE_NAME,
        path="/",
        secure=settings.AUTH_COOKIE_SECURE,
        samesite=settings.AUTH_COOKIE_SAMESITE,
        httponly=False,
    )
