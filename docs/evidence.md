# Evidence and provenance

## Evidence classes

CreditShield distinguishes implementation tests, synthetic technical tests, admitted-dataset research, model-owner acceptance, bank validation and target-infrastructure evidence. These classes are not interchangeable. A passing synthetic test proves only the tested synthetic behavior. A local Docker isolation check does not prove target-zone isolation. A preregistration record does not prove that data was admitted, training was authorized, or a model was trained.

## Claim provenance

Every statement exposed to a client must be traceable to a typed source and current disclosure permission. Keep these categories separate:

| Claim | Required provenance | Meaning |
| --- | --- | --- |
| Application fact | Trusted decision snapshot, field source, observation time, revision and permission | A verified value supplied for the decision |
| CreditShield risk factor | Accepted model artifact, feature snapshot, prediction/version and verified contribution evidence | A factor affecting the model's serious-delinquency risk estimate |
| Official bank reason | Bank-authorized reason code/catalog, mapping version and permission | A reason explicitly supplied by the bank |
| Delivery/review state | Authenticated bank event or receipt, event ID/version and timestamp | Only the state confirmed by the bank or trusted recipient |

Never derive an official bank reason from a risk factor. Never claim delivery or review without the corresponding trusted event. On missing/withdrawn permission, remove the claim from the current projection, questions, scenarios and cached dialogue context. Preserve the immutable internal historical record and audit the permission change.

## Versioning and integrity

Evidence should bind the exact Git SHA, requirement ID, test/profile, input fixture or sanitized manifest hash, model/artifact hash where applicable, configuration, toolchain, timestamp and result. Model/data evidence additionally binds source admission, terms, split manifest, preprocessing, training run, calibration, evaluation and owner approval. Do not include raw customer rows, labels, secrets, prompts containing personal data, private keys or model weights in committed evidence.

## Recording a requirement result

1. Select the stable ID and profile from [`production-readiness.md`](production-readiness.md); do not invent or rename acceptance IDs.
2. Freeze the code SHA, test command, configuration and permitted input class before execution.
3. Run the exact command and preserve its exit status and sanitized output as a CI artifact. For acceptance use `make acceptance ID=<ID> PROFILE=<PROFILE>`; `make acceptance-focused` is diagnostic only and cannot produce a full PASS.
4. Validate the generated report with `make acceptance-validate ACCEPTANCE_OUTPUT=<path>` (or the documented report path), and ensure the result is bound to the same SHA and evidence.
5. Record unavailable external approvals as `BLOCKED` or `NOT_TESTED`; never substitute a local self-check.

## Current evidence inventory

The recorded local baseline is `make ci` PASS (562 unit tests, 42 synthetic ML tests, 55 contract tests, 15 worker tests, mypy 82 and Ruff 163) and `make test-e2e` PASS (13 PostgreSQL integration checks). These results demonstrate the tested local baseline only. They do not prove target data-zone isolation, accepted model quality, Qwen inference, target restore, production capacity or external sign-offs. The full acceptance registry contains 77/77 `NOT_TESTED`; the diagnostic test map is 77/77 and is not a substitute for running the full acceptance suite. The current GMSC record is metadata-only with `training_authorized=false`.

## Evidence handling

Store evidence in controlled CI artifacts or approved evidence storage with access controls and retention. Commit only sanitized, non-sensitive source documentation and deterministic test fixtures. Keep provenance metadata sufficient for independent reproduction without exposing protected data. See [model card](model-card.md), [monitoring](monitoring.md) and [release checklist](release-checklist.md).
