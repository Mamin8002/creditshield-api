# Acceptance reports and readiness

The only acceptance requirement register is [`production-readiness.md`](production-readiness.md). The report generator freezes the expected ID set independently of the Markdown contents: 65 baseline IDs and 12 supplementary `SUP-*` IDs. Removing a requirement from the register therefore makes report generation fail.

Run the normative full acceptance command for one registered criterion, or run its diagnostic subset separately:

```bash
make acceptance ID=R02 PROFILE=LOCAL_OPS
make acceptance-focused ID=R02 PROFILE=LOCAL_OPS
make acceptance-report
make acceptance-validate
make handoff-check
```

`make acceptance ID=... PROFILE=...` is the full criterion command referenced by the normative registry. It looks for `tests/acceptance/test_<ID>.py`; a successful suite must also emit the criterion-specific `artifacts/evidence/full-criterion/<ID>-<PROFILE>.json` manifest described below. If the normative suite is absent, the result stays `NOT_TESTED` and the command exits nonzero. A suite that passes without a valid full-criterion manifest can produce only `PARTIAL`.

`make acceptance-focused ID=... PROFILE=...` runs the mapped unit/contract regression subset. Success is `PARTIAL`, never full acceptance. It is a diagnostic command and does not replace the normative command in the registry.

`make test-load LOAD_PROFILE=<approved-profile.json> LOAD_BASE_URL=http://127.0.0.1:8000` runs the separate synthetic load harness used to support R13/V5-11/SUP-010. The profile must predeclare monthly volume, peak RPS, duration, request mix, concurrency, retries, completion minimum and error budget. The harness does not infer a peak from monthly volume, disables proxies/redirects, and only targets loopback by default; private IP requires the explicit `LOAD_EXTRA_ARGS=--allow-private-test-target` gate. A passing run records that profile's thresholds only and does not claim target capacity evidence. The current repository contains no approved production load profile and no target capacity result.

`make test-qwen-benchmark QWEN_BENCHMARK_ARGS="..."` runs the 100-turn technical Qwen CPU benchmark. The arguments must pin the signed GGUF manifest/signature/model, independent trust-root verifier and signer, frozen benchmark plan/dialogue/config/prompt, exact llama.cpp binary/build and output report. The runner requires the dedicated cgroup v2, zero swap/OOM, a clean SHA-bound checkout and a valid current trust attestation before starting the process. Without these real inputs it exits `BLOCKED`; synthetic unit fixtures cannot produce an accepted model benchmark. Even a successful 100-turn technical run is not the 500+ dialogue R09 quality acceptance.

The default artifact is `artifacts/acceptance-report.json`. It records the current commit SHA, whether the working tree is dirty, the exact registry SHA-256, the frozen baseline manifest hash, every expected ID, diagnostic-suite mapping coverage, prior focused run artifacts and the three readiness decisions. A report generated without full per-ID evidence marks every requirement `NOT_TESTED`; separately successful focused runs appear under `focused_runs` as `PARTIAL` or `NOT_TESTED` and never change the full criterion status. Passing `make ci`, PostgreSQL tests or Compose smoke does not silently promote a complete acceptance ID to `PASS`.

## Supplying measured results

Create a separate JSON input file and pass it with `ACCEPTANCE_RESULTS`:

```bash
make acceptance-report ACCEPTANCE_RESULTS=artifacts/acceptance-input.json
make acceptance-validate
```

The input has exactly two top-level fields, `results` and `gates`. `results` contains exactly one record for each of the 77 frozen IDs. A record has `id`, `status`, `profile`, `tested_sha`, `command` and `evidence`; `blocker` and `residual_risk` are optional. `profile` must be one of the profiles declared for that ID in the registry. `tested_sha` must match the report's current Git HEAD. `evidence` is a non-empty list for `PASS`; each entry contains a repository-relative `path` and its actual lowercase SHA-256. A PASS also needs a criterion-specific JSON manifest with schema `creditshield-criterion-evidence-v1`, the same ID/profile/SHA, the registry SHA, the exact frozen registry command, `result=PASS`, `coverage=FULL_CRITERION`, a non-empty `checks` list and `verified_by`. The PASS command must equal the command frozen in the registry. This prevents a generic test log or one evidence file from being reused as proof for every criterion. Paths outside the repository, missing files, hash mismatches, duplicate/missing IDs and unknown fields are rejected. A `PASS` on a dirty working tree is rejected. A `BLOCKED` result must identify its owner, unavailable resource and exact unblock condition.

