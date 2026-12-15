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

## Synthetic load harness (R13 / V5-11)

`scripts/load_test.py` accepts only `creditshield-load-profile-v2`. A profile has a stable `profile_id` and freezes the exact target origin, target environment, approval reference (for a private test host), monthly planning volume, peak RPS, duration, request mix and weights, retry rate, concurrency, error budget and minimum completed logical requests. Unknown profile fields are rejected. The runner hashes the exact profile file, records a canonical configuration hash and load-tool source SHA-256, requires a clean Git worktree, and discards the result if the profile, source file, Git HEAD or worktree state changes during the run. Primary attempts and worst-case configured polling are capped at 2,000,000 HTTP requests per run; request timeouts and polling deadlines are capped at one hour.

`--base-url` must match the target origin declared in the profile. Targets must be IP literals: loopback is the default scope; every DNS name, including `localhost`, is rejected. A private IP requires both `target.environment=APPROVED_PRIVATE_SYNTHETIC` with a non-empty `approval_reference` in the frozen profile and the explicit `--allow-private-test-target` command-line flag. Private ranges are limited to RFC 1918 IPv4 and IPv6 unique-local addresses. Public/reserved addresses, URL credentials, target paths, query strings, fragments, redirects and environment proxy settings are not used. Request and result-poll paths reject query/fragment delimiters, dot segments, malformed percent escapes, encoded separators/dot/control bytes and authority forms. Header environment references are checked after resolution; CR/LF is forbidden. Each header value is limited to 8 KiB, the aggregate request headers to 16 KiB, and each serialized request body to 64 KiB. All request bodies must be explicitly marked `synthetic=true`.

The v3 report distinguishes scheduled attempt slots, unsent slots, logical requests and actual HTTP attempts. `ingress_status_counts` records the first response for each idempotency key; `status_counts` records its final response after any planned retries. Both contain accepted, completed, rejected, expired and queued separately. `error_count` and `timeout_count` count HTTP attempts, while `final_error_count` identifies logical requests whose last attempt did not map to a lifecycle status. `unsent_attempt_slots` counts arrivals that found all concurrency slots occupied; the scheduler never waits for a slot and silently lowers the offered rate. Any unsent slot fails the `scheduler_capacity` gate and overall run. Retries preserve their existing semantics: each scheduled retry probabilistically replays the immediately preceding logical request with the same idempotency key, independent of whether that preceding response succeeded or failed. Thus `retry_rate` is duplicate-replay probability, not a failure-retry probability.

For asynchronous routes, a request-mix entry may declare `result_poll`: a bounded GET path containing `{resource_id}`, the JSON pointer that extracts that ID from the accepted response, a polling interval and a timeout. The runner polls only the same frozen target origin. Poll requests count toward HTTP attempts, request latency and the error budget. If the polling deadline expires while the status remains accepted/queued, the logical request remains in that status, `result_poll_timeout_count` increases and it does not count toward completions. A polling HTTP failure counts as an error.

`request_latency_ms` measures each primary and polling HTTP request. `ingress_to_result_ms` measures from the first request entering the transport until the final response for a logical request classified as `completed`; when configured, this includes the result-poll interval and queue wait. Accepted or queued requests without a completed result do not create a result-latency sample. `queue_delay_ms` uses the declared JSON pointer and unit. The report also includes generator scheduling lag, template fallback count/fraction, throughput and sample counts for p50/p95/p99. `peak_rps` controls the scheduled primary attempts; polling GETs are additional measured HTTP traffic. The workload summary includes method/path templates and a hash of each synthetic body template; configured header values and environment secrets are never copied into the report.

Only 2xx HTTP responses may be classified by the configured body status pointer; every 3xx response is an error regardless of its body. If the fallback pointer resolves to a non-null value, that value must be a JSON boolean or the response is an error. There are three mandatory gates: the error fraction across attempted HTTP requests must be at or below `allowed_error_fraction`, completed logical requests must meet `minimum_completed_requests`, and all scheduled slots must have been dispatched. Overall `result` is `PASS` only when all three gates pass; latency values cannot override any failure. A synthetic load result never sets `capacity_evidence=true`. Qwen chat quality is always separate: FACTS_ONLY is marked `NOT_APPLICABLE`, while QWEN_CHAT/MIXED load runs remain `NOT_EVALUATED` for quality and cannot replace the signed-model dialogue evaluation.

## Reproducibility requirements

Every future benchmark report must bind exact Git SHA, hardware/OS/container limits, database version/configuration, model and llama.cpp hashes where relevant, frozen workload/profile hash, target, concurrency, duration, warmup, sample count, accepted/completed/rejected/expired/queued counts, errors, retries, ingress-to-result p50/p95/p99, request latency, queue delay and fallback rate. Separate technical results from extrapolated estimates. Do not turn proposed thresholds in the specification into measured facts or SLAs.

## Running planned tests

- Synthetic load: `make test-load LOAD_PROFILE=<frozen-v2-profile.json> LOAD_BASE_URL=<same-origin-as-profile>`; private test IPs additionally require the profile approval reference and `LOAD_EXTRA_ARGS=--allow-private-test-target`.
- Qwen technical run: `make test-qwen-benchmark QWEN_BENCHMARK_ARGS='...'` after all signed artifact and frozen-plan prerequisites exist.
- Acceptance: `make acceptance ID=<ID> PROFILE=<PROFILE>`.

See [capacity planning](capacity-planning.md), [LLM evaluation](llm-evaluation.md) and [evidence](evidence.md).
