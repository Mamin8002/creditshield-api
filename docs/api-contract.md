# CreditShield REST API — контракт интеграции v1

## Статус и источник истины

[`contracts/openapi.json`](../contracts/openapi.json) — машинно-читаемый OpenAPI 3.1 design contract. Он генерируется из строгих Pydantic transport schemas командой `uv run --frozen python scripts/generate_openapi.py`; проверка актуальности — `make test-contract`. Рядом находятся синтетические fixtures в [`contracts/examples/`](../contracts/examples/) и самостоятельные JSON Schema внешних событий в [`contracts/events/`](../contracts/events/).

**Важно:** локальный ASGI runtime уже монтирует операции `/v1/*`, но часть из них имеет только ограниченное fail-closed поведение. OpenAPI использует `x-creditshield-runtime-status`: `implemented` — доступный runtime-путь; `partial` — путь активен, но безопасно ограничен до завершения зависимостей; `contract-only` — операция не подключена. Наличие маршрута не означает готовность сквозного процесса или разрешение на реальные данные. До закрытия соответствующих acceptance ID используйте только синтетические записи и локальные тестовые credentials.

## Базовые правила доверия

- API вызывается только сервером банка/МФО по `Authorization: Bearer …`. Организация, стабильный integration ID и permissions выводятся из проверенной service identity. В JSON нет принимаемых от клиента `tenant_id` или `organization_id`.
- Запрос `/v1/decisions` допустим только после уже состоявшегося банковского отказа. CreditShield не принимает кредитное решение, не переигрывает отказ и не выводит официальную причину из риска просрочки.
- Точный вектор — десять CSV-полей из §4.1 технической спецификации. Все обязательны; `null` разрешён только у `MonthlyIncome` и `NumberOfDependents`. Счётчики — строгие неотрицательные целые; boolean, дополнительные ключи, `NaN` и бесконечности запрещены. Отношения выше `1` не обрезаются.
- Клиентский субъект передаётся псевдонимным `subject_ref` и банковской привязкой `subject_binding_ref`. Само наличие строки в запросе не заменяет проверку принадлежности субъекта доверенному integration context.
- `profile_version` ссылается на версионированный профиль организации: единицы, продукт, окна наблюдений, семантика полей и разрешённые раскрытия. Неподтверждённые единицы/коды не угадываются.
- `trusted_metadata` находится отдельно от десяти признаков. `decision_at` не заменяется временем приёма. `official_reason_refs` — ссылки на банковские записи/каталог, а не готовый текст причины и не автоматическое разрешение на раскрытие.

## REST operations

| Метод и путь | Runtime | Фактическое поведение сейчас |
|---|---:|---|
| `POST /v1/decision-contexts` | implemented | Регистрирует неизменяемый доверенный контекст |
| `POST /v1/decisions` | implemented | Регистрирует состоявшееся решение банка и первый snapshot |
| `POST /v1/decisions/{decision_id}/revisions` | implemented | Добавляет корректирующую revision с optimistic version |
| `POST /v1/decisions/{decision_id}/explanations` | implemented | Ставит job для текущей revision; deterministic Core worker обрабатывает job в polling mode |
| `GET /v1/explanations/{explanation_id}` | partial | Читает состояние и заново применяет текущую disclosure policy к typed revision-bound projection; VERIFIED/FACTS_ONLY доступны только при complete bank evidence/catalog, иначе neutral LIMITED |
| `POST /v1/explanations/{explanation_id}/delivery-receipts` | partial | Записывает receipt только для ранее выданного токена; internal issuer существует, но публичная выдача ждёт отдельного утверждённого POST contract (BLK-009); metering DISABLED |
| `POST /v1/explanations/{explanation_id}/questions` | partial | Первый вопрос атомарно создаёт диалог (`201`), продолжение добавляет сообщение по `dialog_id + expected_dialog_version` (`200`); template renderer использует только текущую заново проверенную типизированную проекцию, свободный текст получает список поддерживаемых тем; Qwen runtime ещё не подключён к API |
| `GET /v1/dialogs/{dialog_id}` | implemented | Читает историю с повторной фильтрацией по текущим правам |
| `POST /v1/explanations/{explanation_id}/scenarios` | partial | Fail-closed: сценарный пересчёт пока не поддержан |
| `POST /v1/explanations/{explanation_id}/reviews` | implemented | Создаёт обращение в состоянии `CREATED` |
| `GET /v1/reviews/{review_id}` | implemented | Читает последнее сохранённое состояние и append-only историю |
| `POST /v1/reviews/{review_id}/events` | partial | Fail-closed 503 до утверждения банковской callback authority и state-transition matrix |

