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
    assert settings.outbox_receiver_url is None
    assert settings.dialog_ttl_seconds == 3600
    assert settings.dialog_max_messages == 20


def test_outbox_receiver_accepts_only_explicit_loopback_urls() -> None:
    settings = Settings(
        _env_file=None,
        environment="test",
        outbox_receiver_url="http://127.0.0.1:8089/events",
    )
    assert settings.outbox_receiver_url == "http://127.0.0.1:8089/events"


@pytest.mark.parametrize(
    "receiver_url",
    [
        "https://receiver.example/events",
        "http://192.0.2.10:8089/events",
        "http://localhost:8089/events?token=secret",
        "http://user:password@localhost:8089/events",
        "http://localhost:invalid/events",
    ],
)
def test_outbox_receiver_rejects_external_or_credential_bearing_urls(
    receiver_url: str,
) -> None:
    with pytest.raises(ValidationError, match="outbox receiver"):
        Settings(_env_file=None, environment="test", outbox_receiver_url=receiver_url)


def test_outbox_receiver_is_disabled_outside_local_test_environments() -> None:
    with pytest.raises(ValidationError, match="only for local/test"):
        Settings(
            _env_file=None,
            environment="staging",
            outbox_receiver_url="https://localhost:8089/events",
        )


@pytest.mark.parametrize("ttl", [59, 604801])
def test_dialog_ttl_is_bounded(ttl: int) -> None:
    with pytest.raises(ValidationError, match="dialog_ttl_seconds"):
        Settings(_env_file=None, dialog_ttl_seconds=ttl)


@pytest.mark.parametrize("message_limit", [0, 101])
def test_dialog_message_limit_is_bounded(message_limit: int) -> None:
    with pytest.raises(ValidationError, match="dialog_max_messages"):
        Settings(_env_file=None, dialog_max_messages=message_limit)


def _valid_staging_settings() -> dict[str, object]:
    return {
        "_env_file": None,
        "environment": "staging",
        "database_url": SecretStr(
            "postgresql+psycopg://creditshield_api_login:rotated-db-password@db:5432/creditshield"
        ),
        "worker_database_url": SecretStr(
            "postgresql+psycopg://creditshield_worker_login:rotated-worker-password@db:5432/creditshield"
        ),
        "api_key_pepper": SecretStr("api-production-pepper-" + "a" * 32),
        "subject_reference_pepper": SecretStr("subject-production-pepper-" + "b" * 32),
        "idempotency_key_pepper": SecretStr("idempotency-production-pepper-" + "c" * 32),
    }


def test_staging_requires_explicit_dialog_limits() -> None:
    with pytest.raises(ValidationError, match="explicitly configure dialog limits"):
        Settings(**_valid_staging_settings())


def test_staging_accepts_explicit_dialog_limits() -> None:
    settings = Settings(
        **_valid_staging_settings(),
        dialog_ttl_seconds=1800,
        dialog_max_messages=25,
    )
    assert settings.dialog_ttl_seconds == 1800
    assert settings.dialog_max_messages == 25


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
