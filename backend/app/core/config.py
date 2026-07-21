from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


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
    FIRMS_MAP_KEY: str = ""
    FIRMS_SOURCES: str = "VIIRS_NOAA20_NRT,VIIRS_NOAA21_NRT"
    FIRMS_DAY_RANGE: int = 1
    FIRMS_TIMEOUT_SECONDS: float = 10.0


@lru_cache
def get_settings() -> Settings:
    return Settings()
