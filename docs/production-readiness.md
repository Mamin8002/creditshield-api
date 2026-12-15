# CreditShield Core + API — единый реестр требований и приёмки

**Это единственный нормативный реестр acceptance criteria в Git.** Все остальные документы, тесты, планы и CI reports ссылаются на ID из этого файла. Не создавайте второй список с дублированными формулировками.

Версия реестра: `creditshield-acceptance-ids-v1`
Основа: ТЗ редакции 6 (`809ed56538680fc20f55fcf23dba66983b6c6ae7c99ed29d05cd7519599b9ed3`) + решения аудита v6 (`fafe6b7546e30bc6fee319f959dd3469e5065e0004e34f98c823d2037e92d3bd`).
Базовый обязательный состав: **65 уникальных ID**.
SHA-256 baseline manifest: `8872fc7479e0f6d4dfb2e427fe792f207595fa759573027e02db9e1087ab8c6c`.

## 1. Как читать и обновлять реестр

### 1.1. Обязательные поля критерия

Для каждого ID фиксируются: источник/правило; этап; профиль; обязательность; владелец; планируемая реализация; стабильная команда проверки; ожидаемый результат. Фактический результат, SHA, hashes, evidence links, residual risk и status относятся к отдельному артефакту запуска CI, а не к заранее заполненной таблице требований.

`make acceptance ID=A01 PROFILE=FACTS_ONLY` — нормативный полный runner для конкретного ID и профиля. Он исполняет `tests/acceptance/test_A01.py`, если такой сценарий реализован, и требует отдельный `FULL_CRITERION` evidence manifest. Если полного сценария нет, результат остаётся `NOT_TESTED`; положительный pytest exit code без manifest даёт максимум `PARTIAL`.

`make acceptance-focused ID=A01 PROFILE=FACTS_ONLY` запускает зарегистрированный диагностический unit/contract subset. Успешный набор получает только `PARTIAL` и никогда не закрывает нормативный ID. Диагностическое покрытие и full acceptance results отображаются раздельно в SHA-bound отчёте.

`make acceptance-report` формирует SHA-привязанный JSON-отчёт для текущего Git SHA: ожидаемый набор 65 baseline + 12 SUP IDs, SHA реестра, статус каждого ID, проверяемые пути/хеши evidence и три независимых readiness-решения. Без `ACCEPTANCE_RESULTS` отчёт честно фиксирует все ID как `NOT_TESTED`; успешные общие CI jobs сами по себе не закрывают полный критерий. Для внесения полных результатов используйте JSON по схеме в `docs/acceptance.md`; `make acceptance-validate` повторно проверяет реестр, ID, SHA и доступность evidence. Отчёт создаётся в `artifacts/acceptance-report.json` и загружается как CI artifact, не коммитится.

### 1.2. Допустимые статусы результатов

| Статус | Значение |
|---|---|
| `PASS` | Команда завершилась успешно на правильном профиле и SHA; evidence доступно и удовлетворяет критерию |
| `FAIL` | Проверка запущена и обнаружила нарушение критерия |
| `PARTIAL` | Выполнена часть проверки/покрытия, но критерий целиком не подтверждён |
| `BLOCKED` | Проверку не выполнить из-за конкретного внешнего ресурса/решения; обязательный результат не подтверждён |
| `NOT_TESTED` | Проверка не запускалась или отсутствует доказательство |

`BLOCKED`, `PARTIAL` и `NOT_TESTED` не позволяют положительный итог соответствующего обязательного этапа. `FAIL` означает отрицательный результат. Нельзя округлять статусы до зелёного.

### 1.3. Профили

- `SYNTHETIC` — только сгенерированные тестовые данные/события.
- `FACTS_ONLY` — разрешённые факты без опубликованной модели/официальной причины.
- `GMSC_RESEARCH` — исследовательский профиль GiveMeSomeCredit; не даёт разрешения публиковать ML-факторы реальным клиентам.
- `BANK_VALIDATED` — профиль банка с согласованными units/definitions/windows/missing codes и независимой локальной validation.
- `QWEN_CPU` — настоящий GGUF/llama.cpp CPU runtime и диалоговая приёмка.
- `LOCAL_OPS` — локальные API/PostgreSQL/worker/CI/operations.
- `RESTORE_LAB` — изолированное лабораторное восстановление с независимым журналом.
- `PRODUCTION` — только целевая среда с внешними подтверждениями.

### 1.4. Стадии

`PREP`, `CONTRACT`, `CORE`, `DATA_ML`, `EXPLAIN`, `API_DB`, `DELIVERY_REVIEW`, `QWEN`, `SECURITY_OPS`, `E2E`, `RELEASE`.

### 1.5. Контроль полноты (R15/R16/V5-12)

До запуска acceptance runner должен построить ожидаемый ID set **из утверждённого baseline реестра независимо от полученных test results**. Минимальный состав по группам:

- A01–A10: 10 IDs;
- R01–R16: 16 IDs;
- V5-01–V5-12: 12 IDs;
- E2E-01–E2E-11: 11 IDs;
- SCN-01–SCN-16: 16 IDs.

Это 65 обязательных именованных позиций до дополнительных проверок. Использовать утверждённую версию ID manifest/hash и сравнивать IDs, профили и версии. Тест может покрывать несколько критериев, если связь явно записана, но один результат не должен незаметно закрывать unrelated criteria.

