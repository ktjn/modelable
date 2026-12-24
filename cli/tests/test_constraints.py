from pathlib import Path

from modelable.compiler.render import render_mdl
from modelable.compiler.workspace import load_workspace
from modelable.emitters.json_schema import emit_json_schema
from modelable.parser.ir import UniqueConstraint
from modelable.parser.parse import parse_text_to_ir
from modelable.validation.semantic import validate_diagnostics


def test_constraints_round_trip_and_emit_json_schema(tmp_path: Path) -> None:
    source = tmp_path / "customer.mdl"
    source.write_text(
        """domain customer {
  owner: "customer-team"
  entity Customer @ 1 (additive) {
    @key
    customerId: uuid
    age: int constraint { min: 0, max: 150 }
    code: string constraint { min_length: 2, max_length: 8, pattern: "^[A-Z]+$" }
    tags: array<string> constraint { min_items: 1, unique_items: true }
  }
}""",
        encoding="utf-8",
    )
    workspace = load_workspace(source)
    assert not workspace.errors
    fields = workspace.mdl.domains[0].models["Customer"][0].fields
    assert [(item.kind, item.value) for item in fields[1].constraints] == [("min", 0), ("max", 150)]
    rendered = render_mdl(workspace.mdl)
    assert "constraint { min: 0, max: 150 }" in rendered
    artifacts = emit_json_schema(workspace, tmp_path / "out")
    customer = next(artifact for artifact in artifacts if artifact.ref == "customer.Customer@1")
    assert customer.content["properties"]["age"]["minimum"] == 0
    assert customer.content["properties"]["tags"]["uniqueItems"] is True


def test_named_enum_semantic_type_emits_as_reusable_enum(tmp_path: Path) -> None:
    source = tmp_path / "customer.mdl"
    source.write_text(
        """domain customer {
  owner: "customer-team"
  semantic CustomerStatus: enum(active, blocked)
  entity Customer @ 1 (additive) {
    @key
    customerId: uuid
    status: CustomerStatus
  }
}""",
        encoding="utf-8",
    )
    workspace = load_workspace(source)
    assert not workspace.errors
    artifact = next(item for item in emit_json_schema(workspace, tmp_path / "out") if item.ref == "customer.Customer@1")
    # Evolution plan E9: a nominal enum-backed semantic reference is a $ref
    # into a reusable named definition, not a re-inlined enum array.
    assert artifact.content["properties"]["status"] == {"$ref": "#/$defs/CustomerCustomerStatus"}
    assert artifact.content["$defs"]["CustomerCustomerStatus"] == {
        "title": "CustomerStatus",
        "type": "string",
        "enum": ["active", "blocked"],
    }


def test_versioned_enum_evolution_is_rendered_and_additive_removals_are_rejected(tmp_path: Path) -> None:
    source = tmp_path / "customer.mdl"
    source.write_text(
        """domain customer {
  owner: "customer-team"
  semantic CustomerStatus @ 1 (additive): enum(active, blocked)
  semantic CustomerStatus @ 2 (additive): enum(active)
}""",
        encoding="utf-8",
    )
    workspace = load_workspace(source)
    assert any("additive enum evolution removes values: blocked" in error.message for error in workspace.errors)
    assert "semantic CustomerStatus @ 1 (additive): enum(active, blocked)" in render_mdl(workspace.mdl)


def test_versioned_enum_additions_are_accepted(tmp_path: Path) -> None:
    source = tmp_path / "customer.mdl"
    source.write_text(
        """domain customer {
  owner: "customer-team"
  semantic CustomerStatus @ 1 (additive): enum(active)
  semantic CustomerStatus @ 2 (additive): enum(active, blocked)
}""",
        encoding="utf-8",
    )
    workspace = load_workspace(source)
    assert not workspace.errors


def test_constraints_unaffected_by_a_mapping_targeting_the_same_model(tmp_path: Path) -> None:
    """A 3.0 mapping carries only representation options; it must not change constraint semantics (C05, D3)."""
    without_source = tmp_path / "without" / "customer.mdl"
    without_source.parent.mkdir()
    without_text = """domain customer {
  owner: "customer-team"
  entity Customer @ 1 (additive) {
    @key
    customerId: uuid
    age: int constraint { min: 0, max: 150 }
  }
}"""
    without_source.write_text(without_text, encoding="utf-8")

    with_source = tmp_path / "with" / "customer.mdl"
    with_source.parent.mkdir()
    with_source.write_text(
        without_text.replace(
            "  }\n}",
            '  }\n  mapping Legacy for Customer @ 1 {\n    json { age as "customer_age" }\n  }\n}',
        ),
        encoding="utf-8",
    )

    without_ws = load_workspace(without_source)
    with_ws = load_workspace(with_source)
    assert without_ws.errors == []
    assert with_ws.errors == []
    without_fields = without_ws.mdl.domains[0].models["Customer"][0].fields
    with_fields = with_ws.mdl.domains[0].models["Customer"][0].fields
    assert without_fields == with_fields
    assert without_ws.semantic_mdl.domains[0].models["Customer"][0].fields == with_fields


def test_single_field_unique_annotation_round_trips_and_resolves_business_uniqueness() -> None:
    """`@unique` on a field is sugar for a one-element composite (T04, D3)."""
    mdl = parse_text_to_ir(
        """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    @unique
    confirmationCode: string
  }
}
"""
    )
    version = mdl.domains[0].models["Order"][0]

    field = next(f for f in version.fields if f.name == "confirmationCode")
    assert field.is_unique
    assert version.effective_unique_constraints() == [("confirmationCode",)]

    rendered = render_mdl(mdl)
    reparsed = parse_text_to_ir(rendered)
    assert reparsed.domains[0].models["Order"][0].effective_unique_constraints() == [("confirmationCode",)]


def test_composite_unique_declaration_is_independent_of_physical_indexes() -> None:
    """A declaration-level composite is business uniqueness, independent of any physical index (T04, D3)."""
    mdl = parse_text_to_ir(
        """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @unique(fields: [tenantId, externalId])
    @key orderId: uuid
    tenantId: string
    externalId: string
  }
  index Order @ 1 {
    secondary idx_tenant {
      key: [tenantId]
    }
  }
}
"""
    )
    version = mdl.domains[0].models["Order"][0]

    assert version.unique_constraints == [UniqueConstraint(fields=["tenantId", "externalId"])]
    assert version.effective_unique_constraints() == [("tenantId", "externalId")]
    assert mdl.domains[0].index_decls[0].secondary[0].unique is False

    rendered = render_mdl(mdl)
    reparsed = parse_text_to_ir(rendered)
    assert reparsed.domains[0].models["Order"][0].unique_constraints == version.unique_constraints


def test_unique_declaration_referencing_an_unknown_field_is_rejected() -> None:
    mdl = parse_text_to_ir(
        """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @unique(fields: [tenantId, missingField])
    @key orderId: uuid
    tenantId: string
  }
}
"""
    )

    diagnostics = validate_diagnostics(mdl)

    assert any("missingField" in d.message for d in diagnostics)


def test_both_single_and_composite_unique_constraints_coexist() -> None:
    mdl = parse_text_to_ir(
        """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @unique(fields: [tenantId, externalId])
    @key orderId: uuid
    @unique
    confirmationCode: string
    tenantId: string
    externalId: string
  }
}
"""
    )
    version = mdl.domains[0].models["Order"][0]

    assert sorted(version.effective_unique_constraints()) == [
        ("confirmationCode",),
        ("tenantId", "externalId"),
    ]
