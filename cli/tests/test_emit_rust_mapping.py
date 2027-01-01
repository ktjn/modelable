"""Rust's JSON representation resolves through the mapping system (T11a, D1).

T11 fixed rust.py's projection shape-chain bug but left serde/type resolution
mapping-unaware, since its field-spec helpers received no mdl/domain/version
context. That gap blocks converting an inline `@wire(json: ...)` hint to a
`mapping` for any rust-emitting workspace: the conversion must leave generated
output byte-identical, which it cannot while rust reads only the legacy hint.
"""

from pathlib import Path

from helpers import legacy_intake_errors

from modelable.compiler.workspace import load_workspace
from modelable.emitters.rust import emit_rust


def _emit(root: Path, source: str) -> str:
    (root / "test.mdl").write_text(source, encoding="utf-8")
    workspace = load_workspace(root)
    assert not legacy_intake_errors(workspace)
    artifacts = emit_rust(workspace, root / "out")
    return next(artifact for artifact in artifacts if artifact.ref == "types.Counters@1").content


def test_mapping_using_number_omits_the_json_string_codec(tmp_path: Path) -> None:
    content = _emit(
        tmp_path,
        """
domain types {
  owner: "test-team"
  entity Counters @ 1 (additive) {
    @key id: uuid
    a: u64
    b: u64
  }
  mapping Legacy for Counters @ 1 {
    json { a using number }
  }
}
""",
    )

    a_block = content.split("pub a:")[0]
    b_block = content.split("pub a:")[1].split("pub b:")[0]
    assert "modelable_json_str" not in a_block.rsplit("pub struct", 1)[-1]
    assert 'with = "modelable_json_str"' in b_block


def test_mapping_using_string_keeps_the_json_string_codec(tmp_path: Path) -> None:
    content = _emit(
        tmp_path,
        """
domain types {
  owner: "test-team"
  entity Counters @ 1 (additive) {
    @key id: uuid
    @wire(json: "number")
    a: u64
  }
  mapping Legacy for Counters @ 1 {
    json { a using string }
  }
}
""",
    )

    assert 'with = "modelable_json_str"' in content


def test_mapping_as_renames_the_serialized_field(tmp_path: Path) -> None:
    content = _emit(
        tmp_path,
        """
domain types {
  owner: "test-team"
  entity Counters @ 1 (additive) {
    @key id: uuid
    totalCount: int
  }
  mapping Legacy for Counters @ 1 {
    json { totalCount as "grand_total" }
  }
}
""",
    )

    assert '#[serde(rename = "grand_total")]' in content
    assert "pub total_count: i64" in content


def test_mapping_as_overrides_a_declaration_field_case(tmp_path: Path) -> None:
    content = _emit(
        tmp_path,
        """
domain types {
  owner: "test-team"
  @wire(json.fieldCase: "camelCase")
  entity Counters @ 1 (additive) {
    @key id: uuid
    totalCount: int
    otherCount: int
  }
  mapping Legacy for Counters @ 1 {
    json { totalCount as "grand_total" }
  }
}
""",
    )

    assert '#[serde(rename = "grand_total")]' in content
    assert '#[serde(rename = "otherCount")]' in content
    assert '#[serde(rename = "totalCount")]' not in content


def test_a_rust_type_override_is_untouched_by_a_sibling_mapping(tmp_path: Path) -> None:
    """`rust.type` and a mapping `using` cannot collide on one field.

    `rust.type` is accepted only on an unsized `int` or a temporal field, while
    the `number`/`string` `using` vocabulary is registered only for the wide
    integer family -- so the override path stays reachable only through the
    legacy hint, and a mapping on a sibling field leaves it alone.
    """
    content = _emit(
        tmp_path,
        """
domain types {
  owner: "test-team"
  entity Counters @ 1 (additive) {
    @key id: uuid
    @wire(rust.type: "u32")
    a: int constraint { min: 0, max: 100 }
    b: u64
  }
  mapping Legacy for Counters @ 1 {
    json { b using number }
  }
}
""",
    )

    assert "pub a: u32" in content
    assert "pub b: u64" in content
    assert "modelable_json_str" not in content


def test_a_workspace_without_a_mapping_is_unaffected(tmp_path: Path) -> None:
    source = """
domain types {
  owner: "test-team"
  entity Counters @ 1 (additive) {
    @key id: uuid
    @wire(json: "number")
    a: u64
    b: u64
  }
}
"""
    content = _emit(tmp_path, source)

    a_block = content.split("pub a:")[0].rsplit("pub struct", 1)[-1]
    b_block = content.split("pub a:")[1].split("pub b:")[0]
    assert "modelable_json_str" not in a_block
    assert 'with = "modelable_json_str"' in b_block


def test_a_plain_int_honours_an_explicit_string_representation(tmp_path: Path) -> None:
    """C22 recorded this as rust's own cross-target inconsistency: json-schema,
    typescript, csharp, python and go all honour a `string` representation on a
    plain `int`, and rust honoured neither the mapping nor the annotation. A
    plain `int` renders as `i64`, the same Rust type a declared `i64` uses, so
    the field was silently serialized as a JSON number against five other
    targets emitting a string from the same declaration.
    """
    content = _emit(
        tmp_path,
        """
domain types {
  owner: "test-team"
  entity Counters @ 1 (additive) {
    @key id: uuid
    a: int
    b: int
  }
  mapping Legacy for Counters @ 1 {
    json { a using string }
  }
}
""",
    )

    a_block = content.split("pub a:")[0].rsplit("pub struct", 1)[-1]
    b_block = content.split("pub a:")[1].split("pub b:")[0]
    assert 'with = "modelable_json_str"' in a_block
    assert "modelable_json_str" not in b_block


def test_a_plain_int_still_defaults_to_a_json_number(tmp_path: Path) -> None:
    """The half that must not change. `string` is the default for the wide
    kinds, because they exceed JavaScript's safe-integer range; a plain `int`
    has no such problem and stays a number unless a representation says
    otherwise. Flipping that default would rewrite every plain-`int` field in
    every rust-emitting workspace.
    """
    content = _emit(
        tmp_path,
        """
domain types {
  owner: "test-team"
  entity Counters @ 1 (additive) {
    @key id: uuid
    a: int
  }
}
""",
    )

    assert "pub a: i64" in content
    assert "modelable_json_str" not in content
