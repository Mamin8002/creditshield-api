# Security policy

## Scope

This is the CreditShield Core + API repository. Reports should cover this code and its supported local deployment path. Do not include real borrower data, credentials, private keys or production configuration in an issue.

## Reporting

Report a suspected vulnerability privately to the repository owner through GitHub's private vulnerability reporting, when enabled. Include affected commit/version, impact, reproducible steps using synthetic data, and a proposed mitigation. Do not publish an exploit involving real customer records.

## Current safeguards and limitations

- `.env`, local credentials, source datasets, model weights, archives, logs and private reports are excluded from Git.
- The runtime uses a non-root container user, loopback-only local port bindings, a read-only application filesystem and dropped Linux capabilities where applicable.
- Structured logs use an explicit metadata allowlist; request/response bodies and exception messages are not emitted.
- Readiness currently checks PostgreSQL connectivity only. Application audit, tenant authorization, RLS, migrations, service-key rotation, artifact trust roots, encryption/key management, retention/deletion and restore quarantine are not implemented in this stage. Do not deploy this P1 foundation with real borrower data or production credentials.
- Local `.env.example` credentials are development-only and must be replaced for any non-local environment.

## Supported environment

Use the exact dependency lock and the documented Python/Docker versions. Keep secrets in the runtime secret manager, never in the repository or CI logs. Do not attach real credit application or decision records to bug reports.
