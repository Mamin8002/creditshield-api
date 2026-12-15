# Configuration

## Environment variables

`Settings` uses the `CREDITSHIELD_` prefix. `.env` and `.env.local` are read for local development; actual environment variables take precedence. Secrets use Pydantic `SecretStr`, and the logging layer does not serialize the settings object.

| Variable | Default | Description |
|---|---|---|
| `CREDITSHIELD_ENVIRONMENT` | `local` | `local`, `test`, `staging` or `production` |
| `CREDITSHIELD_SERVICE_NAME` | `creditshield-api` | Process service label for logs |
| `CREDITSHIELD_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` |
| `CREDITSHIELD_DATABASE_URL` | local PostgreSQL URL | Must use `postgresql+psycopg://` |
| `CREDITSHIELD_DATABASE_POOL_SIZE` | `5` | Positive SQLAlchemy pool size |
| `CREDITSHIELD_DATABASE_MAX_OVERFLOW` | `5` | Non-negative pool overflow |
| `CREDITSHIELD_DATABASE_CONNECT_TIMEOUT_SECONDS` | `5` | Positive connection timeout |
| `CREDITSHIELD_DIALOG_TTL_SECONDS` | `3600` | Dialog lifetime in seconds; range 60–604800 and explicitly required in staging/production |
| `CREDITSHIELD_DIALOG_MAX_MESSAGES` | `20` | Maximum user messages per dialog; range 1–100 and explicitly required in staging/production |
| `CREDITSHIELD_OUTBOX_RECEIVER_URL` | unset | Optional local/test HTTP(S) receiver; must use `localhost` or a loopback IP and is disabled by default |

Compose additionally accepts `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_PORT` and `API_PORT`. These are local-only convenience variables. The default password is intentionally rejected when `CREDITSHIELD_ENVIRONMENT=production`.

## Local environment setup

```bash
cp .env.example .env
uv sync --frozen --all-groups --python 3.12
```

Never commit `.env`. For non-local deployments, inject database credentials through the deployment's secret-management facility. The current P1 code does not provide production service authentication or KMS integration.

## Docker

`compose.yaml` binds API and PostgreSQL ports to loopback only, waits for PostgreSQL health before starting API/worker, persists Postgres data in a named volume and constrains API/worker containers with a non-root UID, read-only root filesystem, a small `/tmp`, dropped capabilities and `no-new-privileges`.

Use `docker compose down` to stop without deleting local data. `docker compose down --volumes` is destructive to the named local Postgres volume.

## Environment-specific policy

This stage validates basic process and database connection settings. Trusted profile versions, tenant identity, service keys, disclosure policies, audit dependencies, model registry and external bank rules remain future-stage responsibilities. Do not treat environment variables supplied by a caller as trusted tenant metadata.

The dialog TTL and message count are bounded operational settings. Their configured values do not constitute an external legal-retention approval. The optional outbox receiver is a local integration-test facility only; setting it outside `local`/`test` is rejected. No receiver is configured by default, so the dispatcher remains in standby and claims no events.
