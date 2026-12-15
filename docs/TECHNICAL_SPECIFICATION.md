# CreditShield Core + API — согласованная техническая спецификация

**Версия документа:** 1.0-prep
**Исходный нормативный источник:** `CreditShield-Agent.md`, редакция 6, SHA-256 `809ed56538680fc20f55fcf23dba66983b6c6ae7c99ed29d05cd7519599b9ed3`
**Аудит:** `CreditShield-Audit-v6.md`, 13.12.2026, SHA-256 `fafe6b7546e30bc6fee319f959dd3469e5065e0004e34f98c823d2037e92d3bd`
**Статус:** согласованная проектная редакция для реализации; банковские/платформенные/инфраструктурные решения, помеченные как внешние, ещё не утверждены.

## 0. Назначение, приоритет источников и управление изменениями

1. Главный источник требований на всём протяжении разработки — исходное ТЗ редакции 6. Настоящий документ систематизирует его положения и уточняет только неоднозначности, выявленные аудитом v6. Он не отменяет и не снижает исходные требования.
2. При расхождении краткого описания с исходным ТЗ применяются исходные требования редакции 6 и зарегистрированные решения из `DECISIONS.md`. Изменение требований допустимо только как явное решение с владельцем, обоснованием, версией и обновлением `docs/production-readiness.md`.
3. Единственный нормативный реестр требований и приёмочных критериев — `docs/production-readiness.md`. Все тесты, планы, отчёты и другие документы ссылаются на стабильные ID. Копии полного текста реестра в других местах запрещены.
4. `ACCEPTED_LOCAL` в `DECISIONS.md` означает выбор детерминированного поведения для локальной реализации. Это не является подписью или согласием банка, платформы, владельца модели либо инфраструктурной команды.
5. Предварительные показатели нагрузки/покрытия/доступности не являются договорным SLA до утверждения владельцами. Запреты на недостоверное объяснение, раскрытие и подмену модели остаются обязательными независимо от целевых показателей.

## 1. Продуктовая цель и корректность объяснений

CreditShield обрабатывает **уже состоявшийся отказ** по запросу доверенного сервера банка/МФО. Он предоставляет проверяемое объяснение, разрешённые рекомендации и, если входы достаточны, условные математические сценарии. Банк сохраняет ответственность за кредитное решение, исправление данных, рассмотрение обращения и пересмотр.

Три сущности должны быть раздельны во всех слоях:

| Сущность | Подтверждение | Допустимая формулировка |
|---|---|---|
| Факт анкеты | Проверенное значение на момент решения и источник | «По переданным данным использовано 94% лимита» |
| Фактор риска CreditShield | Воспроизводимый вклад собственной модели в прогноз риска просрочки | «Этот показатель повысил оценку риска в модели CreditShield» |
| Официальная причина | Разрешённый однозначный код/основание итогового решения банка | «Банк указал эту причину» |

Запрещено:

- выдавать вероятность SeriousDlqin2yrs за вероятность отказа;
- выдавать вклад признака в прогноз за настоящую причину решения банка;
- выдавать изменение прогноза за обещание одобрения или изменения решения;
- формулировать «банк, вероятно, отказал из-за…» на основании одного прогноза;
- выдумывать новый платёж, сумму заявки, кредитный лимит в деньгах, сумму погашения, даты просрочек, причину банка или срок одобрения;
- обещать «когда одобрят» или прогнозировать approval/decline.

Если нет опубликованного банковского кода, но доступны другие разрешённые утверждения, клиенту явно сообщается: **«Точная причина отказа неизвестна»**. Если после фильтрации не осталось ни одного допустимого утверждения, возвращается нейтральное **«Объяснение сейчас недоступно»**.

## 2. Scope и границы команд

### 2.1. Команда Core + API

- Самостоятельная Python-библиотека CreditShield Core, доменная модель, доказательства, объяснения и сценарии.
- Подготовка данных, обучение/оценка и lifecycle собственной модели риска GMSC.
- Объяснение факторов модели и проверяемые проекции.
- Русскоязычный диалоговый адаптер локальной Qwen3 на CPU.
- REST API, авторизация доверенных интеграций, tenant isolation, хранение, revision, worker, квитанции, локальный учёт использования, outbox, review lifecycle и audit.
- PostgreSQL schema/migrations/roles/RLS, Docker Compose, локальный worker, CI, health, метрики, трассировки, инструкции и integration contracts.

### 2.2. Не входит в scope

Не разрабатывать и не менять чужие репозитории: website, frontend, кабинеты банка, личные кабинеты, админку, dashboard, widget, web chat UI, браузерную авторизацию, регистрацию организаций через UI, биллинг, тарифы, выставление счетов/платежи, внешние банковские адаптеры и платформенную эксплуатацию Kafka/Kubernetes/оркестрации/серверов. Не добавлять API-маршруты управления платформой ради будущих экранов. Для интеграции поставляются OpenAPI, JSON, curl/SDK/Postman примеры, инструкции и тестовый получатель событий.

Не создавать новый скоринг для одобрения или отказа. Если при последующей инвентаризации появится действующий legacy API/scoring, найти его потребителей, сохранить совместимость либо описать версионированный переход; не удалять существующие функции и данные без согласования.

## 3. Архитектура и технологические ограничения

### 3.1. Два логических слоя

**CreditShield Core** — локальная Python-библиотека. При фиксированных типизированных входах и фиксированных версиях ресурсов она детерминирована, без HTTP, ORM/БД, системных часов и внешней LLM. Основные операции:

- `explain(snapshot, policy, catalog)`;
- `simulate(snapshot, changes, policy)`;
- `verify(result, evidence, policy)`.

**CreditShield API** отвечает за service auth, tenant isolation, snapshots/revisions, запуск Core, очередь, чтение клиентских/банковских проекций, вопросы, сценарии, запросы проверки, audit и эксплуатационные проверки.

### 3.2. Слои кода

В `src/` логические пакеты `domain`, `core`, `application`, `adapters`, `api`, `worker`. Core не импортирует FastAPI, SQLAlchemy или инфраструктурные адаптеры. Application управляет транзакциями и вызовами. Adapters отвечают за БД, каталоги, модельные артефакты и внешние контракты. Не дробить каждый модуль в сетевой сервис.

### 3.3. Стек и локальная среда

Сохранять совместимый стек, если он обнаружится в репозитории. Так как исходный remote пуст, при bootstrap использовать Python, FastAPI, Pydantic, SQLAlchemy, Alembic, PostgreSQL, pytest, Hypothesis, Ruff и проверку типов с зафиксированными совместимыми версиями.

Docker Compose должен запускать API, PostgreSQL и отдельный процесс worker. Qwen/llama-server — отдельный внутренний процесс/опциональный профиль. Базовые API/Core/FACTS_ONLY tests должны работать без Redis, GPU, внешней LLM, облака, веб-платформы, Kafka и Kubernetes. Для очереди допустим PostgreSQL-backed устойчивый механизм или уже существующий брокер; для нового локального проекта не добавлять обязательный Redis.

## 4. Интеграционный API-контракт

Прежде чем добавлять маршруты, повторно проверить опубликованные маршруты. В текущем baseline remote пуст, поэтому нижеследующая схема — исходный контракт для нового API. Если позже будет найден legacy endpoint, сохранить его либо версионировать несовместимое изменение. Не создавать дубли.

