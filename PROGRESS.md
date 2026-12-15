# CreditShield Core + API — прогресс

Последнее обновление: 2026-12-15 14:50 (+05:00). Ветка `feat/creditshield-explanations`; локальный HEAD и upstream совпадают на `b6665cbe252ecc3c4da9c6d937d73d63ed0230da`. Рабочее дерево содержит 68 изменённых tracked paths и 151 untracked path; индекс Git пуст. Пользовательский `CreditShield-Agent.md` остаётся untracked. Ничего не очищалось/reset/stash и не коммитилось/push/merge/release/deploy.

Ускоренная реализация API/Core: добавлены field-level evidence references, immutable evidence hashes, typed projection codec, deterministic `CoreJobExecutor`, worker polling и current-policy GET projection. API принимает DECLINED bank decision, сохраняет revision-bound feature/official-reason evidence; worker вызывает Core без Qwen, пишет typed projection, PostgreSQL completion gate проверяет envelope/revision/hash/fencing, GET повторно фильтрует результат текущей disclosure policy. На настоящем PostgreSQL ASGI path подтверждён `COMPLETED/VERIFIED` с тремя разрешёнными фактами и официальной причиной; без полного provenance результат остаётся нейтральным `LIMITED`.

**Финальная проверка 2026-12-15:** `make ci` PASS — Ruff format 198 файлов, Ruff lint, mypy 87 source files, unit **785 passed**, ML synthetic **42 passed**, contracts **55 passed**, worker **15 passed**, OpenAPI/docs/GMSC preregistration/empty registry PASS. `make test-e2e` PASS — чистая Compose сборка API/worker, readiness, fresh migrations до `a2c7e9f1b640`, downgrade/re-upgrade, `alembic check`, PostgreSQL integration **15 passed**, synthetic isolation **17 negative checks**, worker polling + graceful shutdown. `make acceptance-report`/`make acceptance-validate` PASS; все **77 полных acceptance IDs остаются NOT_TESTED**, `ENGINEERING_READY`, `PILOT_READY`, `PRODUCTION_READY` — `NOT_READY`.

## Текущее состояние на 2026-12-15

**Реализовано в рабочем дереве:** чистый Core с typed facts/official reasons/risk factors, проверкой и режимами VERIFIED/FACTS_ONLY/LIMITED; field-level provenance storage и immutable typed projection codec; deterministic Core worker, PostgreSQL fenced completion gate и текущая policy-filtered GET projection; API context/decision/revision/explanation, dialog read, receipt, question capture, review create/read; PostgreSQL schema/roles/RLS/idempotency/audit/jobs; outbox producers и fenced dispatcher adapter; key-admin CLI; Compose API/worker runtime. Qwen adapter/benchmark harness и GMSC ML tooling существуют отдельно от базового deterministic refusal path.

**Фактически подтверждено:** `make ci` PASS — Ruff/format 198 files, mypy 87 source files, 785 unit, 42 ML synthetic, 55 contract/OpenAPI, 15 worker. `make test-e2e` PASS — Alembic fresh install до head `a2c7e9f1b640`, `alembic check`, полный downgrade/re-upgrade, PostgreSQL integration **15 passed**, API/worker healthy, worker polling и graceful shutdown. `make isolation-check` PASS: 17 synthetic negative checks; report records `target_environment_verified=false`. `make docs-check` и acceptance report validation PASS. `make security-check` remains BLOCKED: Trivy vulnerability database download/update недоступен, поэтому vulnerability scan PASS не получен.

**Ограничения runtime:** вопрос сохраняется, но `answer_status=UNAVAILABLE`; API пока не создаёт первый dialog; scenarios unsupported; delivery-token issuer отсутствует, receipt требует заранее provisioning-ом выданный token; authoritative review callback 503 до bank authority/state matrix. Outbox dispatcher имеет claim/ack/retry, но не подключён к worker main и external sink отсутствует. Qwen/GGUF не требуется для базового Core explanation path, однако настоящий Qwen runtime и 500+ dialogue evaluation отсутствуют. Worker polling работает; lease renewal/per-node workload identity остаются открыты.

