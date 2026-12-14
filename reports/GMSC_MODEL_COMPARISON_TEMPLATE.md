# CreditShield GMSC — Model Comparison

**Plan:** `creditshield-gmsc-risk-v1`
**Status:** `NOT_RUN — data/approval gates open`
**Do not populate with synthetic results as if they were GMSC results.**

## Experiment provenance

- Plan SHA-256: `NOT_PINNED`
- Commit SHA: `NOT_RUN`
- Source archive SHA-256: `e7fab05b971f058cbf73df3839bae2e16ae366de41c142c55064344c0b9ccac8`
- Prepared pack SHA-256: `NOT_RUN`
- Split manifest SHA-256: `NOT_RUN`
- Dependency lock SHA-256: `NOT_RUN`
- Runner / hardware: `NOT_RUN`
- Independent evaluator receipt: `NOT_RUN`

## Candidate comparison

| Model | Status | AP (CV) | ROC-AUC | Gini | Brier | Log Loss | ECE | Fit time | Peak RSS | Inference p95 | Bundle size |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Constant prior | NOT_RUN | — | — | — | — | — | — | — | — | — | — |
| Logistic Regression | NOT_RUN | — | — | — | — | — | — | — | — | — | — |
| CatBoost | NOT_RUN | — | — | — | — | — | — | — | — | — | — |
| LightGBM | NOT_RUN | — | — | — | — | — | — | — | — | — | — |
| XGBoost | NOT_RUN | — | — | — | — | — | — | — | — | — | — |
| Explainable Boosting Machine | NOT_RUN | — | — | — | — | — | — | — | — | — | — |

## Calibration comparison

| Model | None | Sigmoid/Platt | Isotonic | Selected method |
|---|---:|---:|---:|---|
| Frozen candidate(s) | NOT_RUN | NOT_RUN | NOT_RUN | NOT_SELECTED |

## Subgroups / ablations / stability

| Slice / ablation | Rows | Positives | AP | ROC-AUC | Brier | ECE | Status |
|---|---:|---:|---:|---:|---:|---:|---|
| Age groups | — | — | — | — | — | — | NOT_RUN |
| Dependents groups | — | — | — | — | — | — | NOT_RUN |
| Income missing/zero/positive | — | — | — | — | — | — | NOT_RUN |
| Without age | — | — | — | — | — | — | NOT_RUN |
| Without dependents | — | — | — | — | — | — | NOT_RUN |
| Without both | — | — | — | — | — | — | NOT_RUN |

## Selection decision

- Frozen selection rule: see `configs/ml/gmsc_preregistration.json`.
- Model selected: `NONE — EXPERIMENTS NOT RUN`.
- Rationale: `BLK-004`, `BLK-005`, `BLK-011`.
- Locked-final evaluation: `PROHIBITED` until separate evaluator approval.
- Industrial applicability: `NOT ESTABLISHED`.
