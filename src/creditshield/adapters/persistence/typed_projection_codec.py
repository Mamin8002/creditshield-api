"""Strict v1 JSONB codec for immutable typed explanation material.

This envelope is storage serialization only: it does not establish provenance or
authorization. Callers must load trusted catalog/evidence and apply current Core
disclosure policy on every GET. It is not a feature-complete projection pipeline.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, cast

from creditshield.domain.explanations import (
    CatalogEntry,
    DecisionSnapshot,
    EvidenceRecord,
    EvidenceStatus,
    ExplanationCatalog,
    ModelAvailability,
    ModelCompatibility,
    ModelCompatibilityState,
    ModelRiskFactor,
    OfficialBankReason,
    Recommendation,
    RiskDirection,
    VerifiedFact,
)

SCHEMA = "creditshield.typed-explanation-material"
SCHEMA_VERSION = 1
_HASH = re.compile(r"[0-9a-f]{64}\Z")
_DECIMAL = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[Ee][+-]?[0-9]+)?\Z")


@dataclass(frozen=True, slots=True)
class TypedExplanationMaterial:
    snapshot: DecisionSnapshot
    evidence: tuple[EvidenceRecord, ...]
    catalog: ExplanationCatalog
    model_compatibility: tuple[ModelCompatibility, ...]


type Assertion = VerifiedFact | OfficialBankReason | ModelRiskFactor | Recommendation


def _aware(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("naive datetime is not supported")
    return value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _datetime(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError("timestamp must be a string")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    except ValueError as exc:
        raise ValueError("invalid timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("naive datetime is not supported")
    return parsed.astimezone(UTC)


def _decision_datetime(value: object) -> datetime | None:
    if value is None:
        return None
    return _datetime(value)


def _decimal(value: Decimal) -> dict[str, str]:
    if not value.is_finite():
        raise ValueError("non-finite Decimal is not supported")
    exponent = value.as_tuple().exponent
    if len(value.as_tuple().digits) > 1000 or (isinstance(exponent, int) and abs(exponent) > 10000):
        raise ValueError("decimal overflow")
    # str() preserves the Decimal coefficient/exponent exactly.
    return {"$type": "decimal", "value": str(value)}


def _read_decimal(value: object) -> Decimal:
    if (
        not isinstance(value, dict)
        or set(value) != {"$type", "value"}
        or value["$type"] != "decimal"
    ):
        raise ValueError("Decimal must use the tagged decimal envelope")
    raw = value["value"]
    if not isinstance(raw, str) or _DECIMAL.fullmatch(raw) is None:
        raise ValueError("malformed decimal string")
    try:
        result = Decimal(raw)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("malformed decimal string") from exc
    exponent = result.as_tuple().exponent
    if (
        not result.is_finite()
        or len(result.as_tuple().digits) > 1000
        or (isinstance(exponent, int) and abs(exponent) > 10000)
    ):
        raise ValueError("decimal overflow or non-finite value")
    return result


def _assertion_to_dict(item: object) -> dict[str, object]:
    if isinstance(item, VerifiedFact):
        value: object = _decimal(item.value) if isinstance(item.value, Decimal) else item.value
        return {
            "type": "fact",
            "assertion_id": item.assertion_id,
            "field": item.field,
            "value": value,
            "unit": item.unit,
            "title": item.title,
            "explanation": item.explanation,
            "evidence_refs": list(item.evidence_refs),
        }
    if isinstance(item, OfficialBankReason):
        return {
            "type": "official_reason",
            "assertion_id": item.assertion_id,
            "code": item.code,
            "title": item.title,
            "explanation": item.explanation,
            "catalog_version": item.catalog_version,
            "evidence_refs": list(item.evidence_refs),
        }
    if isinstance(item, ModelRiskFactor):
        return {
            "type": "risk_factor",
            "assertion_id": item.assertion_id,
            "code": item.code,
            "direction": item.direction.value,
            "title": item.title,
            "explanation": item.explanation,
            "model_version": item.model_version,
            "output_scale": item.output_scale,
            "contribution": _decimal(item.contribution),
            "fact_refs": list(item.fact_refs),
            "evidence_refs": list(item.evidence_refs),
            "stability_verified": item.stability_verified,
        }
    if isinstance(item, Recommendation):
        return {
            "type": "recommendation",
            "assertion_id": item.assertion_id,
            "code": item.code,
            "title": item.title,
            "explanation": item.explanation,
            "catalog_version": item.catalog_version,
            "related_factor_id": item.related_factor_id,
            "related_reason_id": item.related_reason_id,
            "evidence_refs": list(item.evidence_refs),
        }
    raise ValueError("unsupported assertion type")


def _keys(value: object, required: set[str], label: str) -> dict[str, object]:
    if not isinstance(value, dict) or set(value) != required:
        raise ValueError(f"{label} has missing or unknown keys")
    return value


def _str(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string")
    return value


def _str_tuple(value: object, label: str, *, nonempty: bool = True) -> tuple[str, ...]:
    if (
        not isinstance(value, list)
        or (nonempty and not value)
        or any(not isinstance(x, str) or not x.strip() for x in value)
    ):
        raise ValueError(f"{label} must be a {'non-empty ' if nonempty else ''}string array")
    if len(set(value)) != len(value):
        raise ValueError(f"{label} contains duplicates")
    return tuple(value)


def _assertion_from_dict(raw: object) -> Assertion:
    if not isinstance(raw, dict):
        raise ValueError("assertion must be an object")
    kind = raw.get("type")
    common = {"assertion_id", "title", "explanation", "evidence_refs", "type"}
    refs = _str_tuple(raw.get("evidence_refs"), "evidence_refs")
    base = (
        _str(raw.get("assertion_id"), "assertion_id"),
        _str(raw.get("title"), "title"),
        _str(raw.get("explanation"), "explanation"),
        refs,
    )
    if kind == "fact":
        data = _keys(raw, common | {"field", "value", "unit"}, "fact")
        value = data["value"]
        if isinstance(value, dict):
            value = _read_decimal(value)
        elif value is not None and (isinstance(value, bool) or not isinstance(value, (str, int))):
            raise ValueError("unsupported fact value")
        unit = data["unit"]
        if unit is not None and not isinstance(unit, str):
            raise ValueError("invalid fact unit")
        if value is not None and not isinstance(value, (str, int, Decimal)):
            raise ValueError("unsupported fact value")
        return VerifiedFact(
            base[0], _str(data["field"], "field"), value, unit, base[1], base[2], base[3]
        )
    if kind == "official_reason":
        data = _keys(raw, common | {"code", "catalog_version"}, "official reason")
        return OfficialBankReason(
            base[0],
            _str(data["code"], "code"),
            base[1],
            base[2],
            _str(data["catalog_version"], "catalog_version"),
            base[3],
        )
    if kind == "risk_factor":
        data = _keys(
            raw,
            common
            | {
                "code",
                "direction",
                "model_version",
                "output_scale",
                "contribution",
                "fact_refs",
                "stability_verified",
            },
            "risk factor",
        )
        if not isinstance(data["stability_verified"], bool):
            raise ValueError("invalid stability_verified")
        try:
            direction = RiskDirection(_str(data["direction"], "direction"))
        except ValueError as exc:
            raise ValueError("invalid risk direction enum") from exc
        return ModelRiskFactor(
            base[0],
            _str(data["code"], "code"),
            direction,
            base[1],
            base[2],
            _str(data["model_version"], "model_version"),
            _str(data["output_scale"], "output_scale"),
            _read_decimal(data["contribution"]),
            _str_tuple(data["fact_refs"], "fact_refs"),
            base[3],
            data["stability_verified"],
        )
    if kind == "recommendation":
        data = _keys(
            raw,
            common | {"code", "catalog_version", "related_factor_id", "related_reason_id"},
            "recommendation",
        )
        for key in ("related_factor_id", "related_reason_id"):
            if data[key] is not None and not isinstance(data[key], str):
                raise ValueError(f"invalid {key}")
        factor_id = cast(str | None, data["related_factor_id"])
        reason_id = cast(str | None, data["related_reason_id"])
        return Recommendation(
            base[0],
            _str(data["code"], "code"),
            base[1],
            base[2],
            _str(data["catalog_version"], "catalog_version"),
            factor_id,
            reason_id,
            base[3],
        )
    raise ValueError("unsupported assertion type")


def _validate_material(material: TypedExplanationMaterial) -> None:
    snapshot = material.snapshot
    if not isinstance(snapshot, DecisionSnapshot):
        raise ValueError("snapshot must be DecisionSnapshot")
    if any(
        not isinstance(items, tuple)
        for items in (
            snapshot.facts,
            snapshot.official_reasons,
            snapshot.risk_factors,
            snapshot.recommendations,
        )
    ):
        raise ValueError("snapshot assertions must be immutable tuples")
    if (
        any(not isinstance(x, VerifiedFact) for x in snapshot.facts)
        or any(not isinstance(x, OfficialBankReason) for x in snapshot.official_reasons)
        or any(not isinstance(x, ModelRiskFactor) for x in snapshot.risk_factors)
        or any(not isinstance(x, Recommendation) for x in snapshot.recommendations)
    ):
        raise ValueError("snapshot collections must contain their declared typed assertions")
    if not isinstance(material.evidence, tuple) or any(
        not isinstance(x, EvidenceRecord) for x in material.evidence
    ):
        raise ValueError("evidence must be a tuple of EvidenceRecord")
    if len({x.evidence_id for x in material.evidence}) != len(material.evidence):
        raise ValueError("duplicate evidence IDs")
    if not isinstance(material.catalog, ExplanationCatalog):
        raise ValueError("catalog must be ExplanationCatalog")
    if not isinstance(material.model_compatibility, tuple) or any(
        not isinstance(x, ModelCompatibility) for x in material.model_compatibility
    ):
        raise ValueError("model compatibility must be a typed tuple")
    keys = [
        (x.model_version, x.profile_version, x.catalog_version)
        for x in material.model_compatibility
    ]
    if len(set(keys)) != len(keys):
        raise ValueError("duplicate model compatibility keys")
    if snapshot.catalog_version and material.catalog.version != snapshot.catalog_version:
        raise ValueError("catalog version mismatch")
    evidence = {x.evidence_id: x for x in material.evidence}
    assertions: tuple[Assertion, ...] = cast(
        tuple[Assertion, ...],
        (
            *snapshot.facts,
            *snapshot.official_reasons,
            *snapshot.risk_factors,
            *snapshot.recommendations,
        ),
    )
    fact_ids = {x.assertion_id for x in snapshot.facts}
    factor_ids = {x.assertion_id for x in snapshot.risk_factors}
    reason_ids = {x.assertion_id for x in snapshot.official_reasons}
    for record in material.evidence:
        if record.decision_id != snapshot.decision_id:
            raise ValueError("evidence decision/tenant identity mismatch")
        _aware(record.observed_at)
    for assertion in assertions:
        if not set(assertion.evidence_refs).issubset(evidence):
            raise ValueError("evidence reference mismatch")
        if isinstance(assertion, VerifiedFact):
            catalog_key = f"fact:{assertion.field}"
        elif isinstance(assertion, OfficialBankReason):
            catalog_key = f"reason:{assertion.code}"
        elif isinstance(assertion, ModelRiskFactor):
            catalog_key = f"risk:{assertion.code}"
        else:
            catalog_key = f"recommendation:{assertion.code}"
        catalog_entries = {entry.entry_id: entry for entry in material.catalog.entries}
        entry = catalog_entries.get(catalog_key)
        if (
            entry is None
            or entry.title != assertion.title
            or entry.explanation != assertion.explanation
        ):
            raise ValueError("catalog assertion entry mismatch")
        if isinstance(assertion, ModelRiskFactor) and not set(assertion.fact_refs).issubset(
            fact_ids
        ):
            raise ValueError("risk factor fact reference mismatch")
        if isinstance(assertion, Recommendation):
            if (
                assertion.related_factor_id is not None
                and assertion.related_factor_id not in factor_ids
            ):
                raise ValueError("recommendation factor reference mismatch")
            if (
                assertion.related_reason_id is not None
                and assertion.related_reason_id not in reason_ids
            ):
                raise ValueError("recommendation reason reference mismatch")
    for compat in material.model_compatibility:
        if (
            compat.profile_version != snapshot.profile_version
            or compat.catalog_version != snapshot.catalog_version
        ):
            raise ValueError("model compatibility profile/catalog mismatch")
    if snapshot.decision_at is None and (
        snapshot.facts
        or snapshot.official_reasons
        or snapshot.risk_factors
        or snapshot.recommendations
    ):
        # A timestamp-less revision can be preserved for neutral LIMITED output,
        # but assertions cannot be considered disclosable by Core.
        pass
    elif snapshot.decision_at is not None:
        _aware(snapshot.decision_at)


def serialize_typed_material(
    snapshot: DecisionSnapshot,
    evidence: tuple[EvidenceRecord, ...],
    catalog: ExplanationCatalog,
    model_compatibility: tuple[ModelCompatibility, ...] = (),
) -> dict[str, object]:
    material = TypedExplanationMaterial(snapshot, evidence, catalog, model_compatibility)
    _validate_material(material)
    s = snapshot
    return {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "identity": {
            "decision_id": s.decision_id,
            "revision_id": s.revision_id,
            "revision_version": s.revision_version,
            "profile_version": s.profile_version,
            "snapshot_hash": s.snapshot_hash,
        },
        "snapshot": {
            "decision_id": s.decision_id,
            "revision_id": s.revision_id,
            "revision_version": s.revision_version,
            "decision_at": _aware(s.decision_at) if s.decision_at is not None else None,
            "snapshot_hash": s.snapshot_hash,
            "facts": [_assertion_to_dict(x) for x in s.facts],
            "official_reasons": [_assertion_to_dict(x) for x in s.official_reasons],
            "risk_factors": [_assertion_to_dict(x) for x in s.risk_factors],
            "recommendations": [_assertion_to_dict(x) for x in s.recommendations],
            "model_availability": s.model_availability.value,
            "model_version": s.model_version,
            "profile_version": s.profile_version,
            "policy_version": s.policy_version,
            "catalog_version": s.catalog_version,
        },
        "evidence": [
            {
                "evidence_id": x.evidence_id,
                "decision_id": x.decision_id,
                "source_id": x.source_id,
                "field_refs": list(x.field_refs),
                "observed_at": _aware(x.observed_at),
                "rule_or_formula": x.rule_or_formula,
                "version": x.version,
                "permission_id": x.permission_id,
                "status": x.status.value,
            }
            for x in evidence
        ],
        "catalog": {
            "version": catalog.version,
            "entries": [
                {"entry_id": x.entry_id, "title": x.title, "explanation": x.explanation}
                for x in catalog.entries
            ],
        },
        "model_compatibility": [
            {
                "model_version": x.model_version,
                "profile_version": x.profile_version,
                "catalog_version": x.catalog_version,
                "registry_version": x.registry_version,
                "state": x.state.value,
            }
            for x in model_compatibility
        ],
    }


def deserialize_typed_material(
    payload: object,
    *,
    expected_decision_id: str,
    expected_revision_id: str,
    expected_revision_version: int,
    expected_profile_version: str,
    expected_snapshot_hash: str,
) -> TypedExplanationMaterial:
    def scan(value: object) -> None:
        if isinstance(value, float):
            if not math.isfinite(value):
                raise ValueError("non-finite JSON float is forbidden")
            raise ValueError("JSON floats are forbidden; decimals must be tagged strings")
        if type(value) is int and len(str(abs(value))) > 1000:
            raise ValueError("JSON integer overflow")
        if isinstance(value, list):
            for x in value:
                scan(x)
        elif isinstance(value, dict):
            for x in value.values():
                scan(x)
        elif value is not None and not isinstance(value, (str, int, bool)):
            raise ValueError("payload is not JSON-safe")

    scan(payload)
    payload = cast(dict[str, Any], payload)
    root = _keys(
        payload,
        {
            "schema",
            "schema_version",
            "identity",
            "snapshot",
            "evidence",
            "catalog",
            "model_compatibility",
        },
        "envelope",
    )
    if (
        root["schema"] != SCHEMA
        or type(root["schema_version"]) is not int
        or root["schema_version"] != SCHEMA_VERSION
    ):
        raise ValueError("unsupported typed material schema/version")
    identity = _keys(
        root["identity"],
        {"decision_id", "revision_id", "revision_version", "profile_version", "snapshot_hash"},
        "identity",
    )
    expected = (
        expected_decision_id,
        expected_revision_id,
        expected_revision_version,
        expected_profile_version,
        expected_snapshot_hash,
    )
    actual = (
        identity["decision_id"],
        identity["revision_id"],
        identity["revision_version"],
        identity["profile_version"],
        identity["snapshot_hash"],
    )
    if actual != expected:
        raise ValueError(
            "decision/revision/profile/snapshot identity mismatch (stale revision or tenant)"
        )
    s = _keys(
        root["snapshot"],
        {
            "decision_id",
            "revision_id",
            "revision_version",
            "decision_at",
            "snapshot_hash",
            "facts",
            "official_reasons",
            "risk_factors",
            "recommendations",
            "model_availability",
            "model_version",
            "profile_version",
            "policy_version",
            "catalog_version",
        },
        "snapshot",
    )
    if any(
        s[k] != identity[k]
        for k in (
            "decision_id",
            "revision_id",
            "revision_version",
            "snapshot_hash",
            "profile_version",
        )
    ):
        raise ValueError("snapshot identity mismatch")
    arrays: dict[str, tuple[Assertion, ...]] = {}
    for key in ("facts", "official_reasons", "risk_factors", "recommendations"):
        if not isinstance(s[key], list):
            raise ValueError(f"{key} must be an array")
        decoded = tuple(_assertion_from_dict(x) for x in cast(list[object], s[key]))
        expected_type = {
            "facts": VerifiedFact,
            "official_reasons": OfficialBankReason,
            "risk_factors": ModelRiskFactor,
            "recommendations": Recommendation,
        }[key]
        if any(not isinstance(x, expected_type) for x in decoded):
            raise ValueError(f"wrong assertion type in {key}")
        arrays[key] = decoded
    try:
        availability = ModelAvailability(_str(s["model_availability"], "model_availability"))
    except ValueError as exc:
        raise ValueError("invalid model availability enum") from exc
    revision_version = s["revision_version"]
    if type(revision_version) is not int:
        raise ValueError("revision_version must be an integer")
    model_version = s["model_version"]
    if model_version is not None and not isinstance(model_version, str):
        raise ValueError("model_version must be null or a string")
    snapshot = DecisionSnapshot(
        _str(s["decision_id"], "decision_id"),
        _str(s["revision_id"], "revision_id"),
        revision_version,
        _decision_datetime(s["decision_at"]),
        _str(s["snapshot_hash"], "snapshot_hash"),
        cast(tuple[VerifiedFact, ...], arrays["facts"]),
        cast(tuple[OfficialBankReason, ...], arrays["official_reasons"]),
        cast(tuple[ModelRiskFactor, ...], arrays["risk_factors"]),
        cast(tuple[Recommendation, ...], arrays["recommendations"]),
        availability,
        model_version,
        _str(s["profile_version"], "profile_version"),
        _str(s["policy_version"], "policy_version"),
        _str(s["catalog_version"], "catalog_version"),
    )
    if not isinstance(root["evidence"], list):
        raise ValueError("evidence must be an array")
    evidence_items = []
    for raw in root["evidence"]:
        d = _keys(
            raw,
            {
                "evidence_id",
                "decision_id",
                "source_id",
                "field_refs",
                "observed_at",
                "rule_or_formula",
                "version",
                "permission_id",
                "status",
            },
            "evidence",
        )
        try:
            status = EvidenceStatus(_str(d["status"], "status"))
        except ValueError as exc:
            raise ValueError("invalid evidence status enum") from exc
        evidence_items.append(
            EvidenceRecord(
                _str(d["evidence_id"], "evidence_id"),
                _str(d["decision_id"], "decision_id"),
                _str(d["source_id"], "source_id"),
                _str_tuple(d["field_refs"], "field_refs"),
                _datetime(d["observed_at"]),
                _str(d["rule_or_formula"], "rule_or_formula"),
                _str(d["version"], "version"),
                _str(d["permission_id"], "permission_id"),
                status,
            )
        )
    c = _keys(root["catalog"], {"version", "entries"}, "catalog")
    if not isinstance(c["entries"], list):
        raise ValueError("catalog entries must be an array")
    entries = []
    for raw in c["entries"]:
        d = _keys(raw, {"entry_id", "title", "explanation"}, "catalog entry")
        entries.append(
            CatalogEntry(
                _str(d["entry_id"], "entry_id"),
                _str(d["title"], "title"),
                _str(d["explanation"], "explanation"),
            )
        )
    catalog = ExplanationCatalog(_str(c["version"], "catalog version"), tuple(entries))
    if not isinstance(root["model_compatibility"], list):
        raise ValueError("model_compatibility must be an array")
    registry = []
    for raw in root["model_compatibility"]:
        d = _keys(
            raw,
            {"model_version", "profile_version", "catalog_version", "registry_version", "state"},
            "model compatibility",
        )
        try:
            state = ModelCompatibilityState(_str(d["state"], "state"))
        except ValueError as exc:
            raise ValueError("invalid model compatibility enum") from exc
        registry.append(
            ModelCompatibility(
                _str(d["model_version"], "model_version"),
                _str(d["profile_version"], "profile_version"),
                _str(d["catalog_version"], "catalog_version"),
                _str(d["registry_version"], "registry_version"),
                state,
            )
        )
    result = TypedExplanationMaterial(snapshot, tuple(evidence_items), catalog, tuple(registry))
    _validate_material(result)
    return result
