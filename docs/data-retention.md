# Data retention and deletion requests

## Current database model

`retention_policies` stores organization-scoped policy configuration:

- stable data category;
- configured retention period in days;
- configured action (`DELETE`, `ANONYMIZE` or `RESTRICT`);
- enabled/disabled state;
- legal-hold flag.

`deletion_requests` stores a subject-scoped request with category, status and reason code. Both tables are protected by forced RLS. API/worker roles can read policy state; API can create a deletion request. Status changes use the narrow `creditshield.block_deletion_request()` security-definer function because API/worker roles have no direct update privilege on the request table.

## Fail-closed workflow

`create_deletion_request()` validates the protected transaction scope, inserts a `PENDING` request and appends an audit event in the same transaction.

`evaluate_retention_eligibility()` reads the current organization's enabled policy. It reports the configured action and period, but does not calculate an expiry date because the current model does not define the authoritative retention start event.

`execute_deletion_request()` checks the request and policy, then blocks the request when any required condition is absent:

- policy is missing or disabled;
- legal hold is active;
- the configured action is restrictive or the retention period is undefined;
- the category is an immutable snapshot/evidence category;
- legal-basis and approval references are absent;
- subject authority is not verified;
- external data-store scope is not verified;
- recovery and journal controls are not ready;
- an approved deletion/anonymization executor is unavailable.

The block status and reason are persisted through `block_deletion_request()` and an audit event is appended in the same transaction. The function checks the current organization and subject scope. It is idempotent for a request already marked `BLOCKED`.

**No physical deletion or anonymization is implemented.** Even when the policy says `DELETE` or `ANONYMIZE`, this module returns `BLOCKED` until a reviewed executor and all required attestations exist. This avoids treating a policy setting as proof of legal eligibility.

## Immutable data categories

The current workflow never destructively changes these categories:

- `decision_contexts`;
- `decision_revisions`;
- `evidence_records`;
- `review_events`;
- `delivery_receipts`;
- `usage_operations`.

PostgreSQL triggers also reject `UPDATE` and `DELETE` for these tables. Audit events and projections are append-only at the database layer as well. A retention request cannot bypass those triggers.

## Audit and transaction behavior

Request creation, blocking and the associated audit event use the caller's transaction. If the transaction rolls back, the request/audit write rolls back with it. Audit metadata uses an explicit allowlist with typed identifier/code checks; actor/resource identifiers and result codes are validated before persistence. Raw tokens, client references, contact details and arbitrary nested values are not accepted. The audit table has a database trigger that rejects mutation/deletion.

The API/worker roles have no direct update/delete privilege on `deletion_requests`. `block_deletion_request()` is a security-definer function owned by the migrator role, has a pinned search path, has `PUBLIC` execution revoked and is granted only to API/worker roles. It updates only a pending request matching the active protected organization/subject scope.

## Retention limitations

The following are not implemented and must be completed before any destructive retention workflow is enabled:

1. An authoritative retention-start event for every category and a deterministic expiry calculation.
2. Verified legal-basis and approval references from the owning legal/CRM workflow.
3. Verified authority of the person requesting erasure.
4. An inventory of all external copies, exports, backups and connected stores.
5. A recovery/journal design that proves the required audit trail survives the operation.
6. A reviewed deletion/anonymization executor with per-category rules, idempotency, retries and postcondition checks.
7. An independent audit of the executor and a real-PostgreSQL acceptance artifact.

Until these controls exist, requests remain blocked and original decision/audit history is preserved. No product documentation should describe the current workflow as completed data erasure or regulatory compliance.

## Tests

- `tests/unit/test_retention.py` covers scope checks, missing/disabled policy, legal hold, immutable categories, missing legal prerequisites and fail-closed behavior.
- `tests/integration/test_storage_security.py` verifies that the database security-definer function persists `BLOCKED` under API scope while direct table updates remain unavailable, and that original decision data remains present.
- `make test-postgres` runs these checks against a temporary real PostgreSQL database after fresh/upgrade/downgrade migration checks.
