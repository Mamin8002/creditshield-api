# CreditShield GMSC — предрегистрация модельных экспериментов

**Plan:** `creditshield-gmsc-risk-v1`
**Статус:** `PAUSED_BY_USER_PENDING_SOURCE_TERMS_AND_ISOLATION`
**Acceptance:** R06, R07, R14, V5-09, SCN-01, SCN-04, SCN-13, SCN-14, SCN-15, SUP-005
**Ограничение:** действует явная пользовательская пауза: не читать ZIP payload, не обучать, не проводить реальные эксперименты и не открывать locked-final labels. `training_authorized=false`, `locked_final_evaluation_authorized=false`.

## 1. Назначение

Модель оценивает только риск целевого события `SeriousDlqin2yrs=1`: серьёзная просрочка 90+ дней в двухлетнем горизонте. Это не вероятность отказа банка, не модель принятия кредитного решения и не источник официальной причины отказа. GMSC не содержит причин банковских отказов.

План зафиксирован до любых экспериментов в `configs/ml/gmsc_preregistration.json`. Его SHA-256 выводится командой `make gmsc-model-plan-check` и должен быть записан в каждый экспериментальный результат. Это локальная предрегистрация Core + API, **не подпись и не утверждение Model Owner**. Критерии/допуски должны быть заморожены до экспериментов; Model Owner утверждает первую принятую версию модели, а не каждую экспериментальную итерацию.

## 2. Доступ к данным и запрет запуска

BLK-004 остаётся OPEN только потому, что точный source reference не записан и terms-of-use для local research/training не подтверждены. По r6 §6/A10/R14 row 478 signed Data Owner manifest требуется только для production, не для local research. BLK-005 остаётся OPEN: физическая изоляция трёх trust zones и независимые negative ACL tests не доказаны. BLK-011 относится к approval первой принятой/активируемой модели, не к permission каждому эксперименту. Никакого project-owner consent на data use не зафиксировано: действует `NOT_AUTHORIZED_USER_PAUSE`. CSV/XLS payload не открывался. Реальные статистики, split packs, CV, обучение, поиск параметров, fit калибратора и финальная оценка не проводились и не должны запускаться.

Условия для первой реальной training-команды:

1. BLK-004 (local): exact ZIP SHA-256, recorded source/reference and confirmed terms-of-use permitting the specific local research/training use. Signed Data Owner manifest is production-only.
2. BLK-005: trusted preparation создаёт immutable development/calibration и locked-final packs с цепочкой source/member/pack hashes; training CI не имеет mount, credentials или filesystem/network path к raw ZIP и final labels; negative ACL tests действительно блокируют чтение.
3. R07: before the first experiment, freeze baselines, metrics, tolerances and evaluation protocol. This is a prerequisite for experiment reproducibility, not a Model Owner preapproval gate. Model Owner approval applies to the first accepted/activated model after evaluation.
4. ML dependencies закреплены в отдельной optional-группе `ml` и `uv.lock`; SHA lockfile и версии библиотек входят в run manifest. Текущий import smoke проверяет публичные классы, но не запускает fit и не доказывает готовность к обучению на реальном pack.

`scripts/prepare_gmsc_data.py` и training runner fail-closed проверяют source/terms, physical isolation evidence и explicit training authorization до чтения payload/pack; signed Data Owner manifest и Model Owner preapproval не требуются для local experiments. Read-only JSON с описанием mounts проверяется на целостность и соответствие профилю, но его поля являются декларативными и сами по себе не доказывают mount/ACL/credential isolation. Режимы файлов и каталогов `0400/0444/0700` также не доказывают физическое разделение процессов и хранилищ. BLK-005 требует независимых evidence и negative tests на целевой среде.

Наличие CLI, `training_authorized=false` или защитного Python-флага само по себе не является ACL. Реальное обучение запускается только в отдельной разрешённой training zone.

## 3. Выборки и cross-validation

До tuning фиксируются development/calibration/locked-final = 70/15/15. Группировка — полный feature vector; canonical numeric normalization объединяет численно равные записи. Raw и canonical duplicate metrics измеряются отдельно; sensitivity analysis сравнивает raw-only и canonical policy. Нельзя называть эти группы borrower clusters: идентификатора заёмщика и дат решений нет.

На development — один фиксированный `StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=7331)` набор фолдов для всех кандидатов. Модуль `adapters.modeling.folds` создаёт общий fold manifest один раз; его row-index assignments сохраняются только в приватный каталог 0700/0600, а manifest SHA и group digest привязывают их к конкретному prepared development pack. Повторная загрузка проверяет SHA, индексы, размеры, prevalence, групповую непересекаемость и точное покрытие validation rows. Все шесть модельных семейств обязаны переиспользовать этот manifest без пересоздания folds. В каждом fold imputer/scaler/любые обучаемые преобразования fit только на train part. Валидационная prevalence сохраняется; row-level split, global fit, resampling и tuning по locked-final запрещены. Если group split не даёт оба класса в каждом split, run fail-closed; row-level fallback запрещён.

