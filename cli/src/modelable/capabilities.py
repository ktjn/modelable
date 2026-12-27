from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from modelable.emitters.sql import SQL_DIALECTS
from modelable.emitters.targets import CODEGEN_TARGETS
from modelable.parser.ir import ModelKind


class CapabilityStatus(StrEnum):
    """One of the five capability statuses exposed by Modelable."""

    implemented = "implemented"
    experimental = "experimental"
    deferred = "deferred"
    candidate = "candidate"
    removed = "removed"


@dataclass(frozen=True)
class Capability:
    name: str
    category: str
    status: CapabilityStatus
    description: str
    notes: str | None = None
    # Test references prove capability status against implementation. Historical
    # slice vocabulary is retained in docs/roadmap-archive-2026-08.md.
    test_refs: tuple[str, ...] = ()


@dataclass(frozen=True)
class CapabilityManifest:
    targets: tuple[Capability, ...]
    sql_dialects: tuple[Capability, ...]
    model_kinds: tuple[Capability, ...]
    annotations: tuple[Capability, ...]
    language_capabilities: tuple[Capability, ...]
    registry_capabilities: tuple[Capability, ...]
    deferred_features: tuple[Capability, ...]
    removed_features: tuple[Capability, ...] = ()

    def all(self) -> tuple[Capability, ...]:
        return (
            self.targets
            + self.sql_dialects
            + self.model_kinds
            + self.annotations
            + self.language_capabilities
            + self.registry_capabilities
            + self.deferred_features
            + self.removed_features
        )


_MODEL_KIND_DESCRIPTIONS: dict[str, str] = {
    "entity": "A model with a single stable identity, mutable over time",
    "aggregate": "A model composed of related entities under one consistency boundary",
    "event": "An immutable fact emitted at a point in time",
    "value": "A model with no independent identity, embedded within another model",
}

_ANNOTATION_DESCRIPTIONS: dict[str, str] = {
    "key": "Marks a field as the model's identity field",
    "pii": "Marks a field as personally identifiable information",
    "classification": "Sets a field's data-classification level",
    "deprecated": "Marks a field as deprecated in favor of a named replacement",
    "owner": "Attaches an owning team to a declaration",
    "server": "Marks a field as server-assigned, excluded from write models",
    "wire": "Attaches target-specific wire representation hints to a field",
    "pit_cutoff": "Attaches a point-in-time cutoff expression to a join",
    "latest_before": "Attaches a latest-before expression to a join",
    "latest_only": "Restricts a join to only the latest matching row",
    "custom": "Attaches an opaque, target-defined annotation",
}

_LANGUAGE_CAPABILITIES: tuple[Capability, ...] = (
    Capability(
        name="composite-keys",
        category="language_capability",
        status=CapabilityStatus.implemented,
        description="Ordered multiple @key fields on an entity or aggregate",
        notes=(
            "Core semantics, compatibility, browser/native conformance, and per-target "
            "capability admission are shipped. Targets without composite-key support "
            "reject compilation explicitly rather than dropping key components."
        ),
        test_refs=("test_semantic.py::test_composite_key_is_validated_as_an_ordered_key_set",),
    ),
)


