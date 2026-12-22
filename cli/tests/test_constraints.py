from pathlib import Path

from modelable.compiler.render import render_mdl
from modelable.compiler.workspace import load_workspace
from modelable.emitters.json_schema import emit_json_schema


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
