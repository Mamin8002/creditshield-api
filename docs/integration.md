# CreditShield — server-to-server integration guide

This guide is for a bank/MFO backend developer integrating with the CreditShield v1 contract. It does not describe a borrower-facing UI.

> **Runtime status:** the local explanation path is active end to end. A bank-provided DECLINED decision with complete revision-bound evidence can be processed by the deterministic Core worker and returned by authenticated GET as VERIFIED/FACTS_ONLY after current-policy filtering. Missing provenance returns neutral LIMITED. The worker does not need Qwen/GGUF for this base path. Other operations remain partial: no delivery-token issuer, no dialog provisioning or generated question answer, unsupported scenarios, review callbacks 503 pending bank authority, and no configured external outbox sink. Examples remain synthetic; don't use real borrower data or production credentials before acceptance and owner approvals.

## 1. Prepare a local client

Use a disposable local environment and a bank profile explicitly marked synthetic. Do not copy real credentials into a shell history or the repository.

```bash
export CREDITSHIELD_BASE_URL="http://127.0.0.1:8000"
export CREDITSHIELD_SERVICE_TOKEN="<local-only-service-token>"
```

Every mutation uses a unique, opaque `Idempotency-Key`. On timeout or a lost response, retry the same operation with the same key and identical body. Never generate a new key just because the response was not received.

## 2. Register trusted context and the decision

