# CreditShield Core + API — журнал решений

Здесь фиксируются решения о трактовке требований и локальные архитектурные выборы. Это не замена исходному ТЗ и не подтверждение внешнего согласования. Нормативные acceptance criteria остаются в `docs/production-readiness.md`.

Статусы: `ACCEPTED_LOCAL` — принято для согласованной локальной реализации; `PENDING_EXTERNAL` — требуется утверждение владельца; `SUPERSEDED` — заменено более поздним решением.

| ID | Статус | Решение | Основание / последствия |
|---|---|---|---|
| D-001 | ACCEPTED_LOCAL | Исходное ТЗ редакции 6 — главный источник требований; аудит v6 уточняет неоднозначности и не заменяет ТЗ | Не снижать требования. Изменения требований допускаются только с явным решением и обновлением реестра |
| D-002 | ACCEPTED_LOCAL | Текущая рабочая ветка — `feat/creditshield-explanations`; локальная identity — `mamin8002 <mamin8002@yandex.ru>` | Ветки remote пока отсутствуют; не создавать самостоятельные коммиты в `main` |
| D-003 | ACCEPTED_LOCAL | Core — чистая детерминированная библиотека; API/worker/adapters находятся снаружи | Не импортировать FastAPI/ORM/system clock/LLM в Core; закреплять версии ресурсов и политику явно |
| D-004 | ACCEPTED_LOCAL | Вход модели — ровно десять признаков GMSC по §4.1; контекст банка/tenant/decision/reason не входят в feature vector | Допускают `null` только MonthlyIncome и NumberOfDependents в базовом профиле; неизвестные поля запрещены |
| D-005 | ACCEPTED_LOCAL | Fact, CreditShield risk factor и official bank reason — три независимые сущности | Ни одна модельная оценка не маскируется под официальный мотив; вероятность просрочки не называется вероятностью отказа |
| D-006 | ACCEPTED_LOCAL | Исследовательский профиль GMSC не может публиковать ML-факторы реальным клиентам банка без отдельной репрезентативной локальной validation | Валютная конвертация или совпадение имён колонок недостаточны; GMSC не размечает причины отказов |
| D-007 | ACCEPTED_LOCAL | Применить аудит v6 по V5-09: trusted preparation получает ZIP и создаёт immutable split manifest; training/working CI не получают исходный ZIP/CSV/closed labels; отдельный independent evaluator получает закрытую часть по R07 | Данные development и calibration доступны только утверждённым моделирующим job; final labels изолированы. Все artifact hashes связать в отчёте. Реализация должна технически запретить чтение закрытого набора training job |
| D-008 | ACCEPTED_LOCAL | Применить аудит v6 к конфликту Idempotency-Key и delivery_id: после auth сначала проверяется занятость ключа; ключ, связанный с иным fingerprint, даёт 409 без изменений; затем проверяется business repeat delivery_id | Для свободного ключа точный повтор ранее принятой доставки возвращает 200 с прежним receipt_id и атомарно связывает свободный ключ; запись учёта/event не повторяются. Проверка доступа имеет приоритет над любым повтором |
| D-009 | ACCEPTED_LOCAL | GET envelope имеет взаимоисключающие 200-ветви по внешнему status: QUEUED/RUNNING, SUPERSEDED, FAILED, COMPLETED/LIMITED | REVIEW_REQUIRED — только внутренний флаг. Для FINISHED внешний status = projection.status. У QUEUED/RUNNING/SUPERSEDED/FAILED нет `projection` и `delivery`; при `mode=null` delivery отсутствует |
| D-010 | ACCEPTED_LOCAL | Внутренние revision_state, phase и REVIEW_REQUIRED хранятся независимо от клиентского результата | `SUPERSEDED` не фаза. Воркер проверяет актуальность revision и сохраняет результат той же транзакцией; поздний старый результат отбрасывается |
| D-011 | ACCEPTED_LOCAL | E2E-11 использует отдельный полный положительный fixture/report, не текущую матрицу фактических результатов | Тест удаляет только лабораторную строку в копии, проверяет точный NOT_TESTED ID, возвращает строку и проверяет восстановление положительного расчёта |
| D-012 | ACCEPTED_LOCAL | E2E-05 и E2E-06 выполняются для одного bank/subject/decision/current revision | В E2E-05 политика v1 скрывает все клиентские утверждения, но оставляет read permission; в E2E-06 политика v2 разрешает один заранее заданный факт без изменения snapshot; повторная выдача подтверждает отсутствие/наличие delivery корректно |
| D-013 | ACCEPTED_LOCAL | Delivery TTL проверяется по `issued_at` сервера и времени получения первой квитанции на доверенной стороне; проверка `displayed_at` отдельна | На `received_at == expires_at` первая квитанция истекла. Допуск рассинхронизации для displayed_at задаётся политикой. Проверки используют управляемые часы, не sleep на 15 минут. Уже принятый exact repeat проходит бизнес-дедупликацию |
| D-014 | ACCEPTED_LOCAL | Минимальный нормативный набор реестра состоит из 65 стабильных именованных позиций: A01–A10 (10), R01–R16 (16), V5-01–V5-12 (12), E2E-01–E2E-11 (11), SCN-01–SCN-16 (16) | CI сверяет состав ID с baseline manifest до расчёта итогов. Допускаются тесты, покрывающие несколько IDs, но нельзя удалять/понижать обязательность без отдельного утверждённого решения |
| D-015 | ACCEPTED_LOCAL | Единственный нормативный реестр — `docs/production-readiness.md`; отчёты прогонов — отдельные CI artifacts для SHA | Не копировать описания требований в дополнительные реестры. В report фиксировать SHA, profile, hashes, evidence refs, residual risk, status |
| D-016 | ACCEPTED_LOCAL | Performance/coverage/SLA цифры §8.1 и §8.2 — предварительные цели для согласования, а не договорный SLA; обязательные запреты и лимит RAM сохраняют силу | Любое испытание должно фиксировать план, фактическое оборудование/нагрузку и измерения. Нельзя объявить availability 99.9% по короткому запуску |
| D-017 | ACCEPTED_LOCAL | Commercial metering выключен по умолчанию до письменного согласования момента учёта и правил LIMITED/FACTS_ONLY | Разрабатывается локальный профиль с явными тестовыми правилами и test receiver; никаких платежей/тарифов/биллинга |
| D-018 | ACCEPTED_LOCAL | Внешний user interface/portal/admin/dashboard/chat UI не входит в scope | Подготовить OpenAPI, примеры curl/SDK/Postman и тестового получателя, не создавать frontend |
| D-019 | ACCEPTED_LOCAL | Пустой репозиторий не даёт оснований заявлять о совместимости с неизвестным legacy API | Перед первым маршрутом/миграцией повторно обследовать remote; при появлении кода сохранить существующий контракт и оформить переход |
| D-020 | PENDING_EXTERNAL | Банковский набор десяти полей, units, missing codes, наблюдательные окна, продукт и reason catalog закрепляются только подписанным profile банка | См. BLK-007/008; до решения используется профиль исследования или явно синтетический профиль |
| D-021 | PENDING_EXTERNAL | TTL, clock skew, delivery event, late receipt, deduplication window и metering unit должны быть согласованы банком/платформой | Локальные default из ТЗ не превращаются в коммерческие правила; см. BLK-009 |
| D-022 | PENDING_EXTERNAL | Оценочные пороги risk model, explanation stability и Qwen quality должны быть утверждены ответственными владельцами до открытия locked eval | См. BLK-011/013; технический запуск не равен качественной приёмке |
| D-023 | PENDING_EXTERNAL | Production trust roots, signer allowlist, KMS/HSM, retention, recovery/SLO targets и legal review принадлежат внешним ответственным | См. BLK-014/015/017; локальная self-check не является внешним подтверждением |
| D-024 | ACCEPTED_LOCAL | По A06 Core + API поддерживает версии банковских профилей/правил и контракт адаптера модели банка, но не реализует сам адаптер и не принимает его непроверенные выводы; новая версия может выполняться в shadow без влияния на выдачу | Внешняя команда поставляет bank-model adapter; model/profile/rule versions закрепляются за расчётом; несовместимость блокирует только зависимый вывод с fallback по A01; см. P4.8 и TECH SPEC §8.7 |

