"""Environment configuration. Secrets are represented by SecretStr and never logged."""

from functools import lru_cache
from pathlib import Path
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
        "postgresql+psycopg://creditshield_api_login:local-api-only-change-me@localhost:5432/creditshield"
    )
    worker_database_url: SecretStr = SecretStr(
        "postgresql+psycopg://creditshield_worker_login:local-worker-only-change-me@localhost:5432/creditshield"
    )
    api_key_pepper: SecretStr = SecretStr("local-test-pepper-change-before-use-000000000000")
    subject_reference_pepper: SecretStr = SecretStr(
        "local-subject-reference-pepper-change-before-use-000000000000"
    )
    idempotency_key_pepper: SecretStr = SecretStr(
        "local-idempotency-key-pepper-change-before-use-000000000000"
    )
    database_pool_size: int = 5
    database_max_overflow: int = 5
    database_connect_timeout_seconds: int = 5
    recovery_marker_path: Path = Path("/var/lib/creditshield/recovery/quarantine.json")
    recovery_journal_path: Path = Path("/var/lib/creditshield/recovery/journal.jsonl")

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: SecretStr) -> SecretStr:
        url = value.get_secret_value()
        if not url.startswith("postgresql+psycopg://"):
            raise ValueError("CREDITSHIELD_DATABASE_URL must use postgresql+psycopg")
        if "@" not in url or url.endswith("@"):
            raise ValueError("CREDITSHIELD_DATABASE_URL must include a database host")
        return value

    @field_validator("worker_database_url")
    @classmethod
    def validate_worker_database_url(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().startswith("postgresql+psycopg://"):
            raise ValueError("CREDITSHIELD_WORKER_DATABASE_URL must use postgresql+psycopg")
        return value

    @model_validator(mode="after")
    def validate_production_configuration(self) -> "Settings":
        if self.database_pool_size < 1:
            raise ValueError("database_pool_size must be greater than zero")
        if self.database_max_overflow < 0:
            raise ValueError("database_max_overflow cannot be negative")
        if self.database_connect_timeout_seconds < 1:
            raise ValueError("database_connect_timeout_seconds must be greater than zero")
        if (
            not self.recovery_marker_path.is_absolute()
            or not self.recovery_journal_path.is_absolute()
            or self.recovery_marker_path == self.recovery_journal_path
        ):
            raise ValueError("recovery marker and journal must be distinct absolute paths")
        if self.environment in {"staging", "production"}:
            database_url = self.database_url.get_secret_value()
            if "local-" in database_url or "change-me" in database_url:
                raise ValueError("production cannot use the local development database password")
            worker_database_url = self.worker_database_url.get_secret_value()
            if "local-" in worker_database_url or "change-me" in worker_database_url:
                raise ValueError("production cannot use the local worker database password")
            if len(
                self.api_key_pepper.get_secret_value()
            ) < 32 or self.api_key_pepper.get_secret_value().startswith("local-"):
                raise ValueError("production API key pepper must contain at least 32 characters")
            if len(
                self.subject_reference_pepper.get_secret_value()
            ) < 32 or self.subject_reference_pepper.get_secret_value().startswith("local-"):
                raise ValueError(
                    "production subject reference pepper must contain at least 32 characters"
                )
            if len(
                self.idempotency_key_pepper.get_secret_value()
            ) < 32 or self.idempotency_key_pepper.get_secret_value().startswith("local-"):
                raise ValueError(
                    "production idempotency key pepper must contain at least 32 characters"
                )
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Load settings once per process; tests can instantiate Settings directly."""

    return Settings()
