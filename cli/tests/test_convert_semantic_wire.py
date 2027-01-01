"""Convert a semantic declaration's inline `@wire` into a mapping (M02d, D1/D2/D6).

C27 built the destination -- a mapping target block's declaration-scope `type`
and `using`. This performs the move, under the same equivalence gate M02a
established for a field's hints: the declaration's semantic-only signature must
be unchanged and every verified target's artifact bytes identical, except where
the difference is provably confined to an embedded legacy signature or to the
echoed metadata of the hint being removed.

A semantic declaration is the last `@wire` scope without a conversion, and the
annotation is only ever at declaration scope there, so the translation table is
two entries wide: `rust.type` becomes `rust { type "..." }` and `json: "number"`
becomes `json { using number }`. Anything else is refused with its reason rather
than partially converted.
"""

from pathlib import Path

import pytest

from modelable.compiler.workspace import load_workspace
from modelable.refactor.convert_semantic_wire import (
    _translate,
    apply_convert_semantic_wire,
    convert_semantic_wire,
    discover_semantic_wire_annotations,
)
from modelable.refactor.convert_wire import ConvertWireError

_RUST = """domain events {
  owner: "events-team"

  @wire(rust.type: "jiff::Timestamp")
  semantic When: timestamp

  entity Span @ 1 (additive) {
    @key
    spanId: uuid
    startedAt: When
  }
}
"""

_JSON = """domain events {
  owner: "events-team"

  @wire(json: "number")
  semantic Big: int

  entity Span @ 1 (additive) {
    @key
    spanId: uuid
    total: Big
  }
}
"""


def _workspace(root: Path, source: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "events.mdl").write_text(source, encoding="utf-8")
    return root


def test_a_rust_type_annotation_becomes_a_declaration_scope_mapping(tmp_path: Path) -> None:
    root = _workspace(tmp_path, _RUST)

    result = convert_semantic_wire(root, "events", "When", 0)

    block = next(item for item in result.mapping.targets if item.target == "rust")
    assert block.physical_type == "jiff::Timestamp"
    assert block.fields == []
    assert "@wire(" not in result.changes[root / "events.mdl"]
    assert 'type "jiff::Timestamp"' in result.changes[root / "events.mdl"]


def test_a_json_encoding_annotation_becomes_a_declaration_scope_mapping(tmp_path: Path) -> None:
    root = _workspace(tmp_path, _JSON)

    result = convert_semantic_wire(root, "events", "Big", 0)

    block = next(item for item in result.mapping.targets if item.target == "json")
    assert block.using == "number"
    assert "@wire(" not in result.changes[root / "events.mdl"]


def test_a_versioned_declaration_converts_at_its_own_version(tmp_path: Path) -> None:
    root = _workspace(tmp_path, _RUST.replace("semantic When: timestamp", "semantic When @ 3: timestamp"))

    result = convert_semantic_wire(root, "events", "When", 3)

    assert "mapping WhenJson for When @ 3" in result.changes[root / "events.mdl"]


def test_discovery_lists_every_annotated_semantic_declaration(tmp_path: Path) -> None:
    source = _RUST.removesuffix("}\n") + '\n  @wire(json: "number")\n  semantic Big: int\n}\n'
    root = _workspace(tmp_path, source)
    assert discover_semantic_wire_annotations({root / "events.mdl": source}) == [
        ("events", "When", 0),
        ("events", "Big", 0),
    ]


def test_discovery_ignores_an_unannotated_declaration(tmp_path: Path) -> None:
    source = _RUST.replace('  @wire(rust.type: "jiff::Timestamp")\n', "")
    _workspace(tmp_path, source)

    assert discover_semantic_wire_annotations({tmp_path / "events.mdl": source}) == []


def test_apply_writes_the_conversion_and_reloads_clean(tmp_path: Path) -> None:
    root = _workspace(tmp_path, _RUST)

    apply_convert_semantic_wire(root, "events", "When", 0)

    written = (root / "events.mdl").read_text(encoding="utf-8")
    assert "@wire(" not in written
    assert 'type "jiff::Timestamp"' in written
    assert not load_workspace(root).errors