Calibration 15% не используется для выбора гиперпараметров и семейства модели. Она применяется для fit уже выбранного метода калибровки после freeze. Locked final 15% остаётся недоступным до отдельного evaluator.

## 4. Кандидаты и одинаковый бюджет

Сравниваются шесть кандидатов:

| Кандидат | Задача |
|---|---|
| Constant prior | База: prevalence обучающей части каждого fold |
| Logistic Regression | Регуляризованный прозрачный baseline |
| CatBoost | Gradient boosting, ordered categorical-free numeric inputs |
| LightGBM | Histogram gradient boosting |
| XGBoost CPU-only (`xgboost-cpu`) | Histogram gradient boosting |
| Explainable Boosting Machine | Additive/interpretable boosting with native terms |

Для каждого из пяти настраиваемых семейств — ровно 20 конфигураций, 5 одинаковых grouped folds на конфигурацию: максимум 100 конфигураций и 500 CV model fits. Constant prior не тюнится. Используется seeded Optuna TPE (`seed=7331`, первые 8 trials — startup exploration, остальные TPE). Бюджет не переносится между семействами. Ошибка trial записывается и расходует слот; незаметная замена запрещена.

Пространства поиска и bounds закреплены машиночитаемо в JSON. В v1 нет early stopping по внешнему validation fold; `n_estimators`/`iterations` — параметры поиска. Класс не перевзвешивается и не ресэмплируется: все validation folds имеют естественную prevalence. Это ограничивает сравнение намеренно и сохраняет честную интерпретацию вероятностей.

## 5. Преобразования

Единственный детерминированный входной transform — `gmsc-feature-pipeline-v1`. Он сохраняет десять признаков и явные индикаторы, 96/98 не трактует как literal delinquency counts, различает null/zero income и missing dependents. Median imputation fit-ится внутри train fold; StandardScaler — только в Logistic Regression и также внутри train fold. Для деревьев масштабирование не применяется. Нет clipping ratios, глобальных статистик, fit по `cs-test.csv` или подмены missing нулём.

Фит в любом другом scope блокирует эксперимент. Все версии feature transform, imputer/scaler, порядок/тип полей и точные параметры сохраняются в model bundle.

## 6. Метрики и подбор

**Primary:** Average Precision (`average_precision_score`); не подменять trapezoidal area PR curve. **Secondary:** ROC-AUC, Gini = `2*ROC-AUC - 1`, Brier, Log Loss, ECE, calibration intercept/slope, PR/ROC curves. ECE — 15 equal-frequency bins с weighted absolute gap; сохранять число наблюдений и позитивов на bin.

Development CV model selection использует primary AP. Предварительные числовые gates указаны в JSON: минимум +0.005 AP над constant prior, maximum CV fold AP SD 0.015, ROC-AUC shortfall ≤0.01, Brier shortfall vs calibrated LR ≤0.002, Log Loss shortfall ≤0.01, ECE ≤0.02. Для сложной модели необходимо +0.002 AP над LR; в AP tie band 0.002 выбирается простая модель по порядку LR → EBM → CatBoost → LightGBM → XGBoost. Если ни одна модель не выполняет минимальный gain — release candidate отсутствует. CV после поиска — selection signal, а не unbiased estimate победителя; независимую оценку даёт только locked evaluator.

Эти пороги — **предложенные frozen criteria**, а не уже достигнутые метрики. Их необходимо заморозить до экспериментов; Model Owner утверждает первую принятую версию модели. Их нельзя менять после просмотра результатов; изменение требует новой версии плана и ещё не открытого независимого набора.

## 7. Калибровка

Сравнить none, sigmoid/Platt и isotonic на development cross-fitted OOF predictions: calibrator fit на OOF predictions остальных фолдов, оценка — на отложенном фолде. Log Loss — основной критерий; кандидат допускается только при снижении AP не более чем на 0.001, росте Brier не более чем на 0.002 и ECE не выше 0.02 относительно no-calibration baseline. Выбирается метод с наименьшим cross-fitted Log Loss. Более сложный метод допускается при улучшении Log Loss минимум на 0.005; при разнице Log Loss в пределах 0.005 в худшую сторону он может быть выбран только при улучшении Brier минимум на 0.001. Иначе сохраняется более простой метод в порядке none → sigmoid → isotonic. Isotonic не допускается при менее 10 000 fit rows или 500 positives.

После freeze base model и calibrator method финальный base estimator fit-ится на development, выбранный calibrator fit-ится на calibration split. Locked-final не используется для fit или выбора calibrator. Не подбирается approval/denial threshold.

## 8. Доверительные интервалы, подгруппы и абляции

95% percentile CIs — 2 000 paired bootstrap replicates, seed `20261214`, resampling canonical duplicate-vector groups. Это кластеры совпадающих признаков, не подтверждённые идентификаторы заёмщиков; CI не заявляется person-cluster или temporal CI.

Заранее фиксируются age bins (`age=0 anomaly`, 18–24, 25–34, 35–44, 45–54, 55–64, 65+), dependents (`0`, `1`, `2`, `3+`, missing), income missing/observed, income zero/positive, DebtRatio × income state и наличие 96/98. Для subgroup metrics требуется минимум 500 строк и 30 positive; иначе `INSUFFICIENT_SAMPLE` без сравнительного вывода.

