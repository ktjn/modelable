from __future__ import annotations

import pytest

from modelable.emitters.targets import get_codegen_target
from modelable.extensions import (
    PROTOCOL,
    ExtensionDescriptor,
    ExtensionDescriptorError,
    advisory_capability_losses,
    required_capabilities,
    required_capabilities_by_declaration,
    validate_extension_admission,
    validate_extension_capabilities,
)
from modelable.parser.parse import parse_text_to_ir
from modelable.planner.protocol import PLAN_SCHEMA


def _descriptor(*capabilities: str) -> ExtensionDescriptor:
    return ExtensionDescriptor(
        protocol=PROTOCOL,
        id="test.target",
        version="test",
        accepted_plan_versions=("modelable.plan/v0",),
        capabilities=tuple(capabilities),
        configuration_schema=None,
        output_kinds=("artifact",),
        compatibility_support=False,
    )


def test_required_capabilities_are_canonical_and_derived_from_field_types() -> None:
    mdl = parse_text_to_ir(
        """
        domain orders {
          entity Order @ 1 (additive) {
            @key id: uuid
            labels: map<string, string>
            method: union<kind> { card: Card, bank: Bank }
          }
        }
        """
    )

    assert required_capabilities(mdl) == ("maps", "records", "unions")


def test_composite_keys_require_explicit_target_capability() -> None:
    mdl = parse_text_to_ir(
        """
        domain orders {
          entity OrderLine @ 1 (additive) {
            @key orderId: uuid
            @key lineNumber: int
          }
        }
        """
    )

    assert required_capabilities(mdl) == ("composite-keys", "records")
    validate_extension_capabilities(_descriptor("composite-keys", "records"), mdl)
    with pytest.raises(ExtensionDescriptorError, match="composite-keys"):
        validate_extension_capabilities(_descriptor("records"), mdl)


def test_enum_projection_fields_require_the_target_capability() -> None:
    mdl = parse_text_to_ir(
        """
        domain orders {
          semantic OrderStatus @ 1 (additive): enum(active, blocked)
          enum projection PublicStatus @ 1 (additive) from OrderStatus @ 1 pick(active)
          entity Order @ 1 (additive) {
            @key id: uuid
            status: PublicStatus
          }
        }
        """
    )

    assert required_capabilities(mdl) == ("enum-projections", "enums", "records", "semantic-types")
    validate_extension_capabilities(_descriptor("enum-projections", "enums", "records", "semantic-types"), mdl)
    with pytest.raises(ExtensionDescriptorError, match="enum-projections"):
        validate_extension_capabilities(_descriptor("enums", "records"), mdl)


def test_capability_validation_rejects_unsupported_requirements_deterministically() -> None:
    mdl = parse_text_to_ir(
        """
        domain orders {
          entity Order @ 1 (additive) {
            @key id: uuid
            method: union<kind> { card: Card, bank: Bank }
          }
        }
        """
    )

    with pytest.raises(
        ExtensionDescriptorError,
        match=r"target 'test\.target' does not support required capability 'unions'",
    ):
        validate_extension_capabilities(_descriptor("records"), mdl)


def test_capability_validation_accepts_all_required_capabilities() -> None:
    mdl = parse_text_to_ir(
        """
        domain orders {
          entity Order @ 1 (additive) {
            @key id: uuid
            labels: map<string, string>
          }
        }
        """
    )

    validate_extension_capabilities(_descriptor("maps", "records"), mdl)


def test_builtin_targets_advertise_capabilities_they_implement() -> None:
    assert "unions" in get_codegen_target("json-schema").extension_descriptor().capabilities
    assert "unions" in get_codegen_target("openapi").extension_descriptor().capabilities
    assert "unions" in get_codegen_target("rust").extension_descriptor().capabilities
    assert "unions" not in get_codegen_target("avro").extension_descriptor().capabilities
    assert "unions" not in get_codegen_target("typescript").extension_descriptor().capabilities
    assert "enum-projections" in get_codegen_target("json-schema").extension_descriptor().capabilities
    assert "enum-projections" in get_codegen_target("openapi").extension_descriptor().capabilities
    assert "enum-projections" in get_codegen_target("rust").extension_descriptor().capabilities
    assert "enum-projections" not in get_codegen_target("markdown").extension_descriptor().capabilities


def test_structured_targets_advertise_composite_key_capability() -> None:
    for target in (
        "json-schema",
        "openapi",
        "protobuf",
        "grpc",
        "sql-postgres",
        "sql-clickhouse",
        "odcs",
        "openmetadata",
        "markdown",
    ):
        assert "composite-keys" in get_codegen_target(target).extension_descriptor().capabilities
    assert "composite-keys" not in get_codegen_target("python").extension_descriptor().capabilities