Точные имена полей, типы, обязательность, operation IDs, permissions, headers и примеры находятся в OpenAPI. Статус каждой операции синхронизируется с текущим ASGI composition root при генерации контракта.

## Заголовки и версии

Все изменяющие `POST` операции требуют:

```http
Authorization: Bearer <service-credential>
Content-Type: application/json
Idempotency-Key: <opaque-retry-key>
```

Дополнительно `POST /v1/decisions` и `POST /v1/decisions/{decision_id}/revisions` требуют `Decision-Context-Id`, выданный регистрацией контекста.

Ответы `/v1/*` имеют `API-Version: 1`. Сервер генерирует `X-Request-ID` независимо от клиентского ввода. В error body поле `trace_id` содержит тот же request ID. При `201`/`202` заголовок `Location` указывает фактический URI созданного ресурса; демонстрационные ID в OpenAPI не являются константами.

`/v1` — major API version, `info.version=1.0.0` — версия публикации контракта, `x-contract-revision` — ревизия design contract. Совместимое добавление необязательных полей/операций допускается в v1; несовместимое изменение схемы, семантики или порядка состояний требует новой major path version. Нельзя менять fingerprint semantics или business identity под прежним контрактом.

## Trusted context и десять признаков

Порядок регистрации:

1. Банк формирует десять признаков и доверенные метаданные уже состоявшегося отказа.
2. Банк фиксирует `data_hash` канонического тела для `REGISTER_DECISION` и регистрирует `/v1/decision-contexts`. Владелец профиля определяет смысл единиц и источников; контекст не переносится между организациями, интеграциями, субъектами, продуктами или операциями.
3. Из ответа берётся `context.id`; затем банк отправляет ровно десять признаков в `/v1/decisions` с `Decision-Context-Id` и новым `Idempotency-Key`.
4. Сервер повторно сверяет привязку контекста, feature hash, service identity и профиль. Успех возвращает стабильный `decision_id`, `revision_id`, `revision_version=1`, `data_hash`, `received_at`.

`DecisionContextCreateRequest.target_operation` — `REGISTER_DECISION` или `REVISE_DECISION`. Для `REVISE_DECISION` обязательно непустое `related_decision_id`; для регистрации нового решения это поле должно отсутствовать. Запрос не принимает организацию/tenant от вызывающей стороны.

### Канонизация и hash separation

`data_hash` и fingerprint транспортной команды — **разные хеши**. Нормативный алгоритм `H(x)` из технической спецификации §6.3 — SHA-256 канонических JSON UTF-8 bytes без BOM и завершающего newline, hex в нижнем регистре. Канонизация сортирует object keys рекурсивно по scalar Unicode code points, сохраняет строки без Unicode normalization, порядок массивов и различие `null`/missing. Повторные JSON keys, непарные surrogate, `NaN`/Infinity отклоняются. Числа читаются из исходных лексем без binary-float округления и нормализуются в десятичную запись без экспоненты/лишних нулей; signed zero → `0`.

```text
data_hash = H(["bind-v1", schema_version, operation, body])
```

Для регистрации snapshot используются `schema_version=creditshield.decision-features.v1`, `operation=REGISTER_DECISION`, `body` — ровно десять §4.1 keys. Для correction используются `schema_version=creditshield.decision-revision.v1`, `operation=REVISE_DECISION`, `body` — `previous_revision_id`, `expected_version`, `reason_code` и полный объект десяти `features`. Значение `schema_version=decision-context.v1` в DTO регистрации контекста — версия самого контекста, а не версия хешируемого набора. `Decision-Context-Id`, Idempotency-Key, credentials и trace ID в `data_hash` не входят.

Operation fingerprint:

```text
H(["op-v1", schema_version, operation, target, body, context_ref,
   subject, profile_version, expected_dialog_version, semantic_params])
```

