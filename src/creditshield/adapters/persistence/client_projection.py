"""Pure bridge from an immutable typed envelope to a current-policy client view.

This adapter is not evidence persistence, an API integration, or a provenance
approval mechanism. The envelope is untrusted input: its embedded catalog and
evidence are not authenticated by this codec. The caller must ensure those
inputs come from trusted sources and apply current Core policy on every GET.
It never derives VerifiedFacts from raw feature snapshots or bank metadata.
"""

from __future__ import annotations

from collections.abc import Mapping

from creditshield.adapters.persistence.typed_projection_codec import (
    deserialize_typed_material,
)
from creditshield.core.explanations import (
    ClientProjection,
    DisclosurePolicy,
    explain,
    project_client,
)


class UntrustedProjectionMaterial(ValueError):
    """The supplied immutable projection envelope failed validation or binding."""


def build_client_projection(
    payload: Mapping[str, object],
    *,
    expected_decision_id: str,
    expected_revision_id: str,
    expected_revision_version: int,
    expected_profile_version: str,
    expected_snapshot_hash: str,
    current_policy: DisclosurePolicy,
) -> ClientProjection:
    """Decode and re-evaluate immutable typed material under the current Core policy.

    Each invocation decodes afresh, calls Core ``explain`` and then delegates
    the public projection to Core ``project_client``. This preserves its
    current-policy re-filtering, model-registry binding and verification gate.
    No result or filtered view is cached. No raw feature or bank metadata is
    promoted to evidence or facts; callers remain responsible for trusted
    catalog/evidence provenance and current policy selection on every GET.
    """

    if not isinstance(current_policy, DisclosurePolicy):
        raise UntrustedProjectionMaterial("current_policy must be a DisclosurePolicy")
    if not isinstance(payload, Mapping):
        raise UntrustedProjectionMaterial("projection payload must be a mapping")
    try:
        material = deserialize_typed_material(
            dict(payload),
            expected_decision_id=expected_decision_id,
            expected_revision_id=expected_revision_id,
            expected_revision_version=expected_revision_version,
            expected_profile_version=expected_profile_version,
            expected_snapshot_hash=expected_snapshot_hash,
        )
        result = explain(
            material.snapshot,
            current_policy,
            material.catalog,
            material.evidence,
            material.model_compatibility,
        )
        return project_client(
            result,
            material.evidence,
            current_policy,
            material.catalog,
            material.model_compatibility,
        )
    except (TypeError, ValueError, KeyError) as exc:
        raise UntrustedProjectionMaterial(
            "projection material is untrusted or incompatible"
        ) from exc
