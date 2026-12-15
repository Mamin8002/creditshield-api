# Capacity planning

## Planning profiles

The specification defines monthly decision-volume scenarios of 100,000, 500,000, 1,000,000 and 5,000,000. These are planning inputs only. They are not measured supported volumes, service commitments or an SLA. Each scenario must include peak requests per second, peak duration, request mix, retries, messages per decision, context length and concurrent dialogues.

## Frozen workload profile

The `scripts/load_test.py` harness requires a `creditshield-load-profile-v2` JSON profile. It contains a stable profile ID and freezes the exact target origin, target environment, monthly volume, peak RPS, duration, concurrency, timeout, seed, minimum completed logical requests, allowed error fraction, workload kind, synthetic data classification, weighted request mix, messages per decision, context length, concurrent dialogues and retry rate. The runner rejects unknown fields, records the exact raw profile-file SHA-256, canonical config SHA-256 and load-tool source SHA-256, requires a clean Git worktree, and rechecks the profile, source bytes, Git HEAD and worktree state before writing the report. Reports use `creditshield-load-report-v3` to make scheduler saturation explicit while retaining ingress/final status accounting and the existing result-poll contract.

Every profile must declare a target using an IP literal only; all DNS names, including `localhost`, are rejected. Use `LOOPBACK_SYNTHETIC` with a loopback IP address for local tests. A private IP must be declared as `APPROVED_PRIVATE_SYNTHETIC`, include the approval reference, and be accompanied by the operator's `--allow-private-test-target` flag. Private ranges are limited to RFC 1918 IPv4 and IPv6 unique-local addresses. The command-line `LOAD_BASE_URL` must exactly match the origin in the profile. Public/reserved addresses and real customer traffic are outside the runner's allowed scope. Request and result-poll paths reject query/fragment delimiters, dot segments, malformed/unsafe percent escapes and authority forms. Environment-sourced headers are validated after resolution and cannot contain CR/LF. Header values are limited to 8 KiB each and 16 KiB total; serialized request bodies are limited to 64 KiB. Request bodies must be synthetic and explicitly marked `synthetic=true`.

The scheduler creates `floor(peak_rps × duration_seconds)` open-loop primary attempt slots. It does not wait when all configured concurrency slots are busy: the arrival is counted in `unsent_attempt_slots`. Any unsent slot fails the scheduler-capacity gate and overall run, even if the completion and error gates pass. Retries retain their current semantics: with probability `retry_rate`, a scheduled slot replays the immediately preceding logical request using its original idempotency key, regardless of the previous response outcome. `retry_rate` is therefore duplicate-replay probability, not a failure-only retry rate. Retries consume scheduled slots; result-poll GETs are additional traffic. The report records scheduled slots, unsent slots, unique logical requests and actual HTTP attempts separately. The error budget is calculated over all actual HTTP attempts, including polling. The reported retry fraction is retries divided by dispatched primary slots. The completion floor counts unique logical requests whose final response is `completed`.

Run with a reviewed, frozen profile:

```bash
make test-load LOAD_PROFILE=path/to/frozen-profile.json \
  LOAD_BASE_URL=http://127.0.0.1:8000 \
  LOAD_OUTPUT=artifacts/load-test.json
```

The profile's `target.base_url` must be the same origin as `LOAD_BASE_URL`. For an approved private test IP, add the profile's `APPROVED_PRIVATE_SYNTHETIC` environment and approval reference, then set `LOAD_EXTRA_ARGS=--allow-private-test-target`. Preserve the generated report as SHA-bound evidence.

The report contains separate ingress and final counts for accepted, completed, rejected, expired and queued operations. Only 2xx HTTP responses can be classified from HTTP/body status; 3xx is always an error regardless of body content. If the fallback pointer resolves to a non-null value, it must be a JSON boolean. For asynchronous routes, declare a `result_poll` object in each relevant request-mix item. It pins a local GET path with `{resource_id}`, the JSON pointer that reads the returned job ID, and a bounded polling interval/timeout. The runner follows that job until it reaches a terminal state or the deadline expires. Poll requests contribute to HTTP latency and the error budget; a poll timeout leaves the item accepted/queued and does not create a completed result sample.

The report records HTTP request latency, ingress-to-result time from the first request through the final completed result, queue delay, errors, timeouts, retries, polling and final template fallback. `result` passes only when the predeclared error budget, minimum completed-request count and zero-unsent scheduler gate all pass. A queued/accepted response is not treated as a completed result, and a FACTS_ONLY load run cannot establish Qwen chat quality.

## Capacity dimensions

Estimate database connection budgets across API and worker replicas, query/transaction rates, index and storage growth, job lease/queue age, retry amplification, outbox throughput and audit retention. For Qwen, measure model resident memory, context/output limits, CPU thread count, parallel slots, cold/warm latency and fallback rate separately. Include failure and recovery headroom rather than sizing only for average load.

## Current measurement gaps

No load result or target hardware profile is available. No accepted ML model or real Qwen runtime exists. The deterministic Core worker consumes explanation jobs, but the outbox dispatcher is not wired to its process and no external sink is configured. Therefore there is no evidence for a capacity number or safe production replica count. The load harness's PASS is limited to the exact synthetic profile and its three gates; it never sets `capacity_evidence=true`. Infrastructure and product owners must approve the peak workload and SLOs after measurement. See [scaling](scaling.md) and [benchmarks](benchmarks.md).
