"""Inline `@wire(json: ...)` to `mapping` conversion (M02a, D1/D2/D6).

Closes the second of the three blockers the Observable consumer-check record
lists against consumer-check step 3: a workspace whose only 2.x representation
syntax is inline `@wire` had no automated migration path at all, and
`modelable migrate --preview` could not even see it.
"""

from pathlib import Path

import pytest

from modelable.compiler.workspace import load_workspace
from modelable.emitters.rust import emit_rust
from modelable.refactor.convert_wire import (
    WIRE_CONTRACT_TARGETS,
    ConvertWireError,
    apply_convert_wire,
    convert_wire,
    discover_wire_annotations,
)

WIRE_TARGETS = WIRE_CONTRACT_TARGETS


def _write(root: Path, source: str) -> None:
    (root / "orders.mdl").write_text(source, encoding="utf-8")


_FIELD_ENCODING = """domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key
    orderId: uuid
    @wire(json: "number")
    amount: u64
  }
}
"""

_DECLARATION_FIELD_CASE = """domain orders {
  owner: "orders-team"
  @wire(json.fieldCase: "camelCase")
  entity Order @ 1 (additive) {
    @key
    orderId: uuid
    total_amount: int
  }
}
"""

_NATIVE_TYPE = """domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key
    orderId: uuid
    @wire(rust.type: "u32")
    amount: int constraint { min: 0, max: 100 }
  }
}
"""

# Every clickhouse encoding converts since C20, so the untranslatable example is
# a json modifier with no mapping equivalent: `json.overrides` renames individual
# enum members, which no `as`/`using`/`type` option expresses.
_UNTRANSLATABLE = """domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key
    orderId: uuid
    @wire(json.overrides: { Active: "active", Closed: "closed" })
    status: enum(Active, Closed)
  }
}
"""


def test_discovery_finds_every_declaration_carrying_a_json_wire_hint(tmp_path: Path) -> None:
    _write(tmp_path, _FIELD_ENCODING)

    workspace = load_workspace(tmp_path)
    sources = {source.path: source.text for source in workspace.sources if source.path is not None}

    assert discover_wire_annotations(sources) == [("orders", "Order", 1)]


def test_discovery_finds_a_declaration_carrying_only_a_native_type_hint(tmp_path: Path) -> None:
    """Discovery covered only `json` hints until M02b gave a native type a
    mapping destination; such a declaration is now eligible for conversion."""
    _write(tmp_path, _NATIVE_TYPE)

    workspace = load_workspace(tmp_path)
    sources = {source.path: source.text for source in workspace.sources if source.path is not None}

    assert discover_wire_annotations(sources) == [("orders", "Order", 1)]


def test_converting_a_field_encoding_hint_produces_an_equivalent_mapping(tmp_path: Path) -> None:
    _write(tmp_path, _FIELD_ENCODING)

    result = convert_wire(tmp_path, "orders", "Order", 1, targets=WIRE_TARGETS)

    assert "@wire" not in result.candidate_text
    assert "mapping OrderJson for Order @ 1 {" in result.candidate_text
    assert "amount using number" in result.candidate_text


def test_a_declaration_field_case_expands_to_per_field_names(tmp_path: Path) -> None:
    """A declaration-level convention expands to one explicit per-field `as`,
    because `naming` resolves only at domain scope (C06) and would otherwise
    change every other declaration in the domain. Unblocked by T06a/T07a/T08a,
    which made json-schema honour the convention and TypeScript/C# consume a
    mapping's per-field `as`."""
    _write(tmp_path, _DECLARATION_FIELD_CASE)

    result = convert_wire(tmp_path, "orders", "Order", 1, targets=WIRE_TARGETS)

    assert "@wire" not in result.candidate_text
    assert 'total_amount as "totalAmount"' in result.candidate_text
    assert 'orderId as "orderId"' not in result.candidate_text


def test_conversion_changes_only_the_embedded_legacy_signature(tmp_path: Path) -> None:
    """The generated representation is preserved exactly; the only byte
    difference is the legacy signature, which counts wire annotations as schema
    identity and so cannot survive moving an option into a sibling mapping."""
    _write(tmp_path, _FIELD_ENCODING)
    before = next(
        artifact.content
        for artifact in emit_rust(load_workspace(tmp_path), tmp_path / "out")
        if artifact.ref == "orders.Order@1"
    )

    result = apply_convert_wire(tmp_path, "orders", "Order", 1, targets=WIRE_TARGETS)

    after = next(
        artifact.content
        for artifact in emit_rust(load_workspace(tmp_path), tmp_path / "out")
        if artifact.ref == "orders.Order@1"
    )
    assert "rust:orders.Order@1" in result.signature_only_artifacts
    assert result.legacy_signature_before != result.legacy_signature_after
    assert _strip_signature(after) == _strip_signature(before)


def _strip_signature(content: str) -> str:
    head, _, tail = content.partition("SCHEMA_CONTENT_SIGNATURE")
    return head + tail.partition("];")[2]


def test_apply_rewrites_the_source_and_reloads_cleanly(tmp_path: Path) -> None:
    _write(tmp_path, _FIELD_ENCODING)

    apply_convert_wire(tmp_path, "orders", "Order", 1, targets=WIRE_TARGETS)

    text = (tmp_path / "orders.mdl").read_text(encoding="utf-8")
    assert "@wire" not in text
    assert "mapping OrderJson for Order @ 1 {" in text
    reloaded = load_workspace(tmp_path)
    assert not reloaded.errors
    assert [mapping.name for mapping in reloaded.mdl.domains[0].mappings] == ["OrderJson"]


def test_a_second_conversion_of_converted_output_is_rejected(tmp_path: Path) -> None:
    _write(tmp_path, _FIELD_ENCODING)
    apply_convert_wire(tmp_path, "orders", "Order", 1, targets=WIRE_TARGETS)

    with pytest.raises(ConvertWireError, match="nothing to convert"):
        convert_wire(tmp_path, "orders", "Order", 1, targets=WIRE_TARGETS)


def test_an_untranslatable_hint_is_refused_rather_than_partially_converted(tmp_path: Path) -> None:
    _write(tmp_path, _UNTRANSLATABLE)
    original = (tmp_path / "orders.mdl").read_text(encoding="utf-8")

    with pytest.raises(ConvertWireError):
        apply_convert_wire(tmp_path, "orders", "Order", 1, targets=WIRE_TARGETS)

    assert (tmp_path / "orders.mdl").read_text(encoding="utf-8") == original


def test_a_mixed_annotation_is_refused_and_never_half_removed(tmp_path: Path) -> None:
    _write(
        tmp_path,
        """domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key
    orderId: uuid
    @wire(json: "string", json.overrides: { Active: "active" })
    status: enum(Active, Closed)
  }
}
""",
    )
    original = (tmp_path / "orders.mdl").read_text(encoding="utf-8")

    with pytest.raises(ConvertWireError, match="untranslatable"):
        apply_convert_wire(tmp_path, "orders", "Order", 1, targets=WIRE_TARGETS)

    assert (tmp_path / "orders.mdl").read_text(encoding="utf-8") == original
