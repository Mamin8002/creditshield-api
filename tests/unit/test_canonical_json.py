"""Tests for the normative canonical JSON contract."""

import hashlib
import json
from decimal import Decimal

import pytest

from creditshield.domain.canonical_json import (
    CanonicalJSONError,
    ParsedDecimal,
    canonical_json_bytes,
    canonical_json_text,
    canonical_sha256,
    decision_data_hash,
    parse_decimal_lexeme,
    parse_json_preserving_numbers,
)


def test_decimal_lexemes_normalize_without_binary_float() -> None:
    for raw in (b"0.94", b"0.940", b"9.4e-1"):
        value = parse_json_preserving_numbers(raw)
        assert value == Decimal("0.94")
        assert canonical_json_bytes(value) == b"0.94"
        assert (
            canonical_sha256(value)
            == "119e73caef7730ccc4c080b14f716ece0b91fddf01b5b6bac2a57f54d3465157"
        )


def test_reference_vectors_match_canonical_bytes_and_hashes() -> None:
    vectors = json.loads(
        (
            __import__("pathlib").Path(__file__).parents[2]
            / "contracts"
            / "canonicalization-v1.json"
        ).read_text(encoding="utf-8")
    )["vectors"]
    for vector in vectors:
        raw_examples = vector.get("raw_json_examples")
        if raw_examples:
            value = parse_json_preserving_numbers(raw_examples[0])
        else:
            value = parse_json_preserving_numbers(vector["raw_number_lexemes"][0])
        assert canonical_json_bytes(value).hex() == vector["canonical_bytes_hex"]
        assert canonical_sha256(value) == vector["sha256"]


@pytest.mark.parametrize(
    "raw",
    [
        b'{"a":1,"a":2}',
        b'"\\ud800"',
        b"NaN",
        b"Infinity",
        b"-Infinity",
        b"\xef\xbb\xbf{}",
        b"1e1001",
        b"1" * 129,
    ],
)
def test_invalid_json_is_rejected(raw: bytes) -> None:
    with pytest.raises(CanonicalJSONError):
        parse_json_preserving_numbers(raw)


@pytest.mark.parametrize("value", [0.1, 1.0, float("nan"), float("inf")])
def test_hashing_rejects_binary_floating_point_values(value: float) -> None:
    with pytest.raises(CanonicalJSONError, match="binary floating-point"):
        canonical_sha256({"value": value})


def test_hashing_rejects_unbounded_python_integer_values() -> None:
    with pytest.raises(CanonicalJSONError, match="source lexeme length"):
        canonical_sha256({"value": 10**128})


def test_hashing_rejects_decimal_without_validated_source_lexeme() -> None:
    with pytest.raises(CanonicalJSONError, match="retain a validated source JSON lexeme"):
        canonical_sha256({"value": Decimal("0.94")})


def test_standalone_decimal_parser_applies_source_lexeme_limit() -> None:
    with pytest.raises(CanonicalJSONError, match="lexeme exceeds"):
        parse_decimal_lexeme("1" * 129)


@pytest.mark.parametrize("lexeme", ["+1", "1_0", " 1 ", "01", "1.", ".1"])
def test_standalone_decimal_parser_rejects_non_json_numeric_grammar(lexeme: str) -> None:
    with pytest.raises(CanonicalJSONError, match="invalid JSON number lexeme"):
        parse_decimal_lexeme(lexeme)


def test_parsed_decimal_cannot_be_subclassed_or_forged() -> None:
    with pytest.raises(TypeError, match="cannot be subclassed"):
        type("LyingDecimal", (ParsedDecimal,), {"source_lexeme_length": 1})
    with pytest.raises(CanonicalJSONError, match="lexeme exceeds"):
        ParsedDecimal("1" * 129)


def test_hashing_accepts_lexeme_preserving_decimals() -> None:
    value = parse_decimal_lexeme("9.4e-1")
    assert value.source_lexeme_length == 6
    canonical_sha256({"value": value})


def test_parsed_decimal_source_metadata_is_immutable() -> None:
    value = parse_decimal_lexeme("0.94")
    with pytest.raises(AttributeError, match="immutable"):
        value.source_lexeme_length = 1  # type: ignore[misc]
    with pytest.raises(AttributeError):
        object.__setattr__(value, "_source_lexeme_length", 1)
    with pytest.raises(AttributeError):
        object.__delattr__(value, "_source_lexeme_length")
    assert canonical_sha256(value) == canonical_sha256(parse_decimal_lexeme("0.940"))


def test_object_keys_sort_by_unicode_code_point_without_normalization() -> None:
    value = parse_json_preserving_numbers('{"b":2,"a":1,"é":3,"é":4}')
    assert canonical_json_text(value) == '{"a":1,"b":2,"é":4,"é":3}'


def test_control_characters_use_six_character_lowercase_unicode_escapes() -> None:
    value = '\b\t\n\f\r\x00\x1f"\\'
    assert canonical_json_text(value) == (
        '"\\u0008\\u0009\\u000a\\u000c\\u000d\\u0000\\u001f\\"\\\\"'
    )


def test_signed_zero_and_nested_decimal_values_are_canonical() -> None:
    value = parse_json_preserving_numbers('{"z":-0.000e+12,"a":[1.2300,9.4e-1]}')
    assert canonical_json_text(value) == '{"a":[1.23,0.94],"z":0}'


def test_decision_hash_uses_the_bound_envelope() -> None:
    body = {"feature": parse_decimal_lexeme("0.940")}
    expected = hashlib.sha256(
        b'["bind-v1","creditshield.decision-features.v1","REGISTER_DECISION",{"feature":0.94}]'
    ).hexdigest()
    assert (
        decision_data_hash(
            schema_version="creditshield.decision-features.v1",
            operation="REGISTER_DECISION",
            body=body,
        )
        == expected
    )
