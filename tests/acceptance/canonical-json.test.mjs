import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import {
  canonicalJsonBytes,
  canonicalJsonText,
  canonicalSha256,
  canonicalizeJson,
  decisionDataHash,
  operationFingerprint,
  parseJsonPreservingNumbers,
} from "../../examples/integrations/server-js/canonical-json.mjs";

const contract = JSON.parse(await readFile(new URL("../../contracts/canonicalization-v1.json", import.meta.url), "utf8"));

test("all published canonicalization vectors match exact UTF-8 bytes and SHA-256", () => {
  assert.equal(contract.contract, "creditshield.canonical-json.v1");
  for (const vector of contract.vectors) {
    const inputs = vector.raw_number_lexemes ?? vector.raw_json_examples;
    assert.ok(inputs?.length, vector.name);
    for (const raw of inputs) {
      const bytes = canonicalJsonBytes(parseJsonPreservingNumbers(raw));
      assert.equal(bytes.toString("utf8"), vector.canonical_utf8, vector.name);
      assert.equal(bytes.toString("hex"), vector.canonical_bytes_hex, vector.name);
      assert.equal(createHash("sha256").update(bytes).digest("hex"), vector.sha256, vector.name);
    }
  }
});

test("rejects every published invalid input", () => {
  for (const { raw_json: raw } of contract.rejected_inputs) {
    assert.throws(() => parseJsonPreservingNumbers(raw));
  }
});

test("preserves numeric precision and canonicalizes decimals without Number conversion", () => {
  assert.equal(canonicalizeJson("9007199254740993"), "9007199254740993");
  assert.equal(canonicalizeJson("-9007199254740993.000"), "-9007199254740993");
  for (const [raw, expected] of [
    ["0.940", "0.94"], ["9.4e-1", "0.94"], ["100.000", "100"],
    ["1.2300e2", "123"], ["1.2300e-2", "0.0123"],
    ["-12.5000", "-12.5"], ["0.00000100", "0.000001"],
    ["1e1000", `1${"0".repeat(1000)}`], ["1e-1000", `0.${"0".repeat(999)}1`],
    ["-0.000e+12", "0"],
  ]) assert.equal(canonicalizeJson(raw), expected, raw);
});

test("rejects duplicate keys at every depth, including escaped-equivalent names", () => {
  for (const raw of [
    '{"a":1,"a":2}', '{"x":{"a":1,"a":2}}',
    '{"a":1,"\\u0061":2}', '{"x":[{"\\u0061":1,"a":2}]}',
  ]) assert.throws(() => parseJsonPreservingNumbers(raw), /duplicate/);
});

test("rejects malformed JSON, BOM, invalid UTF-8, non-finite values and invalid Unicode", () => {
  for (const raw of [
    "\ufeff{}", "{", "[1,]", "01", "1.", "+1", "NaN", "Infinity", "-Infinity",
    '"\\ud800"', '"\\udfff"', '{"\\ud800":1}', '"\\ud800x"',
  ]) assert.throws(() => parseJsonPreservingNumbers(raw), undefined, raw);
  assert.throws(() => parseJsonPreservingNumbers(Buffer.from([0xc3, 0x28])), /UTF-8/);
  assert.throws(() => parseJsonPreservingNumbers(Buffer.from([0xef, 0xbb, 0xbf, 0x7b, 0x7d])), /BOM/);
  assert.throws(() => parseJsonPreservingNumbers('"\ud800"'), /surrogate/);
  assert.equal(canonicalizeJson('"\\ud83d\\ude00"'), '"😀"');
});

test("enforces numeric lexeme and exponent bounds", () => {
  const atLimit = `1${"0".repeat(127)}`;
  assert.equal(canonicalizeJson(atLimit), atLimit);
  assert.throws(() => parseJsonPreservingNumbers(`1${"0".repeat(128)}`), /lexeme/);
  assert.equal(canonicalizeJson("1e1000").length, 1001);
  assert.equal(canonicalizeJson("1e-1000").length, 1002);
  assert.throws(() => parseJsonPreservingNumbers("1e1001"), /exponent/);
  assert.throws(() => parseJsonPreservingNumbers("1e-1001"), /exponent/);
});

test("sorts keys by Unicode code point and preserves normalization, null, missing and array order", () => {
  assert.equal(canonicalizeJson('{"𐀀":2,"\ue000":1}'), '{"\ue000":1,"𐀀":2}');
  assert.equal(canonicalizeJson('{"é":1,"é":2}'), '{"é":1,"é":2}');
  assert.notEqual(canonicalSha256(parseJsonPreservingNumbers('{"value":null}')), canonicalSha256(parseJsonPreservingNumbers("{}")));
  assert.notEqual(canonicalSha256(parseJsonPreservingNumbers('["a","b"]')), canonicalSha256(parseJsonPreservingNumbers('["b","a"]')));
  assert.equal(canonicalJsonText(parseJsonPreservingNumbers('"\\u0001\\n\\t"')), '"\\u0001\\u000a\\u0009"');
  assert.equal(canonicalJsonBytes(parseJsonPreservingNumbers("{}" )).toString("hex"), "7b7d");
});

test("decision and operation hashes use the normative envelopes", () => {
  const body = parseJsonPreservingNumbers('{"age":34,"utilization":0.940}');
  assert.equal(decisionDataHash({ schemaVersion: "creditshield.decision-features.v1", operation: "REGISTER_DECISION", body }),
    canonicalSha256(["bind-v1", "creditshield.decision-features.v1", "REGISTER_DECISION", body]));
  const params = {
    operationId: "askExplanationQuestion", target: "explanation-01",
    body: parseJsonPreservingNumbers('{"question":"Why?","dialog_id":"dialog-01"}'),
    contextRef: ["context-01", 4], subject: "subject-01", profileVersion: "profile-v7",
    expectedDialogVersion: 6, semanticParams: parseJsonPreservingNumbers('{"locale":"ru-RU"}'),
  };
  assert.equal(operationFingerprint(params), canonicalSha256([
    "op-v1", "creditshield.rest.v1", "askExplanationQuestion", "explanation-01", params.body,
    ["context-01", parseJsonPreservingNumbers("4")], "subject-01", "profile-v7",
    parseJsonPreservingNumbers("6"), params.semanticParams,
  ]));
  assert.throws(() => decisionDataHash({ schemaVersion: "x", operation: "OTHER", body }));
});

test("the server-js synthetic feature snapshot reproduces its published data_hash", () => {
  const rawFeatures = '{"RevolvingUtilizationOfUnsecuredLines":0.94,"age":34,' +
    '"NumberOfTime30-59DaysPastDueNotWorse":3,"DebtRatio":0.72,"MonthlyIncome":85000,' +
    '"NumberOfOpenCreditLinesAndLoans":7,"NumberOfTimes90DaysLate":1,' +
    '"NumberRealEstateLoansOrLines":1,"NumberOfTime60-89DaysPastDueNotWorse":2,"NumberOfDependents":2}';
  const digest = decisionDataHash({
    schemaVersion: "creditshield.decision-features.v1",
    operation: "REGISTER_DECISION",
    body: parseJsonPreservingNumbers(rawFeatures),
  });
  assert.equal(digest, "b27f2aa44f77421d8152d35493d4f906f7da90704beb1b00cfc0ea737b12b383");
});