**GMSC:** исходный ZIP и CSV/XLS payload не читались; обучение, tuning, calibration, experiments и locked-final evaluation не запускались. Preregistration: `training_authorized=false`, `locked_final_evaluation_authorized=false`, registry records=0. Kaggle terms `Subject to Competition Rules`; применимое разрешение на локальное product research не подтверждено. В metadata-only inventory найдены `development.csv`, `calibration.csv`, `evaluator/locked_final.csv` и `split_manifest.json` в `artifacts/private-data`; содержимое/хеши не открывались, происхождение и ACL неизвестны, прежнее утверждение об отсутствии pack-файлов снято. BLK-004 открыт по source/terms; BLK-005 — по provenance/physical isolation; BLK-006 — no trusted GGUF; BLK-011 — approval первой принятой модели. User pause сохраняется.

**Нормативная сверка:** актуальный SHA `CreditShield-Agent.md` — `809ed56538680fc20f55fcf23dba66983b6c6ae7c99ed29d05cd7519599b9ed3`; `docs/TECHNICAL_SPECIFICATION.md` обновлён. Сам исходный файл остаётся untracked; preregistration проверяет pinned SHA в спецификации и сверяет байты локально, когда файл доступен.

**Готовность:** `ENGINEERING_READY=NOT_READY`, `PILOT_READY=NOT_READY`, `PRODUCTION_READY=NOT_READY` по fail-closed SHA-bound report. Полный local refusal explanation path работает на attested bank evidence, но formal per-ID acceptance artifacts требуют чистого проверенного commit SHA и независимой проверки. Engineering дополнительно ждёт разрешённые GMSC source/terms + физическую изоляцию и model acceptance там, где это требуется r6. Pilot ждёт bank profile/units/catalog/disclosure approvals и совместную validation; production — trust roots, target DR/RPO/RTO, legal/owner sign-offs, quotas/mTLS and target capacity.

**Следующее действие:** продолжать функциональные API gaps: dialog provisioning + answer path; delivery token issuance/receipt lifecycle; bank-authorized review callbacks; outbox dispatcher + sink. Внешние gates BLK-004/005/006/007/008/011/013/015/016/017 остаются открытыми. Не открывать GMSC payload и не запускать обучение, пока source/terms/ACL evidence и user pause не разрешат это отдельно.

## Текущее состояние

**Этап:** проектные шаги 01–03 завершены; storage/access subset шага 04 опубликован. Шаг 05/P3 — инженерная подготовка (metadata-only audit, feature/split primitives, CV/metrics/registry/bundle tooling) готова для синтетических проверок; эмпирическая подготовка настоящих данных заблокирована BLK-004/005, запуск обучения — также BLK-011. Релизный пакет для получения трёх внешних согласований подготовлен, но сами согласования отсутствуют. P5 целиком остаётся частичным до HTTP/use-case интеграции, worker polling/lease renewal, Qwen execution и outbox delivery.

## P3 — обновление 2026-12-14 22:57 (+05:00)

Коммит `5d623bfb76f9f50fe4b29a4079812d9e318ec7cd` добавил рабочие engineering primitives для GMSC: подготовку hash-bound split packs, development-only CV runner для constant prior + Logistic Regression/CatBoost/LightGBM/XGBoost/EBM, Optuna budget, cross-fitted calibration, metrics/bootstrap, explainability/stability helpers, registry/bundle checks и synthetic tests. Подготовка и обучение fail-closed, пока preregistration остаётся `DRAFT_PENDING_MODEL_OWNER_APPROVAL`; точный plan SHA — `1c3548c464b038c101183354461bbdeacb4c9a787a7fa559ec49f5c5654599b6`.

В P3 завершён metadata-only audit и значительная часть кода/синтетической проверки. Полный этап остаётся незавершённым: реальный GMSC payload, статистики и split packs заблокированы BLK-004; физическая изоляция preparation/training/evaluator и negative ACL tests — BLK-005; утверждение модели, числовых порогов и протокола — BLK-011. P3.8 selection сейчас остаётся provisional до интеграции stability/explainability, subgroup/bootstrap CIs и age/dependents ablations в hard gates. P3.9 требует отдельного final-calibration workflow, immutable frozen bundle и независимого одноразового locked-final evaluator. Registry пока пуст.

