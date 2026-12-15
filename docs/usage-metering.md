# Usage metering

## Current state

Commercial metering is **DISABLED**. No billing, tariff, invoice, charge, payment or payment-provider functionality is implemented or enabled. The API does not claim that a customer has been charged. The product/platform owner must approve the billable unit, eligible completion state, mode, idempotency and reconciliation window before commercial use.

## Intended technical boundary

The technical contract separates ordinary reads from a confirmed client display. GET polling and staff rereads do not create usage. A potential usage event is tied to one decision/revision and a trusted delivery receipt, subject to the approved policy. Retries must resolve to the same business operation; concurrent duplicate receipts must not double count. Dialog messages and repeated model calls for the same application are not independent units unless a future platform policy explicitly says otherwise.

## Current implementation gaps

The delivery receipt endpoint is mounted and the receipt workflow models `metering_status=DISABLED`. The delivery-token issuer is unavailable, so a valid end-to-end trusted receipt cannot currently be issued through the complete workflow. Outbox event contracts exist, but the dispatcher is not connected to a configured sink. Consequently there is no operationally verified metering export or reconciliation with a platform ledger.

## Before enabling

Obtain written product/platform and bank approval for the unit, eligibility conditions, status policy, deduplication/replay rules, tenant quotas, dialog TTL and dispute process. Implement and independently test token issuance, receipt binding, transactional outbox, recipient deduplication, reconciliation and revocation behavior. Keep the feature explicitly disabled until the external policy and end-to-end tests pass. See A03, R01/R02, V5-01/V5-02/V5-05/V5-07 and E2E-07/E2E-08 in [the registry](production-readiness.md).
