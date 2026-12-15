# CreditShield model card

## Intended use

The planned GMSC model estimates the risk of the `SeriousDlqin2yrs` target event (serious delinquency within the dataset's target window). It is intended as an optional, versioned risk signal in an explanation for a decision that a bank or MFO has already made. It does not estimate the probability of bank refusal, recommend approval or decline, or replace a bank decision. The bank remains the decision owner. See [the technical specification](TECHNICAL_SPECIFICATION.md) and [known limitations](known-limitations.md).

## Input and target

The registered feature profile contains ten named GMSC features. `MonthlyIncome` and `NumberOfDependents` may be null; the remaining fields follow the registered schema. The target is `SeriousDlqin2yrs`, kept outside the feature matrix. The model must never consume decision outcome, row index, split marker, bank context, or target-derived information as a feature. Feature meanings, units, missingness and distribution are dataset-specific; a bank profile requires separate approval before use.

## Data provenance and admission

The current GMSC preregistration is a gate record, not evidence that the source archive was admitted or that training ran. It records `training_authorized=false`; source/terms admission, data-owner approval, and physical-zone isolation proof remain open. The current GMSC work has been limited to preregistration and archive metadata checks. No ZIP member payload has been admitted for model training under this status. Synthetic isolation tests demonstrate only the synthetic test setup; they do not prove access controls in the target data environment.

## Model status

**No trained and accepted production model exists.** There is no accepted artifact, approved model owner, validated bank profile, or authorized customer-facing model output. Do not infer model quality from synthetic CI fixtures or code that implements candidate training and evaluation. Until the admission and evaluation gates pass, model status is unavailable and client output must follow the permitted facts-only/neutral fallback rules.

## Evaluation and explainability requirements

Before acceptance, the model owner must approve a frozen evaluation protocol, baselines, calibration criteria, subgroup analysis, stability thresholds and final evaluation access. Contributions must be checked for additivity, sign, grouping and stability against the exact artifact. Model bundle identity, source hashes, split manifests, preprocessing, calibration, code and environment must be bound to the evidence. The final locked evaluation set must not be used for fitting or tuning. Required criteria are registered under A05/A06 and R06–R09, V5-09, SCN-01/14/15/16 and SUP-005.

## Limitations and prohibited interpretation

- Dataset target risk is not bank refusal probability or an official refusal reason.
- GMSC data does not establish performance, fairness, calibration or suitability for any particular bank or current population.
- Missing values, distribution shift, feature semantics and observation windows require explicit treatment and validation.
- A model contribution is a statement about the model prediction, not a causal explanation of the bank's decision.
- No customer-facing model factors may be emitted until data, model, disclosure and bank-profile permissions are approved.

## Versioning and change control

Every accepted model must have a unique immutable artifact identifier and hashes for all components, feature profile, training code, data/split manifests, evaluation report and runtime. Activation, shadow evaluation, rollback and revocation follow the registered model lifecycle. Revocation must suppress affected claims in current projections and subsequent reads without rewriting the historical internal result. See [evidence](evidence.md), [operations](operations.md) and [release checklist](release-checklist.md).

## Current acceptance state

All 77 full acceptance criteria are `NOT_TESTED`; the 77/77 diagnostic test map is not full acceptance evidence. The current three readiness decisions are `NOT_READY`. See `docs/production-readiness.md` for the sole normative registry.