_DEFERRED_FEATURES: tuple[Capability, ...] = (
    Capability(
        name="model-lifecycle-status",
        category="deferred_feature",
        status=CapabilityStatus.deferred,
        description="Draft, published, deprecated, and retired version status",
        notes=(
            "docs/architecture.md explicitly records that lifecycle status is not represented "
            "in the current stable grammar or IR. Lifecycle remains external metadata by design; see docs/architecture.md §8.3."
        ),
        test_refs=("test_capabilities.py::test_model_version_has_no_lifecycle_status_field",),
    ),
    Capability(
        name="nominal-semantic-types-beyond-rust",
        category="deferred_feature",
        status=CapabilityStatus.deferred,
        description="Preserving semantic-type nominal identity in targets other than Rust, Protobuf, and gRPC",
        notes=(
            "Other targets resolve a semantic type reference structurally today. "
            "Support remains target-specific and capability-negotiated; see docs/architecture.md §13.1. "
            "Not yet linked to a proving test; the intended output for each target needs "
            "target-specific scoping before implementation."
        ),
    ),
    Capability(
        name="workspace-registry",
        category="deferred_feature",
        status=CapabilityStatus.deferred,
        description="Workspace-level `registry {}` configuration",
        notes=(
            "Parses but is discarded before IR construction; has no effect on compilation. "
            "The disposition is retain + explicit DEFERRED diagnostic; see ROADMAP.md "
            "Parsed-but-deferred syntax."
        ),
        test_refs=("test_deferred_syntax.py::test_workspace_registry_block_produces_deferred_warning",),
    ),
    Capability(
        name="workspace-peers",
        category="deferred_feature",
        status=CapabilityStatus.deferred,
        description="Workspace-level `peers: [...]` federation declarations",
        notes=(
            "Parses but is discarded before IR construction; has no effect on compilation. "
            "Peer identifiers referenced elsewhere are checked by a separate editor-only text scan. "
            "The disposition is retain + explicit DEFERRED diagnostic; see ROADMAP.md Parsed-but-deferred syntax."
        ),
        test_refs=("test_deferred_syntax.py::test_workspace_peers_block_produces_deferred_warning",),
    ),
    Capability(
        name="consumer-declarations",
        category="deferred_feature",
        status=CapabilityStatus.deferred,
        description="Top-level `consumer {}` declarations",
        notes=(
            "Parses but is discarded before IR construction; consumer registration and impact analysis "
            "have no effect. Retained with DEFERRED diagnostics for language stability; compiled "
            "usage evidence is the preferred consumer signal."
        ),
        test_refs=("test_deferred_syntax.py::test_top_level_consumer_declaration_produces_deferred_warning",),
    ),
    Capability(
        name="subscriptions",
        category="deferred_feature",
        status=CapabilityStatus.deferred,
        description="Per-projection and top-level `subscription {}` declarations",
        notes=(
            "Parses but is discarded before IR construction; no runtime subscription behavior is implemented. "
            "Retained with explicit DEFERRED diagnostics; runtime execution remains outside the core roadmap."
        ),
        test_refs=(
            "test_deferred_syntax.py::test_top_level_subscription_declaration_produces_deferred_warning",
            "test_deferred_syntax.py::test_projection_subscription_block_produces_deferred_warning",
        ),
    ),
    Capability(
        name="materialisation",
        category="deferred_feature",
        status=CapabilityStatus.deferred,
        description="Per-projection `materialisation {}` declarations",
        notes=(
            "Parses but is discarded before IR construction; no runtime materialization is implemented. "
            "Retained with explicit DEFERRED diagnostics; runtime execution remains outside the core roadmap."
        ),
        test_refs=("test_deferred_syntax.py::test_projection_materialisation_block_produces_deferred_warning",),
    ),
    Capability(
        name="projection-event-operation-coverage-compatibility",
        category="deferred_feature",
        status=CapabilityStatus.deferred,
        description="Comparing event operation coverage between two projection versions",
        notes=(
            "AutoProjectionTarget.operations only exists on the pre-expansion `auto projections {}` declaration "
            "and is discarded during expansion; it is not present on the resulting ProjectionVersion to diff. "
            "Layered compatibility intentionally leaves this as a known deferred edge case. Not yet linked to a proving test."
        ),
    ),
)

_REMOVED_FEATURES: tuple[Capability, ...] = (
    Capability(
        name="binding-opaque-content",
        category="removed_feature",
        status=CapabilityStatus.removed,
        description="Unrecognized keys inside `binding {}` beyond `adapter`, `model`, and `table`",
        notes=(
            "Removed in Modelable 3.0 (M07, D4): an unsupported property is rejected with a located error naming "
            "it, rather than parsed and discarded. Deployment, broker and connection settings are outside the "
            "product boundary; keep them in the deployment tooling that applies them."
        ),
        test_refs=("test_deferred_syntax.py::test_binding_opaque_content_is_rejected_once_per_unsupported_property",),
    ),
)
"""Constructs Modelable 3.0 removed outright.

Reported separately from a deferred feature, which still parses and is
merely not acted on: a removed construct is rejected with a located error.
Keeping it in the manifest is what makes the rejection discoverable from
`modelable capabilities` rather than only from a failed compile.
"""