def test_an_option_the_validator_rejects_never_reaches_the_conversion(tmp_path: Path) -> None:
    """A semantic declaration accepts only `rust.type` and `json: "number"`, so
    every other option fails validation before the conversion sees it: the
    refusal is the workspace's own diagnostic, not an invented mapping."""
    root = _workspace(tmp_path, _RUST.replace('rust.type: "jiff::Timestamp"', 'rust.case: "snake_case"'))

    with pytest.raises(ConvertWireError) as error:
        convert_semantic_wire(root, "events", "When", 0)

    assert "workspace has validation errors" in str(error.value)
    assert "only supports the rust.type option" in str(error.value)


def test_the_translation_table_names_an_option_it_cannot_move() -> None:
    """The guard behind that: no loadable workspace can reach it today, so it is
    exercised directly rather than left unverified. It is what keeps a future
    widening of the annotation's own vocabulary from being converted into a
    mapping that does not mean the same thing."""
    blocks, untranslatable = _translate({"rust": {"case": "snake_case"}, "json": {"": "string"}})

    assert blocks == {}
    assert untranslatable == ["json: 'string'", "rust.case: 'snake_case'"]


def test_a_declaration_without_an_annotation_is_refused(tmp_path: Path) -> None:
    root = _workspace(tmp_path, _RUST.replace('  @wire(rust.type: "jiff::Timestamp")\n', ""))

    with pytest.raises(ConvertWireError) as error:
        convert_semantic_wire(root, "events", "When", 0)

    assert "nothing to convert" in str(error.value)


def test_an_unknown_declaration_is_refused(tmp_path: Path) -> None:
    root = _workspace(tmp_path, _RUST)

    with pytest.raises(ConvertWireError) as error:
        convert_semantic_wire(root, "events", "Missing", 0)

    assert "not found" in str(error.value)


@pytest.mark.parametrize("source,name", [(_RUST, "When"), (_JSON, "Big")], ids=["rust", "json"])
def test_the_conversion_preserves_every_verified_target(tmp_path: Path, source: str, name: str) -> None:
    """The gate itself: `convert_semantic_wire` only returns when every target's
    artifacts matched, so a successful call is the assertion. Recorded here
    explicitly so a weakened gate fails a test rather than passing quietly."""
    root = _workspace(tmp_path / name, source)

    result = convert_semantic_wire(root, "events", name, 0)

    assert result.semantic_signature
    assert result.legacy_signature_before != result.legacy_signature_after


_BOTH = """domain events {
  owner: "events-team"

  @wire(rust.type: "jiff::Timestamp")
  semantic When: timestamp

  entity Span @ 1 (additive) {
    @key
    spanId: uuid
    @wire(json: "string")
    total: int
    startedAt: When
  }
}
"""


def test_migrate_preview_lists_a_semantic_conversion(tmp_path: Path) -> None:
    """A conversion nobody can invoke is not a migration: `migrate --preview`
    discovers the semantic scope beside the field one."""
    from modelable.refactor.plan_migration import preview_migration

    root = _workspace(tmp_path, _RUST)

    preview = preview_migration(root)

    entry = next(item for item in preview.wire_conversions if item.declaration == "When")
    assert entry.scope == "semantic"
    assert entry.ready, entry.error
    assert entry.acceptance_key


def test_migrate_apply_writes_a_semantic_conversion(tmp_path: Path) -> None:
    from modelable.refactor.apply_migration import apply_migration
    from modelable.refactor.plan_migration import preview_migration

    root = _workspace(tmp_path, _RUST)
    keys = [entry.acceptance_key for entry in preview_migration(root).wire_conversions]

    apply_migration(root, accept=keys)

    written = (root / "events.mdl").read_text(encoding="utf-8")
    assert "@wire(" not in written
    assert 'type "jiff::Timestamp"' in written
    assert not load_workspace(root).errors


def test_both_scopes_convert_in_one_batch(tmp_path: Path) -> None:
    """The two scopes share a file, so each conversion's own gate has to hold
    after the other's write -- which is why apply recomputes against disk."""
    from modelable.refactor.apply_migration import apply_migration
    from modelable.refactor.plan_migration import preview_migration

    root = _workspace(tmp_path, _BOTH)
    preview = preview_migration(root)
    assert {entry.scope for entry in preview.wire_conversions} == {"semantic", "declaration"}

    apply_migration(root, accept=[entry.acceptance_key for entry in preview.wire_conversions])

    written = (root / "events.mdl").read_text(encoding="utf-8")
    assert "@wire(" not in written
    assert 'type "jiff::Timestamp"' in written
    assert "total using string" in written
    assert not load_workspace(root).errors
