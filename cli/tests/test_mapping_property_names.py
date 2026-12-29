"""TypeScript and C# resolve a property name through the mapping system.

T06 made `json-schema`'s property name mapping-aware; T07/T08 made TypeScript's
and C#'s *numeric representation* mapping-aware but left their property names
reading only the field's own source name and a declaration-level
`@wire(json.fieldCase: ...)`. M02a recorded that gap as one of the two defects
blocking conversion of a declaration-level `fieldCase` into a mapping.
"""

from pathlib import Path

import pytest
from helpers import legacy_intake_errors

from modelable.compiler.workspace import load_workspace
from modelable.emitters.csharp import emit_csharp
from modelable.emitters.json_schema import emit_json_schema
from modelable.emitters.typescript import emit_typescript

_RENAMED = """domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key
    orderId: uuid
    totalCount: int
    otherCount: int
  }
  mapping OrderJson for Order @ 1 {
    json { totalCount as "grand_total" }
  }
}
"""

_RENAMED_UNDER_FIELD_CASE = """domain orders {
  owner: "orders-team"
  @wire(json.fieldCase: "snake_case")
  entity Order @ 1 (additive) {
    @key
    orderId: uuid
    totalCount: int
    otherCount: int
  }
  mapping OrderJson for Order @ 1 {
    json { totalCount as "grand_total" }
  }
}
"""


def _workspace(root: Path, source: str):
    (root / "orders.mdl").write_text(source, encoding="utf-8")
    workspace = load_workspace(root)
    assert not legacy_intake_errors(workspace)
    return workspace


def _artifact(artifacts, ref: str) -> str:
    return next(item for item in artifacts if item.ref == ref).content


def test_typescript_uses_a_mapping_as_for_the_property_name(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path, _RENAMED)

    content = _artifact(emit_typescript(workspace, tmp_path / "out"), "orders.Order@1")

    assert "grand_total" in content
    assert "totalCount" not in content
    assert "otherCount" in content


def test_csharp_uses_a_mapping_as_for_the_property_name(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path, _RENAMED)

    content = _artifact(emit_csharp(workspace, tmp_path / "out"), "orders.Order@1")

    assert '"grand_total"' in content
    assert '"totalCount"' not in content


def test_a_mapping_as_wins_over_a_declaration_field_case(tmp_path: Path) -> None:
    """Explicit `as` always beats a computed naming convention (C06)."""
    workspace = _workspace(tmp_path, _RENAMED_UNDER_FIELD_CASE)

    typescript = _artifact(emit_typescript(workspace, tmp_path / "out"), "orders.Order@1")
    csharp = _artifact(emit_csharp(workspace, tmp_path / "out"), "orders.Order@1")

    assert "grand_total" in typescript
    assert "total_count" not in typescript
    assert "other_count" in typescript
    assert '"grand_total"' in csharp
    assert '"total_count"' not in csharp


def test_every_target_agrees_on_the_resolved_property_name(tmp_path: Path) -> None:
    """json-schema, TypeScript and C# must not disagree about one field's
    serialized name -- the inconsistency M02a found between them."""
    workspace = _workspace(tmp_path, _RENAMED)

    schema = _artifact(emit_json_schema(workspace, tmp_path / "out"), "orders.Order@1")
    typescript = _artifact(emit_typescript(workspace, tmp_path / "out"), "orders.Order@1")
    csharp = _artifact(emit_csharp(workspace, tmp_path / "out"), "orders.Order@1")

    assert "grand_total" in schema["properties"]
    assert "grand_total" in schema["required"]
    assert "grand_total" in typescript
    assert '"grand_total"' in csharp


def test_a_workspace_without_a_mapping_is_unaffected(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path, _RENAMED.replace('    json { totalCount as "grand_total" }\n', ""))

    typescript = _artifact(emit_typescript(workspace, tmp_path / "out"), "orders.Order@1")
    csharp = _artifact(emit_csharp(workspace, tmp_path / "out"), "orders.Order@1")

    assert "totalCount" in typescript
    assert '"totalCount"' in csharp


_FIELD_CASE_ONLY = """domain orders {
  owner: "orders-team"
  @wire(json.fieldCase: "snake_case")
  entity Order @ 1 (additive) {
    @key
    orderId: uuid
    totalCount: int
  }
}
"""


def test_json_schema_honours_a_declaration_field_case(tmp_path: Path) -> None:
    """json-schema ignored a declaration-level `@wire(json.fieldCase: ...)`
    entirely, emitting the source name where TypeScript, C# and rust emit the
    cased one -- so one field's serialized name disagreed across targets."""
    workspace = _workspace(tmp_path, _FIELD_CASE_ONLY)

    schema = _artifact(emit_json_schema(workspace, tmp_path / "out"), "orders.Order@1")
    typescript = _artifact(emit_typescript(workspace, tmp_path / "out"), "orders.Order@1")

    assert "total_count" in schema["properties"]
    assert "totalCount" not in schema["properties"]
    assert "total_count" in schema["required"]
    assert "total_count" in typescript


def test_two_competing_mappings_fail_emission_rather_than_picking_one(tmp_path: Path) -> None:
    """Name resolution never silently prefers one of two equal-scope mappings.

    Recorded while pinning this slice's failure mode: the conflict surfaces at
    emission, not from `load_workspace`, so `modelable validate` reports no
    error for a workspace whose compile then fails.
    """
    from modelable.registry.mapping_resolver import MappingSelectionError

    workspace = _workspace(
        tmp_path,
        _RENAMED.replace(
            'mapping OrderJson for Order @ 1 {\n    json { totalCount as "grand_total" }\n  }',
            'mapping A for Order @ 1 {\n    json { totalCount as "one" }\n  }\n'
            '  mapping B for Order @ 1 {\n    json { totalCount as "two" }\n  }',
        ),
    )

    with pytest.raises(MappingSelectionError, match="selection required"):
        emit_json_schema(workspace, tmp_path / "out")
