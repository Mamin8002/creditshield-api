# GiveMeSomeCredit: подготовка данных и границы доступа

**Статус на 2026-12-14:** частичная инженерная подготовка. Проверены SHA-256 и ZIP metadata; содержимое CSV/XLS не открывалось. Полная подготовка реальных данных заблокирована BLK-004 и BLK-005. Пользовательская пауза запрещает чтение payload, обучение, эксперименты и открытие locked-final. `training_authorized=false`, `locked_final_evaluation_authorized=false`.

## 1. Нормативные требования

Основной источник — `docs/TECHNICAL_SPECIFICATION.md`, §8.1–8.5 и §10.7. Приёмочные критерии — `R06`, `R07`, `R14`, `V5-09`, `SCN-13`, `SCN-14`, `SUP-005` в `docs/production-readiness.md`. Решение о трёх trust zones зафиксировано в `D-007`.

Совпадение контрольной суммы подтверждает идентичность байтов, но **не разрешает обработку содержимого**. Для local research/training r6 §6/A10/R14 row 478 требует SHA-256, записанный источник и подтверждённые terms-of-use; signed Data Owner manifest нужен только для production. BLK-005 отдельно требует фактического доказательства physical ACL/mount/credential isolation. До снятия BLK-004/005 и снятия явной пользовательской паузы разрешены только метаданные архива, разработка кода и тесты на синтетических фикстурах. Не читать, не распаковывать и не импортировать CSV/XLS из архива.

## 2. Проверка ZIP без чтения содержимого

Команда:

```bash
make gmsc-archive-audit GMSC_ZIP=/absolute/path/GiveMeSomeCredit.zip
```

`scripts/audit_gmsc_archive.py` проверяет SHA-256 файла, центральный каталог ZIP, точное allowlist имён, повторяющиеся имена, пути/символические ссылки, шифрование, алгоритм сжатия, размер и коэффициент сжатия. Она не извлекает участников архива и не читает их полезную нагрузку. Успешная команда означает только `ARCHIVE_METADATA_VERIFIED`, а не допуск данных.

Подтверждённые метаданные текущего архива:

| Участник ZIP | Сжатый размер, байт | Размер после распаковки, байт | Назначение по ТЗ |
|---|---:|---:|---|
| `Data Dictionary.xls` | 2 164 | 14 848 | Словарь семантики; содержимое не открывалось |
| `cs-test.csv` | 1 880 528 | 4 983 329 | После допуска — только schema/inference, без labels и quality metrics |
| `cs-training.csv` | 2 791 369 | 7 564 965 | После допуска — источник обучения и группового разбиения |
| `sampleEntry.csv` | 734 251 | 1 907 226 | Пример формата submission, не набор меток |

SHA-256: `e7fab05b971f058cbf73df3839bae2e16ae366de41c142c55064344c0b9ccac8`. Размер ZIP: 5 408 918 байт. Суммарный заявленный распакованный размер по центральному каталогу: 14 470 368 байт. Состав содержит ровно четыре ожидаемых имени.

## 3. Запланированное исследование реальных данных

До выдачи допуска фактические статистики не рассчитывались. Значения из ТЗ ниже — ожидаемые ориентиры, а не результаты нового измерения:

- `cs-training.csv`: 150 000 строк, 10 026 положительных и 139 974 отрицательных наблюдений;
- `cs-test.csv`: 101 503 строки без target;
- `MonthlyIncome`: 29 731 пропуск;
- `NumberOfDependents`: 3 924 пропуска;
- в каждом из трёх delinquency counters — 269 значений из `{96, 98}`.

После допуска исследование должно отдельно измерить строки/классы, null/blank, нули, нечисловые и неfinite значения, аномальные диапазоны, точные и канонические дубликаты, совместное появление 96/98, `DebtRatio` при отсутствующем/нулевом доходе и различия подгрупп. Сводка публикуется только в агрегированном виде. Не включать исходные строки, индексы, субъектные идентификаторы или закрытые метки.

## 4. Единственный feature contract и текущая семантика

Вектор содержит ровно десять полей `FEATURE_KEYS`; target, исходный индекс и банковский контекст не входят в признаки.