| Метод | Путь | Поведение |
|---|---|---|
| POST | `/v1/decisions` | Принять уже состоявшийся отказ и неизменяемый snapshot; 201 + внутренний ID |
| POST | `/v1/decisions/{id}/explanations` | Создать задание; 202 + ID + `Location` для опроса |
| GET | `/v1/explanations/{id}` | Текущая разрешённая проекция/status; не создаёт учёт |
| POST | `/v1/decision-contexts` | Зарегистрировать immutable trusted context |
| POST | `/v1/decisions/{id}/revisions` | Исправить snapshot по R03 |
| POST | `/v1/explanations/{id}/delivery-receipts` | Принять подтверждение показа банком по R01/V5-02 |
| POST | `/v1/explanations/{id}/scenarios` | Пересчитать допустимые изменения без изменения исходного snapshot |
| POST | `/v1/explanations/{id}/questions` | Уточнить в границах разрешённых фактов конкретного explanation |
| POST | `/v1/explanations/{id}/reviews` | Зарегистрировать несогласие с данными/объяснением |
| GET | `/v1/reviews/{id}` | Доступный заявителю статус проверки |
| GET | `/health/live` | Проверка жизни процесса |
| GET | `/health/ready` | Готовность обязательных зависимостей без раскрытия конфигурации |

`POST /v1/explanations/{id}/questions` принимает `oneOf`: свободный вопрос `{ "message": "Что означает 94%?" }` или типизированное намерение с параметрами. Поддерживаются вопросы о причине, расчёте, доступных действиях и спорных данных. Для неизвестной темы возвращается список доступных тем. Универсальный чат-сервис не создаётся.

Для запросов проверки: использовать существующий банковский callback/исходящее событие или надёжный outbox. Строго различать `CREATED`, `QUEUED`, `DELIVERED` и фактическое `IN_REVIEW`. Не сообщать о доставке без подтверждения банка.

### 4.1. Основной request schema

По умолчанию банк передаёт ровно десять признаков. Факт отказа — назначение операции, не поле модели. Базовый request body плоский и содержит все десять точных CSV names:

```json
{
  "RevolvingUtilizationOfUnsecuredLines": 0.94,
  "age": 34,
  "NumberOfTime30-59DaysPastDueNotWorse": 3,
  "DebtRatio": 0.72,
  "MonthlyIncome": 85000,
  "NumberOfOpenCreditLinesAndLoans": 7,
  "NumberOfTimes90DaysLate": 1,
  "NumberRealEstateLoansOrLines": 1,
  "NumberOfTime60-89DaysPastDueNotWorse": 2,
  "NumberOfDependents": 2
}
```

- Все десять keys обязательны. Только `MonthlyIncome` и `NumberOfDependents` допускают `null` в базовом профиле.
- OpenAPI: `additionalProperties: false`, конкретные типы, nullable и ограничения. Булевы значения не считаются числами. Неизвестные поля, index, target, незаявленные единицы, NaN/Infinity и malformed numeric input запрещены.
- Все счётчики — целые неотрицательные значения по профилю. Отношения могут быть больше 1; нельзя автоматически клиппировать их до единицы.
- `cs-training.csv` NA на этапе импорта — `null`; доход нельзя заменять нулём; строки с пропусками нельзя целиком удалять.
- Tenant/org, permissions, units, product profile и disclosure policies берутся из доверенной конфигурации/service identity, а не из произвольного `tenant_id`.
- Внешний ID решения, момент принятия решения, банковские коды и дополнительные суммы — отдельные доверенные метаданные вне feature vector. Не подменять неизвестный `decision_at` значением `received_at`.
- При отсутствии устойчивого external decision ID две заявки с одинаковыми десятью значениями не объединять.
- Для клиентской выдачи требуется проверенная subject binding. Без неё разрешён только изолированный тестовый профиль.

### 4.2. Errors и совместимость

Единая ошибка содержит machine `code`, безопасный `detail`, `trace_id` и допустимые сведения о полях. Описать HTTP 400/401/403/404/409/422/429/503, `Retry-After`, повторяемость и скрытие существования чужих объектов. Ошибки не должны требовать разбора текста. Использовать стабильные `operationId`, максимальные размеры, precision, timezone, required/nullable и версионирование контракта.

Базовый каталог кодов HTTP-контракта: `400 INVALID_REQUEST`, `401 UNAUTHENTICATED`, `403 PERMISSION_DENIED`, `404 RESOURCE_NOT_FOUND`, `409` — доменный код конфликта (включая `IDEMPOTENCY_CONFLICT`, `REVISION_CONFLICT`, `REVISION_SUPERSEDED`, `DELIVERY_CONFLICT`, `EVENT_CONFLICT`), `422 VALIDATION_ERROR`, `429 RATE_LIMITED`, `500 INTERNAL_ERROR`, `503 DEPENDENCY_UNAVAILABLE`. В теле `trace_id` совпадает с серверным `X-Request-ID`; пользовательские correlation headers не принимаются как источник request ID. `Location` содержит фактический URI, а не примерный ID из документации.

### 4.3. Клиентская projection

Projection — отдельное представление с allowlist разрешённых полей. Пример LIMITED/FACTS_ONLY (только синтетическая деградация):

```json
{
  "id": "exp_demo_1",
  "status": "LIMITED",
  "mode": "FACTS_ONLY",
  "official_reasons": [],
  "official_reason_status": "UNAVAILABLE",
  "risk_factors": [],
  "facts": [{"field": "RevolvingUtilizationOfUnsecuredLines", "value": 0.94}],
  "model_status": "UNAVAILABLE",
  "summary": "Точная причина отказа неизвестна. По переданным данным использовано 94% кредитного лимита. Оценка модели сейчас недоступна.",
  "recommendations": [],
  "capabilities": {"risk_simulation": false, "bank_decision_simulation": false}
}
```

Это пример только для проверки schema, не доказательство реального вычисления. Успешный COMPLETED с факторами модели должен быть получен запуском обученного и закреплённого artifact; прогноз/порядок вкладов вручную не записываются.

В COMPLETED указываются `model_version` (null, если модель не использовалась), applicability, разрешённые `risk_factors` с `code`, `direction`, `title`, `explanation` и ссылками на разрешённые `facts`. Для recommendation обязательно `related_factor` или `related_reason`. Сырые contributions, внутренние evidence, прогноз риска и диагностика по умолчанию не выдаются клиенту.

В защищённой диагностике отдельно указываются target event, horizon, scale, calibrator version и validation scope. Не возвращать `verdict` и `approval_probability`. Внутренние коды `NOT_PROVIDED`, `UNKNOWN_CODE`, `RESTRICTED`, `REVIEW_REQUIRED`, `MODEL_SUPPORTED`, `INSUFFICIENT`, `CONFLICT` доступны только защищённой диагностике. Клиент получает только `CONFIRMED` или нейтральное `UNAVAILABLE`.

## 5. Disclosure modes, статусы и GET envelope

### 5.1. Режимы A01

После фильтрации по текущим правам выбирается ровно один основной mode:

1. `VERIFIED` — осталась хотя бы одна подтверждённая официальная причина банка;
2. иначе `INDEPENDENT` — есть доступный проверенный и разрешённый модельный вывод CreditShield;
3. иначе `FACTS_ONLY` — есть разрешённые факты/проверенные расчёты без опубликованной причины и модельного вывода.

Официальные причины и модельные факторы всегда отдельные массивы. Наличие обоих не означает конфликт. Неизвестный/закрытый код не должен оставлять признак скрытого основания; неизвестный код направляется на внутреннюю проверку.

### 5.2. R04: нейтральная клиентская проекция

