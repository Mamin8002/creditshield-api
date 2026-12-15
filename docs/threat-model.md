# CreditShield storage and access threat model

## Security objectives

1. A bank integration must access only its own organization's records.
2. A request bound to one end client must not read another subject's records.
3. API and worker database credentials must have distinct, limited privileges.
4. Decision snapshots and audit history must remain immutable.
5. Repeated requests and concurrent workers must not create duplicate or stale state.
6. Destructive retention actions must remain blocked until their legal and operational prerequisites are verified.

## Protected assets

- Organization, integration and pseudonymous subject records.
- Trusted bank context, ten-feature snapshots, decisions and revisions.
- Explanations, evidence, projections, scenarios and conversations.
- API-key verification material, permission sets, expiry and revocation state.
- Idempotency reservations, audit events, receipts, usage records and outbox events.
- Deletion requests and retention policy state.

Raw API tokens are returned only during issue/rotation. Raw external client references are HMAC-hashed with an organization-bound domain before storage. Raw idempotency keys are HMAC-hashed with a separate pepper. Direct personal data is outside the `subjects` key model.

## Principals and trust boundaries

| Principal | Trust | Database identity | Allowed boundary |
|---|---|---|---|
| Bank integration | Authenticated external caller | API token; no direct DB login | Its organization and granted API permissions |
| API process | Trusted application service | `creditshield_api_login` → `creditshield_api` | Token-verified transaction scope |
| Worker process | Trusted background service | `creditshield_worker_login` → `creditshield_worker` | One currently leased explanation job per transaction |
| Key administrator | Protected operator | `creditshield_key_admin_login` → `creditshield_key_admin` | Narrow service-key issue/rotate/revoke/check-access functions; no RLS bypass |
| Schema operator/migration | Highly privileged | `creditshield_migrator_login` → `creditshield_migrator` | Schema and migrations; only application identity with RLS bypass |
| PostgreSQL administrator | Infrastructure root | External superuser/managed DB admin | Entire cluster; outside RLS guarantees |

API, worker and key-admin login roles are non-superuser, `NOINHERIT` and `NOBYPASSRLS`. All four application group roles are `NOLOGIN`. The migrator group is the only application role with `BYPASSRLS`; its login is reserved for migrations and must never be mounted into API, worker or key-admin environments. Key administration uses its own credential and cannot assume the migrator role.

## Implemented attack controls

### Cross-organization reads and writes

**Threat:** a query omits an organization filter, a caller supplies another organization's UUID, or a foreign key accidentally links records across banks.

**Controls:** all tenant-owned tables have forced RLS. Policies derive organization/integration/subject from a protected private scope row, not request-supplied SQL parameters or custom GUCs. Composite foreign keys include organization and relevant integration/subject/decision identifiers. The API role cannot insert organizations or integrations. The worker cannot choose a tenant in its scope call; PostgreSQL derives it from a leased job.

**Verification:** PostgreSQL integration tests create two organizations with the same subject UUID, then assert that each API token sees only its own organization/client. Cross-organization writes fail RLS, and a privileged mismatched organization/subject insert fails its composite FK.

### Tenant-context spoofing through custom GUCs

**Threat:** an API query or SQL injection sets `app.organization_id` or `app.subject_id` to another tenant.

**Controls:** policies ignore `app.*`. `tenant_scopes` is stored in `creditshield_private`, with no schema/table access for API/worker. `current_*` security-definer functions return scope only for the current backend PID, transaction ID and active database role. Scope setters are narrowly granted functions; successful transactions clear the scope before commit and exceptions roll it back.

**Residual risk:** a compromised API process can use a valid token already present in its request memory. That token authorizes its integration's organization; it cannot be used to mint a token for another organization. Parameterized SQL, no token logging and strict request authorization remain mandatory.

### API-key theft, enumeration and replay

**Threat:** raw tokens leak from storage/logs, a key prefix is enumerated to retrieve credential hashes, revoked keys continue to work, or invalid tokens update usage metadata.