Для API v1 используется `schema_version=creditshield.rest.v1`; `operation` — точный case-sensitive OpenAPI `operationId`; `target` — стабильный ID path-resource либо `null` для collection registration. `context_ref` равен `null` для регистрации самого контекста и `[context_id, context_version]` для связанных операций. Неприменимые позиции — `null`. `semantic_params` — закрытый список влияющих на результат path/query/header параметров; секреты, Idempotency-Key и trace IDs исключены. Fingerprint реализуется над raw decoded JSON с сохранением numeric lexemes: hash уже распарсенного Python/JavaScript float недостаточен для нормативной эквивалентности `0.94`, `0.940` и `9.4e-1`.

Текущая нормализация для `operationId` закреплена так:

| operationId | `target` | `context_ref` | `expected_dialog_version` | `semantic_params` |
|---|---|---|---|---|
| `registerDecisionContext` | `null` | `null` | `null` | `null` |
| `createDecision` | `null` | ID/version из `Decision-Context-Id` | `null` | `null` |
| `createDecisionRevision` | `decision_id` | ID/version нового `Decision-Context-Id` | `null` | `null` |
| `createExplanation` | `decision_id` | context текущей revision решения | `null` | `null` |
| `createDeliveryReceipt` | `explanation_id` | context revision explanation | `null` | `null` |
| `askExplanationQuestion` | `explanation_id` | context revision explanation | поле body, отдельно от business body | `null` |
| `createScenario` | `explanation_id` | context базовой revision | `null` | `null` |
| `createReview` | `explanation_id` | context revision explanation | `null` | `null` |
| `acceptReviewEvent` | `review_id` | context revision соответствующего review | `null` | `null` |

В `askExplanationQuestion` `expected_dialog_version` извлекается из JSON body в отдельную позицию fingerprint; `dialog_id` остаётся в business body. В `createDeliveryReceipt` из business body исключается только секретный `delivery_token`; остальные поля квитанции остаются семантическими. `Decision-Context-Id` преобразуется в `context_ref`, а не дублируется в `semantic_params`. Во всех текущих v1 операциях нет дополнительных query/semantic headers, поэтому `semantic_params=null`. Новые влияющие query/headers требуют изменения contract revision и новых hash vectors до включения маршрута.

Нормативный примитивный vector из ТЗ: лексемы `0.94`, `0.940` и `9.4e-1` нормализуются в bytes hex `302e3934`, SHA-256 `119e73caef7730ccc4c080b14f716ece0b91fddf01b5b6bac2a57f54d3465157`. Python Core реализует лексемно-сохраняющий parser и канонизатор в `creditshield.domain.canonical_json`; decision create/revision маршруты разбирают исходное HTTP body через этот parser до вычисления `data_hash`. Локальные unit/contract tests проверяют десятичные reference vectors и отклонение повторных ключей, невалидных чисел и Unicode surrogate. Независимая реализация и совместимость с другим языком (например, server-side JavaScript) ещё не подтверждены; примитивный vector сам по себе такого подтверждения не даёт.

## Idempotency и повтор после потери ответа (R02)

`Idempotency-Key` scoped по стабильным `organization + integration + operation + target resource`. Ротация service secret не меняет stable integration identity. Нормализация body и semantic parameters фиксируется fingerprint; другой payload с тем же ключом в том же scope даёт `409` без изменения состояния.

Порядок обработки для любой изменяющей команды:

1. Проверить текущую аутентификацию, разрешение и объектную/subject привязку. Нельзя выдавать ранее сохранённый результат уже лишённому доступа субъекту.
2. Найти scoped Idempotency-Key. Если ключ занят другим fingerprint — `409`; если fingerprint совпадает — вернуть исходные resource IDs с актуальной фильтрацией прав, не исполняя команду заново.
3. Только для новой команды проверить optimistic version / precondition.
4. Атомарно сохранить idempotency record, бизнес-изменение и устойчивый результат операции. При сбое до commit повтор безопасно исполняется; после commit повтор возвращает прежний ID.

Срок хранения транспортного ключа задаётся утверждённой политикой профиля, а не случайным значением в клиенте. После истечения transport-key бизнес-уникальность решения не исчезает. Два разных решения с одинаковым десятикомпонентным вектором не объединяются.