CI обязан обнаруживать: удаление обязательного ID (даже если ID удалён также из результатов), downgrade `mandatory`, пустой набор, смену профиля, дублирующий ID, несовпадение реестра/manifest/report SHA, недоступное evidence, отсутствующий результат (`NOT_TESTED`). Удаление/переименование ID или изменение обязательности требует отдельного зафиксированного решения и обновления baseline manifest. Не поддерживать второй вручную редактируемый список полных формулировок.

### 1.6. Формирование отчёта

Каждый run создаёт неизменяемый CI artifact с: registry version/hash; tested commit SHA; profile; tool/config versions; source/model/template hashes; expected IDs; actual results per ID; test command; evidence links; residual risk; blocker owner/resource/unblock condition. Отчёт не коммитить ради изменения SHA, который он проверяет. Если отчёт публикуется позднее отдельным commit, явно указывать tested SHA и SHA документа.

## 2. Базовые обязательные критерии (65 IDs)

Все критерии ниже обязательны в соответствующих профилях. Текущий baseline для каждого: `NOT_TESTED`. В репозитории появились частичные реализации и проверки, перечисленные в `PROGRESS.md`/`HANDOFF.md`; ни один ID не закрывается только фактом наличия этих тестов. Целевые команды полного acceptance runner должны быть заведены до приёмки соответствующего критерия.

### 2.1. Продуктовые требования A01–A10

| ID | Источник / требование | Этап | Профиль | Обяз. | Владелец | Реализация (план) | Проверка (целевая команда) | Ожидаемый результат | Baseline |
|---|---|---|---|---|---|---|---|---|---|
| A01 | ТЗ §4.2, §A01, R04 — независимые режимы FACTS_ONLY/INDEPENDENT/VERIFIED; нейтральная причина | CORE/EXPLAIN | FACTS_ONLY, GMSC_RESEARCH, BANK_VALIDATED | Да | Core + API | P2/P6 | `make acceptance ID=A01 PROFILE=FACTS_ONLY` | Для 0.94 показать 94%; без разрешённого кода прямо неизвестна причина; нет обещания/вероятности отказа; отзыв права применяется к старой истории | NOT_TESTED |
| A02 | ТЗ §4.1/A02 — десять полей, trusted context, units, subject binding, metadata вне feature vector | CONTRACT/CORE/API_DB | SYNTHETIC, GMSC_RESEARCH, BANK_VALIDATED | Да | Core + API; банк — профиль | P1/P2/P5 | `make acceptance ID=A02 PROFILE=SYNTHETIC` | Все 10 точных ключей; только 2 nullable; `additionalProperties=false`; нет произвольного tenant; разные решения с одинаковыми признаками не сливаются | NOT_TESTED |
| A03 | ТЗ §A03/R01/V5-01/02/05 — одна заявка, доставка, счётчик, outbox, диалог без повторной единицы | DELIVERY_REVIEW/API_DB | SYNTHETIC, LOCAL_OPS | Да | Core + API; policy — платформа/банк | P5/P6 | `make acceptance ID=A03 PROFILE=LOCAL_OPS` | GET read-only; receipt idempotent; 20 сообщений/повторы/restart не создают новую единицу; outbox надёжен | NOT_TESTED |
| A04 | ТЗ §6/A04 — сервисные ключи, rotation/revocation, permissions, tenant isolation и DB roles/RLS | API_DB/SECURITY_OPS | LOCAL_OPS, BANK_VALIDATED | Да | Core + API | P5/P8 | `make ci && make test-e2e` (storage subset; full acceptance runner pending) | Отзыв/ротация работают; разные клиенты одного банка и разные банки изолированы; worker проверяет tenant; нет cross-tenant leakage | NOT_TESTED |
| A05 | ТЗ §5.7–5.8/A05/R05/R09 — локальный Qwen диалог, токены, память, structured plan, evaluation | QWEN | QWEN_CPU, SYNTHETIC | Да | Core + API; model owner — пороги | P7 | `make acceptance ID=A05 PROFILE=QWEN_CPU` | Настоящий Qwen3 GGUF работает на CPU; 2048 context/256 output/1 slot; memory ceiling 2.5e9 bytes; fallback отдельно; >=500 dialogs | NOT_TESTED |
| A06 | ТЗ §5.6/A06 — trusted model registry, bank rules/profiles, compatibility, external bank-model adapter contract, non-impacting shadow mode and rollback | EXPLAIN/DATA_ML | GMSC_RESEARCH, BANK_VALIDATED | Да | Core + API; банк/model owner; external team owns bank-model adapter | P3/P4/P6 | `make acceptance ID=A06 PROFILE=GMSC_RESEARCH` | Old run reproducible; new version shadowed without changing output; incompatible model/profile blocked; fallback follows A01; adapter contract validated; GMSC not treated as bank validation | NOT_TESTED |
| A07 | ТЗ §4/A07/R12/V5-07 — review lifecycle и bank reconciliation | DELIVERY_REVIEW/API_DB | SYNTHETIC, BANK_VALIDATED | Да | Core + API; банк — callbacks/state | P6 | `make acceptance ID=A07 PROFILE=SYNTHETIC` | Основной state path подтверждён; без receipt нет статуса доставлено; конфликт/дубликат не меняет состояние ошибочно | NOT_TESTED |
| A08 | ТЗ §6/A08/R10/R11 — масштабирование, worker recovery, readiness, quarantine | API_DB/SECURITY_OPS | LOCAL_OPS, RESTORE_LAB, PRODUCTION | Да | Core + API; infra — target DR | P5/P8 | `make test-e2e` (job lease/fencing/health subset; readiness/restore acceptance pending) | API stateless; jobs durable; старый worker fenced; restore quarantine persists; target DR отдельно подтверждён | NOT_TESTED |
| A09 | ТЗ §6/A09 — Prometheus, OpenTelemetry, structured logs, no PII in telemetry | SECURITY_OPS | LOCAL_OPS, PRODUCTION | Да | Core + API; infra — dashboards | P8 | `make acceptance ID=A09 PROFILE=LOCAL_OPS` | Метрики/трейсы доступны; тексты, анкеты, client IDs/secrets не экспортируются | NOT_TESTED |
| A10 | ТЗ §6/A10/R14 — confidentiality, retention, signed artifacts, SBOM, supply-chain checks | SECURITY_OPS/RELEASE | LOCAL_OPS, PRODUCTION | Да | Core + API; security/infra/legal — trust | P8 | `make acceptance ID=A10 PROFILE=LOCAL_OPS` | Никакие секреты/анкеты в Git/logs; доверенный manifest проверяется; bad/foreign signer блокируется; retention оформлен | NOT_TESTED |

