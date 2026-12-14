# План разработки CreditShield Core + API

Статус на 2026-12-14: шаги 01–03 завершены; storage/access subset шага 04 опубликован. P3 — текущий незавершённый этап: инженерный ML pipeline, training/preparation runner и synthetic tests реализованы, fail-closed gates и preregistration согласованы с открытыми блокерами. Полное выполнение P3 остановлено до Data Owner admission (BLK-004), физической изоляции трёх trust zones и negative ACL tests (BLK-005), а также Model Owner approval точного plan SHA (BLK-011). На GMSC не читали payload и не обучали модель; synthetic fits являются только проверками кода. P5 целиком остаётся частичным до подключения HTTP use cases, worker polling/lease renewal и outbox delivery. Единственные нормативные acceptance criteria находятся в `docs/production-readiness.md`.

## 1. Цель и конечный результат

Результат полной разработки — воспроизводимый путь от проверенного GiveMeSomeCredit ZIP до HTTP-ответа работающего API, включая обученную модель риска просрочки, локальный детерминированный Core, доказательное объяснение, PostgreSQL, worker, Qwen3 на CPU, интеграционные контракты, CI и восстановление. Синтетическая модель допустима только для быстрых тестов. Исследовательский профиль GMSC не разрешает выдавать его модельные факторы реальным заёмщикам.

Внешние системы и пользовательские интерфейсы не строятся. Локальная поставка: API + PostgreSQL + отдельный worker; Qwen — отдельный внутренний процесс/опциональный compose profile. Redis, GPU, внешняя LLM, Kafka, Kubernetes и веб-платформа не являются условием базового локального запуска.

## 2. Зависимости и критический путь

```text
P0 Repository/bootstrap + docs + acceptance registry
  └── P1 Contracts + OpenAPI + CI baseline
        ├── P2 Core domain/contracts/evidence (pure Python)
        │     ├── P3 GMSC prepare/splits/model pipeline
        │     │     └── P4 Model explainability/artifact lifecycle
        │     └── P5 API persistence/auth/revisions/jobs
        │           ├── P6 Projection/delivery/metering/reviews/scenarios
        │           └── P7 Qwen/chat adapter and evaluation
        └── P8 Security/observability/ops/restore hardening
              └── P9 Full E2E, performance, acceptance evidence
                    └── P10 Handover and readiness decisions
```

P2, P3 и P5 можно развивать параллельно после фиксации общих контрактов. Публикация модельных факторов требует P3+P4 и разрешения профиля; `INDEPENDENT` для банковского клиента дополнительно требует локальной независимой валидации. Полный E2E зависит от P1–P9. Production readiness зависит также от внешних владельцев и инфраструктуры.

## 3. Этапы и контрольные выходы

### P0 — Подготовка репозитория и согласованной спецификации (завершён)

Выходы: `AGENTS.md`, `DEVELOPMENT_PLAN.md`, `PROGRESS.md`, `DECISIONS.md`, `BLOCKERS.md`, `HANDOFF.md`, `docs/TECHNICAL_SPECIFICATION.md`, `docs/production-readiness.md`, безопасный `.gitignore`.

Задачи:

- P0.1 — зафиксировать полные версии источников, их SHA и границы аудита.
- P0.2 — проверить локальный каталог, remote, ветви, историю, идентичность Git и доступ GitHub.
- P0.3 — инвентаризировать код, API, БД, миграции, тесты, CI и документацию; не предполагать существование отсутствующих компонентов.
- P0.4 — согласовать уточнения аудита 01–07 и перенести нормативные критерии в единый реестр.
- P0.5 — подготовить handoff и зафиксировать начальный baseline.

Контроль P0: все требуемые файлы существуют; нет противоречий в правилах аудита; 65 базовых ID присутствуют ровно по одному; архив не попадает в Git; staged diff просмотрен; локальный автор/коммитер правильные. Контроль P0 пройден; сам по себе P0 не даёт статуса ENGINEERING_READY.

### P1 — Базовые контракты, схема API и CI

Зависимость: P0. Выходы: версионированный OpenAPI, JSON examples, типизированные error schemas, contract tests, CI skeleton, локальные команды, границы импорта. Сначала маршруты и состояния A01–A03/R01–R04/V5-03/V5-04 согласуются с приложением и независимым интегратором.

Малые задачи:

