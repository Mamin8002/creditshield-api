# Tenant isolation and database access

## Scope

This document describes the implemented PostgreSQL storage boundary for CreditShield Core. Tenant isolation is enforced by PostgreSQL RLS and composite foreign keys, with application checks providing an additional layer. The ASGI composition root now mounts the versioned context/decision/revision/explanation, dialog, delivery, question and review routes. These routes use tenant-scoped persistence gateways, but the incomplete workflows and acceptance limits are recorded in [`api-contract.md`](api-contract.md); mounting a path does not close its acceptance ID.

## PostgreSQL roles

| Role | Login role | RLS bypass | Purpose |
|---|---|---:|---|
| `creditshield_api` | `creditshield_api_login` | No | API reads/inserts and narrowly scoped updates |
| `creditshield_worker` | `creditshield_worker_login` | No | Read tenant-scoped jobs/data and insert worker outputs |
| `creditshield_migrator` | `creditshield_migrator_login` | Yes | Schema owner, migrations and protected operator lifecycle |
| `creditshield_key_admin` | `creditshield_key_admin_login` | No | Protected service-key issue/rotate/revoke/check-access functions only |

The four group roles are `NOLOGIN`. Their four login roles are `NOINHERIT`, non-superuser and cannot create databases or roles. The only permitted membership edges are `api_login → api`, `worker_login → worker`, `migrator_login → migrator` and `key_admin_login → key_admin`, each with `ADMIN FALSE`, `INHERIT FALSE`, `SET TRUE`; bootstrap fails closed on any other membership or option. The application processes use only their own login. The migrator login can `SET ROLE creditshield_migrator`; that role owns the schema and is the only application role with `BYPASSRLS`. It is a privileged operational credential and must not be placed in API, worker or key-admin runtime environments. The separate key-admin group/login have `NOBYPASSRLS` and can execute only the narrow service-key lifecycle functions granted to them. PostgreSQL's external superuser/managed-service administrator remains outside this application-role model.

The init script creates/updates role passwords from environment variables. Before changing existing roles or passwords, the role SQL rejects any unexpected membership involving one of the eight application roles, including an external principal granted an application role, an application login granted another role, or changed ADMIN/INHERIT/SET options. This keeps membership explicit and requires login processes to use `SET ROLE`. Re-running the role SQL rotates those login passwords after the membership preflight succeeds. Existing persistent databases require the operator to run the role bootstrap as a database administrator; changing `.env` alone does not rotate a password already stored in PostgreSQL.

## Protected transaction scope

All tenant-owned tables have both `ENABLE ROW LEVEL SECURITY` and `FORCE ROW LEVEL SECURITY`, with one explicit tenant policy per table. Policies use these `SECURITY DEFINER` functions:

- `creditshield.current_organization_id()`
- `creditshield.current_integration_id()`
- `creditshield.current_subject_id()`

The functions read `creditshield_private.tenant_scopes`, a table in a private schema with no `USAGE` or table privileges for API/worker roles. Each row is keyed by PostgreSQL backend PID and `txid_current()`. A policy therefore sees a scope only inside the transaction that established it on that connection. Every tenant policy checks the verified organization and integration; subject-owned tables additionally check the resolved subject.

`SQLAlchemyDatabase.tenant_transaction()` performs `SET LOCAL ROLE creditshield_api`, verifies the full token in Python and then calls the current `set_api_tenant_scope(token, subject_ref_hash, create_subject)` database function. The database extracts the key prefix, checks the full token's SHA-256 digest against the stored digest, verifies expiry/revocation, and checks that the integration is active and uses the same environment as the key. When a subject reference hash is supplied, the function resolves or creates the active subject only inside that organization and binds it into the private scope row. The row records the resolved organization, integration, subject and credential IDs.

The scope is cleared before a successful transaction commits. If the operation raises, the SQLAlchemy transaction context rolls back the scope row, role change and business writes together; the pooled connection is returned without an active tenant scope. The setter also removes stale rows left by earlier transactions on the same backend. The database wrapper does not set `app.organization_id`, `app.subject_id` or `app.integration_id`; policies ignore caller-controlled custom GUCs. Setting those GUCs manually does not change the RLS scope.

`SQLAlchemyDatabase.worker_transaction()` performs `SET LOCAL ROLE creditshield_worker` and calls `set_worker_tenant_scope(job_id, worker_id)`. The database verifies that the job is `RUNNING`, the lease is still valid, and `locked_by` matches the worker ID. It derives organization, subject and integration through the job's explanation and decision. The caller cannot select a tenant by passing an organization UUID.