Проверки последнего implementation commit: `make ci` PASS (217 unit, 41 ML synthetic, 55 contract; Ruff format/lint; mypy 45 source files; OpenAPI; docs registry; worker; preregistration; empty registry). Core-only dev install без pandas/xlrd: 210 unit passed, 1 пропущен из-за отсутствующего optional sklearn. SHAP/LightGBM выдаёт upstream warning об изменившемся формате TreeExplainer, проверка объяснений проходит. GitHub Actions #14 на точном SHA `2294a2f` прошёл 3/3 jobs, включая PostgreSQL integration и Compose smoke. Никаких GMSC payload reads, GMSC model fits, tuning или locked-final runs не было. Следующее действие: закрыть внешние gates BLK-004/005/011; до этого реальный P3.2–P3.10 не запускать.

**Локальный каталог:** `/home/kirill/Документы/ChatGPT/creditshield-api`
**Целевой remote:** `https://github.com/Mamin8002/creditshield-api.git`
**Рабочая ветка:** `feat/creditshield-explanations`
**Git identity (локальная):** `mamin8002 <mamin8002@yandex.ru>`

**Состояние GitHub:** `feat/creditshield-explanations` опубликована и является default branch. Отдельного `main` ref нет. GitHub app подтверждает `push=true`, `admin=true`.

**P1 implementation commit:** `46a4e04281c1912a5220d1ecfab798586620dce6` (`feat: implement P1 architecture foundation`).
**P1 handoff commit:** `43ec63316b3e3021b5002d17c0f457c8caeab6c9` (`docs: record P1 implementation state`).
**Последний опубликованный HEAD:** `7162a4a8f8a9c00c5327836a4c8787792705b4f5`; remote ref совпадает. GitHub Actions run `49337453501` — success на точном SHA, 3/3 jobs.
Author/committer следующих коммитов: `mamin8002 <mamin8002@yandex.ru>`. Отдельного `main` нет; PR пока не создавался.

## Этап 05/P3 — GiveMeSomeCredit (частичная подготовка; реальный payload закрыт)

**Проверка архива:** `GiveMeSomeCredit.zip` найден в каталоге проекта и `~/Загрузки`; обе копии имеют SHA-256 `e7fab05b971f058cbf73df3839bae2e16ae366de41c142c55064344c0b9ccac8`, совпадающий с ТЗ. Metadata-only audit `make gmsc-archive-audit GMSC_ZIP=GiveMeSomeCredit.zip` прошёл: ZIP 5 408 918 байт, четыре ожидаемых участника, суммарный распакованный размер по central directory 14 470 368 байт. `payload_read=false`, `signed_admission_verified=false`. Архив игнорируется Git (`.gitignore:2`).

**Запрет доступа:** `Data Dictionary.xls`, `cs-training.csv`, `cs-test.csv` и `sampleEntry.csv` не извлекались и не открывались. BLK-004 остаётся OPEN: нет signed admission manifest от владельца данных и trust policy signer. BLK-005 остаётся OPEN: нет физической изоляции trusted preparation / training / independent evaluator и отрицательных ACL-тестов. `R06`, `R07`, `R14`, `V5-09` остаются `NOT_TESTED`.

**Независимо подготовленный код:**

- `src/creditshield/adapters/datasets/archive.py` и `scripts/audit_gmsc_archive.py` — metadata-only проверка SHA, allowlist, дубликатов имён, path traversal, symlink/encryption/compression/size limits; никаких member payload reads.
- `src/creditshield/domain/gmsc_features.py` — чистый `gmsc-feature-pipeline-v1`, общий train/serve transform, десять исходных полей, флаги 96/98, null/zero income, missing dependents и age=0; без fit/imputation/scaling/clipping.
- `src/creditshield/domain/grouped_split.py` — canonical grouped 70/15/15 allocator, раздельные raw/canonical duplicate metrics и `check_split_leakage`.
- Добавлены synthetic unit tests, `docs/GMSC_DATA_PREPARATION.md`, `reports/GMSC_RESEARCH.md` и `reports/GMSC_ARCHIVE_INVENTORY.json`. Реальные статистики, семантика по XLS, split packs и визуализации не выдаются за выполненные.

