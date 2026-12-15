# Локальный Qwen3 adapter

Реализация находится в `src/creditshield/adapters/qwen/`. Она предоставляет изолированную
границу для отдельного `llama-server`: ограниченную конфигурацию CPU, HTTP-клиент,
подсчёт токенов после chat template через обязательный injected token counter и строгую
проверку JSON intent plan. Финальный клиентский текст должен создавать проверяемый
template renderer; этот пакет не рендерит свободную прозу.

## Runtime profile

Значения по умолчанию соответствуют §9.1 технического задания:

| Setting | Default | Constraint |
|---|---:|---|
| Context | 2048 tokens | 1..2048 |
| Reserved completion | 256 tokens | 1..256, меньше context |
| Temperature | 0.3 | 0..0.3 |
| CPU threads | 4 | 1..4 |
| Parallel generation slots | 1 | Fixed at 1 |
| GPU offload | 0 layers | Fixed at 0 |
| Request timeout | 8 seconds | 0.1..30 seconds |
| Runtime enabled | `false` | Must be explicitly enabled |

The client uses the local OpenAI-compatible `POST /v1/chat/completions` endpoint,
requests JSON mode, and sends `chat_template_kwargs.enable_thinking=false`. It does not
accept tool roles or arbitrary message fields. The default endpoint is loopback-only;
non-loopback binding requires an explicit internal-network configuration choice.

## Artifact authorization and current blocker

No Qwen GGUF, signed artifact manifest, verified upstream revision/hash/license, or
compatible llama.cpp build evidence is currently recorded. BLK-006 therefore remains
`OPEN`. The adapter has no built-in trust-root or signature verifier. Before any HTTP
request, `LlamaCppClient` requires an injected `ArtifactAuthorizationGate` backed by the
approved signed-manifest verification flow. With no gate, a disabled runtime, or a
failed gate, it returns `QwenUnavailable` without contacting llama-server. Tests use a
local fake gate and synthetic responses only; they do not authorize a real model.

Do not download or launch a GGUF until the responsible model/security owners provide
the pinned artifact revision, SHA-256, license, trusted signed manifest, and compatible
llama.cpp build. Do not infer RAM use from the file size. A verified download command
and offline launch command remain blocked until those values are established.

## Prompt and output boundary

`fit_prompt` requires a tokenizer callback that counts the fully rendered Qwen chat
template, including special tokens. It reserves completion tokens before fitting and
removes only oldest optional history messages. System restrictions, approved facts,
and the current question must be marked mandatory by the caller. If those messages do
not fit, it raises `QuestionTooLong`; no character-count approximation is provided.

`validate_intent_plan` accepts only the fixed intent enum used by the current question
contract (`REASON`, `CALCULATION`, `ACTIONS`, `DISPUTED_DATA`), allowlisted fact IDs,
allowlisted catalog fragment IDs, and a small clarification-code enum. Extra fields,
duplicate JSON keys/IDs, non-JSON prose, foreign references, and incompatible
clarification codes are rejected. This adapter can check reference membership; the
Core must still check semantic suitability, units, subject/explanation binding, and
current permissions before rendering an answer.

Any timeout, HTTP error, malformed response, rejected plan, or unavailable model must
be handled by the caller's safe template fallback and reported as `intent_source=template`.
Only an accepted plan returned from the real authorized Qwen runtime may be reported as
`intent_source=local_llm`. No API or worker integration is included in this stage.

## Synthetic checks

```bash
uv run --frozen pytest -q tests/unit/test_qwen_adapter.py
uv run --frozen ruff check src/creditshield/adapters/qwen tests/unit/test_qwen_adapter.py
uv run --frozen mypy
```

The tests cover config bounds, exact-template token budgeting via a test counter,
strict JSON/reference validation, fail-closed artifact gating, and the request flags
sent to a local synthetic HTTP server. They do not measure real Qwen quality or memory.

## Acceptance status

- `A05`, `R05`: adapter primitives and synthetic tests are partial implementation only;
  actual GGUF CPU inference and full Core integration remain untested.
- `R09`, `V5-08`: blocked by BLK-013 until the dialog-family split, evaluation protocol,
  class thresholds, aggregation, and frozen configuration are approved.
- `SUP-009`: not tested; requires the real authorized GGUF, cgroup memory measurements,
  and latency/queue benchmark.
