# Шаблон утверждения GMSC-предрегистрации — Model Owner

**Статус:** `NOT_APPROVED_TEMPLATE` — предназначен для review первой принятой/активируемой версии модели. Это не preapproval каждого эксперимента и не условие старта каждого локального эксперимента. Критерии должны быть заморожены до экспериментов по §5.3 r6. Доступ к данным отдельно зависит от BLK-004/005 и явного user authorization.

## 1. Конкретный план к утверждению

- Plan ID: `creditshield-gmsc-risk-v1`
- Версия: `2`
- Файл: `configs/ml/gmsc_preregistration.json`
- SHA-256 на 2026-12-14: `1da0ee00cb3c31c117b4bd8c7e6966bdec726c0690d7a772f3f100f6af00f0d8`
- Проверочная команда: `make gmsc-model-plan-check`
- Техническая спецификация: `docs/TECHNICAL_SPECIFICATION.md` §8.1–8.5
- Acceptance: `R06`, `R07`, `R14`, `V5-09`, `SCN-01`, `SCN-04`, `SCN-13`, `SCN-14`, `SCN-15`, `SUP-005`

Перед подписью повторно вычислить SHA плана. Если он не совпадает с указанным выше, поставить `NEEDS_REVISION`, пересмотреть новую версию и подписать новый точный SHA. Утверждение распространяется только на один plan SHA и его заявленный scope.

## 2. Цель и границы модели

- [ ] Утверждаю target `SeriousDlqin2yrs=1`: серьёзная просрочка 90+ дней в двухлетнем горизонте.
- [ ] Подтверждаю, что это риск целевого события, а не вероятность отказа банка, не новый скоринг одобрения и не официальная причина отказа.
- [ ] Подтверждаю, что GMSC не содержит причин отказов и не валидирует объяснение банковского отказа.
- [ ] Подтверждаю исследовательский scope; никакая публикация клиентских risk factors не разрешается одной этой формой.
- [ ] Утверждаю ограниченную обработку age/dependents: заранее заданные ablations/subgroup checks; эти признаки не могут формулироваться как недостаток клиента или рекомендация изменить возраст/число иждивенцев.

## 3. Baseline, split и CV

- Baseline: constant prior, обучающийся на prevalence соответствующего training fold — `<APPROVED / REJECTED>`.
- Сравнительный прозрачный baseline: Logistic Regression — `<APPROVED / REJECTED>`.
- Split: grouped development/calibration/locked-final = `70/15/15` — `<APPROVED / REJECTED>`.
- Группировка: полный canonical numeric feature vector; raw/canonical duplicates и sensitivity analysis — `<APPROVED / REJECTED>`.
- CV: один общий `StratifiedGroupKFold`, `5` folds, `shuffle=true`, seed `7331` для всех моделей — `<APPROVED / REJECTED>`.
- Fit preprocessing: только внутри train fold; calibration split не используется для выбора гиперпараметров/семейства — `<APPROVED / REJECTED>`.

## 4. Кандидаты и предел поиска

- Кандидаты: Constant prior; Logistic Regression; Explainable Boosting Machine; CatBoost; LightGBM; CPU-only XGBoost — `<APPROVED / REJECTED>`.
- Пять tunable families × `20` trials на каждую; максимум `100` конфигураций и `500` CV fits — `<APPROVED / REJECTED>`.
- Optuna TPE seed `7331`; первые `8` startup trials; budget не переносится между семействами — `<APPROVED / REJECTED>`.
- Ошибка trial расходует слот; неуспешный эксперимент не заменяется незаметно — `<APPROVED / REJECTED>`.
- Search spaces и bounds: точное содержимое подписанного plan SHA — `<APPROVED / REJECTED>`.

## 5. Метрики и предварительные gates CV

Primary metric: Average Precision (`average_precision_score`), без замены trapezoidal PR-AUC. Secondary: ROC-AUC, Gini, Brier, Log Loss, ECE, calibration intercept/slope, PR/ROC curves. ECE: 15 equal-frequency bins.

| Критерий из плана | Значение | Решение Model Owner |
|---|---:|---|
| Minimum AP improvement over constant prior | `+0.005` absolute | `<APPROVED / REJECTED>` |
| Minimum AP improvement for complex model over logistic | `+0.002` absolute | `<APPROVED / REJECTED>` |
| AP tie band | `0.002` absolute | `<APPROVED / REJECTED>` |
| Maximum fold AP standard deviation | `0.015` | `<APPROVED / REJECTED>` |
| Maximum ROC-AUC shortfall from best | `0.01` | `<APPROVED / REJECTED>` |
| Maximum Brier shortfall vs calibrated logistic | `0.002` | `<APPROVED / REJECTED>` |
| Maximum Log Loss shortfall vs calibrated logistic | `0.01` | `<APPROVED / REJECTED>` |
| Maximum ECE | `0.02` | `<APPROVED / REJECTED>` |