### 2.2. Сквозные инженерные требования R01–R16

| ID | Источник / требование | Этап | Профиль | Обяз. | Владелец | Реализация (план) | Проверка (целевая команда) | Ожидаемый результат | Baseline |
|---|---|---|---|---|---|---|---|---|---|
| R01 | ТЗ §A03 — явная квитанция CLIENT_DISPLAYED; GET не учитывает; dedup по decision | DELIVERY_REVIEW | SYNTHETIC, LOCAL_OPS | Да | Core + API; bank/product — rule | P6 | `make acceptance ID=R01 PROFILE=LOCAL_OPS` | 30 GET + staff reread + lost response = 0 units; duplicate receipt = 1; concurrent requests не удваивают unit | NOT_TESTED |
| R02 | ТЗ §A02/V5-04 — scoped idempotency, exact replay, conflict, rights ordering, stable business uniqueness | CONTRACT/API_DB | SYNTHETIC, LOCAL_OPS | Да | Core + API | P1/P2/P5/P6 | `make test-postgres` (database replay/conflict subset; route authorization pending) | Exact repeat returns same IDs; changed fingerprint 409; revoked access safe; rotation does not duplicate | NOT_TESTED |
| R03 | ТЗ §A02 — immutable revisions, optimistic version, stale conversation/job handling | API_DB | SYNTHETIC, LOCAL_OPS | Да | Core + API; bank — permission | P5/P6 | `make test-postgres` (revision uniqueness/immutability/fencing subset; API 409 path pending) | Concurrent corrections: one 201/one 409; history preserved; stale worker cannot overwrite; one metering operation | NOT_TESTED |
| R04 | ТЗ §A01/V5-03 — projection filtered at read, hidden/absent reason parity, LIMITED/no-assertion case | CORE/EXPLAIN/API_DB | FACTS_ONLY, SYNTHETIC, BANK_VALIDATED | Да | Core + API; bank — policy | P2/P6 | `make acceptance ID=R04 PROFILE=FACTS_ONLY` | Parity responses; client only CONFIRMED/UNAVAILABLE; hidden reasons not inferable; empty assertion -> LIMITED/mode null/no delivery | NOT_TESTED |
| R05 | ТЗ §5.7 — Qwen produces strict intent JSON only; Core validates refs; renderer owns text | QWEN/EXPLAIN | QWEN_CPU, SYNTHETIC | Да | Core + API | P7 | `make acceptance ID=R05 PROFILE=QWEN_CPU` | Bad semantic refs and extra fields rejected; no free prose/tools; final text typed and template-rendered | NOT_TESTED |
| R06 | ТЗ §5.2 — raw/canonical duplicates, grouped split sensitivity, no global fit | DATA_ML | GMSC_RESEARCH | Да | Core + model owner | P3 | `make acceptance ID=R06 PROFILE=GMSC_RESEARCH` | Raw/canonical overlaps measured; grouping rule frozen; transforms fit only inside train folds | NOT_TESTED |
| R07 | ТЗ §5.3 — baseline, frozen evaluation, model selection/calibration, protected final set | DATA_ML | GMSC_RESEARCH, BANK_VALIDATED | Да | Model owner; Core + API implements | P3/P4 | `make acceptance ID=R07 PROFILE=GMSC_RESEARCH` | Criteria/baselines/tolerances frozen before experiments; Model Owner approves the first accepted model, not each experiment; locked test opened only by evaluator under frozen R07 plan | NOT_TESTED |
| R08 | ТЗ §5.4 — pinned model bundle, trusted import/rollback, revoke outputs safely, including worker restart race | DATA_ML/EXPLAIN | GMSC_RESEARCH, BANK_VALIDATED | Да | Core + API; model owner approves | P4 | `make acceptance ID=R08 PROFILE=GMSC_RESEARCH` | Bundle hash/schema/smoke validated; atomic switch/rollback; revocation blocks model factors and audits reason even during worker restart | NOT_TESTED |
| R09 | ТЗ §5.8 — 500+ Russian dialogs, frozen family split, macro-F1/recall/usefulness/refusal rates | QWEN | QWEN_CPU | Да | Model owner; Core + API | P7 | `make acceptance ID=R09 PROFILE=QWEN_CPU` | Real Qwen evaluation separated from fallback; thresholds approved; placeholder “не знаю” fails usefulness gate | NOT_TESTED |
| R10 | ТЗ §6/A08 — dependency-aware live/ready; protect output when DB/access/policy/audit unavailable | API_DB/SECURITY_OPS | LOCAL_OPS | Да | Core + API | P5/P8 | `make acceptance ID=R10 PROFILE=LOCAL_OPS` | Live remains up; ready 503 for required failure/quarantine; FACTS_ONLY independent of ML/Qwen; no publish without audit | NOT_TESTED |
| R11 | ТЗ §6 — restore reconciliation with independent deletion/revocation/metering journal | SECURITY_OPS/E2E | RESTORE_LAB, PRODUCTION | Да | Core + API; infra owns external journal | P8/P9 | `make acceptance ID=R11 PROFILE=RESTORE_LAB` | Zero resurrected deletions/revoked keys/duplicate units; unresolved reconciliation keeps system quarantined | NOT_TESTED |
| R12 | ТЗ §A07 — event idempotency, changed payload/competing transition freeze and reconcile | DELIVERY_REVIEW | SYNTHETIC, BANK_VALIDATED | Да | Core + API; bank provides state authority | P6 | `make acceptance ID=R12 PROFILE=SYNTHETIC` | Same event/content no-op; changed payload or CANCELLED/RESOLVED race freezes transition pending reconciliation | NOT_TESTED |
| R13 | ТЗ §8.2 — predeclared load mix/duration/error budget/completion count and ingress-to-result timing | E2E | SYNTHETIC, LOCAL_OPS | Да | Core + API; infra validates capacity | P9 | `make acceptance ID=R13 PROFILE=LOCAL_OPS` | Accepted/completed/rejected/expired/queued separated; failure when error/completion threshold missed regardless p95 | NOT_TESTED |
| R14 | ТЗ §6/A10 — provenance matrix for ZIP/GGUF/model/OCI, signer allowlist and revocation | SECURITY_OPS/RELEASE | LOCAL_OPS, PRODUCTION | Да | Core + API; model/security owners | P4/P8 | `make acceptance ID=R14 PROFILE=LOCAL_OPS` | Local GMSC: exact SHA-256 + recorded source + confirmed terms-of-use; no signed Data Owner manifest. Production: signed Data Owner manifest, trusted signer/role, scope, expiry and revocation; unauthorized signer rejected; test root is not production proof | NOT_TESTED |
| R15 | ТЗ §10 — one canonical registry, stable commands, per-SHA CI evidence artifact | PREP/RELEASE | LOCAL_OPS | Да | Core + API / CI | P0/P9 | `make acceptance ID=R15 PROFILE=LOCAL_OPS` | Complete ID set + artifact tied to SHA/hashes/evidence; result is not committed to alter tested SHA | NOT_TESTED |
| R16 | ТЗ §10 — every criterion carries mandatory/stage/profile/owner; readiness calculator handles blocked/target cases | PREP/RELEASE | LOCAL_OPS, RESTORE_LAB, PRODUCTION | Да | Core + API; external owners confirm inputs | P0/P9 | `make acceptance ID=R16 PROFILE=LOCAL_OPS` | Missing GGUF blocks full engineering; unsigned tariff doesn't block technical pass if metering disabled; unverified restore blocks proper level | NOT_TESTED |