## Применённые уточнения аудита v6

| Audit item | Закреплено в решении | Где реализовать/проверить |
|---|---|---|
| 01 — граница доступа к закрытой части GMSC | D-007 | V5-09, P3, негативный тест чтения закрытого файла training job |
| 02 — конфликт transport key / delivery_id | D-008 | V5-02, R02, E2E-07, конкурентные receipt tests |
| 03 — взаимоисключающие GET responses | D-009 | V5-03, OpenAPI `oneOf`, contract positive/negative tests |
| 04 — E2E-11 не должен сам менять отчёт, который проверяет | D-011 | Отдельный fixture и copy-on-write report test |
| 05 — непрерывность E2E-05 → E2E-06 | D-012 | Тот же bank/subject/decision/revision; policy v1→v2 |
| 06 — время выдачи/показа/TTL | D-013 | Frozen clock tests: issued_at, expires_at boundary, delayed request, displayed_at tolerance |
| 07 — полнота реестра до формирования результата | D-014/D-015 | Baseline IDs + negative mutation tests; no duplicate manually curated full text |

Все `ACCEPTED_LOCAL` — внутренняя архитектурная фиксация предложенного согласованного поведения, не утверждение банка или платформы. Если последующая проверка существующего API обнаружит несовместимость, требуется отдельное решение о версии/переходе; нельзя тайно менять контракт.
