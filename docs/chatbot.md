# Локальный Qwen3 adapter

Реализация находится в `src/creditshield/adapters/qwen/`. Она содержит отдельный
`llama-server` supervisor, CPU/cgroup gate, loopback HTTP transport, подсчёт токенов
после реального chat template и строгую проверку JSON intent plan. Ответ клиенту
формирует Core renderer по текущим типизированным фактам и правам. API question route
пока использует только deterministic template renderer; Qwen supervisor и
`QwenJobExecutor` не подключены к рабочему HTTP lifecycle и не запускаются основным
worker process.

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

## Подписанный артефакт и разрешение запуска

No Qwen GGUF, signed artifact manifest, final upstream revision/hash/license values,
trusted signer roots or approved llama.cpp binary are currently provisioned. BLK-006
therefore remains `OPEN`. `QwenArtifactPin` fixes the model revision and SHA-256, file
size, llama.cpp build ID and binary hash, chat-template hash, manifest/signature/verifier
hashes and signer identity/role. `SubprocessQwenArtifactGate` delegates signature,
expiry, revocation and signer authorization to a separately managed hash-pinned
verifier executable (`verify-qwen-gguf` contract); this repository does not invent or
ship trust roots. The supervisor requires the authorization gate, verifies the GGUF
and server binary before startup, and checks a dedicated no-swap cgroup v2 with
`memory.max`, `memory.peak` and OOM counters. A missing gate, pin, artifact, verifier,
memory boundary or failed check leaves the runtime unavailable without starting the
model process. Unit tests use only synthetic manifests and a fake verifier.

Do not download or launch a GGUF until model/security owners provision the immutable
pin, signed manifest, separately managed trust roots/verifier, and compatible binary.
Do not infer RAM use from the file size. Verified download and offline launch commands
remain blocked until those values and the actual artifact are approved.

## Prompt and output boundary

`LlamaServerTokenizer` authorizes the artifact, calls llama-server `/apply-template`
and `/tokenize` with special-token parsing, and counts the exact rendered template.
`fit_prompt` reserves completion tokens before fitting and removes only oldest optional
history messages. System restrictions, approved facts, and the current question must
be marked mandatory by the caller. If those messages do not fit, it raises
`QuestionTooLong`; no character-count approximation is provided. Tokenization runs
off the worker's asyncio event loop.

`validate_intent_plan` accepts only the fixed intent enum used by the current question
contract (`REASON`, `CALCULATION`, `ACTIONS`, `DISPUTED_DATA`), allowlisted fact IDs,
allowlisted catalog fragment IDs, and a small clarification-code enum. Extra fields,
duplicate JSON keys/IDs, non-JSON prose, foreign references, and incompatible
clarification codes are rejected. This adapter can check reference membership; the
Core must still check semantic suitability, units, subject/explanation binding, and
current permissions before rendering an answer.

The HTTP transport is restricted to the three required llama-server POST endpoints,
does not use ambient proxies or redirects, limits request/response sizes, deadlines
and concurrent generation to one slot. The supervisor starts CPU-only with the fixed
§9 profile (2048 context, 256 output, temperature 0.3, four CPU threads, one slot,
zero GPU layers and `enable_thinking=false`).

Any timeout, HTTP error, malformed response, rejected plan or unavailable model must
be handled by the caller's safe template fallback and reported as `intent_source=template`.
Only an accepted plan from a real authorized Qwen runtime may be reported as
`intent_source=local_llm`. The current HTTP question workflow does not invoke Qwen; it
re-renders template answers from the live typed projection and policy. `QwenJobExecutor`
is a separately tested adapter primitive and is not connected to `worker/main.py` yet.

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

- `A05`, `R05`: supervisor, authorization contract, bounded transport, exact tokenizer,
  strict plan parsing and synthetic worker executor tests are implemented. The API
  still uses deterministic templates only; Qwen is not wired to the HTTP question
  workflow or main worker process. Actual GGUF CPU inference remains blocked by BLK-006.
- `R09`, `V5-08`: blocked by BLK-013 until the dialog-family split, evaluation protocol,
  class thresholds, aggregation, and frozen configuration are approved.
- `SUP-009`: not tested; requires the real authorized GGUF, cgroup memory measurements,
  and latency/queue benchmark.