def test_codegen_admission_rejects_composite_keys_for_unsupported_targets() -> None:
    mdl = parse_text_to_ir(
        """
        domain orders {
          entity OrderLine @ 1 (additive) {
            @key orderId: uuid
            @key lineNumber: int
          }
        }
        """
    )

    validate_extension_admission(
        get_codegen_target("sql-postgres").extension_descriptor(),
        mdl,
        plan_version=PLAN_SCHEMA,
    )
    with pytest.raises(ExtensionDescriptorError, match="composite-keys"):
        validate_extension_admission(
            get_codegen_target("python").extension_descriptor(),
            mdl,
            plan_version=PLAN_SCHEMA,
        )


def test_extension_admission_rejects_targets_without_compatibility_support() -> None:
    mdl = parse_text_to_ir(
        """
        domain orders {
          entity Order @ 1 (additive) { @key id: uuid }
        }
        """
    )

    with pytest.raises(ExtensionDescriptorError, match="does not support compatibility analysis"):
        validate_extension_admission(
            _descriptor("records"),
            mdl,
            plan_version=PLAN_SCHEMA,
            require_compatibility_support=True,
        )


def test_required_capabilities_are_attributed_to_the_declaration_that_needs_them() -> None:
    """Capability requirements are per declaration, not per workspace: a
    constraint on one model must not be reported as a requirement of its
    unrelated neighbours."""
    mdl = parse_text_to_ir(
        """
        domain logs {
          entity LogRecord @ 1 (additive) {
            @key logId: uuid
            timestampUnixNano: int constraint { min: 0 }
          }

          entity Severity @ 1 (additive) {
            @key severityId: uuid
            label: string
          }
        }
        """
    )

    by_declaration = required_capabilities_by_declaration(mdl)

    assert "constraints" in by_declaration["logs.LogRecord@1"]
    assert "constraints" not in by_declaration["logs.Severity@1"]
    assert "constraints" in required_capabilities(mdl)


def test_capability_rejection_names_the_declaration_requiring_the_capability() -> None:
    """The admission error must identify the offending declaration so an author
    can see which model to change, rather than only the workspace-wide gap."""
    mdl = parse_text_to_ir(
        """
        domain logs {
          entity LogRecord @ 1 (additive) {
            @key logId: uuid
            payload: map<string, string>
          }

          entity Severity @ 1 (additive) {
            @key severityId: uuid
            label: string
          }
        }
        """
    )

    with pytest.raises(ExtensionDescriptorError, match=r"logs\.LogRecord@1") as excinfo:
        validate_extension_capabilities(_descriptor("records"), mdl)

    assert "logs.Severity@1" not in str(excinfo.value)


def test_missing_constraints_capability_is_advisory_not_fatal() -> None:
    """A constraint is metadata a language target drops, not a structural shape it
    cannot emit, so it must not block admission. Structural capabilities still do."""
    mdl = parse_text_to_ir(
        """
        domain logs {
          entity LogRecord @ 1 (additive) {
            @key logId: uuid
            timestampUnixNano: int constraint { min: 0 }
          }
        }
        """
    )

    validate_extension_capabilities(_descriptor("records"), mdl)


def test_dropped_constraints_are_reported_as_an_emit_warning() -> None:
    """Dropping a constraint silently is what the admission gate existed to prevent,
    so the loss has to surface as a warning naming the declaration and the field."""
    mdl = parse_text_to_ir(
        """
        domain logs {
          entity LogRecord @ 1 (additive) {
            @key logId: uuid
            timestampUnixNano: int constraint { min: 0 }
          }

          entity Severity @ 1 (additive) {
            @key severityId: uuid
            label: string
          }
        }
        """
    )

    losses = advisory_capability_losses(_descriptor("records"), mdl)

    assert len(losses) == 1
    assert "EMIT008" in losses[0]
    assert "logs.LogRecord@1" in losses[0]
    assert "timestampUnixNano" in losses[0]
    assert "logs.Severity@1" not in losses[0]
    assert not advisory_capability_losses(_descriptor("records", "constraints"), mdl)


def test_structural_capabilities_still_block_admission() -> None:
    """The advisory carve-out is scoped to constraints only."""
    mdl = parse_text_to_ir(
        """
        domain orders {
          entity Order @ 1 (additive) {
            @key id: uuid
            method: union<kind> { card: Card, bank: Bank }
          }
        }
        """
    )

    with pytest.raises(ExtensionDescriptorError, match="unions"):
        validate_extension_capabilities(_descriptor("records"), mdl)