| Поле | Семантика по ТЗ | Правило подготовки |
|---|---|---|
| `RevolvingUtilizationOfUnsecuredLines` | Баланс к лимитам соответствующих unsecured credit lines; значения выше 1 допустимы | Не обрезать до 1; экстремумы только диагностировать |
| `age` | Полные годы; ноль в архиве помечен в ТЗ как аномальный | Сохранять исходное значение и добавить флаг `age__is_zero_suspect` |
| `NumberOfTime30-59DaysPastDueNotWorse` | Число эпизодов 30–59 дней за двухлетний горизонт | Значения 96/98 не трактовать как число эпизодов; добавить отдельные индикаторы |
| `DebtRatio` | Отношение monthly debt payments, alimony и living costs к gross monthly income по описанию ТЗ; не официальный ПДН | Сохранять без clipping; не вычислять платёж как `DebtRatio × MonthlyIncome` |
| `MonthlyIncome` | Ежемесячный доход в единицах датасета, единицы требуют подтверждения | `null` и `0` различать; не объявлять единицу рублём |
| `NumberOfOpenCreditLinesAndLoans` | Число открытых кредитов и линий, включая карты | Не смешивать с недвижимыми кредитами без подтверждения семантики |
| `NumberOfTimes90DaysLate` | Число эпизодов 90+ дней; точные даты не выводить | Значения 96/98 помечать как сомнительные коды |
| `NumberRealEstateLoansOrLines` | Число займов/линий недвижимости | Сверять с общим числом только при одинаковом определении |
| `NumberOfTime60-89DaysPastDueNotWorse` | Число эпизодов 60–89 дней за двухлетний горизонт | Значения 96/98 помечать как сомнительные коды |
| `NumberOfDependents` | Иждивенцы без заёмщика | Пропуск сохранять отдельно от нуля |

Формулировки в таблице перенесены из ТЗ. Они ещё не сверены с содержимым `Data Dictionary.xls`; банковские definitions/units/windows/missing codes не утверждены (BLK-007).

## 5. Общий train/serve feature transformer

`creditshield.domain.gmsc_features.transform_gmsc_features` — чистая детерминированная функция с версией `gmsc-feature-pipeline-v1`. Она принимает ровно десять полей по исходным именам и используется как единственная точка семантического преобразования для будущих training и inference adapters.

Правила текущей локальной реализации:

- сохраняет порядок исходных десяти признаков;
- `96` и `98` в трёх delinquency counters преобразует в `null` для числового значения и добавляет соответствующие `is_special_96` / `is_special_98` флаги;
- различает отсутствующий и нулевой `MonthlyIncome`, отсутствующий `NumberOfDependents`;
- сохраняет возраст 0 и добавляет диагностический флаг;
- оставляет `DebtRatio` неизменным, а состояние дохода явно кодирует общими `MonthlyIncome__is_missing` / `MonthlyIncome__is_zero` flags для корректного совместного анализа;
- не выполняет imputation, scaling, clipping, feature selection или fit статистик.

Любая обучаемая операция (imputer, scaler, outlier bounds, selector, reweighting) должна fit-иться только внутри train части соответствующего CV fold и сериализоваться вместе с моделью. Serving должен применять сохранённый bundle, а не обучать preprocessing на входном запросе. Версия transformer и порядок полей должны входить в model manifest.

## 6. Групповое стратифицированное разбиение и leakage

`creditshield.domain.grouped_split.grouped_stratified_split` подготовлен как детерминированный allocator для пропорций 70/15/15. Он группирует полные feature vectors по каноническому числовому представлению, сохраняет раздельные счётчики raw/canonical duplicates и распределяет целые группы, балансируя число строк и классов. `check_split_leakage` независимо проверяет непересечение raw/canonical vectors и однократное назначение каждой строки.

Allocator завершится ошибкой, если group constraints делают любую часть пустой или не позволяют оставить оба класса в каждой части. Он не переходит к row-level split ради красивой prevalence.

Группировка по canonical vector нужна, чтобы форматные варианты вроде `0.94` и `0.940` не оказались в разных частях. Это локальное решение `D-051`; чувствительность результата к raw-vs-canonical policy должна быть измерена на разрешённом датасете до freeze. Seed и хеши будущего split manifest должны фиксироваться.

