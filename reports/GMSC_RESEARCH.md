# GiveMeSomeCredit — отчёт исследования данных

**Дата:** 2026-12-14
**Статус:** `PARTIAL / REAL_DATA_ANALYSIS_BLOCKED`
**Профиль:** `GMSC_RESEARCH`
**Репозиторий:** `feat/creditshield-explanations`

## Резюме

Реальный `GiveMeSomeCredit.zip` присутствует локально; SHA-256 и metadata ZIP совпадают с ожидаемыми значениями из ТЗ. Содержимое `cs-training.csv`, `cs-test.csv`, `Data Dictionary.xls` и `sampleEntry.csv` не читалось и не извлекалось. Причина — BLK-004 (источник не записан и terms-of-use не подтверждены для local research) и BLK-005 (не доказана фактическая ACL/mount/credential изоляция). Подписанный Data Owner manifest не требуется для local research по r6 §6/A10/R14 row 478; он требуется для production. Дополнительно действует явная пользовательская пауза на payload access, обучение, эксперименты и locked-final labels. Поэтому эмпирические результаты отсутствуют.

Ниже приведены только проверенные сведения о ZIP и явно отделённые ожидания из ТЗ. Синтетические unit tests не выдаются за результаты исследования данных.

## 1. Контрольная сумма и структура архива

| Проверка | Результат |
|---|---|
| SHA-256 | `e7fab05b971f058cbf73df3839bae2e16ae366de41c142c55064344c0b9ccac8` — совпадает с ТЗ |
| Размер ZIP | 5 408 918 байт |
| Число участников | 4 — совпадает с точным allowlist |
| Сумма uncompressed sizes по ZIP metadata | 14 470 368 байт |
| Повторяющиеся имена / посторонние файлы | Не обнаружены |
| Чтение CSV/XLS payload | Нет |
| Recorded source reference | Не записан / не подтверждён |
| Terms-of-use для local research | Не подтверждены |
| Physical ACL/mount/credential isolation | Не доказана (BLK-005) |
| Signed Data Owner manifest | Не требуется для local research; обязателен для production |

| Имя | Compressed bytes | Uncompressed bytes |
|---|---:|---:|
| `Data Dictionary.xls` | 2 164 | 14 848 |
| `cs-test.csv` | 1 880 528 | 4 983 329 |
| `cs-training.csv` | 2 791 369 | 7 564 965 |
| `sampleEntry.csv` | 734 251 | 1 907 226 |

Команда проверки: `make gmsc-archive-audit GMSC_ZIP=GiveMeSomeCredit.zip`. Результат подтверждает только идентичность файла и безопасный состав ZIP, а не допуск содержимого.

## 2. Размеры и классы — ожидаемые значения ТЗ, не измерения

| Набор | Ожидание в ТЗ | Фактически измерено в этой работе |
|---|---:|---|
| `cs-training.csv` rows | 150 000 | BLOCKED |
| Target = 1 | 10 026 | BLOCKED |
| Target = 0 | 139 974 | BLOCKED |
| `cs-test.csv` rows | 101 503 | BLOCKED |
| `cs-test.csv` labels | отсутствуют | содержимое не проверялось |

Класс-положительная доля, prevalence, schema/header, фактическое количество строк и согласованность target не пересчитывались.

## 3. Пропуски, аномалии, дубликаты и специальные коды

| Объект исследования | Ожидание из ТЗ | Результат исследования |
|---|---:|---|
| Пропуски `MonthlyIncome` | 29 731 | BLOCKED — не проверено |
| Пропуски `NumberOfDependents` | 3 924 | BLOCKED — не проверено |
| Значения из `{96,98}` в каждом delinquency counter | 269 суммарных значений на поле по формулировке ТЗ | BLOCKED — не проверено; распределение 96/98 между собой неизвестно |
| Raw duplicates | требуется измерить | BLOCKED |
| Canonical numeric duplicates | требуется измерить отдельно | BLOCKED |
| `age=0`, extreme ratios, extreme `DebtRatio` | требуют диагностики | BLOCKED |
| `DebtRatio` при null/zero income | требуется совместный анализ | BLOCKED |