- P1.1 — описать существующие маршруты и несовместимости; в текущей пустой базе начать с контрактов §4 ТЗ без дублирующих endpoint.
- P1.2 — закрепить request schema с 10 точными именами полей, nullable, numeric constraints и `additionalProperties: false`.
- P1.3 — описать Decision Context, trusted metadata, revision и idempotency headers.
- P1.4 — описать GET envelope через непересекающийся `oneOf`; проверить целые JSON-конверты.
- P1.5 — определить machine error codes/HTTP status/Retry-After и безопасное сокрытие чужих объектов.
- P1.6 — добавить локальные contract lint/schema tests и GitHub Actions с минимальными permissions.
- P1.7 — закрепить команды `make ci`, `make test-contract`, `make test-core`, `make test-postgres`, `make test-e2e` (допускаются документированные аналоги).

Критерии: OpenAPI валиден; примеры проходят schema validation; позитивные/негативные ветви проверены; CI выполняется на чистом окружении с реальным PostgreSQL для интеграционных тестов.

**Результат P1 (локальная реализация):**

- Создан Python-пакет `src/creditshield` с границами `domain`, `core`, `application`, `adapters`, `api` и `worker`. AST-тесты запрещают нижним слоям импортировать транспорт и инфраструктуру; `application` зависит от портов, а не от SQLAlchemy/FastAPI.
- Добавлены настройки окружения с валидацией PostgreSQL URL и pool-параметров; секреты представлены `SecretStr`. Базовый dev-пароль запрещён при `environment=production`.
- Добавлены async PostgreSQL adapter, независимые liveness/readiness маршруты, унифицированные HTTP errors, request correlation и JSON logging с allowlist полей.
- Добавлен статический версионированный OpenAPI design contract; в runtime включены только `/health/live` и `/health/ready`. Остальные `/v1/*` операции помечены `contract-only` и не выдаются за реализованные маршруты.
- Контракт расширен для регистрации trusted decision context, десяти признаков, создания решения/неизменяемой revision, статусов explanation, доставки/usage, questions/dialogs, scenarios и review events. Добавлены `docs/api-contract.md`, `docs/integration.md`, синтетические examples и отдельные JSON Schema событий.
- Для A01/R04 добавлены согласованные Pydantic/JSON Schema ограничения режимов `VERIFIED`/`INDEPENDENT`/`FACTS_ONLY` и нейтрального `LIMITED/mode=null`; GET имеет disjoint `oneOf` branches. R02 закреплён по operationId, scope, target, context_ref, replay priority и fingerprint normalization; V5-02 priority повторной квитанции закреплён в описании операции и тестах.
- Зафиксированы HTTP machine codes, `API-Version`/`X-Request-ID`/`Location` headers, revision optimistic version, response source `intent_source`, JSON Schema events `explanation.ready` и `usage.recorded`. `contracts/canonicalization-v1.json` содержит reference vectors; полноценный raw-body canonicalizer и cross-language runtime не реализованы и остаются P2.5.
- Добавлен отдельный worker-процесс с сигналами завершения и явным режимом standby (`work_consumption_enabled=false`). Очередь, leases, retries, fencing и outbox не имитируются и остаются P5.
- Зафиксированы Python 3.12 и зависимости через `uv.lock`; добавлены Ruff, строгий mypy, pytest/Hypothesis, Dockerfile, Compose и GitHub Actions.
- Локально пройдены `make ci` (16 unit + 55 contract tests), включая OpenAPI 3.1 validator и синтетические JSON-примеры против JSON Schema, а также `make test-e2e`: чистая сборка, PostgreSQL 17.12, API live/ready, worker standby, UID 10001, read-only API filesystem, реальный PostgreSQL integration test (1 passed) и graceful shutdown.
- Удалённый GitHub Actions CI прошёл на опубликованном stage-2 SHA `43ec63316b3e3021b5002d17c0f457c8caeab6c9`: quality/unit/contracts, PostgreSQL integration и Docker Compose smoke — все три jobs `success` (run `49139731502`).

Границы: доменные сущности/алгоритмы, `explain/simulate/verify`, миграции, tenant authentication/RLS, durable job processing, модель, Qwen, billing и сторонние сервисы не реализованы в P1.

**Текущий API contract task:** локальная реализация и проверки завершены; pending — review полного diff, handoff update, commit/push, GitHub Actions на новом SHA. Успешные P1 runs `49139731502` (43ec...) и `49139963207` (5364...) не являются CI-доказательством ещё не опубликованного contract diff.

### P2 — Доменное ядро и модель доказательств