**Controls:** the database stores a key prefix, HMAC-SHA256 verification hash and SHA-256 digest of a high-entropy token. API/worker roles cannot read the key table. `authenticate_service_key()` requires the full token and matches its digest, so prefix-only enumeration returns no credential. Python compares the HMAC in constant time and checks the expected environment before `touch_service_key()` updates `last_used_at`. The current integration grant set must be intersected with the key's stored grants on every new authentication; an integration-level permission removal therefore takes effect for existing keys. Both authentication and RLS scope creation require an active organization and integration. Key issue and rotation lock and check the organization row as well as the integration.

Rotation uses a staged transition: `ACTIVE(old) → ACTIVE(old) + ACTIVE(replacement) → REVOKED(old) + ACTIVE(replacement)`. The operator deploys and verifies the replacement before separately revoking the old credential. The replacement's grants are intersected with current integration grants. Parent-row locking and a partial unique index on `rotated_from_id` reject repeated/competing rotations from the same parent, including direct privileged inserts; rotating the newest key extends one linear chain. The additive migration fails closed when it finds legacy duplicate parents and does not rewrite those rows. Revoke is idempotent and only the first revoke writes the revoke audit event. Issue, rotation and revocation each append audit events.

**Operational boundary:** issue/rotate/revoke/check-access is available through `scripts/manage_service_api_key.py` and requires `CREDITSHIELD_KEY_ADMIN_DATABASE_URL` plus `CREDITSHIELD_API_KEY_PEPPER`. The URL must use `creditshield_key_admin_login`; the CLI assumes the separate `creditshield_key_admin` role, which has no RLS bypass and receives only narrow `key_admin_*` function grants. It does not use the migrator credential. For rotation, run `rotate --credential-id OLD_ID`, deploy and verify the returned one-time token, then run `revoke --credential-id OLD_ID`. Production key issuance/rotation rejects a local placeholder pepper; API configuration rejects local database passwords and local API, subject-reference and idempotency peppers in staging and production. The raw token is printed once as JSON on stdout, which must be handled as secret-bearing output. It is not written to the database or application logs. Audit actor/resource identifiers and metadata are checked against a restricted technical vocabulary; they cannot contain arbitrary contact data or raw tokens. Audit actor fields currently identify an integration or credential, not a human operator, so operator attribution requires a protected execution environment and external access logging. A public HTTP credential-management API is not implemented.

### Subject confusion

**Threat:** the same external client reference or UUID is accidentally resolved across organizations.

**Controls:** external references are HMAC-SHA256 hashed with a dedicated subject-reference pepper, versioned domain prefix and organization UUID from the verified identity. Identical external references therefore produce different pseudonyms in different organizations. Subject resolution and registration use narrow security-definer functions that take the organization from the verified transaction scope. The composite subject key is `(organization_id, id)`. Subject RLS requires the current subject ID; API direct insert/update/delete on subjects is revoked.

### Idempotency key disclosure

**Threat:** raw caller idempotency keys leak from database rows or allow cross-integration correlation.

**Controls:** `reserve_idempotency()` stores only an HMAC-SHA256 digest using the separate `CREDITSHIELD_IDEMPOTENCY_KEY_PEPPER`. The uniqueness scope includes organization, integration, operation and business target. The request fingerprint binds the canonical operation envelope and subject; exact replay returns the prior resource, while a changed fingerprint conflicts. The reservation and business resource must commit in one transaction.

### Snapshot or audit tampering

**Threat:** a later service operation overwrites an earlier decision, evidence, projection or audit record.

**Controls:** database triggers reject `UPDATE` and `DELETE` on decision contexts/revisions, evidence, projections, review events, delivery receipts, usage operations and audit events. API/worker roles have no direct mutation privileges on these tables. A new decision state is represented by a new revision; a separate pointer on `decisions` identifies the current revision.

`register_decision()` creates the first decision/revision/explanation/job atomically. `append_decision_revision()` locks the decision, checks the expected version and atomically supersedes the prior explanation while creating the next revision/job. A stale expected version raises `RevisionConflict`. Worker claim marks queued/running jobs for old revisions `SUPERSEDED`; completion also checks that the explanation revision still matches the decision's current pointer.

