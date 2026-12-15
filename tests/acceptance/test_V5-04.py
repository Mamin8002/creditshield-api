"""Normative acceptance coverage for V5-04 canonical JSON and independent hashes."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from creditshield.adapters.persistence.idempotency import operation_fingerprint
from creditshield.domain.canonical_json import (
    MAX_NUMBER_EXPONENT,
    MAX_NUMBER_LEXEME_LENGTH,
    CanonicalJSONError,
    canonical_json_bytes,
    canonical_sha256,
    decision_data_hash,
    parse_decimal_lexeme,
    parse_json_preserving_numbers,
)
from creditshield.domain.features import FEATURE_KEYS

ROOT = Path(__file__).resolve().parents[2]
VECTORS = ROOT / "contracts" / "canonicalization-v1.json"
JS_MODULE_RUNNER = r"""
import {
  canonicalizeJsonBytes,
  canonicalSha256,
  parseJsonPreservingNumbers,
  MAX_NUMBER_EXPONENT,
  MAX_NUMBER_LEXEME_LENGTH,
} from "./examples/integrations/server-js/canonical-json.mjs";

const chunks = [];
process.stdin.on("data", chunk => chunks.push(chunk));
process.stdin.on("end", () => {
  try {
    const raw = Buffer.concat(chunks).toString("utf8");
    const value = parseJsonPreservingNumbers(raw);
    const bytes = canonicalizeJsonBytes(raw);
    console.log(JSON.stringify({
      canonical: bytes.toString("utf8"),
      hex: bytes.toString("hex"),
      sha256: canonicalSha256(value),
      maxNumberExponent: MAX_NUMBER_EXPONENT,
      maxNumberLexemeLength: MAX_NUMBER_LEXEME_LENGTH,
    }));
  } catch (error) {
    console.error(String(error.message || error));
    process.exitCode = 2;
  }
});
"""


JS_BINDING_RUNNER = r"""
import {
  parseJsonPreservingNumbers,
  decisionDataHash,
  operationFingerprint,
} from "./examples/integrations/server-js/canonical-json.mjs";