Не удалялись строки, не выполнялась импутация, не создавались искусственные распределения и не строились графики без разрешённых фактических агрегатов.

## 4. Семантика десяти признаков

Реестр описаний и текущие правила преобразования приведены в [`docs/GMSC_DATA_PREPARATION.md`](../docs/GMSC_DATA_PREPARATION.md). Они отражают согласованную спецификацию, но не были перепроверены по `Data Dictionary.xls`, поскольку словарь не открывался. В частности, единицы `MonthlyIncome` не переводятся в рубли, `DebtRatio` не считается официальным ПДН, а произведение `DebtRatio × MonthlyIncome` не интерпретируется как платёж.

## 5. Конвейер и leakage checks

Подготовлены:

- `gmsc-feature-pipeline-v1` — единый детерминированный train/serve transform;
- семантические индикаторы для 96/98, пропуска/нуля дохода, пропуска dependents и `age=0`;
- canonical grouped 70/15/15 allocator с раздельной диагностикой raw/canonical duplicates;
- `check_split_leakage`, проверяющий, что каждая строка назначена ровно один раз и raw/canonical vectors не пересекаются между split;
- metadata-only ZIP audit и синтетические регрессионные тесты.

Реальный split, pack manifest и хеши разделённых частей не выпускались. 5-fold development CV, fit preprocessors в fold, независимое открытие final set и physical ACL proof не выполнялись.

## 6. Независимая оценка и ограничения

Итоговая выборка не создавалась и не открывалась. Обучение модели, настройка, baseline, калибровка и оценка не запускались. `R06`, `R07`, `R14`, `V5-09` остаются `NOT_TESTED`.

## 6.1. Metadata-only inventory anomaly (2026-12-15)

Отдельная инвентаризация только файловых метаданных обнаружила `development.csv`, `calibration.csv`, `evaluator/locked_final.csv` и `split_manifest.json` в `artifacts/private-data`. Содержимое CSV/JSON не открывалось, не парсилось и не хешировалось; происхождение файлов и их авторизация неизвестны. Поэтому формулировка «физически созданных pack-файлов нет» не подтверждается и не используется. При этом ни один допустимый model experiment/fit/locked-final evaluation не запускался, registry остаётся пустым, а сами найденные файлы не считаются доверенными или допущенными наборами. См. BLK-005 и `scripts/audit_gmsc_artifact_presence.py`.

GMSC содержит исход целевого события серьёзной просрочки, но не официальные причины банковского отказа. Качество угадывания официальных причин на нём оценить нельзя; для этого нужна отдельная банковская разметка (BLK-012). Переносимость на локальный банковский профиль также не подтверждена.

## 7. Блокировки и необходимые входы

1. **BLK-004:** точная запись источника и подтверждение terms-of-use, разрешающих local research/training; подписанный Data Owner manifest не требуется для local profile, только для production.
2. **BLK-005:** фактическая физическая граница raw/training/evaluator, training CI без mount/credentials к raw ZIP и locked pack, отрицательные ACL-тесты с логами.
3. **BLK-011:** Model Owner approval первой принятой/активируемой версии модели. По §5.3 r6 критерии замораживаются до экспериментов, но preapproval каждого эксперимента не требуется.
4. **BLK-007 / BLK-012:** подтверждённые банковские definitions/units/windows/missing codes и отдельная разметка официальных причин при необходимости такого исследования.

**Вывод:** доступность и байтовая целостность ZIP подтверждены. Исследование фактического содержимого, распределений, пропусков, аномалий, семантики по словарю и оценочных разбиений не выполнялось. Пользовательская пауза сохраняется; `training_authorized=false` и `locked_final_evaluation_authorized=false`. Этот отчёт не является доказательством качества модели или готовности к обучению.
