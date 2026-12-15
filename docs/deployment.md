# Deployment guide

## Deployment status

Only local Docker Compose deployment is currently implemented and exercised. Compose defines PostgreSQL 17, API and worker containers, with an opt-in operator profile for service-key administration. API and PostgreSQL ports bind to loopback by default. Containers use read-only root filesystems, drop Linux capabilities and enable `no-new-privileges`; these are local container hardening measures, not a production security certification.

There is no approved production topology, production secrets manager, KMS/HSM integration, mTLS trust-root provisioning, IP allowlist/quota service, production database cluster, managed backup/PITR, external event sink, or target-environment sign-off. Production deployment is therefore `NOT_READY`.

## Local setup

1. Install Docker Engine/Compose and the pinned project toolchain.
2. Review `.env.example`; create a local-only environment file with unique development secrets and peppers. Never reuse sample values outside an isolated local environment.
3. Run `make sync` and `make compose-up`.
4. Confirm `/health/live` and `/health/ready`, then run `make test-e2e`.
5. Stop with `make compose-down`. Preserve the PostgreSQL volume if data is needed for further testing.

The Compose profile starts PostgreSQL, API and worker. Database migrations are managed separately through Alembic and the protected migrator URL; consult the repository migration instructions before applying them. The `key-admin` service is opt-in under the `operator` profile and its credentials are not passed to API or worker.

## Configuration and secrets

Use separate database credentials for API, worker, migration and key administration. Keep service-key peppers and subject/idempotency reference peppers private. Do not put credentials in command history, logs, images, Git, tickets or evidence. Rotate/revoke service keys using the protected operator CLI and follow the current authorization policy. Local fallback values in Compose are strictly for isolated development.

## Migration and backup procedure

Before a migration, identify the exact target revision, verify a current restorable backup, run migration tests from an empty database and an upgrade from the previous supported revision, and capture the schema revision. Apply migrations with the dedicated migration identity. Afterward run schema checks, PostgreSQL integration tests and readiness probes. A failed migration requires a reviewed recovery plan; do not assume Alembic downgrade is safe for data-bearing changes.

## Production prerequisites

Production requires an approved target architecture, hardened secret distribution, KMS/HSM and signer trust, mTLS, network policy, rate/IP quotas, database HA and backup/PITR, measured RPO/RTO, centralized monitoring and alerting, independent security scan results, legal/data/model approvals, load/capacity results, and bank/platform integration sign-offs. No production rollout is authorized by this document. See [release checklist](release-checklist.md), [disaster recovery](disaster-recovery.md) and [known limitations](known-limitations.md).