- Для одинаковых разрешённых фактов отсутствующая причина и закрытая причина должны иметь одинаковое клиентское представление (без случайных ID/time).
- Не сообщать «банк не передал причину», если этого не доказано. Клиентский статус причины — `UNAVAILABLE`.
- Конфликт доказательств исключает только затронутые утверждения; независимые разрешённые факты могут остаться.
- Если нет ни одного допустимого утверждения: HTTP 200, `status=LIMITED`, `mode=null`, пустые массивы, `official_reason_status=UNAVAILABLE`, capabilities отключены, summary «Объяснение сейчас недоступно». Не создавать обращение автоматически.
- Если есть факт без причины — summary явно сообщает «Точная причина отказа неизвестна».
- Ожидаемый разрешённый компонент недоступен — частичный ответ LIMITED. Опциональный неиспользуемый компонент не понижает статус.
- Отсутствие авторизации — отдельная ошибка, не LIMITED.
- При каждом повторном GET/вопросе/сценарии/чтении истории projection строится заново по текущим правам; исторический внутренний результат не переписывается.

### 5.3. V5-03: независимые внутренние состояния

Хранить независимо:

- `revision_state`: `CURRENT` или `SUPERSEDED`;
- `phase`: `QUEUED → RUNNING → FINISHED | FAILED`; временный сбой допускает `RUNNING → QUEUED` в пределах retry budget;
- internal flag `REVIEW_REQUIRED`.

`SUPERSEDED` не является фазой. Завершение расчёта не фиксирует клиентские права. Для устаревшей revision остановить планирование, а поздний write worker запретить атомарной проверкой revision/version в той же транзакции. Внутренний `REVIEW_REQUIRED` не сериализуется клиенту и не образует отдельную schema branch.

### 5.4. Аудит v6: взаимоисключающие GET branches

Для HTTP 200 OpenAPI использует непересекающиеся ветви `oneOf` по внешнему status:

| Внешний status | Terminal | Projection | Delivery | Условия |
|---|---:|---|---|---|
| `QUEUED` / `RUNNING` | false | Отсутствует | Отсутствует | `poll_after_ms > 0`; никаких финальных клиентских данных |
| `SUPERSEDED` | true | Отсутствует | Отсутствует | Нельзя читать текущий результат, получать delivery token или опрашивать его как текущий |
| `FAILED` | true | Отсутствует | Отсутствует | `code=COMPUTATION_FAILED`, нельзя маскировать пустой projection |
| `COMPLETED` / `LIMITED` | true | Обязательна | Опциональна по V5-01/02 | Для финального ответа `projection.status == envelope.status` |

`REVIEW_REQUIRED` проверяется парными тестами для каждой применимой фазы и не меняет публичную форму ответа. Смешанные ответы RUNNING с delivery, FAILED с projection, COMPLETED с nested LIMITED, SUPERSEDED с projection — недействительны. Если `projection.mode=null`, поле `delivery` отсутствует. Ошибки обязательных зависимостей/карантина дают 503 без защищённых данных, при этом live доступен. Недоступность и отсутствие прав должны быть неразличимы для чужого объекта в разрешённых случаях.

Для доступной старой revision разрешено архивное чтение с historical marker и текущей filtering; новые explanation, сообщения, сценарии и reviews на старом снимке — 409 `REVISION_SUPERSEDED`. Точный повтор уже принятой команды обрабатывается R02 без повторного исполнения.

## 6. Контекст, revision, canonicalization и идемпотентность

### 6.1. Trusted Decision Context (A02)

Контекст содержит организацию/интеграцию, subject binding, продукт, profile version, согласованные units/windows, источник и trusted metadata. Контекст не входит в матрицу признаков. Регистрация через `POST /v1/decision-contexts` возвращает устойчивый ID. Основной запрос ссылается через `Decision-Context-Id` или совместимый эквивалент. Контекст связан с org, subject, profile и data hash; его нельзя привязать повторно к иному телу/субъекту. При конфликте — 409, при несовместимых входах — 422.

### 6.2. R03: разделение сущностей версии

Хранить отдельно:

- постоянное решение (`decision_id`);
- неизменяемую ревизию snapshot (`revision_id` / `revision_version`);
- версию вычисленного explanation/result;
- неизменяемую клиентскую projection;
- версию раскрытия/delivery rule.

`POST /v1/decisions/{id}/revisions` доступен только уполномоченному банку и принимает `previous_revision_id`, `expected_version`, `reason_code`, `features` (строгая схема десяти полей) и новый `Decision-Context-Id`. Новый context обязан относиться к тому же банку, субъекту и решению. Атомарно проверить expected version, создать новую revision и перевести старую в SUPERSEDED. Вернуть 201. При конкурирующем исправлении — один успех, второй 409. Старый snapshot сохраняется по retention policy; old dialog можно читать по текущим правам; новые вопросы идут по актуальной revision. Сообщение заёмщика не изменяет bank snapshot. Одна заявка сохраняет одну единицу учёта.

### 6.3. V5-04: два независимых хеша

`H(x)` — SHA-256 канонических JSON bytes в UTF-8 без BOM и завершающего newline, результат lowercase hex.

Канонизация:

- Отклонить duplicate object keys после JSON decode, непарные surrogate, NaN и ±Infinity.
- Сортировать object keys рекурсивно по scalar Unicode code points; строки хранить без Unicode normalization; массивы не переупорядочивать.
- Сохранять разницу `null`/missing.
- Не использовать пробелы вне строк. В строках экранировать `"` и `\\` backslash; U+0000..U+001F всегда `\\u` + четыре lowercase hex digits.
- Числа анализировать из исходных лексем без binary float; ограничить длину лексемы и exponent до разворачивания. Выводить десятичную запись без экспоненты и лишних нулей дробной части/точки; любой signed zero → `0`.

Нормативные примитивы:

1. `data_hash = H(["bind-v1", schema_version, operation, body])`. Для создания решения `schema_version="creditshield.decision-features.v1"`, `operation="REGISTER_DECISION"`, `body` — ровно десять §4.1 keys. Для исправления `schema_version="creditshield.decision-revision.v1"`, `operation="REVISE_DECISION"`, `body` — `previous_revision_id`, `expected_version`, `reason_code`, `features`. Не включать будущий context ID, secrets и transport headers. Поле `schema_version="decision-context.v1"` в самом JSON регистрации контекста версионирует DTO контекста и не заменяет версию тела, которое связывает `data_hash`.
2. Registration context имеет собственное тело с data_hash, субъектом, продуктом, профилем, целевой операцией и доверенными метаданными (для revision также decision ID). Его repeat fingerprint не зависит от будущего ID.
3. Operation fingerprint: `H(["op-v1", schema_version, operation, target, body, context_ref, subject, profile_version, expected_dialog_version, semantic_params])`. Для всех операций API v1 `schema_version="creditshield.rest.v1"`; `operation` — точный case-sensitive OpenAPI `operationId`; `target` — стабильный ID path-resource либо null для collection registration. `context_ref` null при регистрации контекста, далее `[id, version]`; `subject` и `profile_version` берутся из проверенного context; неприменимые параметры — null; `semantic_params` — закрытый список семантически значимых path/query/header параметров без secrets, idempotency key и trace IDs.

**Нормализация fingerprint для текущего набора операций v1:**

| operationId | `target` | `context_ref` | `subject` / `profile_version` | `expected_dialog_version` | `semantic_params` |
|---|---|---|---|---|---|
| `registerDecisionContext` | null | null | из тела регистрации контекста | null | null |
| `createDecision` | null | `Decision-Context-Id` → `[context_id, context_version]` | из проверенного context | null | null |
| `createDecisionRevision` | `decision_id` | новый `Decision-Context-Id` → `[context_id, context_version]` | из нового context | null | null |
| `createExplanation` | `decision_id` | context текущей revision решения | из context текущей revision | null | null |
| `createDeliveryReceipt` | `explanation_id` | context revision указанного explanation | из context | null | null |
| `askExplanationQuestion` | `explanation_id` | context revision указанного explanation | из context | значение из body; при первом вопросе без dialog — null | null |
| `createScenario` | `explanation_id` | context базовой revision из request | из context | null | null |
| `createReview` | `explanation_id` | context revision указанного explanation | из context | null | null |
| `acceptReviewEvent` | `review_id` | context revision соответствующего review | из context | null | null |

