import re
from functools import lru_cache

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# A cookie-name token per RFC 6265 excludes separators/whitespace; this is a
# deliberately narrower, easy-to-reason-about allowlist (alphanumeric,
# underscore, hyphen only) rather than implementing the full token grammar.
_SAFE_COOKIE_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")
_ALLOWED_SAMESITE_VALUES = ("lax", "strict", "none")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    APP_NAME: str = "FireWatch"
    APP_ENV: str = "development"
    APP_DEBUG: bool = True
    APP_TIMEZONE: str = "Asia/Bangkok"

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


@lru_cache
def get_settings() -> Settings:
    return Settings()
