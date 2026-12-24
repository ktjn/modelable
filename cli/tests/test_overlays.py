from __future__ import annotations

from pathlib import Path

import pytest

from modelable.overlays import OverlayConflictError, OverlayError, load_overlay, merge_scope_layers, parse_overlay


def test_overlay_resolution_uses_documented_precedence_and_provenance() -> None:
    document = parse_overlay(
        {
            "target": "csharp",
            "version": 1,
            "defaults": {"namespace": "Contracts", "name": "default"},
            "models": {
                "customer.Customer@*": {"name": "customer"},
                "customer.Customer@>=4,<7": {"name": "versioned"},
                "customer.Customer@6": {"name": "v6"},
            },
            "fields": {
                "customer.Customer@>=4,<7#customerId": {"property_name": "CustomerId"},
                "customer.Customer@6#customerId": {"property_name": "CustomerIdV2"},
            },
        }
    )

    result = document.resolve("customer.Customer@6", "customer.Customer@6#customerId")

    assert dict(result.values) == {
        "namespace": "Contracts",
        "name": "v6",
        "property_name": "CustomerIdV2",
    }
    assert result.provenance["name"] == "customer.Customer@6"
    assert result.provenance["property_name"] == "customer.Customer@6#customerId"


def test_overlay_range_is_not_copied_to_an_unmatched_version() -> None:
    document = parse_overlay(
        {
            "target": "sql-postgres",
            "version": 1,
            "models": {"customer.Customer@>=4,<7": {"table": "customers"}},
        }
    )

    assert document.resolve("customer.Customer@3").values == {}
    assert document.resolve("customer.Customer@6").values["table"] == "customers"
    assert document.resolve("customer.Customer@7").values == {}


def test_overlay_path_wildcard_matches_one_nested_segment() -> None:
    document = parse_overlay(
        {
            "target": "csharp",
            "version": 1,
            "fields": {
                "customer.Customer@>=4,<7#address.*": {"nullable": True},
                "customer.Customer@6#address.street": {"nullable": False},
            },
        }
    )

    street = document.resolve("customer.Customer@6", "customer.Customer@6#address.street")
    city = document.resolve("customer.Customer@6", "customer.Customer@6#address.city")
    name = document.resolve("customer.Customer@6", "customer.Customer@6#name")

    assert street.values["nullable"] is False
    assert city.values["nullable"] is True
    assert name.values == {}


def test_equal_specificity_conflicts_are_rejected() -> None:
    document = parse_overlay(
        {
            "target": "sql-postgres",
            "version": 1,
            "models": {
                "customer.Customer@>=4,<7": {"table": "customers"},
                "customer.Customer@>=5,<8": {"table": "customers_v2"},
            },
        }
    )

    with pytest.raises(OverlayConflictError, match="equal-specificity"):
        document.resolve("customer.Customer@6")


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"target": "sql-postgres"}, "positive integer"),
        ({"target": "sql-postgres", "version": 1, "extra": {}}, "unknown top-level"),
        ({"target": "sql-postgres", "version": 1, "models": {"Customer@1": {}}}, "invalid overlay selector"),
        ({"target": "sql-postgres", "version": 1, "fields": {"customer.Customer@1": {}}}, "requires a semantic path"),
    ],
)
def test_overlay_validation_rejects_malformed_input(data: dict[str, object], message: str) -> None:
    with pytest.raises(OverlayError, match=message):
        parse_overlay(data)


def test_overlay_loads_from_toml(tmp_path: Path) -> None:
    path = tmp_path / "postgres.toml"
    path.write_text(
        'target = "sql-postgres"\nversion = 1\n\n[models."customer.Customer@*"]\ntable = "customers"\n',
        encoding="utf-8",
    )

    document = load_overlay(path)

    assert document.path == path
    assert document.resolve("customer.Customer@1").values["table"] == "customers"


def test_overlay_rejects_noncanonical_or_reversed_ranges() -> None:
    for selector in (
        "customer.Customer@>=4, <7",
        "customer.Customer@>=7,<4",
        "customer.Customer@>=4,<4",
        "customer.Customer@04",
        "customer.Customer@==4",
        "customer.Customer@>=4,>=7",
    ):
        with pytest.raises(OverlayError):
            parse_overlay(
                {
                    "target": "sql-postgres",
                    "version": 1,
                    "models": {selector: {"table": "customers"}},
                }
            )


