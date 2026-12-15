# Local LLM evaluation plan

## Purpose and strict boundary

The planned local Qwen3 component is an intent resolver for Russian-language clarification requests. It must return a constrained structured intent plan; the deterministic application/Core validates references and policy, and a trusted renderer produces user-facing text. The model must not invent facts, bank refusal reasons, calculations, recommendations, tool calls or free-form answer text. Qwen output never changes the bank decision or the underlying risk estimate.

## Current status

No signed, authorized GGUF artifact is available and no real Qwen inference benchmark has passed. The adapter and benchmark harness exist, but a working adapter or a mocked HTTP response is not evidence of actual model execution. The benchmark fails closed until a pre-authorized signed GGUF manifest, trusted signer identity/verifier, frozen plan and exact llama.cpp binary/build are supplied. No Qwen quality acceptance is available.

## Technical benchmark

`make test-qwen-benchmark QWEN_BENCHMARK_ARGS='...'` invokes the frozen SUP-009 harness. It is designed to measure cgroup memory, cold/warm startup, 100 turns, concurrent queue behavior, p50/p95/p99 latency, process restarts/OOM and fallback rate. All artifacts, verifier, signer, config, dialogue set, prompt template, llama.cpp build and model hashes must match the frozen plan. The harness does not download artifacts or authorize a model. A technical run does not close A05/R09/V5-08 by itself.

## Quality evaluation

The required quality evaluation uses at least 500 Russian dialogues, frozen by dialogue-family split to prevent near-duplicate leakage. Required intents are reason, calculation, actions and disputed data, including answerable and unanswerable examples. Measure macro-F1, per-intent recall, usefulness, abstention/refusal behavior, unsupported-claim rate, reference validity and fallback separately. The model owner must approve thresholds before evaluation. Template fallback is reported separately and cannot be counted as successful LLM inference or useful model output.

## Safety and privacy checks

Reject extra JSON fields, unknown intent values, invalid evidence/catalog references, references not allowed for the current intent, malformed output and prompt-injection attempts. Re-check current disclosure permission on every turn; revocation must remove claims from future prompts, answers, histories and caches. Keep prompts and dialogue contents out of logs and telemetry. Evaluation datasets must be approved and sanitized; do not use real customer data without explicit authorization and governance.

## Current diagnostic assets

The repository contains synthetic technical fixtures and a benchmark harness. A 100-turn technical harness is distinct from the 500+ dialogue quality acceptance set. The current full acceptance registry remains `NOT_TESTED`. See A05, R05, R09, V5-06, V5-08 and SUP-009 in [the registry](production-readiness.md).
