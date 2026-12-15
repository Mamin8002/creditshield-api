# CreditShield GMSC Risk Model — текущая Model Card

**Состояние:** `BLOCKED / NOT_TRAINED`
**План экспериментов:** `creditshield-gmsc-risk-v1`
**Профиль применимости:** `GMSC_RESEARCH`
**Дата проверки:** 2026-12-14

## Идентификация модели

Подготовлена предрегистрация и релизный формат model bundle, но обученная модель отсутствует.

| Поле | Состояние |
|---|---|
| Model ID/version | `NOT_TRAINED` |
| Model bundle SHA-256 | `NOT_CREATED` |
| Training commit SHA | `NOT_RUN` |
| Preregistration SHA-256 | Проверяется `make gmsc-model-plan-check` |
| Dependency lock SHA-256 | `3bd8914087f6116f4801ecf08d02954e0f3b0ad5bdf837bd6397727a41a703cd` |
| ML toolchain import smoke | `PASS` — pinned versions checked, no estimator fit |
| Model Owner R07 approval | `PENDING` |
| Independent evaluator receipt | `NOT_CREATED` |

## Предполагаемое назначение

После допуска, обучения и независимой проверки модель должна оценивать только риск события `SeriousDlqin2yrs=1`: серьёзной просрочки 90+ дней в двухлетнем горизонте в исследовательском профиле GiveMeSomeCredit.

## Недопустимое применение

Модель не принимает решение о выдаче кредита, не оценивает вероятность отказа банка и не определяет официальную причину отказа. GMSC не содержит размеченных банковских причин отказа. Само исследовательское качество на GMSC не подтверждает переносимость на российских заёмщиков и промышленную применимость.

## Источник данных и ограничения

| Атрибут | Состояние |
|---|---|
| Source ZIP SHA-256 | `e7fab05b971f058cbf73df3839bae2e16ae366de41c142c55064344c0b9ccac8` |
| ZIP metadata | `VERIFIED` |
| Подписанный admission manifest / signer trust | `BLK-004 OPEN` |
| Physical raw/training/evaluator ACL | `BLK-005 OPEN` |
| Model Owner R07 plan approval | `BLK-011 OPEN` |
| CSV/XLS payload | `NOT_READ` |
| Row/class counts, prevalence, missingness, anomalies | `NOT_MEASURED` |
| Pack filenames observed by metadata-only inventory | `PRESENT_UNVERIFIED` (`development.csv`, `calibration.csv`, `evaluator/locked_final.csv`, `split_manifest.json`) |
| Pack provenance/content hashes/validity | `UNKNOWN_NOT_INSPECTED` |

Ни одна строка CSV/XLS не читалась. Числа, указанные в техническом задании, являются только ожидаемыми ориентирами, не фактическими измерениями этой модели.

Metadata-only inventory от 2026-12-15 обнаружил четыре pack/manifest-файла в `artifacts/private-data`. Инвентаризация использовала только имена и файловые метаданные; содержимое и хеши кандидатов не читались. Их происхождение, авторизация, целостность, соответствие split policy и связь с текущей предрегистрацией неизвестны. Поэтому физическое наличие этих файлов не считается подтверждением подготовленных/допущенных наборов: real training и locked-final evaluation остаются `NOT_RUN`, model status — `NOT_TRAINED`, BLK-004/005 остаются открыты.

## Обучение и независимая оценка

| Этап | Результат |
|---|---|
| Constant prior | `NOT_RUN` |
| Logistic Regression | `NOT_RUN` |
| CatBoost | `NOT_RUN` |
| LightGBM | `NOT_RUN` |
| XGBoost CPU-only | `NOT_RUN` |
| Explainable Boosting Machine | `NOT_RUN` |
| Hyperparameter search | `NOT_RUN` |
| Calibration comparison | `NOT_RUN` |
| Development CV | `NOT_RUN` |
| Calibration fit | `NOT_RUN` |
| Locked final evaluation | `PROHIBITED_PENDING_R07_AND_ACL` |

Не создано весов, calibrator, row-level predictions, метрик или model selection. Это не нулевое качество, а отсутствие результатов.

## Метрики и ограничения

AP, ROC-AUC, Gini, Brier, Log Loss, ECE, calibration intercept/slope, 95% paired canonical-group bootstrap intervals, subgroup metrics, ablations, explainability additivity/stability и runtime metrics — `NOT_RUN`. Все заранее предложенные selection/final tolerances находятся в JSON предрегистрации и требуют письменного подтверждения Model Owner.

## Объяснимость и подгруппы

План предусматривает exact linear logit decomposition, TreeSHAP и native EBM terms, развитие только на development reference population, проверку additivity на raw model margin, stability/sign consistency и публикацию не более трёх устойчивых risk groups. Age и NumberOfDependents не должны представляться как недостаток клиента или как переменные, которые нужно менять. Ни одно объяснение пока не рассчитано.

## Среда и артефакты

ML dependency group закреплена в `uv.lock`, CPU-only XGBoost установлен. Import smoke шести модельных семейств PASS; ни один estimator не fit-ился. Shared grouped five-fold manifest generator/writer/reader прошёл только synthetic regression tests. Model bundle manifest schema и content-integrity checker готовы, но model bundle не существует, подпись/trust root отсутствуют, activation заблокирована.

Экспериментальный registry — локальный приватный JSONL с schema, flock и SHA-256 hash chain. Это защищает обычный append workflow и выявляет частичную порчу; без внешнего immutable head anchor/KMS-подписи нельзя заявлять защиту от администратора, способного переписать весь журнал.

## Готовность и утверждения

| Критерий | Состояние |
|---|---|
| R06 | `NOT_TESTED` |
| R07 | `NOT_TESTED` |
| R08 | `NOT_TESTED` |
| R14 | `NOT_TESTED` |
| V5-09 | `NOT_TESTED` |
| SCN-14 | `NOT_TESTED` |
| Engineering readiness | `BLOCKED` |
| Pilot readiness | `NOT_GRANTED` |
| Production readiness | `NOT_GRANTED` |

## Условия пересмотра Model Card

Обновить эту карточку можно только после снятия BLK-004/BLK-005/BLK-011, реального разрешённого исследования и обучения, выпуска подписанного bundle, независимой locked evaluation и утверждения Model Owner. Никакие синтетические unit tests не могут заменить эти доказательства.