The context body has pseudonymous subject references, profile version, trusted bank metadata, target operation and the hash of the bound feature payload. The `data_hash` in the checked-in sample is calculated over the exact synthetic feature fixture using the canonicalization contract in [`api-contract.md`](api-contract.md#канонизация-и-hash-separation). Replace neither the body nor its hash independently.

```bash
curl --fail-with-body --include \
  --request POST "$CREDITSHIELD_BASE_URL/v1/decision-contexts" \
  --header "Authorization: Bearer $CREDITSHIELD_SERVICE_TOKEN" \
  --header "Content-Type: application/json" \
  --header "Idempotency-Key: demo-context-register-0001" \
  --data-binary @contracts/examples/decision-context-request.json
```

The successful response has `id` and `context_version`. Use this context ID only for the same organization, integration, subject, product/profile and bound data. The example context itself is immutable.

```bash
export CREDITSHIELD_CONTEXT_ID="<context-id-from-response>"

curl --fail-with-body --include \
  --request POST "$CREDITSHIELD_BASE_URL/v1/decisions" \
  --header "Authorization: Bearer $CREDITSHIELD_SERVICE_TOKEN" \
  --header "Content-Type: application/json" \
  --header "Idempotency-Key: demo-decision-register-0001" \
  --header "Decision-Context-Id: $CREDITSHIELD_CONTEXT_ID" \
  --data-binary @contracts/examples/decision-features.json
```

The `201` response contains `decision_id`, `revision_id`, `revision_version=1`, `data_hash` and server `received_at`. The response `Location` is the canonical URI of the created decision. `received_at` is not a substitute for missing bank `decision_at`.

## 3. Queue and poll an explanation

```bash
export CREDITSHIELD_DECISION_ID="<decision-id-from-response>"

curl --fail-with-body --include \
  --request POST "$CREDITSHIELD_BASE_URL/v1/decisions/$CREDITSHIELD_DECISION_ID/explanations" \
  --header "Authorization: Bearer $CREDITSHIELD_SERVICE_TOKEN" \
  --header "Idempotency-Key: demo-explanation-create-0001"
```

The `202` response returns an explanation ID and `Location`. Poll the supplied resource with GET. Polling is read-only and never creates a usage unit.

```bash
export CREDITSHIELD_EXPLANATION_ID="<explanation-id-from-response>"

curl --fail-with-body --include \
  "$CREDITSHIELD_BASE_URL/v1/explanations/$CREDITSHIELD_EXPLANATION_ID" \
  --header "Authorization: Bearer $CREDITSHIELD_SERVICE_TOKEN"
```

The `200` response is exactly one status branch (`QUEUED`, `RUNNING`, `SUPERSEDED`, `FAILED`, `COMPLETED` or `LIMITED`). The worker consumes the job and stores a typed projection bound to the exact decision/revision/version/snapshot hash. GET revalidates the stored envelope and applies the current disclosure policy on every read. Complete approved bank evidence can yield VERIFIED/FACTS_ONLY; old or incomplete evidence, unknown catalog items or revoked permissions yield a neutral LIMITED response. Never infer a hidden bank reason from `UNAVAILABLE` or from a risk-model estimate.

## 4. Correct a decision without overwriting history

Prepare a new `REVISE_DECISION` context whose `data_hash` matches the entire revision body (`previous_revision_id`, `expected_version`, `reason_code`, `features`). The context must bind to the same bank, subject and decision. Then:

```bash
export CREDITSHIELD_REVISION_CONTEXT_ID="<revision-context-id>"

curl --fail-with-body --include \
  --request POST "$CREDITSHIELD_BASE_URL/v1/decisions/$CREDITSHIELD_DECISION_ID/revisions" \
  --header "Authorization: Bearer $CREDITSHIELD_SERVICE_TOKEN" \
  --header "Content-Type: application/json" \
  --header "Idempotency-Key: demo-revision-0001" \
  --header "Decision-Context-Id: $CREDITSHIELD_REVISION_CONTEXT_ID" \
  --data-binary @contracts/examples/decision-revision-request.json
```

Expected version is optimistic concurrency control. One concurrent correction can win; another request based on the stale version receives `409`. The old snapshot remains immutable and its explanation becomes `SUPERSEDED` for current reads.

## 5. Confirm client display, not merely HTTP delivery

Only when the trusted GET response contains a `delivery` envelope may the bank use that opaque token to confirm its own `CLIENT_DISPLAYED` event. The current runtime does not issue such envelopes/tokens yet, so the receipt endpoint can accept only tokens issued and persisted by a separate approved provisioning path. Never expose the token to the borrower, chat history, browser logs, caches, telemetry or general application logs. A receipt is not a bank review state and not proof that the bank started considering an appeal. Metering remains disabled.

```bash
curl --fail-with-body --include \
  --request POST "$CREDITSHIELD_BASE_URL/v1/explanations/$CREDITSHIELD_EXPLANATION_ID/delivery-receipts" \
  --header "Authorization: Bearer $CREDITSHIELD_SERVICE_TOKEN" \
  --header "Content-Type: application/json" \
  --header "Idempotency-Key: demo-receipt-0001" \
  --data-binary @contracts/examples/delivery-receipt-request.json
```

The file is synthetic and its token is not a credential. For a real flow, construct the receipt from the envelope received by the bank server. A new accepted receipt returns `201`; an exact business duplicate returns `200` with the previous `receipt_id`. Observe the audit v6 priority for an occupied transport key conflict before `delivery_id` deduplication. Never treat a GET as a delivery receipt.

The question endpoint currently appends a question only to an existing active dialog and returns `answer_status=UNAVAILABLE`, `answer=null`, `intent_source=template`. No assistant response is generated. Do not report the template path as a successful Qwen invocation. The review callback endpoint returns 503 until the bank confirms the callback identity, event ordering and allowed transition matrix.

Creating a review in `CREATED` also inserts an internal `review.created` event into PostgreSQL outbox in the same transaction as the review and its initial review event. The event uses schema version `creditshield.review-created.v1`; its payload contains only the review, decision and revision IDs plus the `CREATED` state. The API returns the review resource and does not expose outbox contents. The worker currently consumes explanation jobs; the outbox dispatcher is not wired to that process and no sink is configured, so no external callback/event delivery is claimed.

## 6. Request IDs, machine errors and retries

Every response carries server-generated `X-Request-ID`; the error envelope repeats it in `trace_id`. The client must not supply or control this identifier. Use `code` and HTTP status for programmatic handling, never parse `detail`.

For `429` and `503`, honor `Retry-After`. A safe retry after timeout or a transient `500` uses the exact same `Idempotency-Key` and body. A `409` requires inspecting the conflict and must not be blindly retried with a new key. A `404` does not prove that a foreign object exists.

## 7. Contract validation for a consumer

Validate your generated client against [`contracts/openapi.json`](../contracts/openapi.json) and the JSON examples in [`contracts/examples/`](../contracts/examples/). The ten-feature object has exactly ten required source field names. Trusted context, subject binding, product/profile metadata and official reason references must not be added to that feature vector. Do not use any sample model factor as an actual CreditShield prediction.

The event schemas under [`contracts/events/`](../contracts/events/) are separate from HTTP payloads. An `explanation.ready` consumer re-fetches the current explanation and checks currentness; a `usage.recorded` consumer deduplicates by `event_id`. No event contains a projection, borrower feature vector, chat body or delivery token.
