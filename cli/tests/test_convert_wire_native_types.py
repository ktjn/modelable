"""`modelable migrate` converts native-type `@wire` hints too (M02b).

M02a converted a field's own `json` encoding and case, and refused anything
else, because no destination existed. C17 and C18 built two of them -- a storage
mapping's `type` for SQL physical types, and the same clause in a `rust` block
for the native Rust type -- so the converter can now translate them.

`clickhouse` was refused wholesale here; M02c now converts its `uuid` and `u8`
encodings, judging each by what it actually affects. `string` remains refused,
because its rust half needs a `clickhouse_string` codec value that does not
exist -- converting only its column type would silently drop the codec.
"""

from pathlib import Path

import pytest

from modelable.compiler.workspace import load_workspace
from modelable.refactor.convert_wire import ConvertWireError, convert_wire

_RUST_NATIVE = """domain telemetry {
  owner: "telemetry-team"

  entity Reading @ 1 (additive) {
    @key
    readingId: uuid
    @wire(rust.type: "u64")
    observedNanos: int
      constraint { min: 0, max: 9223372036854775807 }
  }
}
"""

_CLICKHOUSE = """domain telemetry {
  owner: "telemetry-team"

  entity Reading @ 1 (additive) {
    @key
    readingId: uuid
    @wire(clickhouse: "string")
    note: string
  }
}
"""


def _workspace(root: Path, source: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "telemetry.mdl").write_text(source, encoding="utf-8")
    return root


def test_a_rust_native_type_converts_to_a_rust_mapping_block(tmp_path: Path) -> None:
    _workspace(tmp_path, _RUST_NATIVE)

    result = convert_wire(tmp_path, "telemetry", "Reading", 1, targets=("rust",))

    blocks = {block.target: block for block in result.mapping.targets}
    assert "rust" in blocks
    option = next(item for item in blocks["rust"].fields if item.field_path == "observedNanos")
    assert option.physical_type == "u64"
    assert 'observedNanos type "u64"' in result.candidate_text
    assert "@wire(rust.type" not in result.candidate_text


def test_the_converted_rust_mapping_preserves_generated_output(tmp_path: Path) -> None:
    """The conversion's own gate: every verified target's bytes are preserved,
    modulo the embedded legacy signature the move necessarily changes."""
    _workspace(tmp_path, _RUST_NATIVE)

    result = convert_wire(tmp_path, "telemetry", "Reading", 1, targets=("rust",))

    assert result.signature_only_artifacts
    assert not [d for d in result.workspace.errors if d.severity == "error"]


def test_the_converted_workspace_still_rejects_a_narrowing_type(tmp_path: Path) -> None:
    """C09's rule has to survive the move: the mapped type is validated the same
    way the annotation was (C18), so conversion cannot launder a narrowing
    override into a valid workspace."""
    _workspace(tmp_path, _RUST_NATIVE.replace("\n      constraint { min: 0, max: 9223372036854775807 }", ""))

    with pytest.raises(ConvertWireError):
        convert_wire(tmp_path, "telemetry", "Reading", 1, targets=("rust",))


def test_a_clickhouse_hint_now_converts_too(tmp_path: Path) -> None:
    """This slice refused `clickhouse` as a class, because one annotation fed two
    consumers and only one had a destination. M02c judged each encoding by what
    it affects, and C20 added the last missing codec value, so the refusal this
    test originally asserted is gone."""
    _workspace(tmp_path, _CLICKHOUSE)

    result = convert_wire(tmp_path, "telemetry", "Reading", 1, targets=("rust", "sql-clickhouse"))

    assert result.mapping.targets


def test_an_untouched_workspace_is_unaffected_by_the_conversion(tmp_path: Path) -> None:
    _workspace(tmp_path, _RUST_NATIVE)
    before = load_workspace(tmp_path)

    convert_wire(tmp_path, "telemetry", "Reading", 1, targets=("rust",))

    after = load_workspace(tmp_path)
    assert [source.text for source in after.sources] == [source.text for source in before.sources]


_MIXED = """domain fleet {
  owner: "fleet-team"

  entity Telemetry @ 1 (additive) {
    @key
    telemetryId: uuid
    @wire(rust.type: "u64")
    observedNanos: int
      constraint { min: 0, max: 9223372036854775807 }
    @wire(json: "string")
    odometer: u64
  }
}
"""


def test_a_declaration_mixing_json_and_native_hints_converts(tmp_path: Path) -> None:
    """Both hints move in one conversion, into their own target blocks."""
    _workspace(tmp_path, _MIXED)

    result = convert_wire(tmp_path, "fleet", "Telemetry", 1, targets=("json-schema", "rust"))

    blocks = {block.target: block for block in result.mapping.targets}
    assert sorted(blocks) == ["json", "rust"]
    assert blocks["rust"].fields[0].physical_type == "u64"
    assert blocks["json"].fields[0].using == "string"


def test_json_schema_stops_echoing_a_moved_wire_annotation(tmp_path: Path) -> None:
    """`json-schema` copies the source annotation into `x-modelable-wire`,
    including hints for other targets. Moving a rust hint into a mapping
    therefore removes `x-modelable-wire.rust` from the document -- a real content
    change the gate has to account for rather than ignore, and the point of
    retiring the annotation. The gate confines the difference to exactly the
    keys this conversion moved and requires everything else to match."""
    _workspace(tmp_path, _MIXED)

    result = convert_wire(tmp_path, "fleet", "Telemetry", 1, targets=("json-schema", "rust"))

    assert any("json-schema" in ref for ref in result.wire_metadata_only_artifacts)