**Ожидаемые ориентиры из ТЗ, не подтверждённые в этой работе:** training 150 000 rows / 10 026 positive / 139 974 negative; test 101 503 rows; 29 731 missing MonthlyIncome; 3 924 missing NumberOfDependents; в каждом delinquency field 269 значений из `{96,98}`. Эмпирические результаты будут считаться только после снятия допуска.

**Локальные targeted проверки на synthetic fixtures:** 28 tests PASS; Ruff PASS; format check PASS; mypy PASS (35 source files). Полный `make ci` PASS: 161 unit, 55 contract, OpenAPI freshness, docs registry, worker lifecycle, Ruff и mypy. `git diff --check`, JSON inventory validation и scan tracked files PASS; ZIP остаётся ignored. Commit `44c9b54fd20663a9b8dcd04deb0a82d96a251abc` опубликован; GitHub Actions run `49318439261` — все три jobs success на exact SHA. Финальное обучение и независимая оценка не запускались.

**Расширение инженерной подготовки P3 (текущая сессия):** добавлены пятифолдовый grouped CV manifest с private 0700/0600 storage и data binding; fixed seed 7331 enforced и при создании, и при повторной проверке manifest; метрики AP/ROC-AUC/Gini/Brier/Log Loss/ECE и calibration coefficients; paired group bootstrap CI; private append-only hash-chained experiment registry; bundle manifest/content hash checks; preregistration validator и отдельная pinned `ml` dependency group. `make ml-env-check` подтвердил версии 12 ML packages и импорты шести семейств; estimator fit не выполнялся. Найдено расхождение Log Loss на граничных вероятностях: прежний epsilon `1e-15` отличался от `scikit-learn` machine epsilon. Исправлено на `sys.float_info.epsilon`; добавлен regression test. Локальная parity-проверка AP/ROC-AUC/Brier/Log Loss прошла на 1 310 детерминированных randomized cases. `make ci`: 208 unit + 55 contract PASS; проверен также базовый dev-only install (`201 passed, 1 skipped` без optional sklearn). `API_PORT=18086 POSTGRES_PORT=15440 make test-e2e`: PostgreSQL 17.12 migrations fresh→head→downgrade→upgrade, integration `2 passed`, Compose API/worker health, non-root/read-only и graceful shutdown PASS. Registry пуст (`registry_records=0`); bundle/training/locked eval не выполнялись.

**Следующее действие:** передать пакет форм уполномоченным Data Owner, Security/Infrastructure Owner и Model Owner, получить надлежащие signatures и защищённые evidence references. Для возобновления реальной подготовки GMSC закрыть BLK-004 — подписанный data-owner manifest и независимая проверка доверенного signer; BLK-005 — физическая изоляция трёх зон и успешные negative ACL tests; BLK-011 — письменное утверждение exact SHA предрегистрации Model Owner. До этого CSV/XLS не открывать, real packs не строить, обучение/locked evaluation не запускать.

### Подготовка внешних согласований перед реальным GMSC

- Добавлены `docs/approvals/README.md`, `DATA_OWNER_ADMISSION_TEMPLATE.md`, `SECURITY_ISOLATION_APPROVAL_TEMPLATE.md`, `MODEL_OWNER_APPROVAL_TEMPLATE.md`.
- Зафиксированы точный архив SHA-256 `e7fab05b971f058cbf73df3839bae2e16ae366de41c142c55064344c0b9ccac8` и текущий SHA-256 плана `412137d2ce5bdf33840ce10d4c4f5ee431bac129efa2b2a548ff6d85c10a3636`.
- `BLOCKERS.md` ссылается на соответствующие шаблоны, но не закрывает блокеры по наличию форм. Реальные подписи, доверенные ключи, физические ACL/negative tests и назначения уполномоченных лиц не предоставлены.
- `make docs-check`, `git diff --check` и `make ci` — PASS; 208 unit + 55 contract tests. Модельный plan checker подтвердил `DRAFT_PENDING_MODEL_OWNER_APPROVAL` и `training_authorized=false`; registry остался пустым.
- Payload CSV/XLS не открывался; real split packs, fit, tuning, calibration и locked-final evaluation не запускались.