Клиенту интеграции следует повторять timeout/потерянный ответ с **тем же** ключом и идентичным body. Для `429`/`503` нужно соблюдать `Retry-After`; сетевой backoff не должен менять ключ или тело.

## Immutable revisions (R03)

`decision_id` идентифицирует постоянное решение; `revision_id`/`revision_version` — неизменяемый snapshot; `result_version` — результат explanation; `projection_id`/rule version — отдельная клиентская проекция и политика раскрытия.

Исправление отправляется на `/v1/decisions/{decision_id}/revisions` с `previous_revision_id`, `expected_version`, `reason_code`, полными десятью `features` и контекстом `REVISE_DECISION`. Новый context обязан относиться к тому же банку, субъекту и решению. Операция атомарно создаёт новую revision и помечает старую `SUPERSEDED`. При гонке optimistic update выигрывает один запрос (`201`), второй получает `409`. Старый snapshot сохраняется по retention policy; сообщение заёмщика не изменяет банковский snapshot. Поздний worker не должен публиковать результат для superseded revision — проверка current revision/version выполняется атомарно с записью результата.

Для доступной старой revision может быть разрешено историческое чтение с marker и **текущей** фильтрацией прав. Новые explanation, вопросы, сценарии и reviews на superseded snapshot отклоняются с `409 REVISION_SUPERSEDED`. Точный ранее принятый повтор проверяется по R02 до version precondition новой команды.

## GET explanation — статусы и нейтральное раскрытие (A01/R04)

`GET /v1/explanations/{id}` read-only: не создаёт receipt, metering operation или usage event. HTTP `200` имеет непересекающийся `oneOf` по внешнему status:

| Status | Terminal | Projection | Delivery |
|---|---:|---|---|
| `QUEUED`, `RUNNING` | `false` | Нет | Нет |
| `SUPERSEDED` | `true` | Нет | Нет |
| `FAILED` | `true` | Нет | Нет |
| `COMPLETED` | `true` | Обязательна, `projection.status=COMPLETED` | Только при допуске |
| `LIMITED` | `true` | Обязательна, `projection.status=LIMITED` | Возможна только при ненулевом mode и правилах допуска |

`LIMITED` с `mode=null` — отдельная схема без свойства `delivery`. `REVIEW_REQUIRED` остаётся внутренним флагом и не образует публичную ветвь. `RUNNING+delivery`, `FAILED+projection`, `SUPERSEDED+projection` и несовпадающий внешний/внутренний status недопустимы.

После проверки current access и revision проектор заново фильтрует утверждения по текущей политике. Выбирается `VERIFIED` при оставшейся подтверждённой официальной причине; иначе `INDEPENDENT` при разрешённом проверенном выводе модели; иначе `FACTS_ONLY` при разрешённых фактах/расчётах. `FACTS_ONLY`, `INDEPENDENT` и `VERIFIED` — разные источники утверждений, а не степени уверенности одного скоринга. Внутренние коды причин и скрытые причины не раскрываются.

Отсутствующая и скрытая причина должны иметь одинаковое клиентское представление при одинаковых разрешённых фактах. При фактах без подтверждённой причины используется фраза «Точная причина отказа неизвестна». При полном отсутствии допустимых утверждений возвращается нейтральное `LIMITED`, `mode=null`, пустые массивы и «Объяснение сейчас недоступно». Не создаётся автоматическое обращение, delivery или учёт. Отсутствие авторизации остаётся HTTP error, а не LIMITED.

## Delivery receipt and usage (A03/R01)

Только доверенный ответ банка может получить server-to-server `delivery` envelope с opaque token и ссылками на decision/revision/result/projection/rule. GET остаётся read-only и поэтому сейчас возвращает `delivery=null`; внутренний issuer сохраняет только token hash и audit row, но не вызывается из GET. Публичная выдача ждёт отдельного утверждённого POST operationId и idempotency/replay contract (D-064/BLK-009). Этот токен не предназначен заёмщику и не должен попадать в client UI, chat/history, кеш общего доступа, logs, traces или metrics.

