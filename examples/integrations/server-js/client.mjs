/** Built-in-fetch client for the synthetic CreditShield v1 workflow. */

import { randomUUID } from "node:crypto";

export const SYNTHETIC_FEATURES = Object.freeze({
  RevolvingUtilizationOfUnsecuredLines: 0.94,
  age: 34,
  "NumberOfTime30-59DaysPastDueNotWorse": 3,
  DebtRatio: 0.72,
  MonthlyIncome: 85000,
  NumberOfOpenCreditLinesAndLoans: 7,
  NumberOfTimes90DaysLate: 1,
  NumberRealEstateLoansOrLines: 1,
  "NumberOfTime60-89DaysPastDueNotWorse": 2,
  NumberOfDependents: 2,
});

export const SYNTHETIC_DATA_HASH =
  "b27f2aa44f77421d8152d35493d4f906f7da90704beb1b00cfc0ea737b12b383";

export class CreditShieldClient {
  constructor({ baseUrl, serviceToken, timeoutMs = 10000 }) {
    const parsed = new URL(baseUrl);
    if (
      !["http:", "https:"].includes(parsed.protocol) ||
      !parsed.hostname ||
      parsed.username ||
      parsed.password ||
      parsed.search ||
      parsed.hash
    ) {
      throw new TypeError("baseUrl must be an HTTP(S) origin with an optional path prefix");
    }
    if (!serviceToken || !Number.isFinite(timeoutMs) || timeoutMs <= 0) {
      throw new TypeError("serviceToken and a positive timeoutMs are required");
    }
    this.baseUrl = parsed.toString().replace(/\/$/, "");
    this.serviceToken = serviceToken;
    this.timeoutMs = timeoutMs;
  }

  async request(method, path, { body, idempotencyKey, contextId } = {}) {
    if (!path.startsWith("/") || path.split("/").includes("..")) {
      throw new TypeError("API path must be absolute and contain no traversal segments");
    }
    const headers = {
      Authorization: `Bearer ${this.serviceToken}`,
      Accept: "application/json",
    };
    const options = {
      method,
      headers,
      redirect: "error",
      signal: AbortSignal.timeout(this.timeoutMs),
    };
    if (body !== undefined) {
      headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }
    if (idempotencyKey) headers["Idempotency-Key"] = idempotencyKey;
    if (contextId) headers["Decision-Context-Id"] = contextId;

    const response = await fetch(`${this.baseUrl}${path}`, options);
    const text = await response.text();
    let responseBody = null;
    if (text) {
      try {
        responseBody = JSON.parse(text);
      } catch {
        responseBody = { parse_error: true };
      }
    }
    return {
      status: response.status,
      body: responseBody,
      requestId: response.headers.get("X-Request-ID"),
    };
  }

  registerSyntheticDeclinedContext({ subjectRef, subjectBindingRef, idempotencyKey }) {
    return this.request("POST", "/v1/decision-contexts", {
      idempotencyKey,
      body: {
        schema_version: "decision-context.v1",
        data_hash: SYNTHETIC_DATA_HASH,
        subject_ref: subjectRef,
        subject_binding_ref: subjectBindingRef,
        product_code: "SYNTHETIC_CASH_LOAN",
        profile_version: "synthetic-demo-v1",
        target_operation: "REGISTER_DECISION",
        trusted_metadata: {
          decision_outcome: "DECLINED",
          external_decision_id: "synthetic-bank-decision-001",
          decision_at: "2026-01-15T10:00:00Z",
          source_system: "synthetic-bank-core",
          official_reason_refs: [],
          additional_amounts: [],
        },
      },
    });
  }

  createSyntheticDecision({ contextId, idempotencyKey }) {
    return this.request("POST", "/v1/decisions", {
      body: SYNTHETIC_FEATURES,
      idempotencyKey,
      contextId,
    });
  }

  enqueueExplanation({ decisionId, idempotencyKey }) {
    return this.request("POST", `/v1/decisions/${decisionId}/explanations`, {
      idempotencyKey,
    });
  }
}

async function runDemo() {
  const serviceToken = process.env.CREDITSHIELD_SERVICE_TOKEN;
  if (!serviceToken) {
    throw new Error("Set CREDITSHIELD_SERVICE_TOKEN to a disposable local test credential.");
  }
  const client = new CreditShieldClient({
    baseUrl: process.env.CREDITSHIELD_BASE_URL ?? "http://127.0.0.1:8000",
    serviceToken,
  });
  const context = await client.registerSyntheticDeclinedContext({
    subjectRef: process.env.CREDITSHIELD_SUBJECT_REF ?? "synthetic-subject-001",
    subjectBindingRef:
      process.env.CREDITSHIELD_SUBJECT_BINDING_REF ?? "synthetic-subject-binding-001",
    idempotencyKey: `synthetic-context-${randomUUID()}`,
  });
  if (context.status !== 201 || typeof context.body?.id !== "string") {
    throw new Error(`Synthetic context registration returned HTTP ${context.status}.`);
  }
  const decision = await client.createSyntheticDecision({
    contextId: context.body.id,
    idempotencyKey: `synthetic-decision-${randomUUID()}`,
  });
  if (decision.status !== 201 || typeof decision.body?.id !== "string") {
    throw new Error(`Synthetic decision registration returned HTTP ${decision.status}.`);
  }
  const queued = await client.enqueueExplanation({
    decisionId: decision.body.id,
    idempotencyKey: `synthetic-explanation-${randomUUID()}`,
  });
  console.log(`Context HTTP ${context.status}; decision HTTP ${decision.status}.`);
  console.log(`Explanation enqueue HTTP ${queued.status}:`, queued.body);
  console.log("HTTP acceptance does not mean a model ran; the local worker is in standby.");
  if (queued.status !== 202) process.exitCode = 1;
}

if (import.meta.url === `file://${process.argv[1]}`) {
  runDemo().catch((error) => {
    console.error(error instanceof Error ? error.message : "CreditShield request failed.");
    process.exitCode = 1;
  });
}