## Этап 04 — PostgreSQL, авторизация и изоляция

**Результат:** storage/access subset реализован, проверен и опубликован. Commit `10669e4c21a21287c640e0bfa99737b2f9f3c9dd`; GitHub Actions run `49311848564` — все три jobs `success` на точном SHA.

Реализованы SQLAlchemy persistence entities и Alembic migrations; composite FKs/constraints/indexes; forced RLS для tenant-owned tables; приватный transaction scope по backend PID + transaction ID; отдельные API/worker/migrator roles и узкие SECURITY DEFINER функции; immutable decision contexts/revisions/evidence/projections/audit; atomic context/decision/revision/job persistence; optimistic revision checks; durable PostgreSQL queue primitives (`SKIP LOCKED`, bounded lease, attempts, fencing); API key full-token + HMAC verification, live permission intersection, organization/integration active-state enforcement, staged no-downtime rotation и explicit revoke; organization-bound subject HMAC; V5-04 canonical JSON; scoped idempotency; fail-closed retention/deletion requests; restricted audit metadata/identifier validation. Миграция `d4c8f19a2e73` привязала audit/outbox/deletion records к `integration_id`, а их RLS и функции удаления теперь проверяют organization + integration + subject; legacy rows без атрибуции скрыты от API/worker.

Ротация закреплена partial unique index `uq_service_api_keys_rotated_from_id`. Миграция обнаруживает прежние duplicate parents и прекращает upgrade без изменения строк. Аудит key issue/rotate/revoke и business actions использует единый typed writer; события из API/worker транзакции получают integration ID из закрытого scope. Role bootstrap и TEST runner отклоняют неожиданное членство app roles и несовместимые ADMIN/INHERIT/SET options; единственный opt-in reuse проверяет точный набор ролей и членств в unique disposable Compose E2E и выдаёт grants только на временную БД. Runner использует настроенный `UV` для вложенных Alembic-команд.

### Проверки этапа 04

| Проверка | Результат |
|---|---|
| `make ci` | PASS: Ruff, mypy (31 source files), 133 unit, 55 contract tests, OpenAPI freshness, docs registry, worker lifecycle |
| `API_PORT=18084 POSTGRES_PORT=15438 make test-e2e` на отдельном PostgreSQL 17.12 | PASS: init SQL отклоняет постороннее role membership; initial install → head `d4c8f19a2e73` → `alembic check` → downgrade to initial → re-upgrade; integration suite `2 passed`, включая межинтеграционную изоляцию same-subject, NULL и legacy-unattributed rows |
| Миграция с историческим duplicate rotation parent | PASS: upgrade остановлен с SQLSTATE 23505 и именем индекса; три исходные key rows и Alembic revision остались без изменений |
| Compose smoke через `make test-e2e` | PASS: отдельный Compose project; PostgreSQL healthy; API `/health/live` и `/health/ready`; worker standby; UID 10001, read-only filesystem, graceful stop |
| `docker compose --env-file .env.example -f compose.yaml config --quiet` | PASS |
| `git diff --check` | PASS |

Остаётся видимая SQLAlchemy `SAWarning` во время `alembic check`: reflection PostgreSQL CheckConstraint возвращает `dialect_options`, переданное `CheckConstraint(**const_d)`. Warning не подавлен; `alembic check` завершился успешно. GitHub Actions для commit `10669e4c21a21287c640e0bfa99737b2f9f3c9dd` завершились `success` (run `49311848564`). Все acceptance IDs остаются `NOT_TESTED`, так как полного acceptance runner/evidence artifacts пока нет.

## Исходные материалы

| Материал | Объём | SHA-256 | Результат |
|---|---:|---|---|
| `CreditShield-Agent.md`, редакция 6 | 644 строки | `b6ff8d4663de696bb8f467443536b6c991bcf4142a7bc8cbf3e6bec4836e120e` | Полностью прочитан |
| `CreditShield-Audit-v6.md` | 122 строки | `fafe6b7546e30bc6fee319f959dd3469e5065e0004e34f98c823d2037e92d3bd` | Полностью прочитан |
| `GiveMeSomeCredit.zip` | 5.2 MiB | `e7fab05b971f058cbf73df3839bae2e16ae366de41c142c55064344c0b9ccac8` | Совпадает с SHA-256 в ТЗ; архив содержит ровно 4 ожидаемых файла |

