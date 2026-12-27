from modelable.capabilities import Capability, CapabilityStatus, build_capability_manifest


def test_manifest_targets_match_the_codegen_registry():
    from modelable.emitters.targets import CODEGEN_TARGETS

    manifest = build_capability_manifest()

    manifest_names = {capability.name for capability in manifest.targets}
    registry_names = {target.name for target in CODEGEN_TARGETS}
    assert manifest_names == registry_names


def test_manifest_sql_dialects_match_the_sql_registry():
    from modelable.emitters.sql import SQL_DIALECTS

    manifest = build_capability_manifest()

    manifest_names = {capability.name for capability in manifest.sql_dialects}
    registry_names = {dialect.name for dialect in SQL_DIALECTS}
    assert manifest_names == registry_names


def test_manifest_model_kinds_match_model_kind_enum():
    from modelable.parser.ir import ModelKind

    manifest = build_capability_manifest()

    manifest_names = {capability.name for capability in manifest.model_kinds}
    enum_names = {kind.value for kind in ModelKind}
    assert manifest_names == enum_names


def test_manifest_annotations_include_all_eleven_kinds():
    manifest = build_capability_manifest()

    manifest_names = {capability.name for capability in manifest.annotations}
    assert manifest_names == {
        "key",
        "pii",
        "classification",
        "deprecated",
        "owner",
        "server",
        "wire",
        "pit_cutoff",
        "latest_before",
        "latest_only",
        "custom",
    }


def test_manifest_marks_composite_keys_as_implemented_language_capability():
    manifest = build_capability_manifest()

    capabilities = {capability.name: capability for capability in manifest.language_capabilities}
    composite = capabilities["composite-keys"]
    assert composite.status is CapabilityStatus.implemented
    assert composite.category == "language_capability"
    assert composite.test_refs


def test_manifest_deferred_features_are_all_status_deferred():
    manifest = build_capability_manifest()

    assert manifest.deferred_features
    assert all(capability.status is CapabilityStatus.deferred for capability in manifest.deferred_features)
    assert all(capability.notes for capability in manifest.deferred_features)


def test_manifest_deferred_features_include_deferred_syntax_constructs():
    manifest = build_capability_manifest()

    manifest_names = {capability.name for capability in manifest.deferred_features}
    assert manifest_names >= {
        "workspace-registry",
        "workspace-peers",
        "consumer-declarations",
        "subscriptions",
        "materialisation",
    }


def test_manifest_reports_removed_constructs_separately():
    """A removed construct is rejected with a located error, unlike a deferred
    one, which still parses and is merely not acted on (M07, D4)."""
    manifest = build_capability_manifest()

    removed = {capability.name: capability for capability in manifest.removed_features}
    assert "binding-opaque-content" in removed
    assert removed["binding-opaque-content"].status is CapabilityStatus.removed
    assert removed["binding-opaque-content"].test_refs
    assert "binding-opaque-content" not in {capability.name for capability in manifest.deferred_features}


def test_manifest_all_returns_every_capability_across_categories():
    manifest = build_capability_manifest()

    total = len(manifest.all())
    expected = (
        len(manifest.targets)
        + len(manifest.sql_dialects)
        + len(manifest.model_kinds)
        + len(manifest.annotations)
        + len(manifest.language_capabilities)
        + len(manifest.registry_capabilities)
        + len(manifest.deferred_features)
        + len(manifest.removed_features)
    )
    assert total == expected
    assert total > 0


def test_capability_status_has_the_plans_five_values():
    assert {status.value for status in CapabilityStatus} == {
        "implemented",
        "experimental",
        "deferred",
        "candidate",
        "removed",
    }


def test_capability_is_a_plain_frozen_record():
    capability = Capability(name="x", category="target", status=CapabilityStatus.implemented, description="d")
    assert capability.notes is None


def test_compile_command_target_choices_match_the_manifest():
    from click.testing import CliRunner

    from modelable.cli import cli

    result = CliRunner().invoke(cli, ["compile", "--help"])
    manifest = build_capability_manifest()
    implemented_target_names = {
        capability.name for capability in manifest.targets if capability.status.value == "implemented"
    }

    for name in implemented_target_names:
        assert name in result.output, f"{name} is implemented but missing from `compile --help`"


def test_manifest_deferred_features_include_projection_event_operation_coverage():
    manifest = build_capability_manifest()

    manifest_names = {capability.name for capability in manifest.deferred_features}
    assert "projection-event-operation-coverage-compatibility" in manifest_names


def test_registry_capability_scope_is_explicit():
    manifest = build_capability_manifest()
    capabilities = {capability.name: capability for capability in manifest.registry_capabilities}

    assert capabilities["local-registry-snapshot"].status is CapabilityStatus.implemented
    assert capabilities["snapshot-provenance"].status is CapabilityStatus.implemented
    assert capabilities["offline-compiler-analysis"].status is CapabilityStatus.implemented
    assert capabilities["transitive-dependency-closure"].status is CapabilityStatus.implemented
    cross_application = capabilities["cross-application-consequence-analysis"]
    assert cross_application.status is CapabilityStatus.implemented

    policy = capabilities["policy-evaluator-boundary"]
    assert policy.status is CapabilityStatus.implemented
    assert policy.test_refs == (
        "test_registry_snapshot.py::test_blocked_action_policy_returns_structured_findings",
        "test_registry_snapshot.py::test_update_accepts_a_policy_evaluator_over_snapshot_diff",
    )


def test_manifest_declares_consequence_graph_coverage():
    manifest = build_capability_manifest()
    capabilities = {capability.name: capability for capability in manifest.registry_capabilities}

    consequence = capabilities["consequence-graph-analysis"]
    assert consequence.status is CapabilityStatus.implemented
    assert consequence.category == "registry_capability"
    assert consequence.test_refs == (
        "test_consequence_protocol.py::test_consequence_graph_protocol_validates_and_serializes_deterministically",
    )


def test_model_version_has_no_lifecycle_status_field():
    """Proves the "model-lifecycle-status" capability's deferred status:
    ModelVersion carries no draft/published/deprecated/retired state, only
    `change_kind` (additive/breaking) -- the version-bump classification,
    a different concept from lifecycle status.
    """
    from modelable.parser.ir import ModelVersion

    fields = set(ModelVersion.model_fields)
    assert "status" not in fields
    assert "lifecycle" not in fields
    assert "change_kind" in fields


def test_compiler_reference_target_capability_matrix_matches_codegen_targets():
    from pathlib import Path

    from modelable.emitters.targets import CODEGEN_TARGETS

    doc = (Path(__file__).resolve().parents[2] / "docs" / "compiler-reference.md").read_text(encoding="utf-8")
    section = doc.split("## Target capability matrix", 1)[1]
    rows: dict[str, tuple[str, tuple[str, ...], bool]] = {}
    for line in section.splitlines():
        stripped = line.strip()
        if not stripped.startswith("| `"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        assert len(cells) == 4, f"Unexpected matrix row format: {line}"
        name = cells[0].strip("`")
        kind = cells[1].strip("`")
        caps = tuple(sorted(part.strip().strip("`") for part in cells[2].split(",") if part.strip()))
        compat = cells[3] == "yes"
        rows[name] = (kind, caps, compat)

    expected = {
        target.name: (
            target.kind,
            tuple(sorted(target.capabilities)),
            target.supports_compat_check,
        )
        for target in CODEGEN_TARGETS
    }
    assert rows == expected