`audit_events`, `outbox_events` and `deletion_requests` also carry `integration_id` with a composite `(organization_id, integration_id)` foreign key. Their policies require an exact organization, integration and subject match (`IS NOT DISTINCT FROM` for nullable subjects). An integration-scoped transaction with no subject can see only that integration's unbound operational rows. A subject-bound transaction cannot see unbound rows. Historical rows for which the originating integration cannot be established retain `integration_id = NULL` and remain invisible to API/worker roles; no integration is inferred from a subject UUID shared by multiple integrations. Attribution requires a separately approved data repair.

## Client binding

Bank-owned external client references are HMAC-SHA256 hashed by `subject_reference_hash()` before persistence, using the separate `CREDITSHIELD_SUBJECT_REFERENCE_PEPPER` secret, a versioned domain prefix and the organization UUID from the verified `ServiceIdentity`. The organization binding prevents identical bank-owned references from producing correlatable pseudonyms across organizations. The helper rejects empty/oversized references and peppers shorter than 32 characters. Raw external references and direct PII are not stored in `subjects.external_ref_hash`; the pepper must remain stable for lookups and be rotated only through a planned re-pseudonymization procedure.

An API transaction can begin with a verified organization/integration scope and no subject. `resolve_client_subject()` resolves the HMAC reference through a narrow `SECURITY DEFINER` function that searches only the verified organization and binds the returned subject into the current transaction scope. `register_client_subject()` creates or returns an active pseudonymous subject and binds it in the same way. API roles cannot directly insert/update/delete subject rows. A normal subject-bound query sees only the bound subject.

The subject primary key is `(organization_id, id)`. The same UUID may exist in two organizations without making the records interchangeable. Composite foreign keys carry organization and subject IDs together so a privileged insert cannot link an organization-A decision to an organization-B-only subject.

## Referential integrity and snapshots

The schema uses composite foreign keys for organization, integration, subject, decision, context, revision, explanation, projection, receipt and usage relationships. In particular:

- a decision revision belongs to the same organization, integration, subject and decision as its context;
- an explanation belongs to the same decision/revision/subject lineage;
- scenario and conversation references retain the decision lineage;
- delivery receipts and usage operations retain the corresponding explanation/decision/subject lineage;
- API-key rotation lineage is constrained to the same organization and integration.

Decision contexts, decision revisions, evidence records, projections, review events, delivery receipts, usage operations and audit events have `BEFORE UPDATE OR DELETE` triggers that reject mutation. API and worker roles do not have direct update/delete privileges on these tables. New decision versions are appended as new revision rows; the decision's current-revision pointer is updated separately. Audit records emitted inside API/worker transactions inherit the current integration from the protected transaction scope; privileged operator audit events without a tenant scope remain unbound and are not exposed through tenant RLS.

`decisions.py` provides atomic application persistence workflows. `register_decision_context()` stores the immutable trusted context. `register_decision()` validates the exact ten feature keys and creates the decision, revision 1, current explanation and durable job in the caller's transaction. `append_decision_revision()` locks the decision row, checks `expected_version`, appends the next revision, moves the current pointer, supersedes the previous explanation and creates a new explanation/job. A concurrent caller with a stale expected version receives `RevisionConflict`; the previous snapshot remains unchanged.

## API-key lifecycle

The raw service token is returned only by the protected operator CLI when a key is issued or rotated. PostgreSQL stores:

- a non-secret key prefix for lookup;
- an HMAC-SHA256 verification hash using `CREDITSHIELD_API_KEY_PEPPER`;
- a SHA-256 token digest used by the database scope function;
- organization, integration, environment, permissions, expiry, revocation and rotation lineage.

The API role cannot read `service_api_keys`. `authenticate_service_key()` requires the full token and matches its digest; it does not enumerate credentials by prefix. Python then checks the HMAC in constant time and verifies the expected environment and current integration state. The database authentication and scope functions also require `organizations.status = 'ACTIVE'`; the issue and rotation adapters lock and check the organization row as well as the active integration. Only after successful HMAC verification does `touch_service_key()` update `last_used_at`. The forward migration exposes current `integration_permissions` from the narrow authentication function; the Python adapter intersects those grants with the key's immutable permission snapshot so integration-level permission removal takes effect for already issued keys.