**Статус: NOT_STARTED.** До отдельного запроса на P2 не добавлять доменные модели, explain/simulate/verify или evidence resolver.

Зависимость: P1. Выход: чистая библиотека `domain/core/application` контрактов, не импортирующая FastAPI/ORM в ядро.

Малые задачи:

- P2.1 — типы snapshot, feature definitions, policy/catalog versions, evidence provenance и projection.
- P2.2 — строгая проверка 10 признаков, профиля единиц, null и диапазонов.
- P2.3 — чистые функции `explain(snapshot, policy, catalog)`, `simulate(snapshot, changes, policy)`, `verify(result, evidence, policy)`.
- P2.4 — раздельные сущности fact / CreditShield risk factor / official bank reason.
- P2.5 — детерминированная канонизация/хеширование по V5-04 и эталонные векторы Python/server-JS.
- P2.6 — evidence resolver, disclosure policy, neutral fallback и групповые ограничения выдачи.
- P2.7 — property-based tests инвариантов, проверка границ импортов и повторяемости без системных часов.

Критерии: фиксированные inputs/resources дают одинаковый результат; ядро без HTTP, ORM, БД, системного времени и LLM; неподтверждённое утверждение не попадает в projection.

### P3 — Подготовка данных и воспроизводимый GMSC pipeline

Зависимость: P1/P2 и BLK-004/005 для полного обучающего прогона. До снятия блокеров допустимы только metadata-only ZIP audit, синтетические и заранее разрешённые открытые данные. Содержимое GMSC ZIP не открывать; архив не отправлять внешним сервисам.

Статус на 2026-12-14: инженерные средства P3 реализованы для синтетической проверки: metadata-only ZIP audit, `gmsc-feature-pipeline-v1`, canonical grouped 70/15/15 allocator, общий пятифолдовый `StratifiedGroupKFold` manifest, шесть model families, CV runner, cross-fitted calibration, binary metrics/paired group bootstrap, explainability/stability helpers, private experiment registry и model-bundle integrity checker. Все пять настраиваемых семейств проходят synthetic fit smoke; эти прогоны не используют GMSC. Preregistration переведена в `DRAFT_PENDING_MODEL_OWNER_APPROVAL`; подготовка данных и training runner блокируются до внешних evidence BLK-004/005/011. Реальный архивный payload не читался; реальные split packs, статистики, model fit, tuning, calibration, subgroup/ablation и locked-final evaluation не выполнялись. Ни одна модель на GMSC не обучена.

Малые задачи:

- P3.1 — реализовать безопасный metadata-only audit CLI с явным `--zip`/`GMSC_ZIP`, лимитами архива и allowlist файлов (payload import требует manifest gate).
- P3.2 — сверить ZIP SHA и состав (выполнено по metadata); строки, классы, пропуски и дубликаты остаются BLOCKED до BLK-004.
- P3.3 — интерпретировать Data Dictionary; не запускать чтение XLS до проверенного допуска. Контракт десяти признаков и исключение индекса/target уже закреплены кодом.
- P3.4 — allocator и split-manifest validator проверяются синтетически; real grouped stratified packs 70/15/15 и их hash chain не созданы.
- P3.5 — fail-closed проверки плана и approval references добавлены в preparation/training; физическое разделение trusted preparation, training/CI и independent evaluator не реализовано и не доказано. BLK-005 открыт; декларативный JSON не принимается как ACL proof.
- P3.6 — transform реализован, но реальные missingness, `96/98`, outlier, DebtRatio профили и ablations не измерены.
- P3.7 — CV runner и fold manifest проходят синтетические проверки; реальные grouped folds, preprocessing fit и CV заблокированы BLK-004/005/011.
- P3.8 — runner/selection код для constant prior, Logistic Regression, CatBoost, LightGBM, XGBoost и EBM проходит только synthetic smoke. Selection пока возвращает `SELECTED_FOR_POST_CV_ANALYSIS`; stability/explainability, subgroup/bootstrap CIs и age/dependents ablations ещё не подключены к hard gates. Реальное сравнение не запускалось.
- P3.9 — cross-fit калибровка проверена на синтетике; helper финального calibrator не образует отдельный workflow. Freeze bundle и отдельный одноразовый locked-final evaluator не реализованы. R07/SCN-14 остаются NOT_TESTED.
- P3.10 — hash-chain registry tooling готов, но реестр пуст; реальный aggregate report и evidence receipts отсутствуют.

