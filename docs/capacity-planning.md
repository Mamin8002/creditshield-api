# Capacity planning

## Planning profiles

The specification defines monthly decision-volume scenarios of 100,000, 500,000, 1,000,000 and 5,000,000. These are planning inputs only. They are not measured supported volumes, service commitments or an SLA. Each scenario must include peak requests per second, peak duration, request mix, retries, messages per decision, context length and concurrent dialogues.

## Frozen workload profile

The `scripts/load_test.py` harness requires a versioned profile containing the monthly volume, peak RPS, duration, concurrency, timeout, seed, minimum completed requests, allowed error fraction, workload kind, synthetic data classification, request mix, messages per decision, context length, concurrent dialogues and retry rate. It classifies accepted, completed, rejected, expired and queued separately. The profile must be frozen before a run and must target an approved loopback/private endpoint. Real customer traffic is not an allowed load-test input.

Run with:

```bash
make test-load LOAD_PROFILE=path/to/frozen-profile.json \
  LOAD_BASE_URL=http://127.0.0.1:8000 \
  LOAD_OUTPUT=artifacts/load-test.json
```

The example path is illustrative; create and review a valid synthetic profile before execution. Preserve the generated report as SHA-bound evidence.

## Capacity dimensions

Estimate database connection budgets across API and worker replicas, query/transaction rates, index and storage growth, job lease/queue age, retry amplification, outbox throughput and audit retention. For Qwen, measure model resident memory, context/output limits, CPU thread count, parallel slots, cold/warm latency and fallback rate separately. Include failure and recovery headroom rather than sizing only for average load.

## Current measurement gaps

No load result or target hardware profile is available. No accepted ML model or real Qwen runtime exists. The deterministic Core worker consumes explanation jobs, but the outbox dispatcher is not wired to its process and no external sink is configured. Therefore there is no evidence for a capacity number or safe production replica count. Infrastructure and product owners must approve the peak workload and SLOs after measurement. See [scaling](scaling.md) and [benchmarks](benchmarks.md).