Issue, rotate, revoke and check-access operations use `scripts/manage_service_api_key.py` (or `make service-key ARGS='…'`) with `CREDITSHIELD_KEY_ADMIN_DATABASE_URL` and `CREDITSHIELD_API_KEY_PEPPER` supplied through the protected operator environment. The URL must authenticate as `creditshield_key_admin_login`; the CLI assumes the separate `creditshield_key_admin` role. That role has no RLS bypass and receives only the explicitly granted `key_admin_*` functions. It does not use or require the migrator credential. Production issue/rotation rejects a local-development pepper. The API configuration also rejects local database passwords and local API, subject-reference and idempotency peppers in staging and production.

Rotation is staged to avoid downtime. Run `rotate --credential-id OLD_ID`, securely deploy the one-time token returned in JSON, verify clients have switched, then run `revoke --credential-id OLD_ID`. The old key remains valid during deployment; the replacement is immediately valid and has grants narrowed to the intersection of the old key's grants and the current integration grants. Its expiry is inherited from the old key unless an explicit new expiry is supplied. Repeating rotation for a parent that already has a replacement is rejected; rotate the newest active key to continue the lineage. Revocation is idempotent and emits one revoke audit event. Issue, rotation and revocation are audited separately. Parent-row locking serializes supported writes, and the partial unique index `uq_service_api_keys_rotated_from_id` makes the one-child rule a database invariant. The forward migration checks for historical duplicate parents and aborts with the conflicting parent ID/count without rewriting data; downgrade removes the index. Current audit actor fields identify the integration for issue and the credential for rotate/revoke; the CLI does not yet authenticate or record a human operator identity. Issue/rotate print the raw token once as JSON on stdout; stdout must be treated as secret-bearing output and must not be copied into tickets, shell transcripts, CI logs or general application logs. Errors intentionally omit database exception details and secret values. There is no public HTTP endpoint for credential administration in this stage.

## Idempotency and transaction boundaries

`reserve_idempotency()` requires an active transaction scope whose organization, integration and subject exactly match its explicit arguments. It HMAC-SHA256 hashes the caller's idempotency key with the separate `CREDITSHIELD_IDEMPOTENCY_KEY_PEPPER` secret (at least 32 characters) and stores only that digest. API configuration exposes the secret independently from API-key and subject-reference peppers, and staging/production configuration rejects the local placeholder. The uniqueness scope is `(organization_id, integration_id, operation_id, target_key, key_hash)`, so identical caller keys in different banks, integrations, operations or business targets do not collide.

The operation fingerprint uses the `creditshield.rest.v1` envelope and binds operationId, target, canonical request body, context reference/version, subject, profile version, expected dialog version and semantic parameters. Exact retries return the previously committed resource ID and status. Reusing the same scoped key with a changed fingerprint raises `IdempotencyConflict`; an expired reservation may be replaced. Timestamps must be timezone-aware. The application caller owns the surrounding transaction and must create the business resource in that same transaction, so a failed business write rolls the reservation back.

The persistence gateways verify service identity, organization/integration scope and current operation grants before performing their mutations or returning scoped resources. The route and gateway tests cover selected permission, replay and resource boundaries. A complete proof that permission checks precede idempotency replay and resource access across every v1 route and every stale/revoked projection path remains an open acceptance requirement; a mounted route alone is not sufficient evidence.

## Permissions by role

### API

- `SELECT` and `INSERT` on tenant tables subject to RLS;
- `SELECT` on subjects, subject to the exact subject policy;
- on `outbox_events`, no general `SELECT`: only the generated `id` column can be read after insert; insert is constrained by RLS to `event_type='review.created'`;
- no direct access to API-key hashes or the private scope table;
- no direct insert/update/delete of subjects;
- no direct update/delete of immutable tables;
- column-level updates only for decision pointers, current explanation state, conversation/review state and idempotency expiry/replay fields;
- scope, subject resolution/registration and API-key verification through narrowly granted database functions.

`create_review` uses that narrow outbox privilege to append the restricted `review.created` payload in the same transaction as the review and initial review event. The API cannot read the outbox payload or status and cannot claim/dispatch events. Migration `f5b8d2c9a641` revokes general API SELECT and installs the column-limited `SELECT (id)` grant plus the event-type RLS predicate; migration `e7b4c91a6d20` grants the INSERT privilege required by the review producer. Worker claim/lease/retry privileges remain behind database functions.

### Worker