Tie-break order: LR → EBM → CatBoost → LightGBM → XGBoost. Если ни один кандидат не проходит минимальный gain — кандидата к выпуску нет. CV после поиска — selection signal, а не unbiased final estimate.

## 6. Calibration protocol

- Сравниваемые методы: none, sigmoid/Platt, isotonic.
- Selection: cross-fitted OOF predictions; Log Loss — основной критерий. Допуск относительно none: AP decrease ≤ `0.001`, Brier increase ≤ `0.002`, ECE ≤ `0.02`.
- Simplicity rule: выбирать более сложный метод при Log Loss improvement ≥ `0.005`; при Log Loss не хуже текущего простого метода более чем на `0.005` допускается Brier improvement ≥ `0.001`. Иначе оставить более простой метод: none → sigmoid → isotonic.
- Isotonic допустим только при `>=10 000` fit rows и `>=500` positives.
- После freeze base model/calibrator: base estimator fit на development; выбранный calibrator fit на calibration split.
- Locked-final никогда не используется для fit или выбора calibrator.

Решение: `<APPROVED / REJECTED>`; замечания/изменения: `<...>`.

## 7. Confidence intervals, stability, explainability и subgroups

- Paired group-bootstrap: `95%`, `2 000` replicates, seed `20261214`, canonical duplicate-vector groups — `<APPROVED / REJECTED>`.
- Attribution scale: raw margin/logit; additivity tolerance `1e-5` — `<APPROVED / REJECTED>`.
- Minimum top-group Jaccard `0.60`, sign consistency `0.80`; максимум 3 customer-visible groups, нестабильные suppress — `<APPROVED / REJECTED>`.
- Подгрупповые метрики не публикуются как сравнение при `<500` rows, `<30` positives или `<30` canonical groups — `<APPROVED / REJECTED>`.
- ABLATIONS и заранее закреплённые age/dependents/income/96/98 slices — `<APPROVED / REJECTED>`.
- Запрет делать из subgroup результаты правило одобрения/отказа банка — `<APPROVED / REJECTED>`.

## 8. Final evaluation gates и freeze

| Критерий | Значение | Решение Model Owner |
|---|---:|---|
| Minimum AP gain vs development prior baseline | `+0.005` absolute | `<APPROVED / REJECTED>` |
| Lower bound of paired group-bootstrap AP difference CI vs prior | `>=0.0` | `<APPROVED / REJECTED>` |
| Maximum Brier increase vs development prior baseline | `0.0` | `<APPROVED / REJECTED>` |
| Maximum Log Loss increase vs development prior baseline | `0.0` | `<APPROVED / REJECTED>` |
| Maximum final ECE | `0.03` | `<APPROVED / REJECTED>` |

- [ ] Locked-final открывает только отдельный approved evaluator identity, read-only, после R07 approval и freeze всех hashes.
- [ ] Повторная оценка того же locked set/plan не считается независимой.
- [ ] После просмотра locked result запрещены tuning, смена кандидата и выбор runner-up; провал означает reject и новый independent set после новой версии плана.
- [ ] Фиксируются plan/commit/source/pack/split/model/config/dependency hashes, evaluator identity и времена; публикуются только aggregate metrics/CIs.

## 9. Resource budget

- CPU only, one trial at a time, two threads per fit — `<APPROVED / REJECTED>`.
- Max process RSS `3.0 GiB` — `<APPROVED / REJECTED>`.
- Max total wall time `150 min`, max per family `30 min` — `<APPROVED / REJECTED>`.
- При превышении — безопасно остановить с `BUDGET_EXCEEDED`; не уменьшать folds/trials и не заявлять полное сравнение — `<APPROVED / REJECTED>`.
- Перед реальным запуском повторно проверить актуальный hardware/resource envelope — `<APPROVED / REJECTED>`.

## 10. Условия выдачи разрешения

- Статус Data Owner / BLK-004: `<OPEN / VERIFIED; evidence ID>`.
- Статус Security / BLK-005: `<OPEN / VERIFIED; evidence ID>`.
- Отдельный evaluator identity назначен: `<ID; evidence reference>`.
- Trust root, ключи подписи и audit anchoring согласованы: `<evidence reference>`.
- Модельный scope и все условия выше reviewed against exact plan SHA: `<evidence reference>`.

- **Решение Model Owner:** `<APPROVED / REJECTED / NEEDS_REVISION>`
- **ФИО / организация / должность:** `<...>`
- **Основание полномочий:** `<...>`
- **Подпись / evidence reference:** `<...>`
- **Дата/время (UTC):** `<ISO-8601>`
- **Срок действия / условия отзыва:** `<...>`

BLK-011 относится к письменному утверждению первой принятой/активируемой версии модели и её exact evidence, а не к предварительному разрешению каждого эксперимента. Критерии и допуски фиксируются до экспериментов; заполнение формы не закрывает BLK-004/BLK-005 и не меняет `training_authorized=false` или locked-final authorization.