def test_merge_scope_layers_extracted_for_reuse_outside_overlays() -> None:
    """C06: the mapping-scope resolver reuses this core algorithm, not just overlays."""
    values, provenance = merge_scope_layers(
        {"name": "built-in"},
        [
            [({"name": "broad"}, "domain-mapping")],
            [({"name": "narrow", "using": "epochMicros"}, "field-mapping")],
        ],
    )
    assert values == {"name": "narrow", "using": "epochMicros"}
    assert provenance == {"name": "field-mapping", "using": "field-mapping"}


def test_merge_scope_layers_accepts_identical_duplicates_in_one_layer() -> None:
    values, _ = merge_scope_layers(
        {},
        [[({"naming": "snake_case"}, "a"), ({"naming": "snake_case"}, "b")]],
    )
    assert values == {"naming": "snake_case"}


def test_merge_scope_layers_rejects_conflicting_peers_in_either_order() -> None:
    for first, second in (("a", "b"), ("b", "a")):
        with pytest.raises(OverlayConflictError):
            merge_scope_layers(
                {},
                [
                    [
                        ({"naming": "snake_case"}, first),
                        ({"naming": "camelCase"}, second),
                    ]
                ],
            )


def test_named_mapping_selection_switches_and_restores_the_original_result() -> None:
    """Select default/Legacy/a second named representation; switching back restores
    the original result; unknown selections fail without substituting a mapping (C07, D1/D8)."""
    from modelable.compiler.workspace import WorkspaceDocumentSource, load_workspace_from_sources
    from modelable.registry.mapping_resolver import MappingSelectionError, explain_target_mapping

    text = """
    domain customer {
      owner: "test-team"
      entity Customer @ 1 (additive) {
        @key id: uuid
        legalName: string
      }
      mapping Legacy @ 3 for Customer @ 1 {
        json { legalName as "legal_name_legacy" }
      }
      mapping Modern @ 1 for Customer @ 1 {
        json { legalName as "legal_name_modern" }
      }
    }
    """
    workspace = load_workspace_from_sources(
        [WorkspaceDocumentSource(path=Path("customer.mdl"), uri="file:///customer.mdl", text=text)]
    )
    assert workspace.errors == []

    def resolved_name(selection: str | None) -> str:
        values, _ = explain_target_mapping(
            workspace.mdl, "customer", "Customer", 1, "json", mapping_selection=selection
        )["legalName"]
        return values["name"]

    with pytest.raises(MappingSelectionError, match="selection required"):
        resolved_name(None)

    first = resolved_name("Legacy")
    assert first == "legal_name_legacy"
    assert resolved_name("Modern") == "legal_name_modern"
    assert resolved_name("Legacy") == first

    with pytest.raises(MappingSelectionError, match="unknown mapping selection"):
        resolved_name("Ghost")


def test_versioned_mapping_name_requires_explicit_version_when_ambiguous() -> None:
    from modelable.compiler.workspace import WorkspaceDocumentSource, load_workspace_from_sources
    from modelable.registry.mapping_resolver import MappingSelectionError, explain_target_mapping

    text = """
    domain customer {
      owner: "test-team"
      entity Customer @ 1 (additive) {
        @key id: uuid
        legalName: string
      }
      mapping Legacy @ 3 for Customer @ 1 {
        json { legalName as "v3_name" }
      }
      mapping Legacy @ 5 for Customer @ 1 {
        json { legalName as "v5_name" }
      }
    }
    """
    workspace = load_workspace_from_sources(
        [WorkspaceDocumentSource(path=Path("customer.mdl"), uri="file:///customer.mdl", text=text)]
    )
    assert workspace.errors == []

    with pytest.raises(MappingSelectionError, match="ambiguous"):
        explain_target_mapping(workspace.mdl, "customer", "Customer", 1, "json", mapping_selection="Legacy")

    values_v3, _ = explain_target_mapping(
        workspace.mdl, "customer", "Customer", 1, "json", mapping_selection="Legacy@3"
    )["legalName"]
    values_v5, _ = explain_target_mapping(
        workspace.mdl, "customer", "Customer", 1, "json", mapping_selection="Legacy@5"
    )["legalName"]
    assert values_v3["name"] == "v3_name"
    assert values_v5["name"] == "v5_name"


