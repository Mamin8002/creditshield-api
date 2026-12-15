# Benchmark record

## Recorded local verification

The current documented local baseline is:

| Command/suite | Recorded result | What it demonstrates |
| --- | ---: | --- |
| `make ci` | PASS: 785 unit, 42 synthetic ML, 55 contract, 15 worker tests; mypy 87; Ruff 198 | Offline code, synthetic ML, contract, worker and static checks at the tested revision |
| `make test-e2e` | PASS: 15 PostgreSQL integration checks | Local Compose, real PostgreSQL integration, worker polling and the end-to-end Core explanation flow |

These are test counts, not performance benchmarks. They do not demonstrate model quality on admitted GMSC data, target-zone isolation, production availability, Qwen inference, production restore, throughput or capacity. The current registry still records all 77 full acceptance statuses as `NOT_TESTED`; a 77/77 diagnostic test map is not full acceptance evidence.

## Performance benchmark status

No measured API throughput, end-to-end latency distribution, queue capacity, database saturation point, concurrent dialogue capacity or production hardware profile is available. No real Qwen benchmark has run because the required signed GGUF and trusted signer/verifier inputs are unavailable. No load-test result is available for the predeclared monthly profiles.

## Reproducibility requirements

Every future benchmark report must bind exact Git SHA, hardware/OS/container limits, database version/configuration, model and llama.cpp hashes where relevant, frozen workload/profile hash, concurrency, duration, warmup, sample count, accepted/completed/rejected/expired/queued counts, errors, p50/p95/p99, queue delay and fallback rate. Separate technical results from extrapolated estimates. Do not turn proposed thresholds in the specification into measured facts or SLAs.

## Running planned tests

- Synthetic load: `make test-load LOAD_PROFILE=<profile.json> LOAD_BASE_URL=<approved-loopback-or-private-target>`.
- Qwen technical run: `make test-qwen-benchmark QWEN_BENCHMARK_ARGS='...'` after all signed artifact and frozen-plan prerequisites exist.
- Acceptance: `make acceptance ID=<ID> PROFILE=<PROFILE>`.

See [capacity planning](capacity-planning.md), [LLM evaluation](llm-evaluation.md) and [evidence](evidence.md).