Критерии завершения P3 не достигнуты: требуются проверенный Data Owner admission, фактические физические ACL/negative tests, Model Owner approval точного plan SHA, real split manifests, полный воспроизводимый CV/selection/stability/ablation run, frozen calibration bundle, независимый one-time evaluator и aggregate-only evidence. До этого P3 и связанные acceptance IDs не могут быть отмечены завершёнными.

### P4 — Объяснимость и жизненный цикл артефактов

Зависимость: P2/P3.

Малые задачи:

- P4.1 — для линейной модели точное разложение предиктора; для деревьев TreeSHAP; для EBM — собственные члены.
- P4.2 — проверить `base + contributions ≈ raw model output`; не приписывать аддитивность после нелинейной калибровки.
- P4.3 — группировать экономические понятия без повторного учёта компонентов/interactions.
- P4.4 — устойчивость знака/top groups, подавление нестабильных факторов и максимум 3 положительных группы.
- P4.5 — версионированный комплект preprocess/model/calibrator/explainer/reference/profile/manifest.
- P4.6 — подпись/доверенный manifest, smoke, атомарное переключение, rollback и закрепление версии за job.
- P4.7 — отзыв артефакта, запрет модельной публикации, тест гонки с перезапуском worker и чистка Qwen memory/cache по V5-06.
- P4.8 — реестр доверенных версий, банковские rules/profile compatibility, контракт внешнего bank-model adapter и безопасный shadow mode по A06.

Критерии: вклад математически согласован; прогноз/вклад/калибровка проверены по разным шкалам; повреждённый или отозванный artifact не может быть выдан.

### P5 — API, tenant isolation и надёжные задания

Зависимость: P1/P2. Существующий контракт и потребители должны быть обследованы до миграций. Статус на 2026-12-14: storage/access subset этапа 04 реализован и проверен на PostgreSQL 17.12 и Compose; найденная same-bank cross-integration утечка в operational records устранена миграцией `d4c8f19a2e73` и negative integration tests. P5 в целом остаётся частичным до HTTP/use-case интеграции, worker loop и outbox delivery.

Малые задачи:

- [x] P5.1 — service credentials, full-token/HMAC verification, live permission intersection, organization/integration active-state enforcement, staged no-downtime rotation, explicit revoke, operator CLI and protected tenant scope.
- [x] P5.2 — PostgreSQL schema, composite keys/FKs, forced RLS across tenant tables, private transaction scopes, immutable snapshots/audit and separate API/worker/migrator runtime roles; audit/outbox/deletion records additionally require exact organization/integration/subject scope, un-attributed legacy rows are hidden from API/worker, and role bootstrap rejects unapproved memberships/options.
- [x] P5.3 — versioned Alembic migrations; isolated fresh install, upgrade, downgrade/re-upgrade, ORM schema check, exact revision binding and partial unique key-rotation lineage index with duplicate preflight.
- [~] P5.4 — persistence workflows for trusted contexts, decisions, immutable snapshots, explanations and jobs are implemented; HTTP `POST /v1/decision-contexts` and `POST /v1/decisions` routes remain contract-only.
- [x] P5.5 — scoped idempotency reservation, separate HMAC pepper, canonical numeric/string encoding, exact replay/conflict behavior and business uniqueness are implemented at the persistence layer.
- [x] P5.6 — immutable revisions, optimistic expected-version checks, atomic explanation supersede and stale-worker fencing.
- [~] P5.7 — PostgreSQL job queue, `SKIP LOCKED` claims, bounded lease, attempt budget and fencing are implemented; worker polling/Qwen execution, lease renewal, outbox claim/ack and delivery remain pending.
- [~] P5.8 — process lifecycle, request IDs and live/ready endpoints exist; readiness still checks database reachability only and does not implement full R10 dependency/schema verification.
- [x] P5.9 — real-PostgreSQL integration tests cover migration paths, tenant/client isolation (including same-bank, same-subject cross-integration reads of audit/outbox/deletion and NULL/legacy-unattributed records), live permission changes, suspended organizations, staged key rotation/branch rejection, revision/idempotency/job races, immutable triggers and retention blocking.
- [x] P5.10 — append-only audit writer with allowlisted typed metadata, technical actor/resource identifiers and database-aligned result codes; retention/deletion workflow fails closed and never performs unapproved physical erasure.