def _single_entity_mdl(domain: str = "customer", entity: str = "Customer"):
    from modelable.parser.parse import parse_text_to_ir

    return parse_text_to_ir(
        f"""
domain {domain} {{
  owner: "test-team"
  entity {entity} @ 1 (additive) {{
    @key customerId: uuid
    legalName: string
  }}
}}
"""
    )


def test_overlay_conversion_translates_table_and_column_to_mapping_as() -> None:
    """D2: table/column (the only overlay keys any shipped emitter reads) convert to `as`."""
    from modelable.overlay_conversion import convert_overlay_to_mapping

    mdl = _single_entity_mdl()
    document = parse_overlay(
        {
            "target": "sql-postgres",
            "version": 1,
            "models": {"customer.Customer@1": {"table": "customers"}},
            "fields": {"customer.Customer@1#legalName": {"column": "legal_name"}},
        }
    )

    result = convert_overlay_to_mapping(document, mdl, mapping_name="FromOverlay")

    assert result.complete
    assert len(result.mappings) == 1
    mapping = result.mappings[0]
    assert mapping.for_declaration == "customer.Customer"
    assert mapping.for_version.version == 1
    target = mapping.targets[0]
    assert target.target == "sql-postgres"
    assert target.as_name == "customers"
    assert [f.field_path for f in target.fields] == ["legalName"]
    assert target.fields[0].as_name == "legal_name"


def test_overlay_conversion_reports_untranslatable_keys_without_dropping_them() -> None:
    from modelable.overlay_conversion import convert_overlay_to_mapping

    mdl = _single_entity_mdl()
    document = parse_overlay(
        {
            "target": "sql-postgres",
            "version": 1,
            "models": {"customer.Customer@1": {"nullable": True}},
        }
    )

    result = convert_overlay_to_mapping(document, mdl, mapping_name="FromOverlay")

    assert not result.complete
    assert any(item.key == "nullable" and item.value is True for item in result.untranslated)


def test_overlay_conversion_handles_wildcard_range_and_exact_selectors() -> None:
    """Convert wildcard, range and exact selectors (C08): each resolves to the
    concrete declared versions it actually covers, matching resolve_overlay."""
    from modelable.overlay_conversion import convert_overlay_to_mapping
    from modelable.parser.parse import parse_text_to_ir

    mdl = parse_text_to_ir(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
  }
  entity Customer @ 2 (additive) {
    @key customerId: uuid
  }
  entity Customer @ 3 (additive) {
    @key customerId: uuid
  }
}
"""
    )
    document = parse_overlay(
        {
            "target": "sql-postgres",
            "version": 1,
            "models": {
                "customer.Customer@*": {"table": "customers"},
                "customer.Customer@>=2,<4": {"table": "customers_v2"},
            },
        }
    )

    result = convert_overlay_to_mapping(document, mdl, mapping_name="FromOverlay")

    assert result.complete
    by_version = {m.for_version.version: m.targets[0].as_name for m in result.mappings}
    assert by_version == {1: "customers", 2: "customers_v2", 3: "customers_v2"}
    # Compare effective MDL settings with 2.x: resolve_overlay must agree for every version.
    for version, table_name in by_version.items():
        assert document.resolve(f"customer.Customer@{version}").values["table"] == table_name


def test_overlay_conversion_propagates_equal_specificity_conflicts() -> None:
    """Equal-rank conflicts never pass silently: the converter does not swallow them."""
    from modelable.overlay_conversion import convert_overlay_to_mapping
    from modelable.parser.parse import parse_text_to_ir

    mdl = parse_text_to_ir(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
  }
  entity Customer @ 2 (additive) {
    @key customerId: uuid
  }
  entity Customer @ 3 (additive) {
    @key customerId: uuid
  }
}
"""
    )
    # Equal-width overlapping ranges (both width 2) conflict at version 2, where both match.
    conflicting = parse_overlay(
        {
            "target": "sql-postgres",
            "version": 1,
            "models": {
                "customer.Customer@>=1,<3": {"table": "a"},
                "customer.Customer@>=2,<4": {"table": "b"},
            },
        }
    )
    with pytest.raises(OverlayConflictError):
        convert_overlay_to_mapping(conflicting, mdl, mapping_name="FromOverlay")