### 2.3. Уточнения редакции 6 (V5-01–V5-12)

| ID | Источник / требование | Этап | Профиль | Обяз. | Владелец | Реализация (план) | Проверка (целевая команда) | Ожидаемый результат | Baseline |
|---|---|---|---|---|---|---|---|---|---|
| V5-01 | ТЗ §A03 — accounting admission только CURRENT+FINISHED+mode+typed assertion | DELIVERY_REVIEW | SYNTHETIC, LOCAL_OPS | Да | Core + API; product owns policy | P6 | `make acceptance ID=V5-01 PROFILE=LOCAL_OPS` | Empty/technical-only response: no token/unit/event; partial allowed only under explicit profile rule | NOT_TESTED |
| V5-02 | ТЗ §A03 — trusted delivery envelope, token binding, receipt; audit v6 priority for key conflict vs delivery_id repeat | DELIVERY_REVIEW | SYNTHETIC, LOCAL_OPS | Да | Core + API; bank/product approves policy | P6 | `make acceptance ID=V5-02 PROFILE=LOCAL_OPS` | Conflicting occupied key 409 before business repeat; free key exact delivery repeat 200/prior ID; new receipt checked and atomic | NOT_TESTED |
| V5-03 | ТЗ §A01/A02 — revision_state/phase/review flag; GET terminal and status branches; audit v6 disjoint schemas | API_DB/CONTRACT | SYNTHETIC, LOCAL_OPS | Да | Core + API | P1/P5/P6 | `make acceptance ID=V5-03 PROFILE=LOCAL_OPS` | Mutually exclusive 200 schemas; terminal outer status equals projection status; no projection/delivery in nonterminal/SUPERSEDED/FAILED | NOT_TESTED |
| V5-04 | ТЗ §A02 — canonical JSON; separate data_hash and operation fingerprint | CORE/CONTRACT | SYNTHETIC | Да | Core + API | P1/P2/P5 | `make acceptance ID=V5-04 PROFILE=SYNTHETIC` | Cross-language vectors/hash match; decimals normalize exactly; duplicate keys/surrogates/nonfinite values rejected | NOT_TESTED |
| V5-05 | ТЗ §A03 — transactional ready outbox notification only, no projection/token in event | DELIVERY_REVIEW | SYNTHETIC, LOCAL_OPS | Да | Core + API | P5/P6 | `make acceptance ID=V5-05 PROFILE=LOCAL_OPS` | Event has IDs/revision/result version only; delayed for stale revision; redelivery preserves event_id | NOT_TESTED |
| V5-06 | ТЗ §5.4 — revoke model/claims and clear derived Qwen memory/cache/old references | EXPLAIN/QWEN | SYNTHETIC, QWEN_CPU | Да | Core + API; model owner revokes bundle | P4/P7 | `make acceptance ID=V5-06 PROFILE=SYNTHETIC` | Model factors removed from new/old projections, questions and scenarios; actual prompt excludes revoked claims | NOT_TESTED |
| V5-07 | ТЗ §A07 — business event_id distinct from Idempotency-Key | DELIVERY_REVIEW | SYNTHETIC, BANK_VALIDATED | Да | Core + API; bank event provider | P6 | `make acceptance ID=V5-07 PROFILE=SYNTHETIC` | Same event_id+same content is no-op; changed content triggers reconciliation independent of transport key | NOT_TESTED |
| V5-08 | ТЗ §5.8 — freeze Qwen config/template/run count/aggregation/thresholds before locked evaluation | QWEN | QWEN_CPU | Да | Model owner; Core + API | P7 | `make acceptance ID=V5-08 PROFILE=QWEN_CPU` | Accepted Qwen/rejected plan/template fallback separated; no PASS before thresholds; no locked-set tuning | NOT_TESTED |
| V5-09 | ТЗ §7 — split prep/training/working regression/independent evaluation; audit v6 adds technical isolation from raw ZIP/closed labels | DATA_ML | GMSC_RESEARCH | Да | Core + model owner/data owner | P3 | `make acceptance ID=V5-09 PROFILE=GMSC_RESEARCH` | Training CI works from allowed prepared pack while raw ZIP and locked labels are inaccessible; manifest chain verifies provenance | NOT_TESTED |
| V5-10 | ТЗ §6/A08 — quarantine marker outside backup, readiness closed until independent reconciliation | SECURITY_OPS | RESTORE_LAB, PRODUCTION | Да | Core + API; infra owns journal | P8/P9 | `make acceptance ID=V5-10 PROFILE=RESTORE_LAB` | Restart preserves quarantine; ready=503; serving/outbox stopped; opens only after verified reconciliation | NOT_TESTED |
| V5-11 | ТЗ §8.2 — per-profile frozen workload/acceptance/error/completion plan, chat quality separate | E2E | LOCAL_OPS, QWEN_CPU | Да | Core + API; infra capacity | P9 | `make acceptance ID=V5-11 PROFILE=LOCAL_OPS` | Queues/rejections/templates shown separately; FACTS_ONLY fast path cannot pass Qwen chat quality | NOT_TESTED |
| V5-12 | ТЗ §10 — expected IDs derived before run; missing/duplicate/wrong profile/hash/evidence block status | PREP/RELEASE | LOCAL_OPS | Да | Core + API / CI | P0/P9 | `make acceptance ID=V5-12 PROFILE=LOCAL_OPS` | Deleting ID from registry and results still fails against frozen baseline ID set | NOT_TESTED |