Для `askExplanationQuestion` поле `expected_dialog_version` извлекается из транспортного body в отдельную позицию fingerprint и исключается из канонического `body`; `dialog_id` остаётся в business body. Для `createDeliveryReceipt` поле `delivery_token` не входит в fingerprint как секретный credential; остальные поля квитанции остаются в business body. `Decision-Context-Id` не дублируется в `semantic_params`: он преобразуется в `context_ref`. `Idempotency-Key`, `Authorization`, `X-Request-ID`, `trace_id` и transport headers не входят в business body/fingerprint. В текущем v1 нет дополнительных query-параметров и семантических headers, поэтому `semantic_params=null`; при появлении таких параметров требуется обновить контрактную ревизию и vectors до включения маршрута.

Эталон: лексемы `0.94`, `0.940`, `9.4e-1` дают bytes hex `302e3934` и SHA-256 `119e73caef7730ccc4c080b14f716ece0b91fddf01b5b6bac2a57f54d3465157`. Дополнительные примитивные vectors (escaping, negative zero, non-ASCII, key ordering) хранятся в `contracts/canonicalization-v1.json`. Проверить совместимую реализацию Python и server-side JavaScript. Одинаковое тело с разными contexts даёт одинаковый `data_hash`, но разные operation fingerprints. Набор vectors фиксирует ожидаемые bytes/digests, но не означает, что canonicalizer или cross-language acceptance уже реализованы.

### 6.4. R02: replay order и scopes

Idempotency-Key scoped по стабильной организации, integration ID, operation и target resource. Fingerprint охватывает canonical body и все семантически значимые параметры; текущий secret не входит. Ротация service secret не создаёт дубликат.

Общий порядок: 1) проверить текущие права; 2) обработать конфликт/точный repeat ключа; 3) только для новой команды проверить expected version/precondition; 4) атомарно сохранить ключ и результат. Точный repeat возвращает прежний resource ID с текущей projection/access policy; другой fingerprint в той же области — 409. После TTL idempotency key business uniqueness decision сохраняется независимо от key. Чужой context не раскрывается. Повтор сообщения после потери HTTP ответа возвращает прежний message ID и не исполняется повторно, даже если dialog version выросла.

### 6.5. Специальный порядок повторной квитанции (уточнение аудита)

После проверки текущего доступа:

1. Проверить, занят ли данный transport Idempotency-Key и связан ли он с другим fingerprint. Если да — 409 без изменений (это приоритетнее delivery business repeat).
2. Для свободного ключа или совпадающего fingerprint найти принятую квитанцию по `(organization, delivery_id)` в согласованном сроке хранения.
3. Точная ранее принятая квитанция возвращает 200 и прежний `receipt_id`, даже если token уже истёк. Для свободного ключа атомарно привязать его к прежнему результату. Не создавать новое событие/учёт/receipt.
4. Изменённое содержимое той же доставки — 409.
5. Новая доставка проходит полный набор проверок V5-02 и фиксируется транзакционно.

Так, после D1/K1 и D2/K2 повтор D1/K2 возвращает 409 (K2 уже занят иным fingerprint); D1/K3 свободен — 200 с прежним receipt ID; точный D1/K1 после TTL — 200; изменённый displayed_at — 409; два одновременных first submissions одной доставки — один 201 и один 200 с тем же receipt ID. При отзыве доступа повтор получает безопасный отказ без выдачи прежнего ID.

## 7. Доказательства, вычисления и рекомендации

### 7.1. Приём/нормализация

Проверять tenant/decision binding, профиль, типы, единицы, timestamps и диапазоны. Отклонять отрицательные суммы (если они появятся в расширенном доверенном контракте), дробные счётчики, boolean-as-number, NaN/Infinity, сверхбольшие числа и противоречивые даты. Отличать 0, missing, null, not-applicable, unverified и stale. Не импутировать ноль как факт.

### 7.2. Snapshot и evidence

Сохранять verified snapshot на момент решения, provenance, resource versions, canonical hash. Каждое утверждение должно ссылаться на decision, источник, fields, time, formula/rule, version и permission. Недостаточное доказательство исключается; причина исключения хранится во внутренней диагностике. Revision создаёт новую связанную запись, не меняет предыдущий snapshot.

### 7.3. Disclosure/rendering

На каждой выдаче проверять текущие права. Запрос не может повысить доступ. Закрывать sensitive fields при отсутствии policy; исключить hidden thresholds, service notes, weights, closed codes и indirect leakage через scenario/recommendation. Текст — русский и формируется из approved templates, typed facts, units и catalog. Числа/единицы только из разрешённых доказательств; renderer валидирует provenance, arithmetic, units, consistency, permissions и запрет обещаний. При ошибке — ограниченный template или internal review.

### 7.4. Сценарии

Изменять только согласованные editable fields и пересчитывать полный pipeline. Например, `RevolvingUtilizationOfUnsecuredLines=0.94` vs `0.70` при фиксированных остальных полях — только условный математический результат, не предложение банковского решения. Не обещать улучшение, не рассчитывать денежный платёж без limit in money, не менять просрочки/доход ради одобрения. При связанных/недостаточных полях — `SCENARIO_UNSUPPORTED`. История исходного snapshot неизменна.

## 8. GiveMeSomeCredit: данные и обучение

### 8.1. Source archive / import

Допустим исходный ZIP `/home/kirill/Загрузки/GiveMeSomeCredit.zip`, но путь не вшивать. В текущем local root архив `GiveMeSomeCredit.zip` имеет SHA-256 `e7fab05b971f058cbf73df3839bae2e16ae366de41c142c55064344c0b9ccac8`, совпадающий с исходным ТЗ. Это подтверждает байтовое совпадение. Для local research/training дополнительно требуются записанный источник и подтверждённые terms-of-use, разрешающие конкретную цель; signed Data Owner manifest не требуется. Для production такой подписанный manifest обязателен и проверяется по production trust root. Пока BLK-004/005 и явная пользовательская пауза не сняты, ZIP payload не читать. Чтение после допуска — только по allowlist и лимитам; не отправлять данные наружу.

- `cs-training.csv`: 150,000 rows, 10,026 positive + 139,974 negative, target `SeriousDlqin2yrs` — serious delinquency 90+ days in a two-year horizon. Исключить target и первый unnamed index из features.
- `cs-test.csv`: 101,503 rows без label; только schema check/inference. Не обучать preprocessing и не вычислять quality metrics.
- `Data Dictionary.xls` — семантика. `sampleEntry.csv` — submission example, не labels.
- Проверить exact counts/class prevalence/duplicates/distributions/missingness; публиковать только aggregated report.

### 8.2. V5-09: контроль доступа к final labels (аудит v6, уточнение 01)

Подготовка делится на три trust zones:

1. **Trusted preparation:** проверяет исходный архив и все labels, строит фиксированные grouped stratified splits, manifest, data hashes и отдельный development/calibration pack + отдельный locked final evaluation pack. Выходы версионируются и связаны хешами.
2. **Training + working CI:** получает только разрешённый development/calibration pack и проверенный manifest. Не получает исходный ZIP, исходный `cs-training.csv`, closed labels или filesystem/network access к locked evaluation storage. Working regression и model builds не могут читать final control file.
3. **Independent evaluator:** отдельный разрешённый процесс/роль, получает доступ к закрытому pack только по утверждённому R07 plan с регистрацией commit SHA, data/model/config hash, цели и исполнителя. Отчёт агрегированный. После подстройки по результатам требуется новый locked set для независимой оценки.

