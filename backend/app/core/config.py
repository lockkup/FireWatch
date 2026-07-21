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


@lru_cache
def get_settings() -> Settings:
    return Settings()