Банк отправляет квитанцию `event=CLIENT_DISPLAYED`. Она подтверждает показ клиенту на стороне банка, а не факт доставки HTTP-ответа серверу и не то, что банк начал рассмотрение. `issued_at` — серверное время; первая квитанция принимается только при `received_at < expires_at`. Проверка доверенного `displayed_at` выполняется отдельно с конфигурируемым допуском часов. Повтор уже принятой квитанции проверяется по business dedup до повторной проверки истёкшего token.

Специальный приоритет audit v6:

1. Проверить актуальный доступ.
2. Если transport Idempotency-Key уже занят другим fingerprint — `409`, не проверяя business duplicate.
3. Для свободного ключа или совпадающего fingerprint найти квитанцию по `(organization, delivery_id)`.
4. Точный business repeat возвращает `200` и прежний `receipt_id`, даже после expiry токена в пределах хранения записи; свободный ключ связывается с прежним результатом атомарно.
5. Изменённое содержимое той же доставки — `409`. Новая квитанция проходит все token/subject/revision/projection/rule/time/permission checks и записывается транзакционно (`201`).

Конкурентные первые запросы одной delivery должны дать один `201` и один `200` с одним `receipt_id`. Две разные доставки одного решения могут дать две receipt records, но не две единицы учёта.

До учёта V5-01 требуется одновременно: revision `CURRENT`, phase `FINISHED`, ненулевой mode и хотя бы одно разрешённое типизированное утверждение (fact, verified calculation, official reason или allowed risk factor). Технический summary или пустая проекция не подходят. При отключённом commercial accounting API всё равно не создаёт коммерческие списания; локальный учёт/событие по согласованному профилю — отдельная запись. Десятки GET, staff reread, вопросы и сценарии не увеличивают единицу. Первая допустимая receipt создаёт максимум одну стабильную usage operation на `(organization, decision)` и соответствующий outbox event в одной транзакции.

## Dialog, scenario and review

Пункты ниже описывают целевой v1 контракт. Для фактически доступного поведения приоритет имеет таблица Runtime в начале документа: неполный путь может намеренно возвращать безопасное ограниченное состояние, даже если его целевая схема описывает полный workflow. Вопросы создают первый dialog и первое сообщение атомарно; точный повтор по тому же Idempotency-Key возвращает прежние IDs и исходную версию реплики до проверки optimistic version. Template renderer повторно строит проекцию по актуальной disclosure policy и может отвечать только из оставшихся типизированных утверждений. Пользовательская и assistant реплики хранятся упорядоченно; assistant record содержит версию шаблона и policy version, а GET истории заново рендерит ответ с текущими правами, не раскрывая устаревшую прозу. Свободный текст не становится доказательством и получает список поддерживаемых тем; CALCULATION/DISPUTED_DATA используют только разрешённые ссылки на утверждения. Истёкший dialog даёт `410 DIALOG_EXPIRED`, закрытый — `409 DIALOG_UNAVAILABLE`. Реальный Qwen runtime пока не является источником ответов. Сценарный endpoint отклоняет запрос как `SCENARIO_UNSUPPORTED`; callback review events возвращает 503 до утверждения банковской authority/state-transition matrix. `createReview` и `getReview` доступны, при этом создание review транзакционно добавляет внутреннее событие `review.created` в outbox. Worker обрабатывает explanation jobs через deterministic Core и запускает outbox dispatcher; внешний sink по умолчанию выключен и разрешён только как loopback test receiver.

