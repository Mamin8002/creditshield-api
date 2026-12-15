# Disaster recovery

## Current recovery capability

The repository includes a local restore-quarantine mechanism, a recovery journal adapter and synthetic tests for fail-closed readiness behavior. The API returns 503 while restore reconciliation is pending. The Compose smoke test exercises a local startup/readiness path. This is lab/test behavior; it does not demonstrate a complete tested backup-and-restore procedure for a production target.

No target-environment restore drill has established RPO or RTO. Both values remain unresolved and must be agreed by the infrastructure owner and product/bank stakeholders. There is no verified production backup schedule, off-site retention, PITR, cross-zone recovery, database failover, immutable external journal or target restore evidence. Do not publish an RPO/RTO estimate.

## Required recovery sequence

1. Stop or isolate writers and prevent new delivery while recovery is assessed.
2. Restore the database and application state into an isolated recovery environment from an identified backup.
3. Keep the independent quarantine marker closed; do not restore it from the same backup as the database.
4. Verify schema/migration revision, tenant policies, audit continuity, immutable decision/revision history, idempotency records, receipt/review events and outbox state.
5. Reconcile with independent bank/recipient event records to identify deliveries, reviews and metering effects that occurred after the backup point.
6. Resolve conflicts and prove that replay cannot resurrect revoked disclosure claims or duplicate externally visible events.
7. Obtain independent reconciliation approval, then open the quarantine gate and verify readiness.

## Required recovery evidence

For each drill, record the exact Git SHA, database backup identity/hash, schema revision, recovery start/end timestamps, measured data-loss window, service restoration time, reconciliation evidence, missing/duplicate event checks and independent reviewer. Use synthetic fixtures for engineering tests; use approved controlled data and infrastructure owners for target drills.

## Release gate

The lab recovery checks and synthetic tests do not satisfy target RPO/RTO. The absence of target restore evidence blocks `PRODUCTION_READY`; the normative registry also treats required lab recovery evidence as an engineering gate. See V5-10, E2E-10, A08 and SUP-011 in [the registry](production-readiness.md). See [operations](operations.md) for quarantine handling.
