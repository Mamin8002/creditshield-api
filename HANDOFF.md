# HANDOFF — CreditShield Core + API

Этот файл — оперативная передача между агентами. Новую запись добавляй сверху после каждой значимой операции; старые записи не удаляй и не переписывай, кроме явной пометки исправления.

## Текущая передача — P1

- **Дата:** 2026-12-13
- **Этап:** P1 — архитектурная основа / API design contract / CI; P0 завершён, P2 не начат.
- **Рабочий каталог:** `/home/kirill/Документы/ChatGPT/creditshield-api`
- **Remote:** `origin https://github.com/Mamin8002/creditshield-api.git`
- **Ветка:** `feat/creditshield-explanations`
- **Начальный P1 HEAD:** `737ead668f1bebdfffe0259ac3823b16fcbc6fee` (`docs: record final preparation commit`).
- **Remote/default branch:** `feat/creditshield-explanations`; отдельного `main` ref нет.
- **Git identity:** author/committer `mamin8002 <mamin8002@yandex.ru>`; локально проверено через `git var`.
- **P1 implementation commit:** `46a4e04281c1912a5220d1ecfab798586620dce6` (`feat: implement P1 architecture foundation`); author/committer — требуемая identity.
- **P1 handoff commit:** `43ec63316b3e3021b5002d17c0f457c8caeab6c9` (`docs: record P1 implementation state`).
- **Текущий local/remote HEAD:** `43ec63316b3e3021b5002d17c0f457c8caeab6c9`; `git fetch origin` подтвердил совпадение, рабочее дерево чистое после последнего push пользователя.
- **Публикация:** оба P1 commits опубликованы пользователем; GitHub Actions run `49139731502` завершился `success` на точном HEAD.

### P1 implementation

1. Создана структура `src/creditshield/{domain,core,application,adapters,api,worker}`. Application использует Protocol ports; domain/core не зависят от FastAPI, Starlette, SQLAlchemy, Psycopg, adapters, API или worker. AST tests проверяют направление импортов также для application.
2. Реализованы `CREDITSHIELD_*` Settings, SecretStr для пароля БД, validation для PostgreSQL URL/pool/timeouts и запрет локального development password в production.
3. Реализованы SQLAlchemy async PostgreSQL adapter, health routes, safe error envelope, серверный request ID, JSON logger с allowlist, healthcheck и graceful lifecycle.
4. Создан статический `contracts/openapi.json`: точный десятикомпонентный feature request schema, idempotency/context headers, HTTP error schemas и disjoint GET `oneOf`; синтетические examples в `contracts/examples/` проверяются JSON Schema; все `/v1/*` операции помечены `contract-only`. Runtime включает только `/health/live` и `/health/ready`.
5. Worker стартует отдельно, проверяет БД, принимает SIGINT/SIGTERM и явно пишет standby; задача не потребляется, durable queue оставлена P5.
6. Зафиксированы Python 3.12 / uv lock, Ruff, mypy, pytest/Hypothesis, Dockerfile, Compose, Makefile, документация и GitHub Actions (quality, PostgreSQL, Docker Compose jobs).
7. Базовые образы закреплены digest: Python 3.12.16 и PostgreSQL 17.12. API/worker запускаются с UID 10001; API filesystem read-only, локальные порты привязаны к loopback.

### P1 validation (локально)