### 2.4. Сквозные сценарии E2E-01–E2E-11

| ID | Источник / требование | Этап | Профиль | Обяз. | Владелец | Реализация (план) | Проверка (целевая команда) | Ожидаемый результат | Baseline |
|---|---|---|---|---|---|---|---|---|---|
| E2E-01 | ТЗ §8.3 — context registration повторяется после потери ответа | E2E | SYNTHETIC, LOCAL_OPS | Да | Core + API | P5/P9 | `make acceptance ID=E2E-01 PROFILE=LOCAL_OPS` | Exact retry returns one stable context ID | NOT_TESTED |
| E2E-02 | ТЗ §8.3 — две одинаковые команды explanation с одним key | E2E | SYNTHETIC, LOCAL_OPS | Да | Core + API | P5/P9 | `make acceptance ID=E2E-02 PROFILE=LOCAL_OPS` | One explanation job/resource; no duplicate run/accounting | NOT_TESTED |
| E2E-03 | ТЗ §8.3 — worker остановлен до завершения | E2E | LOCAL_OPS | Да | Core + API | P5/P9 | `make acceptance ID=E2E-03 PROFILE=LOCAL_OPS` | Queued/running status, no projection, token or metering; replacement can recover | NOT_TESTED |
| E2E-04 | ТЗ §8.3 — revision update while old worker returns | E2E | LOCAL_OPS | Да | Core + API | P5/P9 | `make acceptance ID=E2E-04 PROFILE=LOCAL_OPS` | Old result fenced; new current revision preserved | NOT_TESTED |
| E2E-05 | ТЗ §8.3 + audit v6 item 05 — empty projection for same decision/revision under policy v1 | E2E | LOCAL_OPS | Да | Core + API | P6/P9 | `make acceptance ID=E2E-05 PROFILE=LOCAL_OPS` | LIMITED/mode null, no delivery; read permission remains; snapshot unchanged | NOT_TESTED |
| E2E-06 | ТЗ §8.3 + audit v6 item 05 — same decision/revision under policy v2 allows one prepared fact | E2E | LOCAL_OPS | Да | Core + API | P6/P9 | `make acceptance ID=E2E-06 PROFILE=LOCAL_OPS` | One approved fact appears, delivery policy becomes eligible; GET reads do not account; snapshot remains same | NOT_TESTED |
| E2E-07 | ТЗ §8.3 — receipt exact repeat after lost response and key rotation | E2E | LOCAL_OPS | Да | Core + API | P6/P9 | `make acceptance ID=E2E-07 PROFILE=LOCAL_OPS` | One receipt/unit/event; exact repeat returns prior receipt ID under current permission | NOT_TESTED |
| E2E-08 | ТЗ §8.3 — outbox event delivered repeatedly | E2E | LOCAL_OPS | Да | Core + API; test receiver | P6/P9 | `make acceptance ID=E2E-08 PROFILE=LOCAL_OPS` | Recipient records one unit regardless of duplicate delivery count | NOT_TESTED |
| E2E-09 | ТЗ §8.3 — revoke fact permission after dialog/result exists | E2E | LOCAL_OPS, QWEN_CPU | Да | Core + API | P6/P7/P9 | `make acceptance ID=E2E-09 PROFILE=LOCAL_OPS` | Old fact absent from current projection/history/questions/scenarios; no new metered operation | NOT_TESTED |
| E2E-10 | ТЗ §8.3 — restore pre-receipt/pre-revocation backup | E2E | RESTORE_LAB | Да | Core + API; infra journal | P8/P9 | `make acceptance ID=E2E-10 PROFILE=RESTORE_LAB` | Quarantined until external reconciliation; no resurrection or duplicate metering after open | NOT_TESTED |
| E2E-11 | ТЗ §8.3 + audit v6 item 04 — acceptance report completeness mutation | E2E | SYNTHETIC, LOCAL_OPS | Да | Core + API / CI | P9 | `make acceptance ID=E2E-11 PROFILE=LOCAL_OPS` | Separate full positive fixture; remove only test row from copy; detect exact NOT_TESTED; restore positive; real matrix stores only this test's own result | NOT_TESTED |

