"""Deterministic JSON canonicalization for contract-bound hashes and JSONB values."""

from __future__ import annotations

import hashlib
import json
import math
import re
import threading
import weakref
from decimal import Decimal, InvalidOperation
from typing import Any

MAX_NUMBER_LEXEME_LENGTH = 128
MAX_NUMBER_EXPONENT = 1000
MAX_CANONICAL_NUMBER_LENGTH = 2048
_JSON_NUMBER_LEXEME = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?\Z")
_PARSED_DECIMAL_SOURCE_LENGTHS: dict[int, tuple[weakref.ReferenceType[ParsedDecimal], int]] = {}
_PARSED_DECIMAL_LOCK = threading.Lock()


def _discard_parsed_decimal_source(
    identity: int, reference: weakref.ReferenceType[ParsedDecimal]
) -> None:
    with _PARSED_DECIMAL_LOCK:
        current = _PARSED_DECIMAL_SOURCE_LENGTHS.get(identity)
        if current is not None and current[0] is reference:
            _PARSED_DECIMAL_SOURCE_LENGTHS.pop(identity, None)


class ParsedDecimal(Decimal):
    """Decimal retaining the validated source JSON number lexeme length."""

    __slots__ = ("__weakref__",)

    def __new__(cls, lexeme: str) -> ParsedDecimal:
        if cls is not ParsedDecimal:
            raise CanonicalJSONError("ParsedDecimal subclasses are forbidden")
        if not isinstance(lexeme, str) or len(lexeme) > MAX_NUMBER_LEXEME_LENGTH:
            raise CanonicalJSONError("JSON number lexeme exceeds the supported length")
        if _JSON_NUMBER_LEXEME.fullmatch(lexeme) is None:
            raise CanonicalJSONError("invalid JSON number lexeme")
        try:
            value = super().__new__(cls, lexeme)
        except InvalidOperation as exc:
            raise CanonicalJSONError("invalid JSON number") from exc
        exponent = value.as_tuple().exponent
        if (
            not value.is_finite()
            or not isinstance(exponent, int)
            or abs(exponent) > MAX_NUMBER_EXPONENT
        ):
            raise CanonicalJSONError("JSON number exponent is outside the supported range")
        identity = id(value)

        def cleanup(dead: weakref.ReferenceType[ParsedDecimal]) -> None:
            _discard_parsed_decimal_source(identity, dead)

        reference = weakref.ref(value, cleanup)
        with _PARSED_DECIMAL_LOCK:
            _PARSED_DECIMAL_SOURCE_LENGTHS[identity] = (reference, len(lexeme))
        return value

    def __init_subclass__(cls, **kwargs: object) -> None:
        raise TypeError("ParsedDecimal cannot be subclassed")

    @property
    def source_lexeme_length(self) -> int:
        with _PARSED_DECIMAL_LOCK:
            source = _PARSED_DECIMAL_SOURCE_LENGTHS.get(id(self))
        if source is None or source[0]() is not self:
            raise CanonicalJSONError("validated JSON number source metadata is unavailable")
        return source[1]

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("ParsedDecimal source metadata is immutable")


class CanonicalJSONError(ValueError):
    """Input cannot be represented by the CreditShield canonical JSON contract."""


def _parse_number(lexeme: str) -> ParsedDecimal:
    return ParsedDecimal(lexeme)


def parse_decimal_lexeme(lexeme: str) -> ParsedDecimal:
    """Parse one standalone JSON numeric lexeme with the contract's source limits."""

    return _parse_number(lexeme)


def _reject_constant(value: str) -> None:
    raise CanonicalJSONError(f"non-finite JSON number {value} is forbidden")


def _object_from_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise CanonicalJSONError(f"duplicate JSON object key: {key}")
        result[key] = value
    return result


