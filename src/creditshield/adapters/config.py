"""Environment configuration. Secrets are represented by SecretStr and never logged."""

from functools import lru_cache
from typing import Literal

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Settings shared by API and worker processes."""

    model_config = SettingsConfigDict(
        env_prefix="CREDITSHIELD_",
        env_file=(".env", ".env.local"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    environment: Literal["local", "test", "staging", "production"] = "local"
    service_name: str = "creditshield-api"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    database_url: SecretStr = SecretStr(
        "postgresql+psycopg://creditshield:local-only-change-me@localhost:5432/creditshield"
    )
    database_pool_size: int = 5
    database_max_overflow: int = 5
    database_connect_timeout_seconds: int = 5

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: SecretStr) -> SecretStr:
        url = value.get_secret_value()
        if not url.startswith("postgresql+psycopg://"):
            raise ValueError("CREDITSHIELD_DATABASE_URL must use postgresql+psycopg")
        if "@" not in url or url.endswith("@"):
            raise ValueError("CREDITSHIELD_DATABASE_URL must include a database host")
        return value

    @model_validator(mode="after")
    def validate_production_configuration(self) -> "Settings":
        if self.database_pool_size < 1:
            raise ValueError("database_pool_size must be greater than zero")
        if self.database_max_overflow < 0:
            raise ValueError("database_max_overflow cannot be negative")
        if self.database_connect_timeout_seconds < 1:
            raise ValueError("database_connect_timeout_seconds must be greater than zero")
        if self.environment == "production":
            database_url = self.database_url.get_secret_value()
            if "local-only-change-me" in database_url:
                raise ValueError("production cannot use the local development database password")
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Load settings once per process; tests can instantiate Settings directly."""

    return Settings()