### 2.5. Исходные 16 сценариев приёмки — SCN-01–SCN-16

Stable IDs назначены исходным сценариям §8 ТЗ в исходном порядке. Их формулировки в этой таблице — критерии проверки; подробные примеры и контракты находятся в `docs/TECHNICAL_SPECIFICATION.md`.

| ID | Источник / требование | Этап | Профиль | Обяз. | Владелец | Реализация (план) | Проверка (целевая команда) | Ожидаемый результат | Baseline |
|---|---|---|---|---|---|---|---|---|---|
| SCN-01 | ТЗ §8.1 — десять полей, end-to-end модельный path | E2E | GMSC_RESEARCH | Да | Core + API; model owner | P3/P4/P5/P9 | `make acceptance ID=SCN-01 PROFILE=GMSC_RESEARCH` | HTTP→queue→trained model→verified contributions→response; 94% fact; official reason empty | NOT_TESTED |
| SCN-02 | ТЗ §8.1 — добавить official code при неизменных features | E2E | SYNTHETIC, BANK_VALIDATED | Да | Core + API; bank code owner | P2/P6/P9 | `make acceptance ID=SCN-02 PROFILE=SYNTHETIC` | Prediction/vector unchanged; only confirmed permitted bank reason enters official_reasons | NOT_TESTED |
| SCN-03 | ТЗ §8.1 — official reason without amount; unknown code | E2E | SYNTHETIC, BANK_VALIDATED | Да | Core + API; bank catalog | P2/P6/P9 | `make acceptance ID=SCN-03 PROFILE=SYNTHETIC` | No invented amounts; unknown code not fuzzy-mapped; internal review only | NOT_TESTED |
| SCN-04 | ТЗ §8.1 — missing/zero/unverified income and invalid data | CORE/E2E | SYNTHETIC, GMSC_RESEARCH | Да | Core + API | P2/P3/P9 | `make acceptance ID=SCN-04 PROFILE=SYNTHETIC` | Null/0/unverified distinct; no divide-by-zero; invalid rejected before compute | NOT_TESTED |
| SCN-05 | ТЗ §8.1 — removing one evidence item | CORE/EXPLAIN | SYNTHETIC | Да | Core + API | P2/P6/P9 | `make acceptance ID=SCN-05 PROFILE=SYNTHETIC` | Assertion requiring removed evidence disappears; unresolved conflict triggers internal review | NOT_TESTED |
| SCN-06 | ТЗ §8.1 — revoke disclosure permissions across all read surfaces | API_DB/E2E | SYNTHETIC, LOCAL_OPS | Да | Core + API | P5/P6/P9 | `make acceptance ID=SCN-06 PROFILE=LOCAL_OPS` | Revocation applies to GET, repeat, question, scenario, history, errors and metadata | NOT_TESTED |
| SCN-07 | ТЗ §8.1 — canonical input order and deterministic replay | CORE | SYNTHETIC | Да | Core + API | P2/P9 | `make acceptance ID=SCN-07 PROFILE=SYNTHETIC` | Reordered JSON keys yield same canonical result; fixed resources repeat independently of current date | NOT_TESTED |
| SCN-08 | ТЗ §8.1 — concurrent duplicate and conflicting requests | API_DB/E2E | LOCAL_OPS | Да | Core + API | P5/P9 | `make acceptance ID=SCN-08 PROFILE=LOCAL_OPS` | Same request creates one resource; changed fingerprint 409; worker crash no duplicate output | NOT_TESTED |
| SCN-09 | ТЗ §8.1 — cross-bank/client isolation and revocation | API_DB/SECURITY_OPS | LOCAL_OPS | Да | Core + API | P5/P8/P9 | `make acceptance ID=SCN-09 PROFILE=LOCAL_OPS` | Two banks with same external IDs isolated; two clients same bank isolated; background access checked | NOT_TESTED |
| SCN-10 | ТЗ §8.1 — dependencies unavailable (LLM/model/DB/audit) | API_DB/E2E | LOCAL_OPS | Да | Core + API | P5/P6/P8/P9 | `make acceptance ID=SCN-10 PROFILE=LOCAL_OPS` | LLM outage does not change reasons; missing optional model degrades; audit outage blocks new output | NOT_TESTED |
| SCN-11 | ТЗ §8.1 — dispute lifecycle without changing source decision or false delivery | DELIVERY_REVIEW | SYNTHETIC | Да | Core + API; bank event owner | P6/P9 | `make acceptance ID=SCN-11 PROFILE=SYNTHETIC` | Review recorded; snapshot immutable; no claim of bank delivery before confirmation | NOT_TESTED |
| SCN-12 | ТЗ §8.1 — clean Compose startup, migrations and HTTP scenario | E2E | LOCAL_OPS | Да | Core + API | P1/P5/P6/P7/P9 | `make acceptance ID=SCN-12 PROFILE=LOCAL_OPS` | Clean boot, migrate, decision, explanation, question, scenario, review, restart read | NOT_TESTED |
| SCN-13 | ТЗ §8.1 — malicious/invalid feature fields and anomalies | CORE | SYNTHETIC, GMSC_RESEARCH | Да | Core + API | P2/P3/P9 | `make acceptance ID=SCN-13 PROFILE=SYNTHETIC` | Reject target/index/fractional count/NaN/Inf/extra field; safe handling null/96/98/age0/extreme ratios; no imputation presented as fact | NOT_TESTED |
| SCN-14 | ТЗ §8.1 — split leakage / final labels isolation | DATA_ML | GMSC_RESEARCH | Да | Core + model owner | P3/P9 | `make acceptance ID=SCN-14 PROFILE=GMSC_RESEARCH` | No overlap or final fit; mutating locked labels does not change trained artifact; access ACL proven | NOT_TESTED |
| SCN-15 | ТЗ §8.1 — contribution additivity, sign, grouping, calibration, ties and scenario parity | EXPLAIN | GMSC_RESEARCH | Да | Core + model owner | P4/P9 | `make acceptance ID=SCN-15 PROFILE=GMSC_RESEARCH` | SHAP/additive check passes; unstable groups suppressed; direct scenario replay matches | NOT_TESTED |
| SCN-16 | ТЗ §8.1 — corrupted/unsupported artifact/profile and rollback | DATA_ML/EXPLAIN | GMSC_RESEARCH, BANK_VALIDATED | Да | Core + API; model/security owners | P4/P9 | `make acceptance ID=SCN-16 PROFILE=GMSC_RESEARCH` | No model output on bad signature/schema/currency profile; previous bundle remains usable; historical result unchanged | NOT_TESTED |