def _validate_unicode(value: Any) -> None:
    if isinstance(value, str):
        if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
            raise CanonicalJSONError("unpaired Unicode surrogate is forbidden")
    elif isinstance(value, list):
        for item in value:
            _validate_unicode(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            _validate_unicode(key)
            _validate_unicode(item)


def parse_json_preserving_numbers(raw: bytes | str) -> Any:
    """Decode JSON while preserving decimal lexemes as Decimal values."""

    if isinstance(raw, bytes):
        try:
            source = raw.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise CanonicalJSONError("request body must be valid UTF-8") from exc
    else:
        source = raw
    if source.startswith("\ufeff"):
        raise CanonicalJSONError("UTF-8 BOM is forbidden")
    try:
        value = json.loads(
            source,
            parse_int=_parse_number,
            parse_float=_parse_number,
            parse_constant=_reject_constant,
            object_pairs_hook=_object_from_pairs,
        )
    except (json.JSONDecodeError, RecursionError) as exc:
        raise CanonicalJSONError("invalid JSON document") from exc
    _validate_unicode(value)
    return value


def _canonical_number(value: Decimal) -> str:
    if not value.is_finite():
        raise CanonicalJSONError("non-finite numbers are forbidden")
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int) or abs(exponent) > MAX_NUMBER_EXPONENT:
        raise CanonicalJSONError("JSON number exponent is outside the supported range")
    if value.is_zero():
        return "0"
    rendered = format(value, "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    if len(rendered) > MAX_CANONICAL_NUMBER_LENGTH:
        raise CanonicalJSONError("expanded JSON number exceeds the supported length")
    return rendered


def _canonical_string(value: str) -> str:
    """Quote a string using the contract's single, six-character control escapes."""

    _validate_unicode(value)
    escaped: list[str] = ['"']
    for character in value:
        codepoint = ord(character)
        if character == '"':
            escaped.append('\\"')
        elif character == "\\":
            escaped.append("\\\\")
        elif codepoint <= 0x1F:
            escaped.append(f"\\u{codepoint:04x}")
        else:
            escaped.append(character)
    escaped.append('"')
    return "".join(escaped)


def canonical_json_text(value: Any) -> str:
    """Serialize JSON values with sorted keys and exact decimal normalization."""

    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, str):
        return _canonical_string(value)
    if isinstance(value, Decimal):
        return _canonical_number(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise CanonicalJSONError("non-finite numbers are forbidden")
        return _canonical_number(Decimal(str(value)))
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(canonical_json_text(item) for item in value) + "]"
    if isinstance(value, dict):
        if not all(isinstance(key, str) for key in value):
            raise CanonicalJSONError("JSON object keys must be strings")
        keys = sorted(value)
        return (
            "{"
            + ",".join(
                canonical_json_text(key) + ":" + canonical_json_text(value[key]) for key in keys
            )
            + "}"
        )
    raise CanonicalJSONError(f"unsupported JSON value type: {type(value).__name__}")


def canonical_json_bytes(value: Any) -> bytes:
    """Return canonical hash bytes, rejecting values whose source number is unknown.

    JSON database serialization may accept Python floats, but hashes must be
    computed from lexeme-preserving Decimal values produced by
    ``parse_json_preserving_numbers``. This prevents a caller from hashing a
    value after binary-float rounding or after an unbounded Python integer has
    bypassed the source-lexeme limits.
    """

    _validate_hash_value(value)
    return canonical_json_text(value).encode("utf-8")


def _validate_hash_value(value: Any) -> None:
    if value is None or isinstance(value, (bool, str)):
        if isinstance(value, str):
            _validate_unicode(value)
        return
    if isinstance(value, Decimal):
        if type(value) is not ParsedDecimal:
            raise CanonicalJSONError(
                "hashed decimal values must retain a validated source JSON lexeme"
            )
        if value.source_lexeme_length > MAX_NUMBER_LEXEME_LENGTH:
            raise CanonicalJSONError("JSON number lexeme exceeds the supported length")
        _canonical_number(value)
        return
    if isinstance(value, float):
        raise CanonicalJSONError("binary floating-point values are forbidden in hashed JSON")
    if isinstance(value, int):
        if len(str(value)) > MAX_NUMBER_LEXEME_LENGTH:
            raise CanonicalJSONError("JSON integer exceeds the supported source lexeme length")
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            _validate_hash_value(item)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise CanonicalJSONError("JSON object keys must be strings")
            _validate_unicode(key)
            _validate_hash_value(item)
        return
    raise CanonicalJSONError(f"unsupported hashed JSON value type: {type(value).__name__}")


def canonical_sha256(value: Any) -> str:
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def decision_data_hash(*, schema_version: str, operation: str, body: dict[str, Any]) -> str:
    """Hash the normative decision/revision binding envelope."""

    if not schema_version or operation not in {"REGISTER_DECISION", "REVISE_DECISION"}:
        raise CanonicalJSONError("invalid decision hash schema or operation")
    return canonical_sha256(["bind-v1", schema_version, operation, body])