Архив оставлен локально и исключён из Git. Его содержимое не распаковывалось и не передавалось во внешние сервисы.

## Инвентаризация репозитория

- При первоначальном осмотре GitHub API подтвердил публичный `Mamin8002/creditshield-api`, ID `1494898293`, `archived=false`; репозиторий был пустым, default branch `main`.
- После этого владелец успешно отправил локальную `feat/creditshield-explanations`; текущее состояние повторно проверено: remote содержит эту ветку с HEAD `737ead668f1bebdfffe0259ac3823b16fcbc6fee`, и GitHub сообщает её как default branch. Отдельного `main` ref нет.
- Подключённый GitHub-аккаунт: `Mamin8002` (ID `119953407`). Метаданные репозитория показывают `push=true`, `admin=true`. Отдельный endpoint collaborator permissions вернул 403 из-за недоступности этого endpoint интеграции; это не опровергает permissions в объекте репозитория.
- Локальный каталог до инициализации содержал только `GiveMeSomeCredit.zip`; `.git`, исходников, README, тестов, миграций, OpenAPI и CI не было.
- `gh` CLI не обнаружен. Первоначальный push без credentials не проходил; затем владелец ввёл PAT в prompt локального Git и успешно опубликовал feature branch. Токен не передавался в чат и не записывался в репозиторий.
- Git инициализирован в корне целевого каталога на `feat/creditshield-explanations`; `origin` выставлен на целевой URL. Локальные author и committer установлены на требуемые значения и проверены командами `git var`.

## Согласование ТЗ и аудита

В спецификации и decision log применены все уточнения аудита:

1. Разнести подготовку исходного GMSC ZIP, рабочее обучение/регрессию и независимую оценку закрытой части (V5-09).
2. Для повторной квитанции закрепить порядок проверки: действующий доступ → конфликт уже занятого Idempotency-Key с иным отпечатком (409) → проверка business identity по `delivery_id` → точный повтор (200, прежний `receipt_id`) → атомарная привязка свободного ключа.
3. Для GET создать непересекающиеся ветви 200 по внешнему status; `REVIEW_REQUIRED` не является публичной ветвью; у финального ответа внешний `status` равен `projection.status`; незавершённый, SUPERSEDED и FAILED ответы не содержат `projection`/`delivery`; `mode=null` исключает `delivery`.
4. E2E-11 выполняется на отдельной копии положительного отчёта, не на реальной матрице результатов.
5. E2E-05/06 проверяют одно решение/субъекта/ревизию с последовательной сменой версии политики (скрыть все утверждения → разрешить один подготовленный факт).
6. TTL delivery-token проверяется по времени получения первой квитанции на доверенной стороне; `displayed_at` валидируется отдельно с допуском часов; точная граница `expires_at` уже истекла; повторы уже принятой квитанции не теряют приоритет бизнес-дедупликации.
7. CI проверяет неизменяемый минимальный состав ID: A01–A10, R01–R16, V5-01–V5-12, E2E-01–E2E-11 и SCN-01–SCN-16 (65 позиций), включая негативную проверку удаления ID из реестра и отчёта.

См. подробные решения в `DECISIONS.md`, владельцев блокеров в `BLOCKERS.md`, требования и критерии в `docs/production-readiness.md`.

## Выполнено