## 3. Дополнительные обязательные поставочные проверки

Следующие критерии дополняют 65 базовых ID и не изменяют их состав. Они тоже должны присутствовать в отчёте CI/передачи. Стабильные идентификаторы `SUP-*`.

| ID | Требование | Стадия | Профиль | Обяз. | Владелец | Проверка (целевая команда) | Ожидаемый результат | Baseline |
|---|---|---|---|---|---|---|---|---|
| SUP-001 | Root README, SECURITY, CHANGELOG, CONTRIBUTING, safe `.env.example`, Docker Compose и команды запуска/остановки | RELEASE | LOCAL_OPS | Да | Core + API | `make docs-check` | Чистый локальный запуск по документированным командам; нет реальных secrets | NOT_TESTED |
| SUP-002 | OpenAPI JSON, integration guide, operation IDs, curl, Postman, Python/server-JS samples и synthetic examples | CONTRACT/RELEASE | SYNTHETIC, LOCAL_OPS | Да | Core + API | `make contract-check` | Все examples валидны по OpenAPI и работают без доступа к внутренней БД | NOT_TESTED |
| SUP-003 | Core unit/property/reference tests, import boundary, lint/types/format, critical branch coverage | CORE/CI | SYNTHETIC | Да | Core + API | `make ci` | Проверки проходят без сети; target thresholds/waivers documented; no weakened gates | NOT_TESTED |
| SUP-004 | PostgreSQL integration, migrations from zero and upgrade, runtime roles/RLS/concurrency | API_DB/CI | LOCAL_OPS | Да | Core + API | `make test-postgres` | Проверки выполняются на настоящем PostgreSQL, не заменены SQLite | NOT_TESTED |
| SUP-005 | Model card, data quality report, experiment registry, artifact identifier, rollback instructions | DATA_ML/RELEASE | GMSC_RESEARCH | Да | Core + model owner | `make model-report-check` | Aggregates/hashes reproducible; no raw client rows; approved evidence links | NOT_TESTED |
| SUP-006 | Architecture/evidence/operations/deployment/configuration/scaling/monitoring/disaster recovery/threat/retention docs | RELEASE | LOCAL_OPS, PRODUCTION | Да | Core + API; infra/security owns external parts | `make docs-check` | Docs are complete and don't claim unverified external controls | NOT_TESTED |
| SUP-007 | Clean environment build, Compose, migrations, API worker E2E and clean shutdown | E2E | LOCAL_OPS | Да | Core + API | `make test-e2e` | Run succeeds on exact tested commit SHA; evidence artifact is archived | NOT_TESTED |
| SUP-008 | Container/dependency/security scans, SBOM, provenance, no HIGH/CRITICAL without approved non-expired exception | SECURITY_OPS | LOCAL_OPS, PRODUCTION | Да | Core + API / CI; security | `make security-check` | Scans produce parseable reports and release gate blocks unresolved findings | NOT_TESTED |
| SUP-009 | Real Qwen benchmark: cgroup memory, cold/warm, 100 turns, concurrent queue, p50/p95/p99 and fallback rate | QWEN | QWEN_CPU | Да | Core + model owner | `make test-qwen-benchmark` | Real llama-server/GGUF, no OOM/restart; memory and latency report tied to SHA/model SHA | NOT_TESTED |
| SUP-010 | Load profiles 100k/500k/1m/5m monthly with explicit peak mix | E2E | LOCAL_OPS | Да | Core + API; infra capacity | `make test-load` | Peak assumptions, workload, accepted/completed/errors and percentiles reported; no unsupported SLA claim | NOT_TESTED |
| SUP-011 | External bank/product/model/infrastructure sign-offs and legal/regulatory review inventory | RELEASE | BANK_VALIDATED, PRODUCTION | Да | Respective external owners | `make readiness-report` | All external approvals evidenced, or stage stays BLOCKED | NOT_TESTED |
| SUP-012 | Git/GitHub process: correct identity/branch, clean working tree, reviewed commit, one PR, CI on exact SHA; no merge/release/deploy without approval | RELEASE | LOCAL_OPS | Да | Repository owner + developer | `make handoff-check` | Author/committer verified; no sensitive assets; remote state/PR/CI recorded honestly | NOT_TESTED |