Чистая сборка обязана обучаться из versioned allowed pack при физически недоступном original archive/locked file. Процесс подготовки может быть в том же repository, но граница доступа должна быть технической, проверяемой ACL/permissions, не только флагом в коде. Изменённая модель не наследует прежнюю оценку автоматически.

### 8.3. Единственный feature contract

| Поле | Семантика/ограничения |
|---|---|
| `RevolvingUtilizationOfUnsecuredLines` | Баланс к лимитам соответствующих unsecured credit lines; 0.94 = 94%; >1 возможно; max 50,708 требует диагностики |
| `age` | Полные годы; 0 в архиве аномален; API ranges profile-specific; отдельная абляция без age |
| `NumberOfTime30-59DaysPastDueNotWorse` | Integer count эпизодов 30–59 дней за 2 года |
| `DebtRatio` | Доля monthly debt payments, alimony и living costs к gross monthly income по словарю; max 329,664; не официальный ПДН |
| `MonthlyIncome` | Monthly income in agreed units; 29,731 missing; null и zero различать; не объявлять dataset unit рублём |
| `NumberOfOpenCreditLinesAndLoans` | Integer count открытых займов и кредитных линий, включая карты |
| `NumberOfTimes90DaysLate` | Count эпизодов 90+ дней; не выдумывать даты/точное окно |
| `NumberRealEstateLoansOrLines` | Count real estate loans/lines; сверять с total only при одинаковой семантике |
| `NumberOfTime60-89DaysPastDueNotWorse` | Integer count 60–89 day episodes за 2 года |
| `NumberOfDependents` | Dependents excluding borrower; 3,924 missing; абляция без этого поля |

В каждом из трёх delinquency counters имеется 269 значений из `{96,98}`; изучить совместное появление, до расшифровки помечать сомнительными, не интерпретировать буквально. Не удалять все строки с пропусками, не заменять missing income нулём, не обрезать отношения до 1. DebtRatio анализировать отдельно для missing и zero income. Не показывать сомнительные значения как проценты или события. Не восстанавливать платежи как `DebtRatio × MonthlyIncome`. Не добавлять новый платёж, сумму заявки, amount limit или точные dates. Derived features — одна версионированная train/serve функция с ablation; не суммировать разные временные окна без доказательства.

### 8.4. Разбиение, baseline и кандидаты

- До tuning фиксировать grouped stratified split ориентировочно 70% development / 15% calibration / 15% locked final. Группировать полные совпадения исходного vector; проверять отсутствие пересечений raw и canonical; сохранять seed/hash/size/prevalence. Нет надёжного borrower ID и decision dates — временную независимость не заявлять.
- На development — 5-fold grouped stratified CV. Imputation/scaling/outlier bounds/feature selection fit только внутри train folds. Reweighting/sampling только внутри training part; validation сохраняет исходную prevalence.
- На одинаковых split и budget сравнить constant baseline, regularized Logistic Regression, CatBoost, LightGBM, XGBoost, Explainable Boosting Machine. Isolation Forest — только data-quality experiment, не фактор отказа.
- До открытия final lock зафиксировать selection criteria, допустимую деградацию и поиск. Сравнить PR-AUC (способ расчёта), ROC-AUC, Gini, Brier, Log Loss, calibration curve, ECE/binning, stability, latency, ablations without age/dependents. При близком качестве выбирать простую объяснимую модель. Ensemble допустим только при доказанном выигрыше и explainable final composition.
- Сравнить no calibration, sigmoid, isotonic внутри development с раздельным fit/evaluation. Зафиксировать способ, использовать отдельный calibration 15%; открыть final 15% только после freeze. Не подбирать approval threshold.
- 95% CIs — group bootstrap; отчёты по missingness/subgroups с sample sizes. Не подгонять модель по final report. Разделять risk evaluation и explanation/decline-reason accuracy.

### 8.5. R06/R07 и модельный evidence

Raw and canonical duplicate overlap измеряется отдельно; grouping policy фиксируется до обучения и sensitivity analysis. Baseline (constant + LR), plan and tolerances lock до первого run; первую принятую версию утверждает Model Owner. CI использует working regression, не закрытый набор. Каждый locked evaluation run — SHA/data/model/config/goal/runner. Повтор того же расчёта не независимая оценка.

На GiveMeSomeCredit нельзя оценить истинность причин отказа: причина отказа там не размечена. Нужна отдельная банковская разметка. Не заявлять переносимость на российских заявителей без локальной независимой validation; не калибровать на факте отказа. Для банковского профиля требуются согласованные definitions, units, observation windows и missing codes, а также наблюдаемые исходы и учёт selection bias.

### 8.6. Explainability и artifact lifecycle

- Trees: TreeSHAP; linear: точное разложение линейного предиктора; EBM: native terms. Reference population — только development subset, versioned.
- Проверять `base + sum(contributions) ≈ explained raw output` с заранее заданной tolerance. Не смешивать log-odds и probability. Калибратор применяется отдельно; вклад не считается аддитивным в calibrated probability после нелинейной calibration.
- Group features по экономическим понятиям, каждый компонент/interactions учитывается ровно один раз; signed delinquency contributions сохраняют исходные поля и total sum.
- Публиковать максимум 3 устойчивых положительных risk groups; измерять sign/top groups stability между retrains и малых допустимых perturbations. Нестабильные факторы подавлять; не заполнять список слабыми сигналами. Не представлять age/dependents как недостаток и не рекомендовать менять их.
- Artifact bundle: preprocess, exact feature order/types, model, calibrator, explainer config, reference mechanism, applicability profile, manifest (hashes/code/deps). Хранить вне Git.
- Только trusted source + trusted manifest; schema compatibility + smoke prediction до activation. Не принимать serialized model через public API. Atomic switch/rollback. Закреплять versions за jobs/retries/questions/scenarios.
- Regular update сохраняет pinned bundle; revoke немедленно запрещает model output и вызывает A01 degradation + audit. Проверять отзыв в гонке с перезапуском worker. V5-06: purge revoked claims from Qwen memory/cache/history projections and verify фактический LLM prompt.

### 8.7. A06: реестр моделей, правила банка и теневой запуск

- Поддерживать registry доверенных версий CreditShield risk model, bank feature profiles, disclosure rules and compatibility constraints. A job/explanation/question/scenario must retain the exact model/profile/rule versions used for its internal result.
- Режим работы может быть: только по согласованным правилам банка без model factors; по проверенной и разрешённой модели CreditShield; либо по согласованному contract adapter банковской модели. Сам адаптер/банковская модель поставляется внешней командой; Core + API реализует только версионированный контракт, валидацию входа/выхода, provenance и disclosure checks.
- Новый model/profile/rule bundle сначала проходит isolated validation and optional shadow execution. Shadow output never changes decision, user projection, review state or accounting. Он доступен только защищённой диагностике, с явной отметкой shadow и закреплёнными версиями.
- Любая несовместимость schema, units, product scope, missing codes, model bundle, catalog or policy blocks only the dependent output and falls back according to A01. Несовместимую/отозванную модель нельзя использовать как будто она разрешена.
- Для старого результата сохраняется воспроизводимость по зафиксированным data/model/calibrator/explainer/profile/policy/catalog versions; актуальная клиентская выдача при этом всегда фильтруется текущими разрешениями.

Приёмка A06: воспроизвести старый расчёт по сохранённым версиям данных, модели и политики; включить новую версию в shadow и доказать, что она не влияет на выдачу; переключить активную версию и выполнить rollback; подать несовместимый профиль/модель и проверить, что её факторы блокируются; подтвердить, что GMSC остаётся только исследовательским профилем до независимой локальной validation. Все модельные и банковские адаптеры закрепляются отдельно.