Storage/access evidence (2026-12-14): commit `10669e4c21a21287c640e0bfa99737b2f9f3c9dd` pushed to `feat/creditshield-explanations`; GitHub Actions run `49311848564` PASS on that exact SHA (PostgreSQL integration, Docker Compose clean-start smoke, Format/Lint/Types/Unit/Contract). Locally, `make ci` PASS (133 unit, 55 contract, 1 worker test; Ruff, mypy, OpenAPI and documentation checks); `API_PORT=18084 POSTGRES_PORT=15438 make test-e2e` PASS on PostgreSQL 17.12 (`2 passed`, fresh schema → head `d4c8f19a2e73` → `alembic check` → downgrade to initial → re-upgrade → head; cross-integration/legacy-unattributed regression cases included). Compose verifies PostgreSQL healthy, API live/ready, worker standby, non-root/read-only containers, rejection of an injected external role membership and graceful stop. Role bootstrap and runner reject unexpected app-role memberships and ADMIN/INHERIT/SET options; `scripts/run_postgres_tests.py` uses the same configurable `UV` executable for nested Alembic commands. The `alembic check` run emits a known SQLAlchemy reflection SAWarning for `dialect_options`; it is not suppressed and the check succeeds. HTTP 409 mapping, business-state + outbox atomicity, Qwen worker execution, key-admin role, network policy and full readiness/restore acceptance remain open; do not mark P5 acceptance IDs PASS yet.

### P6 — Проекции, сценарии, доставка/учёт и рассмотрение

Зависимость: P1/P2/P5 и для реальной банковской выдачи — внешние решения BLK-007–010.

Малые задачи:

- P6.1 — R04 disclosure projection и read-time policy filtering, включая старые истории.
- P6.2 — FACTS_ONLY/INDEPENDENT/VERIFIED и LIMITED/COMPLETED без раскрытия внутренних кодов.
- P6.3 — сценарии только для разрешённых изменяемых полей; полный повтор pipeline; unsupported при зависимых/неизвестных данных.
- P6.4 — delivery envelope/token, token hash, issuance, TTL и запрет утечки в клиент/логи/кеш.
- P6.5 — квитанция CLIENT_DISPLAYED с конфликтным приоритетом R02/V5-02 и граничным временем.
- P6.6 — metering gate V5-01, stable operation ID, transactional outbox, test receiver и reconciliation.
- P6.7 — appeal/review lifecycle, event identity, sequence reconciliation и R12/V5-07.
- P6.8 — отзыв permissions/artifact и безопасная повторная проекция.

Критерии: GET — read-only; учёт только после разрешённой квитанции/локальной политики; повтор не создаёт вторую единицу; пустая projection не имеет delivery; конфликт статусов обращений приостанавливает переходы до сверки.

### P7 — Qwen3 диалоговый адаптер

Зависимость: P1/P2/P5/P6. Реальная модель дополнительно зависит от BLK-006/013.

Малые задачи:

- P7.1 — локальный `llama-server` CPU-only с закреплённой ревизией GGUF, SHA, лицензией и сборкой.
- P7.2 — ограничить память отдельной cgroup: цель 2.0 GB, верхний предел 2.5 GB для сервиса inference.
- P7.3 — закрепить контекст 2048, response 256, temperature 0.3, 4 CPU threads, 1 inference slot, GPU offload 0, `enable_thinking=false`.
- P7.4 — JSON intent plan с закрытой схемой: intent, allowed fact refs, catalog fragment IDs, clarification; zero arbitrary prose/tools.
- P7.5 — проверка семантической совместимости ссылок в Core; финальный текст только шаблонный renderer.
- P7.6 — conversation store/version/idempotency/TTL, token-budget и policy refresh на каждом запросе.
- P7.7 — безопасный fallback, `intent_source=local_llm|template`, отсутствие блокировки базового объяснения при сбое LLM.
- P7.8 — не менее 500 русскоязычных диалогов, frozen split и evaluation R09/V5-08.
- P7.9 — benchmark 100 сообщений, конкурентность, cold/warm memory peak, latency и доля template fallback.

Критерии: тестовый двойник в CI не выдаётся за настоящий GGUF; модель не может иметь DB/tools; неподходящие fact refs отклоняются; текст рендерится из разрешённого каталога.

### P8 — Безопасность, наблюдаемость, надёжность и поставка

Зависимость: P5/P6; параллельно P7.

Малые задачи:

- P8.1 — structured JSON logging, Prometheus metrics, OpenTelemetry traces; исключить анкеты, secrets и message text.
- P8.2 — request/response sizes, rate limits, timeouts, fairness/quota policies и bounded retries.
- P8.3 — retention/deletion policy, audit append-only, fail-closed при недоступности audit.
- P8.4 — SBOM, locked dependencies/image digests, secret/dependency/image scanners, provenance/signature policy.
- P8.5 — backup/restore runbook, quarantine marker вне backup, independent deletion/revocation/metering journal.
- P8.6 — restore test: сверка до readiness/outbox; карантин после рестарта сохраняется.
- P8.7 — threat model, tenant isolation review, license/legal evidence.

Критерии: потеря обязательного audit блокирует выдачу; unknown quarantine state закрывает readiness; high/critical supply findings блокируют release при отсутствии действующего исключения.

### P9 — Контрактные, E2E, нагрузочные и независимые проверки

Зависимость: P1–P8. Выполнять на чистом окружении и точном последнем SHA.

Малые задачи:

- P9.1 — все 65 базовых ID реестра присутствуют и уникальны; completeness mutation test.
- P9.2 — все 16 исходных сценариев и E2E-01..11.
- P9.3 — E2E-05/06 непрерывны для одного решения; E2E-11 изолирован от отчёта, который он проверяет.
- P9.4 — контрактные позитивные и негативные проверки каждой ветви статуса/квитанции/повторов.
- P9.5 — synthetic CI для core/API/model adapter; protected real-dataset job; true GGUF evaluation job.
- P9.6 — нагрузочные профили 100k/500k/1m/5m monthly с явными RPS и распределением chat; measure accepted vs completed.
- P9.7 — API receive p95 200ms, structured explanation p95 500ms, Qwen p95/p99 5s/10s — как предварительные цели после согласования, не SLA.
- P9.8 — measured cgroup RAM/no-swap, p50/p95/p99, queue and fallback proportions.
- P9.9 — CI artifact: run ID, tested SHA, source/model/config hashes, evidence refs, statuses and residual risks.

Критерии: не допускается PASS без доказательства; skipped/duplicate/wrong profile/wrong SHA/missing artifact блокируют итог; отчёт E2E-11 тестируется только на отдельной копии.

### P10 — Передача и независимые статусы готовности

Зависимость: P9 и внешние согласования.

- P10.1 — `docs/model-card.md`, data-quality report, experiment registry и verified model manifest.
- P10.2 — integration pack: OpenAPI, JSON, curl, Postman, Python и server-JS examples, synthetic fixtures.
- P10.3 — architecture/evidence/operations/security/retention/disaster-recovery/runbooks.
- P10.4 — сверка владельцев открытых решений; список исключённых возможностей по профилям.
- P10.5 — отдельные conclusions ENGINEERING_READY, PILOT_READY, PRODUCTION_READY с evidence.
- P10.6 — полный handoff, чистый `git status`, commit/PR/CI record; без merge/release/deploy.

## 4. Правила декомпозиции

Каждая будущая задача должна быть достаточно малой, чтобы её можно было проверить независимо. Карточка задачи обязана содержать: ID плана, привязанные acceptance IDs, предпосылки, изменяемые файлы/слои, тест до/после, риск совместимости, команду проверки, ожидаемый артефакт и конкретный handoff. Один коммит должен представлять один осмысленный проверенный результат, не обязательно одну карточку.

Не объединять в один шаг: обучение и независимую оценку; получение delivery token и client projection; решение банка и model prediction; revision и explanation version; состояние review и кредитное решение; подтверждение доставки и коммерческое списание; внутренний REVIEW_REQUIRED и публичный статус.

## 5. Выходные условия по готовности

- **Подготовительный этап:** документация согласована и зафиксирована. Это не ENGINEERING_READY.
- **ENGINEERING_READY:** полный локальный ZIP → prepared datasets → обученная модель → проверенные вклады → HTTP с PostgreSQL/worker + настоящий GGUF и memory test + migrations/tenant/contract/E2E/restore и CI на точном SHA. Если нет ZIP, отдельно можно проверять FACTS_ONLY, но полное инженерное заключение запрещено.
- **PILOT_READY:** конкретный банк и profile, согласованные semantics/disclosure/receipt/accounting, локальная независимая validation, совместный путь или явно выключенный commercial accounting; недоступные режимы перечислены отдельно.
- **PRODUCTION_READY:** production trust roots, external ownership approvals, legal review, target infrastructure/restore evidence, operational SLO measurements and independent sign-off.

Ни один из этих статусов не присваивается по документам, которые только описывают желаемое состояние.