Для frozen candidate провести абляции: full; без age и derived flags; без NumberOfDependents и missing flag; без обоих. Ни age, ни число иждивенцев не трактовать как недостаток клиента и не рекомендовать менять. GMSC не позволяет делать выводы об официальных причинах отказа.

## 9. Устойчивость и explainability

Для LR — точные вклады в logit; для CatBoost/LightGBM/XGBoost — TreeSHAP; для EBM — native terms. Reference population — development only. Проверяется additivity в raw margin/logit с absolute tolerance `1e-5`. Нельзя заявлять additivity calibrated probabilities после нелинейного calibrator.

Для стабильных групп заранее задан minimum top-group Jaccard 0.60 и sign consistency 0.80 по folds. Публиковать не более трёх устойчивых risk groups; нестабильные suppress, список не заполнять искусственно. Age/dependents не становятся клиентскими risk deficiency factors.

## 10. Выбор модели и допуски final evaluation

Модель выбирается только по development CV и calibration diagnostics, описанным выше. Locked evaluator получает frozen model/calibrator/plan один раз. Предварительные final gates: AP должен превысить prior baseline, рассчитанный по development prevalence, не менее чем на 0.005 absolute; нижняя граница paired group-bootstrap CI для AP difference должна быть выше 0; Brier и Log Loss не должны быть хуже prior baseline; ECE ≤0.03. CV-to-final deltas публикуются как generalization gap, но не используются для выбора модели. Не прошедшая candidate отклоняется. **Нельзя смотреть final result и выбирать runner-up, донастраивать параметры или повторно калибровать на нём.** После адаптации требуется новый locked set.

Отчёт final run содержит агрегированные метрики и CIs, без строковых labels/predictions/examples. Receipt связывает plan, commit, archive, prepared pack, split, model bundle, config, dependency lock, цель, runner identity и время. Один и тот же locked set/plan — один evaluation, повтор не является независимым.

## 11. Compute budget и артефакты

Reference runner: Ubuntu 26.04, Intel i9-13900HK, 20 logical CPUs, 14 GiB reported RAM. Proposed budget: CPU only, one trial at a time, two threads per fit, max RSS 3 GiB, maximum 30 min per model family / 150 min total. При превышении — остановка с `BUDGET_EXCEEDED`, без урезания folds/trials и без заявления полного сравнения. Resource budget должен быть повторно проверен перед реальным запуском, потому что свободная RAM меняется.

Inference benchmark: одинаковый development-only feature sample из 20 000 строк, 1 000 warmup rows, 5 повтора, 1 thread; report load time, p50/p95/p99, rows/sec, peak RSS, bundle bytes. Никакой label data не используется.

Registry/artifacts хранятся вне Git в `artifacts/experiments/creditshield-gmsc-risk-v1/`. В registry каждая строка связывает plan/data/split/model/config/dependency/commit hashes, runner, folds, fit-scope, metrics, calibrator, explanation additivity/stability, resources and data-zone access. `adapters.modeling.registry` проверяет JSON Schema, строгие JSON keys, права файлов, конкурентную запись и SHA-256 chain; `make gmsc-registry-check` проверяет весь журнал. Hash chain обнаруживает локальную порчу/частичную перепись, но не защищает от администратора, который переписывает весь журнал и пересчитывает цепочку. Для релизной гарантии head hash должен быть внешне закреплён в immutable audit/KMS-системе (BLK-014). В Git публикуются только schema, config, методика, templates и aggregate report после approval; raw/prepared data, labels, predictions, model weights, calibrators, private logs и evaluator data не коммитятся.

Model bundle contract закреплён в `schemas/gmsc_model_bundle_manifest.schema.json`; `adapters.modeling.bundle` проверяет feature order, transform version, content hashes, component sizes, private filesystem permissions и signed-payload digest. `make gmsc-bundle-check` намеренно отклоняет самозаявленный статус `VERIFIED`: до появления доверенных production trust roots он не может проверить подпись и всегда оставляет activation blocked.

## 12. Текущий статус

`make gmsc-model-plan-check` проверяет внутреннюю целостность плана, lockfile SHA и exact versions, но не даёт разрешения на обучение. `make ml-env-check` подтверждает версии и импорт шести семейств/инструментов; ни один estimator не fit-ился. `make gmsc-registry-check` сейчас подтверждает пустой журнал (`registry_records=0`); experiment runs не выдумывались. `make gmsc-bundle-check` проверяет content hashes, schema и feature order, но всегда блокирует activation без внешнего trust-root verifier. Experiment registry — private JSONL с schema, flock и tamper-evident hash chain; его head требует внешнего anchoring перед промышленным использованием. BLK-004/005/011 открыты, `R06`, `R07`, `R14`, `V5-09`, `SCN-14` — `NOT_TESTED`. Ни один из шести кандидатов не обучался; никакие метрики или результаты выбора ещё не получены.
