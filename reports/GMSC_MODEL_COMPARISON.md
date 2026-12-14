# CreditShield GMSC — текущий Model Comparison Report

**Состояние:** `NOT_RUN / TRAINING_BLOCKED`
**План:** `creditshield-gmsc-risk-v1`
**Дата:** 2026-12-14

## Важное заключение

Сравнение моделей на реальном GiveMeSomeCredit не запускалось. ZIP metadata и контрольная сумма проверены, но CSV/XLS payload запрещено открывать до закрытия BLK-004 и BLK-005. Предрегистрация ждёт утверждения Model Owner (BLK-011). Поэтому не существует честных численных метрик, результатов tuning, calibrator comparison или победившей модели.

## Зафиксированная матрица кандидатов

| Модель | Статус | Search budget | AP | ROC-AUC | Gini | Brier | Log Loss | ECE | Fit / RSS | Inference p95 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Constant prior | `NOT_RUN` | 0 | — | — | — | — | — | — | — | — |
| Logistic Regression | `NOT_RUN` | 20 trials | — | — | — | — | — | — | — | — |
| CatBoost | `NOT_RUN` | 20 trials | — | — | — | — | — | — | — | — |
| LightGBM | `NOT_RUN` | 20 trials | — | — | — | — | — | — | — | — |
| XGBoost CPU-only | `NOT_RUN` | 20 trials | — | — | — | — | — | — | — | — |
| Explainable Boosting Machine | `NOT_RUN` | 20 trials | — | — | — | — | — | — | — | — |

Пять настраиваемых семейств имеют одинаковый budget: 20 trials × 5 общих grouped folds = 500 максимальных CV model fits. Constant prior считается отдельно на каждом train fold. Фактических folds, trials или fit executions пока не было.

## Калибровка

| Метод | Статус | Причина |
|---|---|---|
| Без калибровки | `NOT_RUN` | Нет base model / development OOF predictions |
| Sigmoid / Platt | `NOT_RUN` | Нет OOF predictions |
| Isotonic | `NOT_RUN` | Нет OOF predictions |

## Подгруппы, абляции, устойчивость

Age/dependents slices, missing/zero income, DebtRatio × income states, 96/98 groups, full/without-age/without-dependents ablations, paired group-bootstrap CIs, fold stability, SHAP/native-term additivity — `NOT_RUN`. Нельзя делать fairness или causality выводы по отсутствующим результатам.

## Инженерные gates, проверенные отдельно от модели

| Проверка | Результат |
|---|---|
| Предрегистрация и SHA lockfile | `PASS` |
| Pinned ML toolchain / public imports | `PASS` |
| Binary metrics + group bootstrap synthetic unit tests | `PASS` |
| Private hash-chained experiment registry synthetic tests | `PASS` |
| Shared 5-fold grouped CV manifest synthetic tests | `PASS` |
| Bundle schema/content-integrity synthetic tests | `PASS` |
| Real GMSC training/evaluation | `BLOCKED` |

Эти engineering tests проверяют программные компоненты и не являются результатами качества моделей.

## Выбор модели

`NONE — NO MODEL WAS TRAINED`. Кандидат не выбирается по предположениям, внешним benchmark или синтетическим фикстурам. После разрешённого обучения selection выполняется строго по development CV, calibration diagnostics и заранее замороженным правилам. Locked final не используется для выбора runner-up или последующей настройки.

## Почему отчёт не подтверждает релиз

BLK-004, BLK-005 и BLK-011 остаются открытыми. R06/R07/R08/R14/V5-09/SCN-14 не пройдены. GMSC-only risk quality, даже после будущей независимой оценки, не докажет локальную банковскую применимость и не покажет истинность официальных причин отказа.