Review creation also appends a restricted `review.created` outbox row in the same transaction as the review and initial review event. The API can insert only this event type under tenant RLS and read back only the generated row ID; the payload and dispatch state are not available to the API. The worker runs a bounded dispatcher through narrow SECURITY DEFINER claim/complete/timestamp functions; the worker role has no direct table access. The sink is disabled by default and the optional receiver is loopback-only for local/test, so no external bank/platform delivery is claimed. Payloads are separately serialized against strict event schemas, contain an opaque organization reference and persisted `occurred_at`, and never forward stored arbitrary JSON.

**Residual risk:** the migrator role owns the schema and can alter triggers/migrations. Production access to its login and database administrator credentials must be tightly controlled and audited outside the application.

### Worker races and stale completion

**Threat:** two workers claim the same job, an expired worker completes after reassignment, or a worker directly changes another tenant's job state.

**Controls:** `claim_next_explanation_job()` uses `FOR UPDATE SKIP LOCKED`, bounded leases, attempt limits and a monotonically increasing fencing token. `set_worker_tenant_scope()` verifies job status, lease expiry, worker ID and that the job revision is still current, then derives the tenant from the job's explanation/decision lineage. `complete_explanation_job()` checks the active worker scope, worker ID, fencing token and current revision. Worker roles have no direct table `UPDATE` privilege.

**Residual risk:** worker identity is currently a process-supplied `worker_id` protected by the shared worker DB credential. Per-node workload identity and lease renewal are not implemented. A worker that cannot finish before lease expiry must allow the job to be reclaimed and must not act on the old lease.

### Retention and deletion abuse

**Threat:** a caller deletes records before legal hold, retention, recovery and audit requirements are met.

**Controls:** retention policies are organization-scoped; deletion requests are subject-scoped and audited. `block_deletion_request()` changes request state through a narrow security-definer function. `execute_deletion_request()` fails closed for missing/disabled policy, legal hold, immutable category, undefined retention period, missing legal prerequisites or absent approved executor. It never deletes or anonymizes records.

**Residual risk:** policy values and legal prerequisites are not yet integrated with an external legal/CRM approval source. Retention-period start events and the destructive executor are not implemented. The current behavior is a recorded block, not a completed erasure workflow.

## Security-definer function controls

Security-definer functions are owned by `creditshield_migrator`, use a pinned `search_path` with `pg_temp` last, and have `PUBLIC` execution revoked. API, worker and key-admin roles receive only the functions required for their respective operations. The private scope table is inaccessible directly. This boundary is powerful: a defect in a definer function could bypass RLS, so changes require review and real-PostgreSQL tests.

## Verification commands

```bash
make ci
export CREDITSHIELD_TEST_DATABASE_URL='postgresql+psycopg://admin:password@127.0.0.1:5432/postgres'
make test-postgres
make docs-check
```

The PostgreSQL runner creates and drops its own uniquely named database. It tests a fresh schema, upgrade from the previous revision, downgrade/re-upgrade, `alembic check`, tenant/client isolation, GUC spoof attempts, API-key lifecycle, idempotency/revision races, worker claim/fencing, append-only triggers, retention blocking and role privileges.

## Remaining risks outside this stage

- `/v1` context/decision/revision/explanation routes are connected end to end with revision-bound typed Core projection and current-policy GET filtering. A bank-proven reason and permitted facts can be returned as VERIFIED/FACTS_ONLY; missing evidence remains neutral LIMITED. Dialog read, receipt, question and review routes are mounted but partial: no dialog provisioning/answer generation, no delivery token issuer, unsupported scenarios and bank review callbacks return 503 until the bank authority contract is approved.
- Route-level permission-before-idempotency ordering and live permission rechecks across every operation/replay/projection surface are not yet proven by a complete runtime HTTP acceptance sweep. The selected route/gateway tests provide local evidence, but do not close this requirement for every path.
- Qwen execution is not required for the deterministic Core refusal path; no signed GGUF is currently configured. The worker polls Core explanation jobs, but does not yet renew leases or use per-node workload identity. A bounded outbox dispatcher component exists, but no production sink is configured and the dispatcher is not called by `worker/main.py`.
- Production KMS/HSM, secret manager integration, automated password/key rotation, backup/restore drills and external identity verification remain deployment/integration work.
- PostgreSQL superusers and the migrator role can bypass RLS by design. Their credentials are infrastructure/operator secrets, not application credentials.
