# Security policy

## Scope

This is the CreditShield Core + API repository. Reports should cover this code and its supported local deployment path. Do not include real borrower data, credentials, private keys or production configuration in an issue.

## Reporting

Report a suspected vulnerability privately to the repository owner through GitHub's private vulnerability reporting, when enabled. Include affected commit/version, impact, reproducible steps using synthetic data, and a proposed mitigation. Do not publish an exploit involving real customer records.

## Current safeguards and limitations

- `.env`, local credentials, source datasets, model weights, archives, logs and private reports are excluded from Git.
- The runtime uses a non-root container user, loopback-only local port bindings, a read-only application filesystem and dropped Linux capabilities where applicable.
- Structured logs use an explicit metadata allowlist; request/response bodies and exception messages are not emitted.
- PostgreSQL tenant authorization, forced RLS, migrations, service-key verification/rotation, append-only audit and fail-closed retention requests are implemented and covered by focused tests. Service-key lifecycle operations use a dedicated `creditshield_key_admin_login` / `creditshield_key_admin` operator identity with narrowly granted database functions; it is separate from the migrator, API and worker credentials. Dialog first-message provisioning and bounded deterministic template responses are implemented against a freshly policy-filtered typed projection; user text is never treated as evidence and Qwen is not reported as the answer source. Some workflows remain partial: typed explanation evidence is exposed only when provenance and policy permit it, delivery-token issuance is unavailable, scenarios are unsupported and bank review callbacks return 503 pending the owning bank's authority contract. Review creation writes a restricted `review.created` outbox event atomically with the review; the worker runs the dispatcher. Its optional HTTP receiver is loopback-only for local/test and disabled by default, so external delivery is not claimed.
- Production trust roots, signed Qwen/model artifact verification, KMS/HSM and secret-manager integration, mTLS/IP allowlists, organization-wide rate limits, off-host backup/restore proof, target capacity and external legal/bank attestations remain open. Local/synthetic test success is not a production security assessment. Do not deploy with real borrower data or production credentials while the relevant acceptance IDs and owner approvals remain open.
- Local `.env.example` credentials are development-only and must be replaced for any non-local environment.

## Supported environment

Use the exact dependency lock and the documented Python/Docker versions. Keep secrets in the runtime secret manager, never in the repository or CI logs. Do not attach real credit application or decision records to bug reports.
