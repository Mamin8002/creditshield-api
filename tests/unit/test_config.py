import pytest
from pydantic import SecretStr, ValidationError

from creditshield.adapters.config import Settings


def test_local_defaults_are_explicitly_development_only() -> None:
    settings = Settings(_env_file=None)
    assert settings.environment == "local"
    assert (
        "creditshield_api_login:local-api-only-change-me"
        in settings.database_url.get_secret_value()
    )
    assert (
        "creditshield_worker_login:local-worker-only-change-me"
        in settings.worker_database_url.get_secret_value()
    )


def test_production_rejects_local_default_password() -> None:
    with pytest.raises(ValidationError, match="production cannot use"):
        Settings(
            _env_file=None,
            environment="production",
            database_url=SecretStr(
                "postgresql+psycopg://creditshield:local-only-change-me@db:5432/creditshield"
            ),
        )


def test_production_rejects_local_worker_database_password() -> None:
    with pytest.raises(ValidationError, match="local worker database password"):
        Settings(
            _env_file=None,
            environment="production",
            database_url=SecretStr(
                "postgresql+psycopg://creditshield_api_login:rotated-secret@db:5432/creditshield"
            ),
        )


def test_production_rejects_known_local_pepper_defaults() -> None:
    with pytest.raises(ValidationError, match="production API key pepper"):
        Settings(
            _env_file=None,
            environment="production",
            database_url=SecretStr(
                "postgresql+psycopg://creditshield_api_login:rotated-secret@db:5432/creditshield"
            ),
            worker_database_url=SecretStr(
                "postgresql+psycopg://creditshield_worker_login:rotated-secret@db:5432/creditshield"
            ),
        )


def test_production_rejects_default_idempotency_pepper() -> None:
    with pytest.raises(ValidationError, match="production idempotency key pepper"):
        Settings(
            _env_file=None,
            environment="production",
            database_url=SecretStr(
                "postgresql+psycopg://creditshield_api_login:rotated-secret@db:5432/creditshield"
            ),
            worker_database_url=SecretStr(
                "postgresql+psycopg://creditshield_worker_login:rotated-secret@db:5432/creditshield"
            ),
            api_key_pepper=SecretStr("api-production-pepper-" + "a" * 32),
            subject_reference_pepper=SecretStr("subject-production-pepper-" + "b" * 32),
        )


def test_staging_rejects_local_database_and_secret_defaults() -> None:
    with pytest.raises(ValidationError, match="production cannot use"):
        Settings(_env_file=None, environment="staging")


def test_database_adapter_requires_postgresql_psycopg() -> None:
    with pytest.raises(ValidationError, match=r"must use postgresql\+psycopg"):
        Settings(
            _env_file=None,
            database_url=SecretStr("sqlite:///not-supported.db"),
        )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("database_pool_size", 0),
        ("database_max_overflow", -1),
        ("database_connect_timeout_seconds", 0),
    ],
)
def test_database_pool_configuration_is_bounded(field: str, value: int) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{field: value})
