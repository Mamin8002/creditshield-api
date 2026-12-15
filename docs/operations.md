# Local operations guide

## Supported operating profile

The supported deployment described here is a local Docker Compose development/test profile containing PostgreSQL, API and a separate worker process. It is not a production runbook or an externally operated service. See [deployment](deployment.md) and [known limitations](known-limitations.md).

## Start and stop

Install the locked development dependencies with `make sync`. Start local services with `make compose-up`; stop them with `make compose-down`. The API listens on loopback by default at `http://127.0.0.1:8000`; PostgreSQL is loopback-bound by default. Local API documentation is enabled only in local/test environments. Do not expose the default Compose credentials or development peppers to a shared network.

## Local test service credential

Create the synthetic organization/integration rows first in the disposable local PostgreSQL test setup. Then issue a short-lived test credential through the separate operator role:

```bash
make service-key ARGS='issue --organization-id <SYNTHETIC_ORG_UUID> --integration-id <SYNTHETIC_INTEGRATION_UUID> --environment test --permissions contexts:write,decisions:write,explanations:create --expires-in-days 1'
```

The operator connection must use `CREDITSHIELD_KEY_ADMIN_DATABASE_URL` with `creditshield_key_admin_login`, and `CREDITSHIELD_API_KEY_PEPPER` must be set in the local operator environment. The command displays the one-time token; keep it out of shell history, logs, Postman exports, documentation, tickets and Git. Revoke the returned credential ID when the test ends:

```bash
make service-key ARGS='revoke --credential-id <CREDENTIAL_UUID>'
```

The Python/JavaScript samples read `CREDITSHIELD_SERVICE_TOKEN` from the process environment and never print it. See [configuration](configuration.md) and [platform integration](platform-integration.md).

Useful checks:

```bash
make ci
make test-e2e
make worker-check
curl --fail http://127.0.0.1:8000/health/live
curl --fail http://127.0.0.1:8000/health/ready
curl --fail http://127.0.0.1:8000/metrics
```

`/health/live` reports process liveness. `/health/ready` checks PostgreSQL, schema/access, audit, disclosure policy and restore quarantine; it returns 503 when a required dependency is unavailable. `/metrics` exposes bounded Prometheus metrics without request/customer identifiers.

## Worker state

The executable worker polls explanation jobs and uses the deterministic Core executor. It can produce VERIFIED/FACTS_ONLY from complete bank-attested evidence or neutral LIMITED when evidence is insufficient; Qwen/GGUF is not required for this base path. The worker also runs the bounded outbox dispatcher with the same stop signal and restore-quarantine gate. With `CREDITSHIELD_OUTBOX_RECEIVER_URL` unset, the dispatcher remains in standby and claims no events. The optional HTTP receiver is restricted to loopback and local/test environments; it is not a bank or platform delivery integration. Questions create a dialog and ordered user/assistant messages on the first request; history reads re-render assistant answers under the current disclosure policy. Expired dialogs return 410. Qwen supervisor/tokenizer/worker-executor components are tested but are not connected to the question HTTP workflow or main worker process. Scenarios are not supported; review callback ingestion is unavailable pending bank authority.

Dialog limits are configured with `CREDITSHIELD_DIALOG_TTL_SECONDS` (default 3600, allowed 60–604800) and `CREDITSHIELD_DIALOG_MAX_MESSAGES` (default 20, allowed 1–100). Both values must be explicitly supplied in staging and production. They are operational limits only; any externally agreed retention/legal schedule remains a separate owner decision.

## Quarantine and restore

The API readiness check fails closed while restore reconciliation is pending. Do not clear the quarantine marker manually to restore service. Reconciliation must compare restored state with an independent journal and resolve delivery, review, revision and metering effects before opening the gate. The existing lab tooling is not evidence of target-environment recovery or an approved RPO/RTO. See [disaster recovery](disaster-recovery.md).

## Logs and alerts

Logs are structured and should contain operational event names, request correlation and bounded technical labels only. Never log feature payloads, prompts, customer identifiers, service keys, authorization headers or secrets. Prometheus metrics are available locally; centralized collection, dashboards, paging, alert ownership and production thresholds are not configured. See [monitoring](monitoring.md).

## Rollback

For a local code rollback, stop Compose, preserve the database volume and evidence, then deploy the previously reviewed source revision and apply only its documented compatible migrations. Do not downgrade or edit migrations ad hoc. For model rollback, only a separately accepted, signed and authorized artifact may be restored; no accepted model currently exists. For schema rollback, use a reviewed forward-fix or a verified backup restore with quarantine and reconciliation. Never delete the volume as a routine rollback step.

## Incident handling

If readiness is 503, inspect the sanitized API logs and database health first; retain quarantine until independently reconciled. If jobs remain queued, inspect worker polling/claim logs, current disclosure policy availability and lease/fencing state. If an outbox sink is later configured and fails, do not claim delivery; preserve outbox state and use the stable event identifier for recipient-side deduplication. Record incident evidence against the affected requirement IDs. Production incident ownership and escalation are open external decisions.