- `SELECT` on tenant tables subject to RLS, except subject and API-key tables;
- `INSERT` on evidence, projections, audit and outbox records;
- no direct table `UPDATE`, `DELETE` or `TRUNCATE`;
- job claim, tenant binding and completion through database functions.

`claim_next_explanation_job()` first marks jobs for superseded decision revisions as `SUPERSEDED`, moves exhausted expired jobs to `DEAD`, then claims a current job with `FOR UPDATE SKIP LOCKED`, increments its fencing token and establishes a bounded lease. Expired jobs can be reclaimed. `set_worker_tenant_scope()` requires the job revision to still match the decision's current revision. `complete_explanation_job()` checks worker ID, tenant scope, fencing token and current revision before changing job/explanation state. A stale worker cannot complete a reclaimed job or publish an explanation for an old revision.

Default privileges for future tables created by `creditshield_migrator` explicitly revoke all table grants from API and worker. Each new table must receive a reviewed RLS policy and explicit grants in its migration.

## Retention and deletion

Retention policies are organization-scoped and carry category, period, action, enabled state and legal hold. Deletion requests are bound to organization, integration and subject, and are audited. `lock_deletion_request()` and `block_deletion_request()` independently compare all three values from the private transaction scope, including inside their `SECURITY DEFINER` execution. `execute_deletion_request()` is fail-closed: it records a blocked status through `block_deletion_request()` and never physically deletes or anonymizes records. Missing policy, disabled/restrictive policy, legal hold, undefined period, immutable category, missing legal prerequisites or absent approved executor prevent destructive action.

Retention-period start events, legal-basis/approval verification, external-store coverage, recovery journal and the destructive executor remain unimplemented. A configured `DELETE` or `ANONYMIZE` value is not proof that data is eligible for erasure.

## Verification

Run the PostgreSQL suite against a disposable PostgreSQL server:

```bash
export CREDITSHIELD_TEST_DATABASE_URL='postgresql+psycopg://admin:password@127.0.0.1:5432/postgres'
make test-postgres
```

The runner creates a uniquely named temporary database, creates only the three application group/login role pairs when none of those cluster-wide names already exist, upgrades from an empty database, upgrades to head, downgrades/re-upgrades, runs `alembic check`, executes the integration tests, and drops only its own temporary database and roles. It refuses to modify pre-existing roles on a shared cluster. The sole reuse exception is the unique disposable Compose E2E project: it opts in explicitly, supplies the init-time passwords, and the runner verifies all six roles' security attributes and exact membership options before reusing them without alteration or deletion. Compose smoke also injects a temporary external role membership and confirms that rerunning `roles.sql` fails closed before it can rewrite the application credentials; the probe role is then removed. Tests cover two organizations, overlapping subject UUIDs, same-bank cross-integration isolation for audit/outbox/deletion records (including NULL and legacy-unattributed rows), custom-GUC spoof attempts, API-key verification and staged rotation/revocation, live-permission changes, organization suspension, invalid-HMAC behavior, composite FK rejection, concurrent revision/idempotency/job claims, worker fencing, append-only enforcement, transaction rollback, retention blocking and role/RLS catalogs.

## Remaining boundaries

- The explanation path is connected end to end: the worker reads only its currently leased tenant/job scope, persists a revision-bound typed Core projection, and authenticated GET re-applies the live disclosure policy. Other routes remain partial (delivery-token issuance, first-dialog provisioning/answers, scenario recalculation and bank event callbacks). A full HTTP acceptance sweep for live permission checks before every replay, resource lookup and mutation is still required.
- The worker executable polls and processes deterministic Core explanation jobs, without requiring Qwen. The database provides claim, scope, result-version allocation and completion functions guarded by tenant scope and fencing. A stop-aware outbox dispatcher exists as a component but is not wired into the executable and has no configured receiver.
- Worker identity is currently represented by the `worker_id` supplied by a process holding the worker DB credential. There is no per-node workload identity or lease-renewal function yet.
- Service-key management uses the dedicated key-admin database identity and narrow SECURITY DEFINER functions. Human operator attribution still relies on the protected execution environment and external access logging; the CLI does not authenticate a named human operator. Permission changes must be rechecked from the live integration grant set on every new authenticated transaction; previously issued key permissions alone are not a current authorization source.
- Production secret storage, KMS/HSM, automated credential rotation, backup/restore drills and external bank identity verification remain deployment/integration responsibilities.
