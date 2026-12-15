# Known limitations

This document describes observed limitations at the current repository state. The normative requirement status remains in [`production-readiness.md`](production-readiness.md); this list does not create or alter acceptance criteria.

## Data and model

- GMSC preregistration and archive metadata checks exist, but data admission is not complete. `training_authorized=false`.
- Source/terms approval and physical target data-zone isolation evidence are open. Synthetic isolation tests are not target proof.
- No trained and accepted model, approved artifact, model-owner acceptance or bank-specific model profile exists.
- `SeriousDlqin2yrs` is a serious-delinquency risk target. It is not a bank refusal label, refusal probability or official reason.

## Dialogue and explanation workflows

- No signed GGUF artifact and trusted signer verification are available; real Qwen inference and its CPU benchmark have not passed.
- The 500+ Russian-dialogue quality evaluation and approved thresholds are absent.
- The deterministic Core explanation path is connected end to end for complete revision-bound bank provenance. It returns VERIFIED/FACTS_ONLY only when the current disclosure policy allows every assertion; otherwise it returns a neutral LIMITED projection. No model-risk factors are emitted without an accepted model artifact and verified contributions.
- Questions are persisted, but no answer is generated.
- Scenario endpoint exists, but scenario computation is unsupported.
- Delivery receipt route exists, but the trusted delivery-token issuer is unavailable.
- Review creation/read routes exist; bank review callback/event ingestion returns 503 pending authoritative bank contract and credentials.

## Background processing and metering

- Worker main polls and executes deterministic Core explanation jobs with PostgreSQL lease/fencing and typed projection completion.
- A durable outbox dispatcher implementation exists, but the worker loop is not wired to it and there is no configured external sink; external delivery is not claimed.
- Usage metering is `DISABLED`; no billing, tariffs, invoices, charges or payments are implemented.

## Security and operations

- Trivy vulnerability database download blocked the local security scan; a successful complete scan and SBOM evidence are unavailable.
- Synthetic isolation evidence does not establish physical data-zone controls in the target environment.
- No production KMS/HSM, trusted signer roots, mTLS, IP quotas or target security approval is present.
- Local Prometheus metrics and structured logs exist, but centralized monitoring, dashboards, alert rules and on-call ownership are not configured.
- Local restore/quarantine tests do not establish target restore capability; RPO/RTO remain unresolved.
- No target load/capacity benchmark or production hardware profile exists.

## Readiness

The recorded local test baseline (`make ci` and `make test-e2e`) is not a product acceptance decision. All 77 full acceptance statuses are `NOT_TESTED`; diagnostic test mapping is 77/77. `ENGINEERING_READY`, `PILOT_READY` and `PRODUCTION_READY` are all `NOT_READY`. See [release checklist](release-checklist.md), [evidence](evidence.md) and [operations](operations.md).
