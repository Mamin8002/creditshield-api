# CreditShield Core + API — прогресс

Последнее обновление: 2026-12-13 (P1 реализован, проверен локально и на GitHub Actions; коммиты опубликованы, все три удалённые CI job успешны).

## Текущее состояние

**Этап:** P1 — архитектурная основа, API design contract и CI. P0 завершён. P1 локально реализован и прошёл все локальные проверки; P2 не начат.

**Локальный каталог:** `/home/kirill/Документы/ChatGPT/creditshield-api`
**Целевой remote:** `https://github.com/Mamin8002/creditshield-api.git`
**Рабочая ветка:** `feat/creditshield-explanations`
**Git identity (локальная):** `mamin8002 <mamin8002@yandex.ru>`

**Состояние GitHub:** `feat/creditshield-explanations` опубликована и является default branch. Отдельного `main` ref нет. GitHub app подтверждает `push=true`, `admin=true`.

**P1 implementation commit:** `46a4e04281c1912a5220d1ecfab798586620dce6` (`feat: implement P1 architecture foundation`).
**P1 handoff commit:** `43ec63316b3e3021b5002d17c0f457c8caeab6c9` (`docs: record P1 implementation state`). Оба коммита опубликованы, author/committer — `mamin8002 <mamin8002@yandex.ru>`. Локальный HEAD и `origin/feat/creditshield-explanations` совпадают на `43ec63316b3e3021b5002d17c0f457c8caeab6c9`; рабочее дерево чистое.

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
| `tests/contracts` | PASS, 31 тест, включая OpenAPI 3.1 validator и JSON Schema examples |
| registry/docs check | PASS, 65 baseline + 12 SUP IDs |
| worker lifecycle | PASS |
| `make test-e2e` | PASS: clean Docker build, PG healthy, API live/ready, worker standby, UID 10001, read-only FS, graceful stop |
| PostgreSQL integration test внутри Compose | PASS, 1 тест на реальном PostgreSQL 17.12 |
| GitHub Actions run `49139731502` на SHA `43ec63316b3e3021b5002d17c0f457c8caeab6c9` | PASS: quality/unit/contracts, PostgreSQL integration и Docker Compose clean-start — все три jobs `success` |

Установленный `uv` — 0.13.15. Docker smoke запускается в уникальном Compose project с собственным volume и удаляет только его; предсуществовавшие `creditshield-api-explainer-1` и `creditshield-api-db-1` не затрагивались.

### Границы и незавершённые внешние проверки

- P2 не начат: доменные типы/алгоритмы `explain`, `simulate`, `verify` и evidence resolver не добавлялись.
- В P1 не реализованы миграции, tenant authentication/RLS, immutable persistence, durable queue/leases/retries/fencing/outbox, delivery/review logic, model pipeline, Qwen, billing или production security controls.
- Workflow `.github/workflows/ci.yml` проверен на удалённом stage-2 SHA; BLK-003 закрыт. После успешного пользовательского push `credential.helper store` сохранил локальную запись (`~/.git-credentials`, mode `0600`); содержимое не читалось. Git хранит PAT в этом файле без шифрования, поэтому доступ к домашнему каталогу должен быть ограничен.
- `main` ref отсутствует; feature branch является default branch. PR в `main` невозможен до того, как владелец репозитория подготовит согласованный base ref (BLK-001).

## Не выполнено / не подтверждено после P1

- Stage-2 implementation и handoff commits опубликованы; remote SHA совпадает с local HEAD.
- GitHub Actions run `49139731502` завершился `success`; все три job на точном SHA прошли (BLK-003 RESOLVED).
- PR в `main` не создаётся, пока владелец не подготовит согласованный `main` base ref (BLK-001). Никаких merge/release/deploy не выполнялось.
- Production readiness не заявляется; acceptance registry по-прежнему нормативен, обязательные будущие критерии не получают PASS от P1 tests.

## Следующее действие

Следующее действие: сохранить текущую ветку и результаты P1; следующий этап начинать только по отдельному запросу. При следующих локальных коммитах выполнить push самостоятельно через сохранённый Git credential и дождаться обязательных GitHub Actions jobs. Не bootstrap-ить `main`, не сливать PR и не выполнять release/deploy.
