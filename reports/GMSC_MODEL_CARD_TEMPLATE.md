# CreditShield GMSC Risk Model — Model Card

> Template only. Do not remove `NOT_RUN`/`NOT_TESTED` labels unless supported by a frozen experiment record and evidence.

## Model identity

- Model ID/version: `NOT_RUN`
- Model bundle SHA-256: `NOT_RUN`
- Preregistration ID/SHA-256: `creditshield-gmsc-risk-v1` / `NOT_PINNED`
- Training commit SHA: `NOT_RUN`
- Dependency lock SHA-256: `NOT_RUN`
- Training runner identity: `NOT_RUN`
- Model Owner approval reference: `PENDING`

## Intended use

Estimate the risk of `SeriousDlqin2yrs=1`: serious delinquency of 90+ days over a two-year horizon in the GMSC research profile.

## Out-of-scope use

This model does not approve or decline credit, does not estimate probability of bank refusal, does not reconstruct official bank decline reasons, and must not be used as a production decision rule. GMSC is not Russian-bank representative validation.

## Data and evaluation

- Source archive SHA-256: `e7fab05b971f058cbf73df3839bae2e16ae366de41c142c55064344c0b9ccac8`
- Owner admission manifest: `BLOCKED / NOT_VERIFIED`
- Prepared pack/split manifest hashes: `NOT_RUN`
- Development/calibration/final access boundaries: `NOT_PROVEN`
- Row count/class prevalence: `NOT_MEASURED`
- Grouped split and CV: `NOT_RUN`
- Independent evaluator receipt: `NOT_RUN`

## Performance

| Metric | Development CV | Calibration | Locked final evaluator |
|---|---:|---:|---:|
| Average Precision | NOT_RUN | NOT_RUN | NOT_RUN |
| ROC-AUC | NOT_RUN | NOT_RUN | NOT_RUN |
| Gini | NOT_RUN | NOT_RUN | NOT_RUN |
| Brier Score | NOT_RUN | NOT_RUN | NOT_RUN |
| Log Loss | NOT_RUN | NOT_RUN | NOT_RUN |
| ECE (15 equal-frequency bins) | NOT_RUN | NOT_RUN | NOT_RUN |
| 95% group-bootstrap interval | NOT_RUN | NOT_RUN | NOT_RUN |

## Calibration and thresholding

- Calibrator: `NOT_SELECTED`
- Calibration split hash: `NOT_RUN`
- Calibration intercept/slope: `NOT_RUN`
- Approval/decline threshold: `NOT_APPLICABLE — CreditShield does not make approval decisions`

## Subgroups and limitations

- Age/dependents ablations: `NOT_RUN`
- Subgroup sample sizes and metrics: `NOT_RUN`
- Small-group reporting policy: minimum 500 rows and 30 positive labels; otherwise insufficient sample.
- No person-level or temporal independence claim without borrower IDs/dates.
- No production transferability claim without independent local bank validation and agreed bank field semantics.

## Explainability

- Method/reference population: `NOT_SELECTED / DEVELOPMENT ONLY`
- Additivity check: `NOT_RUN`
- Top-group stability/sign consistency: `NOT_RUN`
- Age and dependents must not be presented as borrower deficiencies or recommended changes.

## Operational performance

- Fit time / peak RSS: `NOT_RUN`
- Inference load/p50/p95/p99/throughput: `NOT_RUN`
- Bundle size: `NOT_RUN`
- Hardware/software environment: `NOT_PINNED`

## Fairness, safety, and monitoring

Subgroup metrics are descriptive for this research dataset and do not constitute legal fairness certification. Monitor label drift, missingness, calibration, feature distribution, contribution stability and model/profile compatibility only where legally and operationally approved.

## Approval and release status

- Model Owner approval: `PENDING`
- R07: `NOT_TESTED`
- R08: `NOT_TESTED`
- R14: `NOT_TESTED`
- V5-09: `NOT_TESTED`
- Engineering readiness: `BLOCKED`
- Pilot/production approval: `NOT_GRANTED`