- Вопрос — только свободный текст или typed intent (`REASON`, `CALCULATION`, `ACTIONS`, `DISPUTED_DATA`) через `oneOf`. Ответ содержит `intent_source=local_llm` только при принятом структурированном плане локальной Qwen; резервный template path возвращает `intent_source=template`. `answer_status=ANSWERED` требует непустой `answer` и пустой `available_topics`; `TOPICS_SUGGESTED` требует непустой список тем и `answer=null`; `UNAVAILABLE` не содержит ни ответа, ни списка тем. Первый вопрос атомарно создаёт dialog и первую user/assistant пару (`201`); продолжение требует пару `dialog_id + expected_dialog_version` и возвращает `200`. R02 replay проверяется прежде чем optimistic version и возвращает исходную `dialog_version`, даже если диалог позднее продолжен. История сохраняет упорядоченные user/assistant сообщения; assistant records привязаны к версии шаблона/policy и каждый раз рендерятся под текущими разрешениями. Истёкший диалог возвращает `410`, закрытый — `409`. Новые сообщения по superseded revision запрещены; история может читаться с текущей фильтрацией прав. Сообщения не создают новую единицу за решение.
- Scenario request содержит base revision/version и непустой partial patch. Изменяются только поля, разрешённые profile. Полный pipeline пересчитывается; `status=UNSUPPORTED` требует `code=SCENARIO_UNSUPPORTED`, а `SUPPORTED` не может содержать этот code. Snapshot исходного решения неизменен. Сценарий не является банковским решением или обещанием одобрения.
- Review создаётся в `CREATED`; это не подтверждает доставку или рассмотрение. `DELIVERED` требует доверенной банковской квитанции/события, `IN_REVIEW` — авторитетного события банка. Бизнес `event_id` отличен от Idempotency-Key. Повтор event_id с тем же содержимым — no-op; изменённое содержимое — `409` и reconciliation. Конкурирующие переходы на одной ожидаемой версии не разрешаются по timestamp; состояние замораживается до авторитетной сверки.

При создании review runtime записывает `review.created` с schema version `creditshield.review-created.v1` и payload только из review/decision/revision IDs и состояния `CREATED`. API role может вставить только этот тип события и получить только сгенерированный `outbox_events.id`; payload/status доступны диспетчеру worker. Запись outbox атомарна с review и начальным review event. Worker запускает dispatcher, но без явно заданного loopback receiver не захватывает события. `explanation.ready` и `review.created` сериализуются по разным strict JSON Schema (`contracts/events/*.v1.schema.json`); оба содержат псевдоним организации и сохранённое время создания события, полученное через fenced SECURITY DEFINER lookup. Локальный receiver не подтверждает доставку банку или платформе.

## Errors and retry rules

Все ошибки используют закрытый envelope: `code`, безопасный `detail`, `trace_id`, опциональный ограниченный allowlist `field_errors[{path, code}]`. Нет echo исходных значений, токенов, DB message, stack trace или raw exception text. Чужой/невидимый объект возвращает безопасную форму без раскрытия его существования.

| HTTP | Базовый code | Поведение |
|---:|---|---|
| `400` | `INVALID_REQUEST` | Невалидный JSON/кодировка; исправить запрос |
| `401` | `UNAUTHENTICATED` | Проверить service credential |
| `403` | `PERMISSION_DENIED` | Не повторять без изменения полномочий |
| `404` | `RESOURCE_NOT_FOUND` | Не делает вывод о существовании чужого объекта |
| `409` | `IDEMPOTENCY_CONFLICT` / domain-specific conflict | Проверить fingerprint, revision/version, receipt или event conflict |
| `422` | `VALIDATION_ERROR` | Исправить схему/профиль/semantic values |
| `429` | `RATE_LIMITED` | Повторить не раньше `Retry-After` |
| `500` | `INTERNAL_ERROR` | Без внутренних подробностей; безопасный retry только с тем же ключом и неизменным телом |
| `503` | `DEPENDENCY_UNAVAILABLE` | Защищённая выдача закрыта; `Retry-After`; health live остаётся доступен |

`409` также может иметь более точные коды (`REVISION_CONFLICT`, `REVISION_SUPERSEDED`, `DELIVERY_CONFLICT`, `EVENT_CONFLICT`) при сохранении HTTP semantics. В контракте схема кода остаётся строковой, поэтому машинные коды расширяются обратно совместимо; потребитель не должен разбирать `detail`.

## Events and local limitations

`explanation.ready` содержит только event ID, organization pseudonym, decision/revision IDs, result version и timestamp — без projection и delivery token. Получатель заново вызывает GET и проверяет current revision. `usage.recorded` ссылается на стабильную usage operation, receipt, delivery, mode/status и rule version; получатель дедуплицирует `event_id`. Обе JSON Schema находятся в `contracts/events/`.

Банком/владельцем продукта ещё должны быть утверждены семантика полей, units, reason catalog/disclosure, TTL/skew allowance, receipt/metering policy, dialog TTL/quotas и review state source (см. `BLOCKERS.md`). Неизвестные значения остаются profile-owned; контракт не является подтверждением их банковского согласования.
