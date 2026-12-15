# Release checklist

## Current decision: NOT READY

The current project state is `ENGINEERING_READY=NOT_READY`, `PILOT_READY=NOT_READY` and `PRODUCTION_READY=NOT_READY`. All 77 full acceptance criteria remain `NOT_TESTED`. A diagnostic test map of 77/77 does not establish acceptance. The recorded `make ci` and `make test-e2e` local baselines are useful engineering evidence but do not override open mandatory gates.

## Current blocking gates

- GMSC source/terms admission and physical data-zone isolation proof are open; preregistration is metadata-only and `training_authorized=false`.
- No trained and accepted model exists; no model-owner approval or bank profile validation exists.
- No signed GGUF / trusted signer and real Qwen inference benchmark; the 500+ dialogue quality evaluation is also absent.
- Explanation workflow remains limited: terminal GET is neutral `LIMITED`, question requests are stored without answers, scenarios are unsupported, delivery-token issuance is unavailable, and review callback ingestion returns 503 pending bank authority.
- Worker main is standby; outbox dispatcher has no wired loop or real sink.
- Metering is `DISABLED`; there is no billing/payment functionality or approved commercial policy.
- Local Trivy/security scan is blocked by vulnerability database download; no successful complete scan/SBOM evidence is recorded.
- No target restore drill or approved RPO/RTO; no production KMS/HSM, mTLS/IP quotas, target capacity/load evidence or external sign-offs.

## Required review before any release decision

1. Run `make ci`, `make test-e2e`, the applicable PostgreSQL migration/upgrade tests and security checks on the exact candidate SHA.
2. Generate and validate the SHA-bound full acceptance/readiness report; ensure every mandatory criterion has valid evidence.
3. Confirm no secrets, customer data, archives or model weights are included; review dependency/container scan results.
4. Verify model/data admission, model owner approval, Qwen signed artifact and evaluation where those capabilities are in scope.
5. Obtain bank, product/platform, model, infrastructure, security and legal approvals for their respective external decisions.
6. Verify target restore/DR, capacity, monitoring, trust roots, operational ownership and rollback procedures.
7. Obtain explicit repository-owner authorization for any merge, release/tag or production deployment. This checklist itself grants none.

The normative gate definitions and owners are in [`production-readiness.md`](production-readiness.md). See [known limitations](known-limitations.md) for the concrete current feature gaps.
