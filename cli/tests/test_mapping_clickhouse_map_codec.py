"""The clickhouse string codec applies to a map of JSON values (C29, D1/D7).

Found by running the migration against the Observable consumer workspace, which
stores OpenTelemetry attributes as `map<string, json>` columns:

    @wire(clickhouse: "string")
    attributes <- s.attributes

The Rust emitter renders that field as `String` with a `serde_json::to_string`
conversion, for a primitive `json` field and for a `map<string, json>` alike --
both are a JSON document on the wire. The mapping resolver recognised only the
primitive, so `using clickhouse_string` on a map field was rejected
(`MAP-002`), and M02c's conversion table therefore dropped the codec half and
emitted the `sql-clickhouse` column entry alone, on the premise that "rust
ignores the encoding for any other field type". That premise is false here: the
conversion silently changed a struct bound to a ClickHouse `String` column from
`String` to `HashMap<String, serde_json::Value>`.

The value family now follows the emitter's own rule exactly -- a map *of JSON
values*, not every map -- so the destination exists and the conversion keeps
both halves.
"""

from pathlib import Path

import pytest
from helpers import legacy_intake_errors

from modelable.compiler.workspace import load_workspace
from modelable.emitters.rust import emit_rust
from modelable.refactor.convert_wire import WIRE_CONTRACT_TARGETS, convert_wire

_BINDINGS = """binding ch-observable {
  adapter: clickhouse
}

binding span-binding {
  model: tracing.Span @ 1
  adapter: ch-observable
  table: "spans"
}
"""

_SOURCE = """domain tracing {{
  owner: "tracing-team"

  entity Span @ 1 (additive) {{
    @key
    spanId: uuid
    attributes: map<string, json>
    tags: map<string, string>
  }}

  projection SpanRow @ 1
    from tracing.Span @ 1 as s
  {{
    spanId <- s.spanId
    {hint}attributes <- s.attributes
    tags <- s.tags
  }}
{mapping}}}
"""

_MAPPING = """
  mapping SpanRowJson for SpanRow @ 1 {
    rust {
      attributes using clickhouse_string
    }
    sql-clickhouse {
      attributes type "String"
    }
  }
"""

_MAPPED = _SOURCE.format(hint="", mapping=_MAPPING)
_LEGACY = _SOURCE.format(hint='@wire(clickhouse: "string")\n    ', mapping="")
_PLAIN = _SOURCE.format(hint="", mapping="")


def _rust(root: Path, source: str) -> str:
    root.mkdir(parents=True, exist_ok=True)
    (root / "tracing.mdl").write_text(source, encoding="utf-8")
    (root / "bindings.mdl").write_text(_BINDINGS, encoding="utf-8")
    workspace = load_workspace(root)
    assert not legacy_intake_errors(workspace), workspace.errors
    return next(item.content for item in emit_rust(workspace, Path("preview")) if item.ref == "tracing.SpanRow@1")


def test_a_map_of_json_values_accepts_the_codec(tmp_path: Path) -> None:
    rust = _rust(tmp_path, _MAPPED)

    assert "pub attributes: String," in rust


def test_the_mapped_codec_matches_the_legacy_hint(tmp_path: Path) -> None:
    """The equivalence the conversion depends on, including the generated
    `From` impl, which reads the codec through the same fold point (C20)."""
    import re

    mapped = _rust(tmp_path / "mapped", _MAPPED)
    legacy = _rust(tmp_path / "legacy", _LEGACY)

    signature = re.compile(r"^\s+0x[0-9a-f]{2},.*$", re.MULTILINE)
    assert "serde_json::to_string(&src.attributes)" in legacy
    assert signature.sub("<sig>", mapped) == signature.sub("<sig>", legacy)


def test_a_map_of_json_values_is_otherwise_unchanged(tmp_path: Path) -> None:
    plain = _rust(tmp_path / "plain", _PLAIN)

    assert "pub attributes: HashMap<String, serde_json::Value>," in plain


def test_a_map_of_non_json_values_still_rejects_the_codec(tmp_path: Path) -> None:
    """The family follows the emitter's own rule, not "every map": rust renders
    a `map<string, string>` as a HashMap whatever the encoding says, so
    accepting the codec there would be a representation nothing honours."""
    source = _MAPPED.replace("attributes using clickhouse_string", "tags using clickhouse_string")
    (tmp_path / "tracing.mdl").write_text(source, encoding="utf-8")
    (tmp_path / "bindings.mdl").write_text(_BINDINGS, encoding="utf-8")

    errors = [d.message for d in load_workspace(tmp_path).errors if d.severity == "error"]

    assert any("unsupported representation 'clickhouse_string'" in message for message in errors)


def test_the_conversion_keeps_both_halves(tmp_path: Path) -> None:
    """What the Observable run caught: the column entry alone changed the
    generated struct's type, and `convert_wire`'s own gate reported it."""
    root = tmp_path / "convert"
    root.mkdir()
    (root / "tracing.mdl").write_text(_LEGACY, encoding="utf-8")
    (root / "bindings.mdl").write_text(_BINDINGS, encoding="utf-8")

    result = convert_wire(root, "tracing", "SpanRow", 1, targets=WIRE_CONTRACT_TARGETS)

    rust_block = next(item for item in result.mapping.targets if item.target == "rust")
    column_block = next(item for item in result.mapping.targets if item.target == "sql-clickhouse")
    assert {field.field_path: field.using for field in rust_block.fields} == {"attributes": "clickhouse_string"}
    assert {field.field_path: field.physical_type for field in column_block.fields} == {"attributes": "String"}
    assert result.accepted_difference_artifacts == ()


@pytest.mark.parametrize("declaration", ["LogRow", "SpanRow", "SpanEventRow"])
def test_the_consumer_shape_converts_without_review(tmp_path: Path, declaration: str) -> None:
    """Named for the three Observable projections this blocked. The shape, not
    the workspace: a storage-bound projection re-exporting a `map<string, json>`
    column under the clickhouse string codec."""
    root = tmp_path / declaration
    root.mkdir()
    (root / "tracing.mdl").write_text(_LEGACY.replace("SpanRow", declaration), encoding="utf-8")
    (root / "bindings.mdl").write_text(_BINDINGS, encoding="utf-8")

    result = convert_wire(root, "tracing", declaration, 1, targets=WIRE_CONTRACT_TARGETS)

    assert result.accepted_difference_artifacts == ()