На development ещё потребуется 5-fold grouped stratified CV. Все fitted transforms — строго внутри train fold. Без надёжного borrower ID и decision dates временную независимость не заявлять. Закрытая часть не открывалась. При этом metadata-only inventory от 2026-12-15 обнаружил в `artifacts/private-data` файлы с именами `development.csv`, `calibration.csv`, `evaluator/locked_final.csv` и `gmsc/manifests/split_manifest.json`. Их содержимое, происхождение, хеши и соответствие текущей предрегистрации не проверялись. Поэтому утверждать, что split packs физически отсутствуют, больше нельзя; их валидность и допуск остаются `UNKNOWN/BLOCKED` до закрытия BLK-004/005.

## 7.1. Metadata-only inventory anomaly (2026-12-15)

Скрипт `scripts/audit_gmsc_artifact_presence.py` использует только `lstat`/метаданные файловой системы и сравнение имён. На момент проверки обнаружены четыре кандидата: три CSV-пака (`development.csv`, `calibration.csv`, `evaluator/locked_final.csv`) и `split_manifest.json`; model weights/artifacts не обнаружены. Файлы не открывались, не читались, не хешировались, не копировались и не изменялись. Результат `INCONSISTENT` означает только расхождение физического наличия файлов с прежними документами и paused preregistration. Он **не** подтверждает, кто и когда создал файлы, законность доступа, целостность/содержимое, подготовку по текущей методике, корректность разделения или физическую изоляцию. До установления provenance и ACL не использовать эти файлы.

## 7. Три trust zones и условия допуска

1. **Trusted preparation:** после BLK-004 (exact SHA-256 + recorded source + confirmed terms-of-use) отдельная доверенная задача читает исходный ZIP по allowlist, проверяет schema/labels и строит неизменяемые манифесты с цепочкой source/member/pack hashes. Подписанный Data Owner manifest здесь не требуется; он обязателен для production. Задача создаёт отдельные development/calibration и locked final packs.
2. **Training + working CI:** получает только development/calibration pack. Исходный ZIP, `cs-training.csv` до подготовки, locked storage и final labels физически недоступны; read-only/ACL/container mount и отрицательные тесты обязательны. Флаг в коде не является границей безопасности.
3. **Independent evaluator:** отдельная роль/задача получает read-only доступ к locked final pack только по утверждённому R07 plan. Каждый run фиксирует commit SHA, data/model/config hash, goal и runner. Возвращается только агрегированный отчёт. После tuning по результатам требуется новый locked set.

Для снятия блокеров необходимы:

- **BLK-004 / R14 (local):** точный ZIP SHA-256, записанный источник/поставка и подтверждение terms-of-use, разрешающих локальное исследование и обучение. Не требовать Data Owner signature или signed manifest для local profile. Production profile отдельно требует signed Data Owner manifest, trusted signer/trust root, purpose/environment/member scope, expiry и revocation.
- **BLK-005 / V5-09:** фактически отдельные raw/preparation, training и evaluator identities/resources; training CI без доступа к raw ZIP и locked pack; исполняемые негативные filesystem/mount/credential ACL tests и их логи; source→pack provenance связан хешами. Декларативная форма или конфигурация не заменяет техническое доказательство.
- **BLK-011 / R07:** критерии и допуски должны быть заморожены до экспериментов. Model Owner утверждает первую принятую версию модели, а не каждую экспериментальную итерацию; locked-final доступ остаётся отдельным evaluator-only процессом после freeze по R07.
- **BLK-012:** для проверки объяснения официальных причин требуется отдельная банковская разметка; GMSC не содержит причин отказа.

## 8. Выполненные автоматические проверки

Текущие unit-тесты используют только синтетические записи и ZIP fixtures:

- metadata audit: точный allowlist, hash mismatch, traversal/extra files, duplicate ZIP names;
- feature transform: все 96/98 поля, null-vs-zero, age zero, значения ratios выше 1, строгая валидация;
- grouped split: воспроизводимость, приблизительная стратификация, raw/canonical duplicates, уникальное покрытие строк и негативный leakage test.

Эти тесты проверяют механику, а не свойства настоящего GiveMeSomeCredit. `R06`, `R07`, `R14` и `V5-09` остаются `NOT_TESTED`; metadata audit не заменяет полную приёмку. Текущая пауза пользователя остаётся активной: не читать ZIP payload, не тренировать и не запускать эксперименты, не открывать locked-final labels.
