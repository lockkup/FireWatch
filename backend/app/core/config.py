import ipaddress
import re
from functools import lru_cache
from urllib.parse import SplitResult, urlsplit

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# A cookie-name token per RFC 6265 excludes separators/whitespace; this is a
# deliberately narrower, easy-to-reason-about allowlist (alphanumeric,
# underscore, hyphen only) rather than implementing the full token grammar.
_SAFE_COOKIE_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")
_ALLOWED_SAMESITE_VALUES = ("lax", "strict", "none")

# Production startup safety gate (Phase 6.1B2 -- Production Startup
# Configuration Safety Gate). PRODUCTION_ENVIRONMENT is the one normalized
# APP_ENV value that triggers the production-only requirements enforced by
# validate_startup_settings() below -- every other allowed value preserves
# today's development/test flexibility unchanged.
PRODUCTION_ENVIRONMENT = "production"
_ALLOWED_APP_ENV_VALUES = ("development", "test", "testing", "staging", PRODUCTION_ENVIRONMENT)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    APP_NAME: str = "FireWatch"
    APP_ENV: str = "development"
    APP_DEBUG: bool = True
    APP_TIMEZONE: str = "Asia/Bangkok"

    @field_validator("APP_ENV")
    @classmethod
    def _normalize_app_env(cls, value: str) -> str:
        # Normalization only -- deliberately never raises here. Pydantic's
        # own ValidationError formatting always includes the raw
        # `input_value` regardless of this validator's own message text,
        # which would leak a rejected raw APP_ENV value (Phase 6.1B2
        # section F.4 forbids this). The blank/unknown-value rejection
        # itself happens only in validate_startup_settings() below, which
        # raises the fully-controlled UnsafeStartupConfigurationError
        # instead.
        return value.strip().lower()

    API_PREFIX: str = "/api"

    DATABASE_NAME: str = "firewatch_db"
    DATABASE_URL: str = ""

    FRONTEND_ORIGIN: str = "http://localhost:5174"
    FRONTEND_URL: str = "http://localhost:5174"

    MONITORING_PROVINCE: str = "น่าน"
    MONITORING_DISTRICT: str = "เฉลิมพระเกียรติ"

    # NASA FIRMS Area CSV provider (Phase 2.2). FIRMS_MAP_KEY must never be
    # a real key in this repository -- see app/integrations/firms/client.py,
    # which requires it only at request time, never at import time, and
    # never logs, returns, or includes it in any exception message.
    FIRMS_API_BASE_URL: str = "https://firms.modaps.eosdis.nasa.gov/api/area/csv"
    FIRMS_MAP_KEY: str = Field(default="", repr=False)
    FIRMS_SOURCES: str = "VIIRS_NOAA20_NRT,VIIRS_NOAA21_NRT"
    FIRMS_DAY_RANGE: int = 1
    FIRMS_TIMEOUT_SECONDS: float = 10.0

    # Automated ingestion scheduler (Phase 2.8A). Minutes between
    # long-running-loop cycles in app/workers/worker_runner.py -- no
    # bearing on FIRMS_DAY_RANGE (the lookback window per request) or
    # FIRMS_TIMEOUT_SECONDS (per-HTTP-request timeout), both unchanged.
    HOTSPOT_FETCH_INTERVAL_MINUTES: int = 30

    @field_validator("HOTSPOT_FETCH_INTERVAL_MINUTES")
    @classmethod
    def _validate_hotspot_fetch_interval_minutes(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("HOTSPOT_FETCH_INTERVAL_MINUTES must be positive")
        return value

    # Dedicated risk-evaluation worker (Phase 3B3 -- Risk Evaluation Worker
    # and Backfill). Deliberately separate from HOTSPOT_FETCH_INTERVAL_MINUTES
    # above -- this worker is never embedded in or scheduled alongside the
    # FIRMS ingestion worker. RISK_EVALUATION_BATCH_SIZE bounds both the
    # incremental and backfill keyset-pagination query size per round (see
    # app/repositories/risk_evaluation_candidate_repository.py).
    RISK_EVALUATION_INTERVAL_MINUTES: int = 60
    RISK_EVALUATION_BATCH_SIZE: int = 200

    @field_validator("RISK_EVALUATION_INTERVAL_MINUTES")
    @classmethod
    def _validate_risk_evaluation_interval_minutes(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("RISK_EVALUATION_INTERVAL_MINUTES must be positive")
        return value

    @field_validator("RISK_EVALUATION_BATCH_SIZE")
    @classmethod
    def _validate_risk_evaluation_batch_size(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("RISK_EVALUATION_BATCH_SIZE must be positive")
        return value

    # Dedicated alert-generation worker (Phase 3C -- Fire Alert Generation
    # and Persistence). Deliberately separate from
    # RISK_EVALUATION_INTERVAL_MINUTES/RISK_EVALUATION_BATCH_SIZE above --
    # this worker is never embedded in or scheduled alongside the
    # risk-evaluation worker (approved Phase 3C architecture decision 1).
    ALERT_GENERATION_INTERVAL_MINUTES: int = 60
    ALERT_GENERATION_BATCH_SIZE: int = 200

    @field_validator("ALERT_GENERATION_INTERVAL_MINUTES")
    @classmethod
    def _validate_alert_generation_interval_minutes(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("ALERT_GENERATION_INTERVAL_MINUTES must be positive")
        return value

    @field_validator("ALERT_GENERATION_BATCH_SIZE")
    @classmethod
    def _validate_alert_generation_batch_size(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("ALERT_GENERATION_BATCH_SIZE must be positive")
        return value

    # Authentication foundation (Phase 2.4a). No JWT signing key and no
    # session-signing secret here -- the session/CSRF tokens are opaque
    # random values, verified only by looking up their SHA-256 hash in the
    # database (see app/core/security.py), so there is no secret material
    # to configure for them.
    AUTH_SESSION_COOKIE_NAME: str = "firewatch_session"
    AUTH_CSRF_COOKIE_NAME: str = "firewatch_csrf"
    AUTH_SESSION_HOURS: int = 12
    AUTH_MAX_FAILED_ATTEMPTS: int = 5
    AUTH_LOCKOUT_MINUTES: int = 15
    AUTH_COOKIE_SECURE: bool = False
    AUTH_COOKIE_SAMESITE: str = "lax"

    @field_validator("AUTH_SESSION_HOURS")
    @classmethod
    def _validate_auth_session_hours(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("AUTH_SESSION_HOURS must be positive")
        return value

    @field_validator("AUTH_MAX_FAILED_ATTEMPTS")
    @classmethod
    def _validate_auth_max_failed_attempts(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("AUTH_MAX_FAILED_ATTEMPTS must be positive")
        return value

    @field_validator("AUTH_LOCKOUT_MINUTES")
    @classmethod
    def _validate_auth_lockout_minutes(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("AUTH_LOCKOUT_MINUTES must be positive")
        return value

    @field_validator("AUTH_COOKIE_SAMESITE")
    @classmethod
    def _validate_auth_cookie_samesite(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in _ALLOWED_SAMESITE_VALUES:
            raise ValueError(
                f"AUTH_COOKIE_SAMESITE must be one of {_ALLOWED_SAMESITE_VALUES}, "
                f"got {value!r}"
            )
        return normalized

    @field_validator("AUTH_SESSION_COOKIE_NAME", "AUTH_CSRF_COOKIE_NAME")
    @classmethod
    def _validate_cookie_name(cls, value: str) -> str:
        if not value or not _SAFE_COOKIE_NAME_PATTERN.match(value):
            raise ValueError(
                f"cookie name {value!r} must be nonblank and contain only "
                "letters, digits, underscore, or hyphen"
            )
        return value

    @model_validator(mode="after")
    def _validate_samesite_none_requires_secure(self) -> "Settings":
        if self.AUTH_COOKIE_SAMESITE == "none" and not self.AUTH_COOKIE_SECURE:
            raise ValueError(
                "AUTH_COOKIE_SAMESITE='none' requires AUTH_COOKIE_SECURE=true "
                "(browsers reject SameSite=None cookies that are not Secure)"
            )
        return self

    # Bounded, process-local login rate limiting (Phase 6.1B3 -- Bounded
    # Login Rate Limiting). An application-level defense layer only --
    # never a claim of cross-process, cross-server, reverse-proxy, or CDN
    # coordination (see app/core/login_rate_limiter.py). Defaults to
    # enabled; validate_startup_settings() below refuses to start in
    # production with this disabled, exactly like AUTH_COOKIE_SECURE.
    AUTH_LOGIN_RATE_LIMIT_ENABLED: bool = True
    AUTH_LOGIN_RATE_LIMIT_WINDOW_SECONDS: int = 60
    AUTH_LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS: int = 30
    AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS: int = 10
    AUTH_LOGIN_RATE_LIMIT_BLOCK_SECONDS: int = 300
    AUTH_LOGIN_RATE_LIMIT_MAX_ENTRIES: int = 10000

    @field_validator(
        "AUTH_LOGIN_RATE_LIMIT_WINDOW_SECONDS",
        "AUTH_LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS",
        "AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS",
        "AUTH_LOGIN_RATE_LIMIT_BLOCK_SECONDS",
        "AUTH_LOGIN_RATE_LIMIT_MAX_ENTRIES",
        mode="before",
    )
    @classmethod
    def _reject_bool_for_login_rate_limit_integer_fields(cls, value: object) -> object:
        # mode="before" runs on the raw input, ahead of Pydantic's own
        # int coercion -- bool is an int subclass, so an "after" check
        # alone would already see 1/0 and could never tell a real
        # integer apart from a passed-in True/False.
        if isinstance(value, bool):
            raise ValueError("this setting must be a plain integer, not a boolean")
        return value

    @field_validator("AUTH_LOGIN_RATE_LIMIT_WINDOW_SECONDS")
    @classmethod
    def _validate_login_rate_limit_window_seconds(cls, value: int) -> int:
        if not (1 <= value <= 3600):
            raise ValueError("AUTH_LOGIN_RATE_LIMIT_WINDOW_SECONDS must be between 1 and 3600")
        return value

    @field_validator("AUTH_LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS")
    @classmethod
    def _validate_login_rate_limit_ip_max_attempts(cls, value: int) -> int:
        if not (1 <= value <= 10000):
            raise ValueError("AUTH_LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS must be between 1 and 10000")
        return value

    @field_validator("AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS")
    @classmethod
    def _validate_login_rate_limit_username_max_attempts(cls, value: int) -> int:
        if not (1 <= value <= 10000):
            raise ValueError("AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS must be between 1 and 10000")
        return value

    @field_validator("AUTH_LOGIN_RATE_LIMIT_BLOCK_SECONDS")
    @classmethod
    def _validate_login_rate_limit_block_seconds(cls, value: int) -> int:
        if not (1 <= value <= 86400):
            raise ValueError("AUTH_LOGIN_RATE_LIMIT_BLOCK_SECONDS must be between 1 and 86400")
        return value

    @field_validator("AUTH_LOGIN_RATE_LIMIT_MAX_ENTRIES")
    @classmethod
    def _validate_login_rate_limit_max_entries(cls, value: int) -> int:
        if not (100 <= value <= 100000):
            raise ValueError("AUTH_LOGIN_RATE_LIMIT_MAX_ENTRIES must be between 100 and 100000")
        return value

    # Controlled AI activation (Phase 5.3B2A -- Controlled AI Activation
    # Configuration and Runtime Health). Disabled by default -- no real
    # FireWatch model version has been trained, approved, or released,
    # so the default Settings object must always leave inference
    # disabled. AI_ACTIVE_MODEL_VERSION is only whitespace-normalized
    # here; the actual ^[a-z0-9][a-z0-9._-]{0,63}$ contract
    # (app.ai.model_artifact.validate_model_version()) is deliberately
    # never duplicated in this module -- app.services.ai_runtime_service
    # is the only place that validates it, so config.py never imports
    # the model loader.
    AI_INFERENCE_ENABLED: bool = False
    AI_ACTIVE_MODEL_VERSION: str = ""

    @field_validator("AI_ACTIVE_MODEL_VERSION")
    @classmethod
    def _normalize_ai_active_model_version(cls, value: str) -> str:
        return value.strip()


class UnsafeStartupConfigurationError(RuntimeError):
    """Raised when a production-bound Settings object fails the startup
    safety gate (Phase 6.1B2 -- Production Startup Configuration Safety
    Gate). Never includes a secret, credential, cookie value, or a
    complete configured URL -- only the offending setting's field name
    and the required safety condition."""


def _is_loopback_or_unspecified_host(hostname: str) -> bool:
    """Pure string/IP-literal parsing only -- never a DNS lookup or
    network call. hostname is already lowercased by
    urllib.parse.SplitResult.hostname."""
    if hostname == "localhost" or hostname.endswith(".localhost"):
        return True
    try:
        parsed_ip = ipaddress.ip_address(hostname)
    except ValueError:
        return False
    return parsed_ip.is_loopback or parsed_ip.is_unspecified


def _parse_required_https_url(value: str, *, field_name: str) -> SplitResult:
    stripped = value.strip()
    if not stripped:
        raise UnsafeStartupConfigurationError(
            f"{field_name} must be a nonblank absolute HTTPS URL when APP_ENV is production"
        )
    if any(character.isspace() for character in stripped):
        raise UnsafeStartupConfigurationError(
            f"{field_name} must not contain whitespace when APP_ENV is production"
        )

    parsed = urlsplit(stripped)

    if parsed.scheme != "https":
        raise UnsafeStartupConfigurationError(
            f"{field_name} must use the https scheme when APP_ENV is production"
        )
    if not parsed.hostname:
        raise UnsafeStartupConfigurationError(
            f"{field_name} must include a hostname when APP_ENV is production"
        )
    if parsed.username is not None or parsed.password is not None:
        raise UnsafeStartupConfigurationError(
            f"{field_name} must not include user or password information when APP_ENV is production"
        )
    if "*" in parsed.hostname:
        raise UnsafeStartupConfigurationError(
            f"{field_name} must not use a wildcard hostname when APP_ENV is production"
        )
    if _is_loopback_or_unspecified_host(parsed.hostname):
        raise UnsafeStartupConfigurationError(
            f"{field_name} must not target a loopback or localhost host when APP_ENV is production"
        )
    if parsed.fragment:
        raise UnsafeStartupConfigurationError(
            f"{field_name} must not include a URL fragment when APP_ENV is production"
        )

    return parsed


def _validate_production_frontend_origin(value: str) -> None:
    stripped = value.strip()
    if "," in stripped:
        raise UnsafeStartupConfigurationError(
            "FRONTEND_ORIGIN must be exactly one origin (no comma-separated list) when APP_ENV is production"
        )

    parsed = _parse_required_https_url(stripped, field_name="FRONTEND_ORIGIN")

    if parsed.query:
        raise UnsafeStartupConfigurationError(
            "FRONTEND_ORIGIN must not include a query string when APP_ENV is production"
        )
    if parsed.path not in ("", "/"):
        raise UnsafeStartupConfigurationError(
            "FRONTEND_ORIGIN must not include a non-root path when APP_ENV is production"
        )


def _validate_production_frontend_url(value: str) -> None:
    parsed = _parse_required_https_url(value, field_name="FRONTEND_URL")

    if parsed.query:
        raise UnsafeStartupConfigurationError(
            "FRONTEND_URL must not include a query string when APP_ENV is production"
        )


def validate_startup_settings(settings: Settings) -> None:
    """Pure production startup safety gate (Phase 6.1B2 section E).

    Accepts an already-created Settings object, never mutates it, and
    performs no file, environment-variable, database, or network access
    -- only plain attribute reads and stdlib URL/IP-literal parsing.

    settings.APP_ENV is already whitespace-stripped and lowercased by
    Settings._normalize_app_env(), but never validated against the
    allowed set there (raising inside that Pydantic field_validator
    would leak the raw rejected value through Pydantic's own
    ValidationError formatting) -- so a blank or unrecognized value is
    rejected here first, unconditionally, before any environment check,
    so an unknown spelling can never silently bypass the production
    gate below.

    Returns None once APP_ENV is confirmed valid and is not
    "production" -- development, test, testing, and staging keep
    today's flexibility (APP_DEBUG=True, AUTH_COOKIE_SECURE=False, and
    localhost HTTP frontend values all remain allowed). When APP_ENV is
    "production", raises UnsafeStartupConfigurationError (never
    including a secret, a credential, or a complete configured URL) for
    the first unsafe setting found."""
    if settings.APP_ENV not in _ALLOWED_APP_ENV_VALUES:
        raise UnsafeStartupConfigurationError(f"APP_ENV must be one of {_ALLOWED_APP_ENV_VALUES}")

    if settings.APP_ENV != PRODUCTION_ENVIRONMENT:
        return

    if settings.APP_DEBUG:
        raise UnsafeStartupConfigurationError("APP_DEBUG must be false when APP_ENV is production")

    if not settings.AUTH_COOKIE_SECURE:
        raise UnsafeStartupConfigurationError("AUTH_COOKIE_SECURE must be true when APP_ENV is production")

    if not settings.AUTH_LOGIN_RATE_LIMIT_ENABLED:
        raise UnsafeStartupConfigurationError(
            "AUTH_LOGIN_RATE_LIMIT_ENABLED must be true when APP_ENV is production"
        )

    _validate_production_frontend_origin(settings.FRONTEND_ORIGIN)
    _validate_production_frontend_url(settings.FRONTEND_URL)


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    validate_startup_settings(settings)
    return settings