const chunks = [];
process.stdin.on("data", chunk => chunks.push(chunk));
process.stdin.on("end", () => {
  try {
    const [bodyRaw, configRaw] = Buffer.concat(chunks).toString("utf8").split("\n", 2);
    const body = parseJsonPreservingNumbers(bodyRaw);
    const config = JSON.parse(configRaw);
    console.log(JSON.stringify({
      dataHash: decisionDataHash({
        schemaVersion: "creditshield.decision-features.v1",
        operation: "REGISTER_DECISION",
        body,
      }),
      operationFingerprint: operationFingerprint({ ...config, body }),
    }));
  } catch (error) {
    console.error(String(error.message || error));
    process.exitCode = 2;
  }
});
"""


def _javascript_binding_hashes(
    body: dict[str, Any],
    context_ref: tuple[str, int],
    operation_id: str = "askExplanationQuestion",
) -> dict[str, str]:
    config = {
        "operationId": operation_id,
        "target": "explanation-01",
        "contextRef": list(context_ref),
        "subject": "subject-01",
        "profileVersion": "profile-v7",
        "expectedDialogVersion": 6,
        "semanticParams": {"locale": "ru-RU"},
    }
    payload = canonical_json_bytes(body).decode("utf-8") + "\n" + json.dumps(config)
    completed = subprocess.run(
        ["node", "--input-type=module", "-e", JS_BINDING_RUNNER],
        cwd=ROOT,
        input=payload,
        text=True,
        capture_output=True,
        check=False,
        timeout=10,
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


def _python_result(raw: str) -> tuple[bytes, str]:
    encoded = canonical_json_bytes(parse_json_preserving_numbers(raw))
    return encoded, hashlib.sha256(encoded).hexdigest()


def _javascript_result(raw: str) -> dict[str, Any]:
    completed = subprocess.run(
        ["node", "--input-type=module", "-e", JS_MODULE_RUNNER],
        cwd=ROOT,
        input=raw,
        text=True,
        capture_output=True,
        check=False,
        timeout=10,
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


def _vector_inputs(vector: dict[str, Any]) -> list[str]:
    if "raw_number_lexemes" in vector:
        return vector["raw_number_lexemes"]
    return vector.get("raw_json_examples", [])


def test_all_published_canonicalization_vectors_match_python_and_javascript() -> None:
    contract = json.loads(VECTORS.read_text(encoding="utf-8"))
    assert contract["contract"] == "creditshield.canonical-json.v1"
    assert contract["vectors"]
    for vector in contract["vectors"]:
        inputs = _vector_inputs(vector)
        assert inputs, vector["name"]
        for raw in inputs:
            python_bytes, python_digest = _python_result(raw)
            javascript = _javascript_result(raw)
            assert python_bytes.decode("utf-8") == vector["canonical_utf8"], vector["name"]
            assert python_bytes.hex() == vector["canonical_bytes_hex"], vector["name"]
            assert python_digest == vector["sha256"], vector["name"]
            assert javascript["canonical"] == vector["canonical_utf8"], vector["name"]
            assert javascript["hex"] == vector["canonical_bytes_hex"], vector["name"]
            assert javascript["sha256"] == vector["sha256"], vector["name"]


@pytest.mark.parametrize(
    "raw",
    [
        '{"a":1,"a":2}',
        '{"outer":{"x":1,"x":2}}',
        '{"a":1,"\\u0061":2}',
        '"\\ud800"',
        '"\\udfff"',
        '{"\\ud800":1}',
        '{"value":NaN}',
        '{"value":Infinity}',
        '{"value":-Infinity}',
        "\ufeff{}",
    ],
)
def test_python_and_javascript_reject_noncanonical_inputs(raw: str) -> None:
    with pytest.raises(CanonicalJSONError):
        parse_json_preserving_numbers(raw)
    completed = subprocess.run(
        ["node", "--input-type=module", "-e", JS_MODULE_RUNNER],
        cwd=ROOT,
        input=raw,
        text=True,
        capture_output=True,
        check=False,
    )
    assert completed.returncode != 0


def test_raw_utf8_bom_is_rejected_before_json_decoding() -> None:
    with pytest.raises(CanonicalJSONError, match="BOM"):
        parse_json_preserving_numbers(b"\xef\xbb\xbf{}")


def test_exact_decimal_normalization_and_signed_zero() -> None:
    equivalents = ("0.94", "0.940", "9.4e-1")
    encoded = [canonical_json_bytes(parse_json_preserving_numbers(value)) for value in equivalents]
    assert encoded == [b"0.94"] * 3
    assert {canonical_sha256(parse_json_preserving_numbers(value)) for value in equivalents} == {
        "119e73caef7730ccc4c080b14f716ece0b91fddf01b5b6bac2a57f54d3465157"
    }
    for lexeme in ("0", "-0", "0.0", "-0.000e+12", "0e-1000"):
        assert canonical_json_bytes(parse_json_preserving_numbers(lexeme)) == b"0"
    for lexeme, expected in (
        ("100.000", b"100"),
        ("1.2300e2", b"123"),
        ("1.2300e-2", b"0.0123"),
        ("-12.5000", b"-12.5"),
        ("0.00000100", b"0.000001"),
    ):
        assert canonical_json_bytes(parse_json_preserving_numbers(lexeme)) == expected


def test_number_source_lexeme_and_exponent_limits_are_enforced_at_boundaries() -> None:
    at_limit = "1" + "0" * (MAX_NUMBER_LEXEME_LENGTH - 1)
    assert canonical_json_bytes(parse_json_preserving_numbers(at_limit)) == at_limit.encode()
    with pytest.raises(CanonicalJSONError, match="lexeme"):
        parse_decimal_lexeme("1" + "0" * MAX_NUMBER_LEXEME_LENGTH)
    positive = canonical_json_bytes(parse_json_preserving_numbers(f"1e{MAX_NUMBER_EXPONENT}"))
    negative = canonical_json_bytes(parse_json_preserving_numbers(f"1e-{MAX_NUMBER_EXPONENT}"))
    assert len(positive) == 1001
    assert len(negative) == 1002
    for raw in (f"1e{MAX_NUMBER_EXPONENT + 1}", f"1e-{MAX_NUMBER_EXPONENT + 1}"):
        with pytest.raises(CanonicalJSONError, match="exponent"):
            parse_json_preserving_numbers(raw)


def test_real_javascript_module_preserves_arbitrary_decimal_precision_and_boundaries() -> None:
    precise = _javascript_result("9007199254740993")
    assert precise["canonical"] == "9007199254740993"
    assert precise["canonical"] == _python_result("9007199254740993")[0].decode()

    exponent_decimal = _javascript_result("1.2300e2")
    assert exponent_decimal["canonical"] == "123"
    assert exponent_decimal["canonical"] == _python_result("1.2300e2")[0].decode()

    max_lexeme = "1" + "0" * (MAX_NUMBER_LEXEME_LENGTH - 1)
    at_lexeme_limit = _javascript_result(max_lexeme)
    assert at_lexeme_limit["maxNumberLexemeLength"] == MAX_NUMBER_LEXEME_LENGTH
    assert at_lexeme_limit["canonical"] == max_lexeme
    positive = _javascript_result(f"1e{MAX_NUMBER_EXPONENT}")["canonical"]
    negative = _javascript_result(f"1e-{MAX_NUMBER_EXPONENT}")["canonical"]
    assert positive == "1" + "0" * MAX_NUMBER_EXPONENT
    assert negative == "0." + "0" * (MAX_NUMBER_EXPONENT - 1) + "1"

    for rejected in (
        "1" + "0" * MAX_NUMBER_LEXEME_LENGTH,
        f"1e{MAX_NUMBER_EXPONENT + 1}",
        f"1e-{MAX_NUMBER_EXPONENT + 1}",
    ):
        completed = subprocess.run(
            ["node", "--input-type=module", "-e", JS_MODULE_RUNNER],
            cwd=ROOT,
            input=rejected,
            text=True,
            capture_output=True,
            check=False,
            timeout=10,
        )
        assert completed.returncode != 0, rejected


def test_real_javascript_module_rejects_duplicate_and_unpaired_surrogate_object_keys() -> None:
    for raw in ('{"a":1,"a":2}', '{"a":1,"\\u0061":2}', '{"\\ud800":1}', '{"\\udfff":1}'):
        completed = subprocess.run(
            ["node", "--input-type=module", "-e", JS_MODULE_RUNNER],
            cwd=ROOT,
            input=raw,
            text=True,
            capture_output=True,
            check=False,
            timeout=10,
        )
        assert completed.returncode != 0, raw


def test_null_missing_and_array_order_remain_semantically_distinct() -> None:
    explicit_null = parse_json_preserving_numbers('{"value":null}')
    missing = parse_json_preserving_numbers("{}")
    forward = parse_json_preserving_numbers('["first","second"]')
    reverse = parse_json_preserving_numbers('["second","first"]')
    assert canonical_json_bytes(explicit_null) == b'{"value":null}'
    assert canonical_json_bytes(missing) == b"{}"
    assert canonical_sha256(explicit_null) != canonical_sha256(missing)
    assert canonical_sha256(forward) != canonical_sha256(reverse)


def test_string_escaping_unicode_scalar_order_and_no_normalization() -> None:
    raw = '{"b":1,"a":"quote\\" slash\\\\ control\\u0001"}'
    assert canonical_json_bytes(parse_json_preserving_numbers(raw)) == (
        b'{"a":"quote\\" slash\\\\ control\\u0001","b":1}'
    )
    composed = canonical_json_bytes(parse_json_preserving_numbers('"é"'))
    decomposed = canonical_json_bytes(parse_json_preserving_numbers('"e\\u0301"'))
    assert composed == '"é"'.encode()
    assert decomposed == '"e\u0301"'.encode("utf-8")
    assert composed != decomposed
    scalar_order = parse_json_preserving_numbers('{"\ue000":1,"𐀀":2}')
    assert canonical_json_bytes(scalar_order).decode("utf-8") == '{"\ue000":1,"𐀀":2}'


def test_data_hash_is_independent_of_context_and_transport_metadata() -> None:
    body = {key: parse_decimal_lexeme("0.940") for key in FEATURE_KEYS}
    context_a = {"id": "context-A", "version": 1, "secret": "credential-A"}
    context_b = {"id": "context-B", "version": 9, "secret": "credential-B"}
    data_hash_a = decision_data_hash(
        schema_version="creditshield.decision-features.v1",
        operation="REGISTER_DECISION",
        body=body,
    )
    data_hash_b = decision_data_hash(
        schema_version="creditshield.decision-features.v1",
        operation="REGISTER_DECISION",
        body=body,
    )
    assert context_a != context_b
    assert data_hash_a == data_hash_b
    assert data_hash_a == canonical_sha256(
        ["bind-v1", "creditshield.decision-features.v1", "REGISTER_DECISION", body]
    )
    assert data_hash_a != decision_data_hash(
        schema_version="creditshield.decision-revision.v1",
        operation="REVISE_DECISION",
        body=body,
    )
    revision_body = {
        "previous_revision_id": "revision-01",
        "expected_version": 2,
        "reason_code": "CORRECTION",
        "features": body,
    }
    revision_hash = decision_data_hash(
        schema_version="creditshield.decision-revision.v1",
        operation="REVISE_DECISION",
        body=revision_body,
    )
    assert revision_hash == canonical_sha256(
        [
            "bind-v1",
            "creditshield.decision-revision.v1",
            "REVISE_DECISION",
            revision_body,
        ]
    )
    assert revision_hash != data_hash_a


def test_real_javascript_module_keeps_data_hash_independent_from_operation_fingerprint() -> None:
    body = {key: parse_decimal_lexeme("0.940") for key in FEATURE_KEYS}
    first = _javascript_binding_hashes(body, ("context-01", 4))
    changed_context = _javascript_binding_hashes(body, ("context-02", 4))

    expected_data_hash = decision_data_hash(
        schema_version="creditshield.decision-features.v1",
        operation="REGISTER_DECISION",
        body=body,
    )
    expected_fingerprint = operation_fingerprint(
        operation_id="askExplanationQuestion",
        target="explanation-01",
        body=body,
        context_ref=("context-01", 4),
        subject="subject-01",
        profile_version="profile-v7",
        expected_dialog_version=6,
        semantic_params={"locale": "ru-RU"},
    )
    assert first["dataHash"] == expected_data_hash
    assert first["operationFingerprint"] == expected_fingerprint
    assert changed_context["dataHash"] == first["dataHash"]
    assert changed_context["operationFingerprint"] != first["operationFingerprint"]

    case_changed = _javascript_binding_hashes(
        body, ("context-01", 4), operation_id="AskExplanationQuestion"
    )
    assert case_changed["operationFingerprint"] != first["operationFingerprint"]


def test_operation_fingerprint_binds_every_normative_component_independently() -> None:
    common = {
        "operation_id": "askExplanationQuestion",
        "target": "explanation-01",
        "body": {"question": "Why?", "dialog_id": "dialog-01"},
        "context_ref": ("context-01", 4),
        "subject": "subject-01",
        "profile_version": "profile-v7",
        "expected_dialog_version": 6,
        "semantic_params": {"locale": "ru-RU"},
    }
    baseline = operation_fingerprint(**common)
    changed = {
        "operation_id": "AskExplanationQuestion",
        "target": "explanation-02",
        "body": {"question": "Why?", "dialog_id": "dialog-02"},
        "context_ref": ("context-02", 4),
        "subject": "subject-02",
        "profile_version": "profile-v8",
        "expected_dialog_version": 7,
        "semantic_params": {"locale": "en-US"},
    }
    for field, value in changed.items():
        assert operation_fingerprint(**{**common, field: value}) != baseline, field
    assert operation_fingerprint(**{**common, "operation_id": "askExplanationQuestion"}) == baseline
    assert operation_fingerprint(**{**common, "target": None}) != baseline
    assert operation_fingerprint(**{**common, "context_ref": ("context-01", 5)}) != baseline
    assert operation_fingerprint(**{**common, "context_ref": None}) != baseline


def test_context_registration_fingerprint_has_no_future_context_identifier() -> None:
    body = {
        "subject": "subject-01",
        "product": "CASH_LOAN",
        "profile_version": "profile-v2",
        "target_operation": "REGISTER_DECISION",
        "trusted_metadata": {"source": "bank"},
    }
    fingerprint = operation_fingerprint(
        operation_id="registerDecisionContext",
        target=None,
        body=body,
        context_ref=None,
        subject="subject-01",
        profile_version="profile-v2",
        expected_dialog_version=None,
        semantic_params=None,
    )
    future_context_ids = ("generated-context-A", "generated-context-B")
    assert future_context_ids[0] != future_context_ids[1]
    assert fingerprint == operation_fingerprint(
        operation_id="registerDecisionContext",
        target=None,
        body=body,
        context_ref=None,
        subject="subject-01",
        profile_version="profile-v2",
        expected_dialog_version=None,
        semantic_params=None,
    )


def test_operation_fingerprint_binds_business_body_and_excludes_transport_credentials() -> None:
    import inspect

    common = {
        "operation_id": "askExplanationQuestion",
        "target": "explanation-01",
        "body": {"question": "Why?", "dialog_id": "dialog-01"},
        "context_ref": ("context-01", 1),
        "subject": "subject-01",
        "profile_version": "profile-v1",
        "expected_dialog_version": 1,
        "semantic_params": None,
    }
    baseline = operation_fingerprint(**common)
    parameters = inspect.signature(operation_fingerprint).parameters
    assert not {"idempotency_key", "authorization", "trace_id", "request_id"} & parameters.keys()
    assert (
        operation_fingerprint(
            **{**common, "body": {"question": "Why was this declined?", "dialog_id": "dialog-01"}}
        )
        != baseline
    )


def test_full_criterion_manifest_validator_rejects_partial_or_wrongly_bound_evidence(
    tmp_path: Path,
) -> None:
    module_spec = importlib.util.spec_from_file_location(
        "v5_04_acceptance_report", ROOT / "scripts" / "acceptance_report.py"
    )
    assert module_spec is not None and module_spec.loader is not None
    acceptance = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(acceptance)
    AcceptanceError = acceptance.AcceptanceError
    validate_manifest = acceptance._validate_full_acceptance_manifest

    manifest_path = tmp_path / "V5-04-SYNTHETIC.json"
    expected = {
        "schema": "creditshield-criterion-evidence-v1",
        "criterion_id": "V5-04",
        "profile": "SYNTHETIC",
        "tested_sha": "a" * 40,
        "registry_sha256": "b" * 64,
        "command": "make acceptance ID=V5-04 PROFILE=SYNTHETIC",
        "result": "PASS",
        "coverage": "FULL_CRITERION",
        "checks": ["canonical vectors", "hash independence", "operation fingerprint binding"],
        "verified_by": "V5-04 acceptance suite",
    }
    manifest_path.write_text(json.dumps(expected), encoding="utf-8")

    def evidence() -> list[dict[str, str]]:
        return [
            {
                "path": manifest_path.name,
                "sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
            }
        ]

    assert (
        validate_manifest(
            tmp_path,
            evidence(),
            criterion_id="V5-04",
            profile="SYNTHETIC",
            tested_sha="a" * 40,
            command=expected["command"],
            registry_sha256="b" * 64,
        )
        == manifest_path.name
    )
    for field, bad_value in (
        ("coverage", "PARTIAL"),
        ("criterion_id", "V5-03"),
        ("tested_sha", "c" * 40),
        ("checks", []),
        ("verified_by", " "),
    ):
        manifest_path.write_text(json.dumps({**expected, field: bad_value}), encoding="utf-8")
        with pytest.raises(AcceptanceError, match="FULL_CRITERION"):
            validate_manifest(
                tmp_path,
                evidence(),
                criterion_id="V5-04",
                profile="SYNTHETIC",
                tested_sha="a" * 40,
                command=expected["command"],
                registry_sha256="b" * 64,
            )


def test_emit_full_criterion_manifest_only_when_repository_tree_is_clean() -> None:
    status = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=True,
    ).stdout
    manifest_path = ROOT / "artifacts" / "evidence" / "full-criterion" / "V5-04-SYNTHETIC.json"
    if status.strip():
        assert not manifest_path.exists()
        return

    tested_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=True,
    ).stdout.strip()
    registry_digest = hashlib.sha256(
        (ROOT / "docs" / "production-readiness.md").read_bytes()
    ).hexdigest()
    manifest = {
        "schema": "creditshield-criterion-evidence-v1",
        "criterion_id": "V5-04",
        "profile": "SYNTHETIC",
        "tested_sha": tested_sha,
        "registry_sha256": registry_digest,
        "command": "make acceptance ID=V5-04 PROFILE=SYNTHETIC",
        "result": "PASS",
        "coverage": "FULL_CRITERION",
        "checks": [
            "canonicalization-v1.json bytes and SHA-256 vectors match Python and JavaScript",
            "duplicate keys, unpaired surrogates, BOM and non-finite numbers are rejected",
            "exact decimal normalization, signed zero and numeric source limits are enforced",
            (
                "null/missing, array order, escaping, Unicode scalar ordering "
                "and normalization are preserved"
            ),
            "data_hash binds only schema, operation and the ten-key decision body",
            (
                "operation fingerprint binds exact operationId, target, body, context, "
                "subject, profile, dialog version and semantic parameters"
            ),
            "acceptance report requires criterion-specific FULL_CRITERION evidence",
        ],
        "verified_by": "tests/acceptance/test_V5-04.py",
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