- Полностью прочитаны исходные документы.
- Проверен SHA исходного ZIP.
- Проверены состояние GitHub и локального каталога.
- Создан локальный Git repository, рабочая ветка и `origin`.
- Проверены локальные author/committer.
- Подготовлены правила исключения приватного архива и артефактов (`.gitignore`).
- Созданы все 8 обязательных документов, включая `HANDOFF.md`, и единый нормативный реестр.
- В реестре зафиксировано 65 базовых ID и 12 дополнительных `SUP-*` проверок; автоматически проверены уникальность ID, базовый набор и SHA-256 manifest `8872fc7479e0f6d4dfb2e427fe792f207595fa759573027e02db9e1087ab8c6c`.
- Сверена структура таблиц, баланс Markdown code fences и относительные локальные ссылки; добавлено явное описание A06 (банковские профили/правила, внешний adapter, shadow и rollback).
- В `AGENTS.md` закреплены конкретные инструменты Python-тестирования (`pytest`, `Hypothesis`) и точная команда отправки feature-ветки (`git push -u origin <work-branch>`).
- Создан commit `1014efd84581fd6871399c294b994ec9bcde93b6` (`docs: establish CreditShield specification and acceptance registry`) с author и committer `mamin8002 <mamin8002@yandex.ru>`.
- Создан commit `34916a87f3ef1cb77d59c0a16bda0aae51d45c9c` (`docs: record Git bootstrap and push blockers`) с обновлёнными `BLOCKERS.md`, `PROGRESS.md` и `HANDOFF.md`.
- Создан commit `4c3fc689cfaa81e7df6b052e55108226d7df6eb2` (`docs: clarify mandatory agent workflow`); после него рабочее дерево чистое.
- Создан итоговый commit `1ee86e3b011c3c6a206b3294e82954571ab7d778` (`docs: finalize preparation handoff`); рабочее дерево чистое.
- После commit рабочее дерево было чистым; `GiveMeSomeCredit.zip` остался ignored и не попал в commit.

## P1 — архитектурная основа, контракт и CI

### Реализовано

- Добавлен `src/creditshield/` с пакетами `domain`, `core`, `application`, `adapters`, `api`, `worker`; `application` содержит Protocol-порты. Нижние слои защищены AST import-boundary тестом.
- Настройки окружения реализованы через Pydantic Settings (`CREDITSHIELD_*`), секреты — `SecretStr`, валидируются PostgreSQL URL/pool/timeouts; локальный password default запрещён для `production`.
- Добавлен async PostgreSQL adapter (SQLAlchemy + Psycopg), `/health/live` и `/health/ready`, единый safe error envelope, серверный request ID, JSON logger с allowlist.
- Добавлена `DecisionFeatures` с десятью точными alias из §4.1 ТЗ: strict numeric, forbid extra, bool/NaN/Infinity rejected, null разрешён только для `MonthlyIncome` и `NumberOfDependents`, integer counts nonnegative; ratio не обрезается.
- Создан статический `contracts/openapi.json` с Idempotency/Decision Context headers, error envelope и непересекающимися GET branches. Синтетические JSON-примеры в `contracts/examples/` проходят проверку JSON Schema. Все `/v1/*` операции явно помечены `contract-only`; runtime включает только health endpoints.
- Контрактное покрытие этапа 03 расширено: полный маршрутный каталог для context/decision/revision/explanation/receipt/question/dialog/scenario/review/event; точные error codes и headers; события `explanation.ready` и `usage.recorded`; `docs/api-contract.md` и `docs/integration.md` с последовательностью server-to-server интеграции.
- Pydantic и OpenAPI JSON Schema синхронизированы для binding context, recommendation references, question/dialog preconditions, typed intents, review event oneOf, disclosure mode/source consistency и пустого `LIMITED/mode=null`. Примеры привязаны к вычисленным `data_hash`, а не к фиктивным hash placeholders.
- R02 и audit v6 закреплены в контракте: scope ключа, fingerprint formula/operationId/target/context_ref, `expected_dialog_version` extraction, исключение `delivery_token`, replay-before-precondition и receipt-specific key-conflict-before-delivery-dedup. В OpenAPI добавлены extensions, описывающие scope/order/target.
- `contracts/canonicalization-v1.json` содержит контрольные UTF-8/hex/SHA-256 vectors и rejected inputs; это эталоны для будущей реализации, не реализация canonicalizer. `intent_source` различает `local_llm` и `template`, чтобы резервный ответ не засчитывался как запуск Qwen.
- Создан отдельный worker process: DB check, graceful SIGINT/SIGTERM, журналируемый standby; потребления задач нет до P5.
- Закреплены Python 3.12 и runtime/dev зависимости в `pyproject.toml`/`uv.lock`; добавлены Ruff, mypy, pytest/Hypothesis, Dockerfile, Compose, Makefile, документация и GitHub Actions с минимальными permissions.
- Docker images pinned by digest: Python 3.12.16 и PostgreSQL 17.12. API/worker non-root UID 10001, read-only root filesystem, localhost bindings, tmpfs, dropped capabilities, healthchecks.