Example result record shape (the placeholder SHA and paths below are illustrative and must be replaced with a real run and evidence file):

```json
{
  "id": "R02",
  "status": "PASS",
  "profile": "LOCAL_OPS",
  "tested_sha": "0123456789abcdef0123456789abcdef01234567",
  "command": "make test-postgres",
  "evidence": [
    {
      "path": "artifacts/evidence/R02-full-criterion.json",
      "sha256": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    }
  ],
  "residual_risk": "No bank-specific integration profile was tested."
}
```

The referenced JSON evidence manifest for that example follows this shape. It must describe the full normative criterion, not merely a focused unit-test subset:

```json
{
  "schema": "creditshield-criterion-evidence-v1",
  "criterion_id": "R02",
  "profile": "LOCAL_OPS",
  "tested_sha": "0123456789abcdef0123456789abcdef01234567",
  "registry_sha256": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
  "command": "make acceptance ID=R02 PROFILE=LOCAL_OPS",
  "result": "PASS",
  "coverage": "FULL_CRITERION",
  "checks": ["idempotent replay", "changed-payload conflict", "concurrent reservation"],
  "verified_by": "independent-qa-run"
}
```

The focused command stores the full pytest output under `artifacts/acceptance/` and hashes that log into the per-run report. The global report inventories each focused JSON report and the associated log SHA, bound to the exact same Git SHA. A successful focused run records `PARTIAL`, never `PASS`, because its regression tests cover only part of the normative scenario. A run in which no test passed (for example, because every PostgreSQL test was skipped without a database profile) records `NOT_TESTED` while retaining the hashed diagnostic log. IDs without a focused local suite stay `NOT_TESTED` without a run log. The report inventory remains separate from full end-to-end acceptance.

`gates` records separately bind cross-cutting and external evidence. Each required gate has `{ "status": "PASS", "evidence": [...] }`, where evidence uses the same path/hash form. The engineering gates are `gmsc_training_verified`, `contributions_verified`, `http_path_verified`, `postgres_tenant_verified`, `lab_restore_verified`, `qwen_gguf_verified` and `qwen_memory_verified`. Pilot gates are `bank_profile_approved`, `reason_catalog_approved`, `local_validation_verified` and `bank_joint_acceptance_verified`. Production gates are `production_trust_roots_verified`, `target_restore_verified`, `legal_review_verified`, `external_owner_signoffs_verified` and `target_capacity_verified`.

`commercial_metering_enabled` defaults to false. With it disabled, an unsigned commercial tariff does not block a FACTS_ONLY pilot. When it is true, `metering_policy_approved` must also have PASS evidence. Target restore and target trust roots are separate from local laboratory evidence.

`make handoff-check` performs the separate read-only `SUP-012` repository handoff check. It requires the exact author/committer identity, branch/upstream/origin, clean working tree, absence of prohibited assets/secrets, one open PR on the exact HEAD SHA and completed successful CI checks for that SHA. Missing `gh` authentication/permission/PR/CI is reported as `BLOCKED`; a dirty tree is `FAIL`. The command never stages, commits, pushes or writes to GitHub.

## Readiness interpretation

`ENGINEERING_READY` requires every baseline acceptance ID, `SUP-001` through `SUP-010`, `SUP-012`, and all engineering evidence gates. In particular, a real signed Qwen GGUF and its measured memory result are required; a template fallback is not a Qwen pass. `PILOT_READY` has its own bank profile, reason catalog, local validation and joint-acceptance gates; it does not require commercial metering when metering is explicitly disabled. `PRODUCTION_READY` additionally requires production trust roots, target restore, legal review, external owner sign-offs and measured target capacity, as well as engineering and pilot readiness.

The generator is deliberately fail-closed. It does not interpret a focused regression run as a complete acceptance result or invent an external approval. Full result inputs must be supplied with evidence paths and SHA values, and the generator verifies identity, completeness, hash consistency and gate logic. The resulting JSON is a CI artifact tied to the exact tested SHA and must not be committed to change that SHA.