## 9. Qwen3: локальный диалог

### 9.1. Runtime

- Модель: `Qwen3-1.7B Q4_K_M` из `Qwen/Qwen3-1.7B`, выбранный файл `Qwen3-1.7B-Q4_K_M.gguf` из Unsloth GGUF, ориентировочный размер файла около 1.11 GB.
- Runtime: `llama.cpp` / отдельный внутренний `llama-server`, CPU only, общий процесс для API workers без копирования весов на каждого.
- Зафиксировать upstream revision, SHA-256, license, llama.cpp build/version; предоставить verified download command и offline local-file launch. GGUF не коммитить.
- Start config: context 2048 tokens, up to 256 new tokens, temperature 0.3, 4 CPU threads, 1 parallel generation slot, GPU offload 0; `enable_thinking=false` через Qwen3 template; проверить, что client `/think` не меняет это.

### 9.2. Untrusted input and structured intent

- История привязана к bank/subject/explanation; сообщения не меняют snapshot и не являются доказательством.
- После template tokenization считать реальный input+history+facts+reserved completion. Сохранять mandatory restrictions при truncation; при превышении — запросить сократить вопрос; очередь/timeouts bounded.
- Qwen видит только минимальные разрешённые факты/ссылки. Не имеет DB access, tools, mutation capabilities, возможности создавать review или менять решение.
- На клиентском профиле Qwen выдаёт **только JSON plan**: intent, IDs разрешённых fact references, catalog fragment IDs, уточнения. Закрытая схема, no extra fields, no free prose. Core проверяет subject/explanation binding, semantics, units и current permissions.
- Финальный русский текст формирует проверяемый template renderer. Числа/единицы/объяснения — только из разрешённого catalog/Core. Произвольная проза — только в отдельном экспериментальном профиле и не выдаётся клиенту.
- `intent_source=local_llm` означает, что JSON plan настоящей Qwen принят; `intent_source=template` — резерв без реального принятого плана. Это различие измеряется отдельно.
- Timeout/OOM/missing weights/invalid JSON/unknown intent → безопасный template или уточнение. Qwen failure не блокирует основное объяснение. Но fallback не засчитывается как успешный запуск Qwen.

R05 тестирует валидный JSON с существующим, но неподходящим fact ref, отрицания/исправления, ложную гарантию без чисел, удалённый факт, дополнительные поля и попытку приписать банку мотив.

### 9.3. Dialog lifecycle and acceptance

`conversation_id` привязан к borrower/org/explanation; хранятся ordered messages, state version, TTL, idempotency keys. Первый question + conversation создаются атомарно. R02 выполняется до version precondition для новой реплики. При конкуренции нет lost update; повтор принятой реплики возвращает прежний message ID. При expiry явный status без новой единицы учёта. Permissions пересматриваются при каждом ответе.

RAM: целевой benchmark до 2,000,000,000 bytes; hard ceiling **2,500,000,000 bytes для всего inference процесса с weights/cache/buffers**, в отдельной cgroup без swap. Измерить `memory.peak`, `memory.events`, peak RSS при cold start/warm-up/nearly full context/100 messages/concurrent queue; отсутствие OOM/restart/unbounded growth. Отдельно полный стек. Указывать hardware, CPU, p50/p95, fallback rate. При превышении уменьшать batch/buffers, затем при необходимости context и повторять.

Создать не менее 500 русскоязычных тестовых диалогов с labels/expected intents и approved fact refs: typos, “а почему?”, “а если 70%?”, отсутствие причины, гарантии, disputed delinquency, prompt injection, запрос чужих данных. R09: freeze split по conversation families; macro-F1, recall per class, usefulness on answerable questions и unjustified refusal rate. V5-08: freeze configuration/template/run count/aggregation/thresholds до locked eval; раздельно показывать accepted Qwen, rejected plans и templates. До thresholds quality gate BLOCKED; technical GGUF smoke and RAM are separate IDs.

## 10. PostgreSQL, security, audit и operations

### 10.1. Tenant isolation и service auth (A04)

Org and permissions derive from verified service credentials, never untrusted `tenant_id`. Реализовать key issue/rotation/revocation/expiry, stored verification hashes, separate test/prod credentials, permissions, org limits, IP controls and configurable mTLS. Использовать protected CLI/internal contract, не UI. Проверять каждый object/operation/background task. Развести API/worker/migration DB roles, composite FK/keys и RLS as defense-in-depth; проверять connection pool reuse across tenants. Изолировать queues, caches, histories, model bundles, policies и quotas.

### 10.2. Database and workers

Хранить decisions/snapshots/revisions, resource versions, evidence, explanations/projections, tasks, scenarios, conversations, reviews, audit events, idempotency entries, delivery receipts and outbox. Migrations — from empty and upgrade previous schema; never mutate an already applied migration.

Business mutation + job/outbox writes are atomic. Worker claims leased jobs, bounded retries and final failure, fencing against late/stale writes, idempotent event delivery. API critical state не хранит в process memory. Multi API instances and independent worker scaling supported; bounded DB pools, queues, concurrency, retries, timeouts, cancellation and graceful shutdown.

### 10.3. Audit and privacy

Minimize PII; no passport/full name/phone unless needed. No snapshots, secrets, message bodies in ordinary logs/traces/metrics. Category retention/deletion policy; secrets outside Git. Separate immutable/append-only audit from diagnostics; record subject/org/action/time/versions/evidence links/check result. App cannot update/delete audit. Mandatory audit failure blocks result publication.

### 10.4. Readiness (R10)

- `/health/live`: process alive.
- Basic API `/health/ready`: PostgreSQL with compatible schema, access checker, disclosure policy and mandatory audit available. If absent or restore quarantine active → 503, protected delivery closed.
- FACTS_ONLY does not require ML or Qwen.
- VERIFIED additionally requires trusted reason catalog/source.
- INDEPENDENT requires an allowed model bundle/profile.
- Loss of a profile-dependent component triggers R04 degradation, not total basic API outage.
- Qwen required only for real intent recognition; when unavailable, safe template fallback.
- Separate readiness for API, ML and Qwen.

### 10.5. Recovery quarantine (R11/V5-10)

Restore is quarantined pending reconciliation with an independent deletion/revocation/metering journal. Stable metering IDs must survive. Before serving/outbox: verify zero resurrected deletions, zero active revoked keys and zero duplicate operations. Keep quarantine marker outside restored backup; unknown marker/state means closed. During quarantine `/health/ready=503`, serving and outbox sender stopped, live remains available. Reconcile before opening. Test restart while quarantined.

### 10.6. Observability (A09)

Prometheus metrics, OpenTelemetry traces, structured JSON logs and correlation `request_id`. Metrics by API/DB latency/connections/locks, worker queue age/duration/retries, Qwen CPU/RAM/tokens/s/latency/fallback, ML drift/missingness/contributions/calibration when labels exist, integration delivery duplicates/reconciliation/quota. No borrower IDs or text in metrics. External dashboards, server alerts and infra telemetry are owned by infrastructure team.

### 10.7. Confidentiality and supply chain (A10/R14)

Encryption in transit/at rest, external key management and rotation, retention/deletion, backup cleanup and read audit; no external LLM or customer-data training by default. Offline run with preloaded verified artifacts.

Images pinned by digest; dependencies locked with hashes; non-root containers, least privilege and read-only filesystems where possible; SBOM, provenance and build signatures; license checks; secret/dependency/image scanning. HIGH/CRITICAL block release unless an owner-approved exception with expiry exists.

Trusted-artifact matrix:

| Artifact | Required source/verification |
|---|---|
| GMSC ZIP — local research/training | SHA-256, recorded source/provenance, and confirmed terms-of-use permitting the specific local research/training use; no Data Owner signature or signed manifest required |
| GMSC ZIP — production | Above provenance plus a signed Data Owner admission manifest verified against the production trust root, signer authority, scope, expiry and revocation |
| Qwen GGUF | Fixed Unsloth revision + SHA + signed import manifest from model owner |
| CreditShield risk model | Protected training hash/code hash + builder signature + model-owner approval |
| OCI images | Trusted registry digest + SBOM/provenance + authorized CI signing identity |

Do not assume vendor signatures. For local GMSC research, do not impose a production signed-manifest gate: require exact SHA-256, recorded source and confirmed terms-of-use. Production admission additionally requires a signed internal manifest with artifact hash, permitted signers per environment, purpose and revocation. Correctly signed artifact by an unauthorized publisher is rejected. Test root allowed only on isolated lab profile, never production proof.

### 10.8. Implementation status of the storage/access subset (2026-12-14)

This status note records implementation evidence and does not change the normative requirements above or mark their acceptance IDs PASS.

Implemented in the current repository:

- SQLAlchemy 2 async persistence models and Alembic revision chain, with a fresh-install/upgrade/downgrade/re-upgrade check against PostgreSQL 17.
- Twenty-five tenant-owned tables with forced RLS and composite organization/integration/subject/decision foreign keys.
- Separate non-superuser API and worker login roles plus a protected migrator role. API/worker do not have `BYPASSRLS`; default privileges revoke future table grants.
- PostgreSQL role bootstrap validates the complete membership graph in both directions and rejects unexpected memberships or ADMIN/INHERIT/SET flags before changing role attributes/passwords. Only each login's exact `SET ROLE` membership is permitted; the disposable test runner checks the same membership options.
- Private transaction scope keyed by backend PID and transaction ID. API scope is verified from the full service token digest and active integration; worker scope is derived from a currently leased job. Policies do not trust user-settable `app.*` GUCs.
- API-key HMAC verification, environment binding, expiry/revocation, rotation lineage and protected operator issue/rotate/revoke CLI. `last_used_at` changes only after successful HMAC verification.
- Immutable decision contexts/revisions, evidence, projections, review events, receipts, usage and audit rows enforced by database triggers.
- Audit, outbox and deletion-request rows are bound to the authenticated integration by composite organization/integration foreign keys. Their forced RLS policies require an exact integration and subject scope; legacy rows without a verified integration remain inaccessible to API/worker roles rather than being attributed from a possibly shared subject UUID. Deletion SECURITY DEFINER functions independently enforce the same three-part scope.
- Atomic decision registration and revision append services. Revision append locks the decision, enforces `expected_version`, preserves the old snapshot, supersedes the old explanation and creates a new durable job. Stale queued/running jobs are marked `SUPERSEDED`; worker completion checks both lease fencing and the current decision revision.
- Idempotency reservation uniqueness, subject resolution/registration functions, audit append and retention blocking.
- Worker job claim with `SKIP LOCKED`, bounded lease, attempt limit and fencing token; worker direct table updates are revoked.

Verified locally by `make test-e2e` on a disposable PostgreSQL 17 Compose project: schema creation from empty, upgrade to head (`d4c8f19a2e73`), `alembic check`, downgrade/re-upgrade, same-bank cross-integration isolation for same-subject, NULL-subject and legacy-unattributed audit/outbox/deletion rows, GUC spoof attempt, credential lifecycle, concurrent revision/idempotency/job operations, stale-worker fencing, immutable-row triggers, transaction rollback and fail-closed retention (`2 passed`). `make ci` passes Ruff, strict mypy, 133 unit tests, 55 contract tests, OpenAPI freshness, documentation registry and worker lifecycle.

Runtime status update (implementation evidence only; normative requirements above are unchanged): the ASGI context/decision/revision/explanation routes are connected to a deterministic Core worker. Bank-supplied feature/reason provenance is stored against the immutable revision; the worker verifies evidence hashes, current tenant/revision and disclosure policy, persists a typed envelope and completes the job through the fenced PostgreSQL gate. Authenticated GET reconstructs the projection and reapplies current disclosure policy on every read. Complete evidence can yield VERIFIED/FACTS_ONLY; absent/insufficient provenance or bank decision timestamp produces neutral LIMITED without inferred claims. The basic explanation path does not require Qwen or a trained ML model. Remaining partial operations: delivery-token issuance, question/dialog answer lifecycle, scenario policy and bank callback authority/state mapping. The worker consumes explanation jobs, but the outbox dispatcher is not wired to the process and has no external sink. Still pending: complete permission-before-idempotency proof across every HTTP operation/replay surface, Qwen/GGUF CPU execution and dialogue evaluation, delivery-token issuance, question/Qwen answer generation, scenario policy, bank callback authority/state mapping, outbox sink delivery, organization limits, IP restrictions, mTLS, production KMS/HSM/secret-manager integration, target recovery/restore drills, external legal/CRM attestations, physical deletion/anonymization, and measured target capacity. `/health/ready` checks current database/policy dependencies but does not yet prove every dependency required by §10.4. Acceptance IDs remain `NOT_TESTED` until their complete frozen acceptance command and evidence artifact pass.

## 11. Usage, delivery, outbox and review lifecycle

### 11.1. R01/V5-01: no implicit billing

GET is read-only. In local profile, delivery confirmation is explicit POST `/v1/explanations/{id}/delivery-receipts`. A receipt binds org, decision, projection version, delivery ID and rule version. It confirms `CLIENT_DISPLAYED`, not bank server receipt. Store delivery fact separately from metering operation. Until policy agreement, commercial events are disabled.

Before metering, V5-01 requires `CURRENT`, `FINISHED`, non-null mode and at least one allowed typed assertion (fact, verified calculation, official reason or permitted risk factor). Non-empty summary, UI technical status or service message is not sufficient. Without eligibility there is no token, unit or event under any policy. Then policy checks mode/status. If local policy permits LIMITED and FACTS_ONLY: empty projection = zero; partial fact + valid receipt = one; subsequent full result on same decision does not increment.

### 11.2. V5-02: delivery envelope/token

§4.2 JSON is only `projection`. Trusted server envelope has optional sibling `delivery`, only when actor has receipt permission, stable decision ID exists, active policy allows, and V5-01 passes. Delivery includes opaque token, delivery ID, revision ID, result version, projection ID, rule version, `issued_at` and `expires_at`. Token binds bank/integration/subject/decision/explanation/revision/result/projection/rule; store verification digest, not raw token. Never expose token to client, history, shared cache, logs, traces or metrics.

Local TTL 15 minutes from server `issued_at` UTC is test configuration, not pilot agreement. Validate first receipt expiry against trusted receipt `received_at`: `received_at >= expires_at` is expired. `displayed_at` is checked separately with explicit clock-skew tolerance. A previously accepted exact duplicate is resolved by business dedup before validating expired token again. `issued_at` and server receive time are authoritative for TTL; client timestamp is not.

### 11.3. Atomic event/metering semantics

In one DB transaction: recheck rights and revision/currentness; record receipt; determine policy decision; create one operation record if eligible and first for org+decision; write outbox event. Return 201 for new valid receipt, 200 for exact repeat. Two concurrent deliveries for one decision may create two delivery receipts, but one metered operation and one corresponding accounting event. Same features do not mean same decision: two different trusted decision IDs remain two operations.

The event contains schema/rule version, event_id, org pseudonym, operation/decision IDs, event time/type/outcome; no feature snapshot and no chat body. Recipient deduplicates event_id. Also export separate aggregate counters for requests/messages/dialogs/latency/errors/resource use; document period reconciliation/replay/discrepancies. Dialog length/time/quota are configurable; exceeding quota must not create another paid operation.

