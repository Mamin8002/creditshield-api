import pytest
from pydantic import SecretStr, ValidationError

from creditshield.adapters.config import Settings


def test_local_defaults_are_explicitly_development_only() -> None:
    settings = Settings(_env_file=None)
    assert settings.environment == "local"
    assert "local-only-change-me" in settings.database_url.get_secret_value()


def test_production_rejects_local_default_password() -> None:
    with pytest.raises(ValidationError, match="production cannot use"):
        Settings(
            _env_file=None,
            environment="production",
            database_url=SecretStr(
                "postgresql+psycopg://creditshield:local-only-change-me@db:5432/creditshield"
            ),
        )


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
