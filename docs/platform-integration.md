# Platform integration contract

## Trust boundary

Integration is server-to-server. A bank/MFO service authenticates with a service credential and supplies a trusted, immutable decision context. Browser clients must never receive bank service keys. Organization, client identity, permissions, feature semantics, units and disclosure policy are derived from authenticated configuration and registered context, not arbitrary request fields. The bank remains responsible for the original credit decision, official reason codes, corrections, client binding and review outcome.

## Current API surface

The mounted routes currently include:

| Method and path | Current behavior/status |
| --- | --- |
| `POST /v1/decision-contexts` | Registers trusted context |
| `POST /v1/decisions` | Registers a decision snapshot |
| `POST /v1/decisions/{id}/revisions` | Registers a corrected revision |
| `POST /v1/decisions/{id}/explanations` | Enqueues an explanation job |
| `GET /v1/explanations/{id}` | Returns a neutral `LIMITED` terminal projection in the current workflow |
| `POST /v1/explanations/{id}/scenarios` | Route exists, but scenario execution is unsupported |
| `POST /v1/explanations/{id}/questions` | Stores a question only when an existing active dialog ID and current version are supplied; an answer is not generated |
| `POST /v1/explanations/{id}/delivery-receipts` | Receipt route exists, but delivery-token issuer is unavailable |
| `POST /v1/explanations/{id}/reviews` | Creates a review request |
| `GET /v1/reviews/{id}` | Reads the stored review resource |
| `POST /v1/reviews/{id}/events` | Returns 503 while trusted bank authority/callback contract is unavailable |
| `GET /health/live`, `GET /health/ready`, `GET /metrics` | Local health and metrics endpoints |

The OpenAPI contract is in [`contracts/openapi.json`](../contracts/openapi.json); the normative route and acceptance definitions remain in [the production-readiness registry](production-readiness.md). The routes being mounted does not mean each workflow is functionally complete.

## Trusted context and feature contract

The default model feature vector is exactly the ten registered GMSC fields. Only `MonthlyIncome` and `NumberOfDependents` are nullable under the base profile. The target and row/index metadata are never input features. Trusted context binds the bank/org/client scope, subject binding, decision identity, field semantics/units, source provenance, revision and disclosure permissions. The API must reject caller-supplied tenant overrides and unsupported extra fields. See A02, R02–R04 and V5-04.

## Delivery, review and event contracts

GET reads do not create a delivery or usage event. A delivery receipt requires a server-issued, correctly bound delivery token and an authenticated bank/client display confirmation. The token issuer is currently unavailable, so the route cannot complete the full trusted delivery workflow. Review callback ingestion returns 503 pending bank authority and an agreed event source. Event identity/version and idempotency must be distinct; duplicate same-event content is idempotent, while conflicting content requires reconciliation. No `DELIVERED` or `IN_REVIEW` state may be inferred from request acceptance.

## Not yet integrated

There is no API operation that creates a new dialog or external dialog provisioning adapter yet. The question route can only append to an already existing active dialog when the caller provides its ID and optimistic version; without one it returns unavailable. There is no external bank adapter, production callback receiver, platform orchestration, dashboard, billing or payment service. Outbox events have a typed privacy-minimized contract, but the worker dispatcher is not wired to a real sink. Questions do not yet return answers and scenarios are unsupported. These workflows require the corresponding external owners and acceptance tests before pilot use.