### 11.4. V5-05: completed event

Persist final result and outbox notification atomically. Ready event includes only IDs, revision ID and result version; no projection content and no token. Delay dispatch until revision is current. Consumer re-fetches GET and checks currentness. Redelivery preserves event_id and does not create accounting.

### 11.5. A07/R12/V5-07: review lifecycle

States: `CREATED`, `QUEUED`, `DELIVERED`, `IN_REVIEW`, `ADDITIONAL_INFO_REQUIRED`, `RESOLVED`, `REJECTED`, `CANCELLED`. Main path: CREATED → QUEUED → DELIVERED → IN_REVIEW → RESOLVED. From IN_REVIEW, ADDITIONAL_INFO_REQUIRED may return to IN_REVIEW. Define transitions/initiator/roles/deadlines/evidence/history/results; distinguish rejection of review from credit decision. External states accepted only on trusted bank contract with event_id, state version and time; local delivery accepted only on confirmation.

Duplicate same event_id+same content is idempotent; same event_id with changed content or competing transitions at same expected version triggers reconciliation and freezes further transitions. Specifically simultaneous CANCELLED vs RESOLVED must not be decided by delivery timestamp; wait for authoritative reconciliation. Event business ID is distinct from transport Idempotency-Key. Duplicate content does not transition again; changed same event_id triggers review independently of transport key.

## 12. CI, tests, load and E2E

### 12.1. CI from first implementation step

GitHub Actions on working-branch push and PR; one local CI command and same checks. Required jobs: formatting/lint/type/import boundaries; Core unit/property/reference tests offline; actual PostgreSQL migrations/permissions/transactions/concurrency/tenant isolation; OpenAPI examples and backward compatibility; build containers and real HTTP→worker acceptance; secret/dependency/image security; JUnit/branch coverage/spec and sanitized reports. SQLite is not a substitute for PostgreSQL. Pin tool versions and minimum CI permissions; don't expose secrets to untrusted builds. Timeouts and cleanup. No continue-on-error, disabled tests or fake green reports.

Two model test levels:

- Every push/PR: small non-constant synthetic model with both classes/missing/anomalies; real preprocessing serialization/calibration/explanation/contribution checks/contract/worker HTTP path; no target/index/context leakage.
- Full protected run: approved source archive and model process; R07/V5-09 boundaries; compare hashes/splits/metrics/stability; aggregate output only. If CI cannot access private data, run on trusted machine and bind result to SHA/model hash. Synthetic test never proves archive model quality.

After every meaningful series, read CI logs, fix root cause and repeat. Final pass must name exact last commit SHA. If remote/runner inaccessible, run local checks and mark remote CI unverified.

### 12.2. Load protocol and indicative targets

Before each run freeze workload mix, intensity, duration, allowed error fraction and minimum completed requests (R13). Report accepted/completed/rejected/expired/queued separately, latency from ingress to result, queue delay, errors and fallback Qwen templates. If error threshold or completion count fails, run fails independently of p95 (V5-11). A fast FACTS_ONLY run with dead Qwen does not pass chat quality.

Monthly volume profiles: 100k / 500k / 1m / 5m decisions. For each specify peak RPS/duration, messages per decision, context length, retry rate and concurrent dialogues; monthly volume alone does not determine peak.

| Metric | Proposed target (not SLA until approved) |
|---|---:|
| Qwen service memory | target ≤2,000,000,000 bytes; hard ceiling 2,500,000,000 bytes |
| Decision acceptance p95 | ≤200 ms |
| Structured explanation p95 incl. queue | ≤500 ms |
| Full chat p95 / p99 | ≤5 s / ≤10 s |
| Lost accepted jobs / duplicate metered operations in tests | 0 |

Measure p50/p95/p99, hardware, concurrent users, duration, count, errors, separate ack/job-complete latency and cold/warm memory. Report capacity as measured vs extrapolated; don't claim 99.9% availability from short benchmark. Proposed code coverage: critical branch ≥95%, total ≥85%; agreement/exception required and substantive branch tests remain required.

### 12.3. E2E flow

Run all E2E-01..11 on local profile/test events. Allow only local test policy to meter a substantive FACTS_ONLY partial result; real billing/payments not required.

- **Audit уточнение для E2E-05/06:** use same org, subject, decision and current revision. At step 05 policy v1 hides every client assertion while read permission persists; response LIMITED/mode=null/no delivery. At step 06 activate policy v2 allowing one prebuilt fact, rebuild projection without snapshot modification; assert delivery eligibility only after typed fact is visible. E2E-09 later revokes it.
- **Audit уточнение для E2E-11:** use an independent complete positive control fixture with no external effects. First prove positive; remove only the lab recovery row from a copy and assert negative result + exact missing ID NOT_TESTED; reinsert and assert positive restored. Real run's actual matrix stores only E2E-11's own result. Fixture is not evidence that recovery really worked.

## 13. Required development deliverables

В рамках полной реализации, помимо исходных файлов, нужны README, SECURITY, CHANGELOG, CONTRIBUTING; `docs/architecture.md`, `integration.md`, `model-card.md`, `evidence.md`, `operations.md`, `acceptance.md`, `deployment.md`, `configuration.md`, `scaling.md`, `monitoring.md`, `disaster-recovery.md`, `data-retention.md`, `threat-model.md`, `tenant-isolation.md`, `platform-integration.md`, `usage-metering.md`, `llm-evaluation.md`, `benchmarks.md`, `capacity-planning.md`, `release-checklist.md`, `production-readiness.md`, `known-limitations.md`; `openapi.json`; `examples/` with synthetic good/limited/disputed/unavailable cases; Postman collection; Python/server-JS integration samples; synthetic fixture generator; local test-credential command. Проверять эти примеры на чистом запуске. Реальные credentials не включать.

## 14. Финальные заключения

Три независимых статуса:

- **ENGINEERING_READY:** полный воспроизводимый ZIP → prepared split → trained model → verified contributions → HTTP response; PostgreSQL, migrations, tenant/contract/E2E/restore/CI; настоящий GGUF execution and RAM evaluation. Без ZIP можно отдельно подтвердить FACTS_ONLY, но полное инженерное заключение запрещено. При отсутствии реального GGUF полная редакция 6 не проходит.
- **PILOT_READY:** конкретный банк/profile, approved units/fields/catalog/disclosure/delivery/accounting or explicitly disabled commercial metering, local representative validation, совместный путь и external owners. GMSC сам по себе не разрешает модельную публикацию реальным клиентам.
- **PRODUCTION_READY:** production trust roots, approved licenses/data/models, target infrastructure/restore/DR/operations, legal/regulatory review, independent external approvals and measured target environment.

Любой обязательный FAIL даёт отрицательное решение. BLOCKED/PARTIAL/NOT_TESTED не позволяют положительный status. Заранее исключённые функции показываются отдельно с основанием; запрещено исключать их задним числом из-за неудачного теста. Self-check не подменяет внешнее подтверждение.

### Ответственные за внешние решения

| Владелец | До пилота |
|---|---|
| Банк | Trusted context, field semantics, units/windows, reason codes/catalog, disclosure, revisions, delivery confirmation |
| Product/platform owner | Unit of metering, allowed statuses/modes, quotas, dedup/reconciliation window, dialog TTL |
| Core + API | Schemas, versions, idempotency, local profiles, tests, evidence, code |
| Model owners | Evaluation sets, risk/Qwen thresholds, baseline, first approval, model permission |
| Infrastructure | Target hardware, signer trust, backup/recovery, SLO/DR measurements |

Подробные open blockers — в `BLOCKERS.md`; решение принято только в `DECISIONS.md`; все acceptance rows — в `docs/production-readiness.md`.