### Проверки P1 (локально, чистая установка)

| Команда / проверка | Результат |
|---|---|
| `uv lock --python 3.12` | Успешно, `uv.lock` создан |
| `uv sync --frozen --all-groups --python 3.12` | Успешно, 59 пакетов зафиксированы в lock |
| Ruff format check | PASS, 29 файлов |
| Ruff lint | PASS |
| strict mypy | PASS, 18 source files |
| `tests/unit` | PASS, 16 тестов |
| `tests/contracts` | PASS, 55 тестов, включая OpenAPI 3.1 validator, Pydantic/JSON Schema consistency, JSON examples, idempotency, hash fixtures, GET oneOf branches и question/scenario state parity |
| registry/docs check | PASS, 65 baseline + 12 SUP IDs |
| worker lifecycle | PASS |
| `API_PORT=18080 POSTGRES_PORT=15432 make test-e2e` | PASS на текущем локальном дереве: clean Docker build, PG healthy, API live/ready, worker standby, UID 10001, read-only FS, graceful stop |
| PostgreSQL integration test внутри Compose | PASS, `1 passed` на реальном PostgreSQL 17.12 |
| GitHub Actions run `49139731502` на SHA `43ec63316b3e3021b5002d17c0f457c8caeab6c9` | PASS: quality/unit/contracts, PostgreSQL integration и Docker Compose clean-start — все три jobs `success` |

Установленный `uv` — 0.13.15. Docker smoke запускается в уникальном Compose project с собственным volume и удаляет только его; предсуществовавшие `creditshield-api-explainer-1` и `creditshield-api-db-1` не затрагивались.

### Границы и незавершённые внешние проверки

- P2 не начат: доменные типы/алгоритмы `explain`, `simulate`, `verify` и evidence resolver не добавлялись.
- В P1 не реализованы миграции, tenant authentication/RLS, immutable persistence, durable queue/leases/retries/fencing/outbox, delivery/review logic, model pipeline, Qwen, billing или production security controls.
- Workflow `.github/workflows/ci.yml` проверен на удалённом stage-2 SHA; BLK-003 закрыт. После успешного пользовательского push `credential.helper store` сохранил локальную запись (`~/.git-credentials`, mode `0600`); содержимое не читалось. Git хранит PAT в этом файле без шифрования, поэтому доступ к домашнему каталогу должен быть ограничен.
- `main` ref отсутствует; feature branch является default branch. PR в `main` невозможен до того, как владелец репозитория подготовит согласованный base ref (BLK-001).

## Архивное состояние после P1 (историческая запись)

- Последний remote SHA `5364dea...`; текущий расширенный API-contract diff локален и ещё не опубликован. Удалённый CI для этого diff не запускался.
- GitHub Actions run `49139963207` завершился `success` на точном SHA `5364dea8b7f98c7bedcb03e1f5f99c2047759ee6`; все три jobs прошли. [Workflow run](https://github.com/Mamin8002/creditshield-api/actions/runs/49139963207).
- Локальный текущий diff прошёл `make ci` (16 unit + 55 contract), `make test-e2e` (1 PostgreSQL integration test) и `git diff --check`.
- PR в `main` не создаётся, пока владелец не подготовит согласованный `main` base ref (BLK-001). Никаких merge/release/deploy не выполнялось.
- Production readiness не заявляется; acceptance registry по-прежнему нормативен, обязательные будущие критерии не получают PASS от P1 tests.

## Следующее действие

Завершить review diff и restricted-artifact scan этапа 04, зафиксировать проверенные изменения в `feat/creditshield-explanations`, отправить ветку и проверить CI на точном SHA. После подтверждения remote CI перейти к шагу 05 — воспроизводимому исследованию и подготовке GiveMeSomeCredit; обучение начинать только по отдельному заданию № 6 и после выполнения условий допуска закрытой выборки. Не создавать `main`, не выполнять merge/release/deploy.