- `uv lock --python 3.12` — PASS; `uv sync --frozen --all-groups --python 3.12` — PASS (59 locked packages resolve; development extras include OpenAPI/JSON Schema validation).
- `make ci` — PASS: Ruff format/lint, strict mypy, 16 unit tests, 31 contract tests (OpenAPI 3.1 + JSON Schema examples), 65 baseline + 12 SUP ID/docs checks, worker lifecycle.
- `make test-e2e` — PASS: clean build, PostgreSQL healthy, API live/ready, worker standby, UID 10001, read-only API filesystem, graceful shutdown.
- PostgreSQL integration test внутри disposable Compose stack — PASS (`1 passed` на реальном PostgreSQL 17.12).
- GitHub Actions run `49139731502` (`push`, branch `feat/creditshield-explanations`, head `43ec63316b3e3021b5002d17c0f457c8caeab6c9`) — `completed / success`. Все jobs: `Format, lint, types, unit and contract tests` — success; `PostgreSQL integration` — success; `Docker Compose clean-start smoke test` — success. [Workflow run](https://github.com/Mamin8002/creditshield-api/actions/runs/49139731502).
- Последний run после финальной правки `scripts/compose_smoke.sh`: `bash -n scripts/compose_smoke.sh && make ci && make test-e2e` завершился exit code 0.
- Тест создаёт уникальные `creditshield-p1-smoke-*` network/container/volume и удаляет только их. Предсуществовавшие `creditshield-api-explainer-1` и `creditshield-api-db-1` не тронуты.
- `GiveMeSomeCredit.zip` ignored (`.gitignore:2`) и не должен добавляться в Git. `.env.example` — шаблон с явно local-only значениями; реальный `.env` не найден.

### Текущие ограничения и следующий безопасный шаг

- P2 не начат. Не добавлять domain entities, explain/simulate/verify, evidence resolver; это следующий отдельный этап.
- Миграции, tenant auth/RLS, immutable persistence, durable queue/leases/retries/fencing/outbox, delivery/review, ML, Qwen, billing и production hardening не реализованы.
- GitHub Actions проверен на stage-2 SHA, BLK-003 снят.
- После пользовательского push настроенный `credential.helper store` создал `~/.git-credentials` (mode `0600`, размер 70 байт); содержимое не читалось. Помнить, что Git credential store не шифрует сохранённый PAT. Не читать/не выводить токен.
- При следующих изменениях агент должен выполнять обычный `git push` самостоятельно, затем сверять remote SHA и ждать обязательные GitHub Actions jobs; при ошибке аутентификации остановиться, не пытаться обходить её.
- Отдельный `main` отсутствует; не создавать его и не открывать PR до согласованного base ref владельцем (BLK-001).
- Не выполнять merge, release, deploy и не начинать P2.

## Архивная передача P0 — исходная запись, сохранена для истории

- **Дата:** 2026-12-13
- **Этап:** PREPARATION
- **Рабочий каталог:** `/home/kirill/Документы/ChatGPT/creditshield-api`
- **Remote:** `origin https://github.com/Mamin8002/creditshield-api.git`
- **Ветка:** `feat/creditshield-explanations`
- **Git identity:** author/committer `mamin8002 <mamin8002@yandex.ru>` (локально проверено)
- **HEAD после финального коммита документов:** `1ee86e3b011c3c6a206b3294e82954571ab7d778` (`docs: finalize preparation handoff`).
- **Рабочее дерево до генерации документов:** только `GiveMeSomeCredit.zip` (должен оставаться ignored)

### Результаты

1. Прочитаны все 644 строки `CreditShield-Agent.md` редакции 6 и все 122 строки `CreditShield-Audit-v6.md`; хеши зафиксированы в `PROGRESS.md`.
2. Проверен `GiveMeSomeCredit.zip`: SHA-256 `e7fab05b971f058cbf73df3839bae2e16ae366de41c142c55064344c0b9ccac8`; совпадает с ТЗ. Архив содержит `Data Dictionary.xls`, `cs-test.csv`, `cs-training.csv`, `sampleEntry.csv`. Не распаковывать и не коммитить без отдельной задачи.
3. GitHub подтвердил пустой публичный `Mamin8002/creditshield-api`, default branch `main`, size 0, без refs/PR. Подключённый login `Mamin8002`; permissions в metadata `push=true`, `admin=true`. `gh` CLI не найден. Локальный push auth требует проверки.
4. Создан локальный Git repository в указанном каталоге, branch `feat/creditshield-explanations`, `origin` установлен на требуемый remote. Локальные author/committer выставлены на требуемое значение.
5. Ключевые поправки аудита внесены в `DECISIONS.md`/`docs/TECHNICAL_SPECIFICATION.md`: граница доступа к закрытым меткам; порядок повторной квитанции; раздельные GET branches; исправленный E2E-11; непрерывность E2E-05/06; проверка времени с управляемыми часами; фиксированный минимальный реестр из 65 ID.
6. Подготовлены все 8 запрошенных файлов и `.gitignore`; A06 расширен контрактом bank-model adapter и безопасным shadow mode.
7. Автоматическая сверка: 77 уникальных ID (65 базовых + 12 SUP), все базовые ID на месте, baseline manifest hash совпадает; все 8 файлов существуют, code fences сбалансированы, относительные Markdown-ссылки разрешаются; таблицы acceptance имеют ожидаемую структуру.
8. Создан root commit `1014efd84581fd6871399c294b994ec9bcde93b6`; author и committer проверены: `mamin8002 <mamin8002@yandex.ru>`. Сразу после commit рабочее дерево было чистым; исходный ZIP ignored.
9. Push проверен обычной командой с запретом интерактивного запроса: `GIT_TERMINAL_PROMPT=0 git push -u origin feat/creditshield-explanations` → отказ до аутентификации (`could not read Username`). Никакие credentials не выводились и не изменялись. Обычный Git push root feature commit мог бы создать первую remote feature ref после подключения credentials; GitHub `create_branch` API требует существующий remote commit. Прямой commit в main не выполнялся.
10. В `BLOCKERS.md` обновлён BLK-002 (BLOCKED) с точным результатом попытки push; BLK-001 оставлен открытым из-за отсутствующего base ref `main`.
11. `AGENTS.md` уточнён: Python-тесты выполняются через `pytest`/`Hypothesis` (или документированную замену), публикация рабочей ветки — `git push -u origin <work-branch>` после безопасной проверки credentials.
12. Второй локальный commit зафиксирован как `34916a87f3ef1cb77d59c0a16bda0aae51d45c9c`; в нём отражён фактический отказ локального push и разделены блокеры публикации ветки и открытия PR.
13. Третий commit `4c3fc689cfaa81e7df6b052e55108226d7df6eb2` зафиксировал конкретные команды `pytest`/`Hypothesis` и `git push -u origin <work-branch>` в `AGENTS.md`.
14. Финальная автоматическая проверка прошла: 8 обязательных файлов, 65 базовых + 12 SUP ID (77 уникальных), manifest hash, колонки реестра, Markdown fences/links, AGENTS rules и 17 blocker IDs. Restricted-artifact scan чистый; рабочее дерево после commit чистое; origin не имеет refs.
15. Итоговый commit `1ee86e3b011c3c6a206b3294e82954571ab7d778` создан с требуемыми author/committer; последний `git status --short --branch` показывает чистую `feat/creditshield-explanations`; `git ls-remote --heads origin` не вернул refs.

### Важные ограничения

- Это подготовительная документация. Код API/Core, миграции, OpenAPI-файл, CI workflow и тесты пока не реализуются.
- Не создавать компоненты интерфейсной команды, не включать коммерческий учёт по умолчанию, не считать локальный пример доказательством банковского согласования.
- Не коммитить ZIP/CSV/GGUF/модельные артефакты/секреты/реальные данные.
- Не создавать commit в `main`, не сливать PR, не делать release/deploy.
- Локальный push заблокирован до появления безопасного Git credential (BLK-002). Подключённый GitHub metadata подтверждает `push=true/admin=true`, но не заменяет локальный credential.
- `main` отсутствует как ref; PR невозможен до bootstrap base ref владельцем (BLK-001). Публикация feature branch станет возможна обычным Git push после снятия BLK-002. Не создавать commit напрямую в `main` самостоятельно.

### Обязательные файлы подготовительного этапа

- `AGENTS.md`
- `DEVELOPMENT_PLAN.md`
- `PROGRESS.md`
- `DECISIONS.md`
- `BLOCKERS.md`
- `HANDOFF.md`
- `docs/TECHNICAL_SPECIFICATION.md`
- `docs/production-readiness.md` (единственный нормативный реестр)

### Проверки, которые должен выполнить завершающий агент этого этапа

1. Выполнено: 8 файлов на месте, 65 базовых ID + 12 SUP, все ID уникальны; manifest hash проверен.
2. Выполнено: `git diff --cached --check`, Markdown sanity checks, локальные ссылки, таблицы и code fences.
3. Выполнено: ZIP ignored и не добавлен в commit; staged diff просмотрен; forbidden file scan чист.
4. Выполнено: commit создан с точным author/committer `mamin8002 <mamin8002@yandex.ru>`.
5. Не выполнено: push — требуется локальный Git credential (BLK-002); PR — требуется base ref `main` (BLK-001). Feature branch можно отправить обычным Git push независимо от наличия `main`.

### Следующее конкретное действие

Следующее действие: когда владелец подключит безопасные Git credentials `mamin8002`, выполнить `git push -u origin feat/creditshield-explanations` и сверить remote SHA с локальным HEAD. После bootstrap base ref `main` открыть один PR из опубликованной рабочей ветки и проверить CI. Не переписывать существующие commits, не выполнять merge/release/deploy.