_REGISTRY_CAPABILITIES: tuple[Capability, ...] = (
    Capability(
        name="local-registry-snapshot",
        category="registry_capability",
        status=CapabilityStatus.implemented,
        description="Creates and verifies deterministic local lock/object snapshots",
        notes="Local source paths and explicit local Git refs are supported; network-backed source resolution is not included.",
        test_refs=(
            "test_registry_snapshot.py::test_resolve_writes_deterministic_lock_and_objects",
            "test_registry_snapshot.py::test_registry_resolve_uses_explicit_local_source_adapter",
            "test_registry_snapshot.py::test_registry_diff_uses_explicit_local_source_adapter",
            "test_registry_snapshot.py::test_registry_update_uses_explicit_local_source_adapter",
            "test_registry_snapshot.py::test_historical_snapshot_rebuilds_without_original_source",
            "test_registry_snapshot.py::test_git_source_adapter_loads_tracked_mdl_from_local_ref",
            "test_registry_snapshot.py::test_registry_cli_resolve_git_preserves_git_provenance",
            "test_registry_snapshot.py::test_update_rejects_changed_content_for_existing_identity",
        ),
    ),
    Capability(
        name="snapshot-provenance",
        category="registry_capability",
        status=CapabilityStatus.implemented,
        description="Records source provenance alongside content-addressed snapshot objects",
        notes="Provenance is evidence for a local or local-Git snapshot and does not authorize remote refresh.",
        test_refs=("test_registry_snapshot.py::test_resolve_writes_deterministic_lock_and_objects",),
    ),
    Capability(
        name="application-package-identity",
        category="registry_capability",
        status=CapabilityStatus.implemented,
        description="Exposes deterministic workspace application and package identities in usage evidence",
        notes="Identity is derived from explicit workspace and package names and is independent of source paths.",
        test_refs=(
            "test_registry_usage.py::test_usage_evidence_exposes_stable_application_and_package_ids",
            "test_usage_protocol.py::test_usage_protocol_round_trips_application_package_identity",
        ),
    ),
    Capability(
        name="offline-compiler-analysis",
        category="registry_capability",
        status=CapabilityStatus.implemented,
        description="Runs validation, compilation, compatibility, lineage, and usage analysis without registry refresh",
        notes="Network-backed integrations remain explicit commands or external adapters.",
        test_refs=("test_registry_offline.py::test_core_analysis_does_not_invoke_source_adapter_or_network",),
    ),
    Capability(
        name="snapshot-aware-impact",
        category="registry_capability",
        status=CapabilityStatus.implemented,
        description="Runs impact analysis with validated offline snapshots and usage manifests",
        notes="Policy findings are evaluated through the policy-evaluator boundary during snapshot updates.",
        test_refs=(
            "test_cli_impact.py::test_impact_can_load_dependents_from_an_offline_snapshot",
            "test_cli_impact.py::test_impact_includes_known_consumers_from_multiple_usage_manifests",
        ),
    ),
    Capability(
        name="consequence-graph-analysis",
        category="registry_capability",
        status=CapabilityStatus.implemented,
        description="Builds deterministic, validated consequence graphs from semantic and target findings",
        notes="Policy findings retain consequence status, reasons, and causal paths through the policy-evaluator boundary.",
        test_refs=(
            "test_consequence_protocol.py::test_consequence_graph_protocol_validates_and_serializes_deterministically",
        ),
    ),
    Capability(
        name="transitive-dependency-closure",
        category="registry_capability",
        status=CapabilityStatus.implemented,
        description="Resolves and pins direct and transitive dependencies from local mirrored sources",
        notes="Network-backed source adapters remain deferred.",
        test_refs=(
            "test_registry_snapshot.py::test_transitive_dependency_closure_rebuilds_offline_index",
            "test_registry_snapshot.py::test_local_source_adapter_loads_transitive_imported_mirrors",
        ),
    ),
    Capability(
        name="cross-application-consequence-analysis",
        category="registry_capability",
        status=CapabilityStatus.implemented,
        description="Aggregates usage manifests across applications and applies update consequences",
        notes="Impact analysis accepts repeatable validated usage manifests and emits deterministic consumer and artifact consequences for each known application.",
        test_refs=("test_cli_impact.py::test_impact_includes_known_consumers_from_multiple_usage_manifests",),
    ),
    Capability(
        name="policy-evaluator-boundary",
        category="registry_capability",
        status=CapabilityStatus.implemented,
        description="Evaluates staged semantic, usage, and consequence facts with structured policy findings",
        notes="Host-specific policy evaluators can block updates without grammar or semantic-IR changes.",
        test_refs=(
            "test_registry_snapshot.py::test_blocked_action_policy_returns_structured_findings",
            "test_registry_snapshot.py::test_update_accepts_a_policy_evaluator_over_snapshot_diff",
        ),
    ),
)


def build_capability_manifest() -> CapabilityManifest:
    targets = tuple(
        Capability(
            name=target.name,
            category="target",
            status=CapabilityStatus.implemented if target.status == "implemented" else CapabilityStatus.deferred,
            description=target.description,
        )
        for target in CODEGEN_TARGETS
    )
    sql_dialects = tuple(
        Capability(
            name=dialect.name,
            category="sql_dialect",
            status=CapabilityStatus.implemented,
            description=dialect.description,
        )
        for dialect in SQL_DIALECTS
    )
    model_kinds = tuple(
        Capability(
            name=kind.value,
            category="model_kind",
            status=CapabilityStatus.implemented,
            description=_MODEL_KIND_DESCRIPTIONS[kind.value],
        )
        for kind in ModelKind
    )
    annotations = tuple(
        Capability(
            name=name,
            category="annotation",
            status=CapabilityStatus.implemented,
            description=description,
        )
        for name, description in _ANNOTATION_DESCRIPTIONS.items()
    )
    return CapabilityManifest(
        targets=targets,
        sql_dialects=sql_dialects,
        model_kinds=model_kinds,
        annotations=annotations,
        language_capabilities=_LANGUAGE_CAPABILITIES,
        registry_capabilities=_REGISTRY_CAPABILITIES,
        deferred_features=_DEFERRED_FEATURES,
        removed_features=_REMOVED_FEATURES,
    )