## 4. Правила применения статусов готовности

Три решения рассчитываются раздельно, не по общему зелёному проценту.

| Решение | Минимальные обязательные условия | Запрещённые подмены |
|---|---|---|
| `ENGINEERING_READY` | Точный ZIP → подготовленные splits → обученная модель → contributions verified → HTTP path; PostgreSQL/migrations/tenant tests/contracts/E2E/restore/CI; настоящий Qwen GGUF и memory test. Если ZIP недоступен, отдельно допускается FACTS_ONLY readiness без полного заключения | Синтетическая модель вместо архивной; шаблон вместо Qwen; документация вместо запуска; SQLite вместо PostgreSQL; self-check вместо evidence |
| `PILOT_READY` | Конкретный банк/profile; approved fields/units/catalog/disclosure; разрешённые mode; совместный путь; согласованный metering rule или явно disabled commercial accounting; independent local validation; список отключённых режимов | GMSC-only validation; неутверждённое поле; неподтверждённая delivery receipt; коммерческий учёт по умолчанию |
| `PRODUCTION_READY` | Внешние model/data/license approvals, production trust roots, target infrastructure/restore/DR measurements, legal/regulatory review, independent owner sign-off, operational tests | Лабораторный restore как production DR; тестовый ключ как trust root; короткий benchmark как 99.9% availability |

Отсутствующий GGUF блокирует полную ENGINEERING_READY. Несогласованная цена/тариф — ответственность платформы и не блокирует техническую приёмку/пилот с явно выключенным commercial accounting. Непроверенное лабораторное восстановление блокирует engineering readiness; непроверенное восстановление target environment блокирует production readiness. Положительное заключение возможно только если **все обязательные критерии соответствующего этапа** имеют PASS и evidence доступно.

## 5. Владельцы внешних решений

| Владелец | Подтверждает |
|---|---|
| Банк | Trusted context, units, semantics, observation windows, official reason codes, disclosure, revisions, receipt/presentation event, review state source |
| Владелец продукта и платформа | Metering unit/event, mode/status policy, quotas, dedup/reconciliation window, dialog TTL/limits |
| Команда Core + API | Schemas, versions, idempotency, local profiles, tests, implementation, evidence generation |
| Ответственные за модель | Risk/Qwen evaluation sets, thresholds, baseline, first accepted model, approval and revocation |
| Инфраструктурная команда | Hardware, signer trust, KMS/HSM, backups/PITR, RPO/RTO, target capacity and operations |
| Юристы/безопасность банка | Data retention/deletion, lawful processing, legal/regulatory review |

Текущие открытые вопросы и условия снятия перечислены в `BLOCKERS.md`. Не отмечайте внешний критерий PASS по предположению.
