"""The `clickhouse_string` codec, and the conversion it unblocks (C20).

C19 added `clickhouse_uuid`, which left `@wire(clickhouse: "string")` as the one
encoding M02c still had to refuse. This adds the missing value and converts it.

The encoding's effect is type-dependent, which is why it is judged per field
rather than translated by a fixed rule:

- a `document`/`json` field becomes `String` in the generated Rust *and* in the
  ClickHouse column, so it needs both a `rust` and a `sql-clickhouse` entry;
- any other field type is untouched by rust and only changes the column, so it
  needs the `sql-clickhouse` entry alone.

Converting a json field to only one of the two would drop the other consumer --
exactly what M02b refused the whole encoding to avoid.
"""

from pathlib import Path

import pytest
from helpers import legacy_intake_errors

from modelable.compiler.workspace import load_workspace
from modelable.emitters.rust import emit_rust
from modelable.emitters.sql import emit_sql
from modelable.refactor.convert_wire import WIRE_CONTRACT_TARGETS, convert_wire

_BINDINGS = """binding ch-conn {
  adapter: clickhouse
}

binding span-row-binding {
  model: telemetry.Span @ 1
  adapter: ch-conn
  table: "spans"
}
"""


def _source(*, hint: str = "", mapping: str = "") -> str:
    return f"""domain telemetry {{
  owner: "test-team"

  entity Span @ 1 (additive) {{
    @key spanId: uuid
    payload: json
  }}

  projection SpanRow @ 1
    from telemetry.Span @ 1 as s
  {{
    spanId <- s.spanId
    {hint}
    payload <- s.payload
  }}
  {mapping}
}}
"""


_MAPPED = _source(
    mapping="""mapping RowCodec for telemetry.SpanRow @ 1 {
    rust {
      payload using clickhouse_string
    }
    sql-clickhouse {
      payload type "String"
    }
  }"""
)

_LEGACY = _source(hint='@wire(clickhouse: "string")')


def _workspace(root: Path, source: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "model.mdl").write_text(source, encoding="utf-8")
    (root / "bindings.mdl").write_text(_BINDINGS, encoding="utf-8")
    return root


def _rust(root: Path) -> str:
    workspace = load_workspace(root)
    assert not legacy_intake_errors(workspace), workspace.errors
    artifact = next(a for a in emit_rust(workspace, root / "out") if a.ref == "telemetry.SpanRow@1")
    assert isinstance(artifact.content, str)
    return artifact.content


def _ddl(root: Path) -> str:
    workspace = load_workspace(root)
    return "\n".join(
        a.content for a in emit_sql(workspace, Path("preview"), "clickhouse") if isinstance(a.content, str)
    )


def test_the_codec_forces_a_string_column_in_generated_rust(tmp_path: Path) -> None:
    root = _workspace(tmp_path, _MAPPED)

    assert "payload: String" in _rust(root)


def test_the_codec_matches_the_legacy_hint(tmp_path: Path) -> None:
    mapped = _workspace(tmp_path / "mapped", _MAPPED)
    legacy = _workspace(tmp_path / "legacy", _LEGACY)

    assert "payload: String" in _rust(legacy)
    assert _ddl(mapped) == _ddl(legacy)


def test_the_codec_is_rejected_on_a_field_type_it_cannot_apply_to(tmp_path: Path) -> None:
    """The value belongs to the document value family; a uuid field has its own
    codec (`clickhouse_uuid`) and cannot select this one."""
    source = _MAPPED.replace("payload using clickhouse_string", "spanId using clickhouse_string")
    _workspace(tmp_path, source)

    errors = [d.message for d in load_workspace(tmp_path).errors if d.severity == "error"]

    assert any("clickhouse_string" in message for message in errors)


def test_a_json_field_hint_converts_to_both_entries(tmp_path: Path) -> None:
    """Both consumers are preserved: rust's String annotation and the ClickHouse
    column type."""
    root = _workspace(tmp_path, _LEGACY)

    result = convert_wire(root, "telemetry", "SpanRow", 1, targets=WIRE_CONTRACT_TARGETS)

    blocks = {block.target: block for block in result.mapping.targets}
    assert sorted(blocks) == ["rust", "sql-clickhouse"]
    assert blocks["rust"].fields[0].using == "clickhouse_string"
    assert blocks["sql-clickhouse"].fields[0].physical_type == "String"


def test_a_non_json_field_hint_converts_to_the_column_entry_only(tmp_path: Path) -> None:
    """Rust ignores the encoding for any other field type, so there is no codec
    entry to write -- and writing one would be rejected as inapplicable."""
    source = (
        _source(hint='@wire(clickhouse: "string")')
        .replace("payload: json", "payload: int")
        .replace("payload <- s.payload", "payload <- s.payload")
    )
    root = _workspace(tmp_path, source)

    result = convert_wire(root, "telemetry", "SpanRow", 1, targets=WIRE_CONTRACT_TARGETS)

    blocks = {block.target: block for block in result.mapping.targets}
    assert sorted(blocks) == ["sql-clickhouse"]
    assert blocks["sql-clickhouse"].fields[0].physical_type == "String"


@pytest.mark.parametrize("encoding", ["uuid", "u8", "string"])
def test_every_clickhouse_encoding_now_converts(tmp_path: Path, encoding: str) -> None:
    """The refusal M02b recorded and M02c narrowed is now gone entirely: every
    encoding the grammar accepts has a complete destination."""
    field = {"uuid": "spanId", "u8": "payload", "string": "payload"}[encoding]
    kind = {"uuid": "json", "u8": "int", "string": "json"}[encoding]
    source = _source(hint=f'@wire(clickhouse: "{encoding}")').replace("payload: json", f"payload: {kind}")
    if field == "spanId":
        source = source.replace(f'@wire(clickhouse: "{encoding}")\n    payload', "payload").replace(
            "spanId <- s.spanId", f'@wire(clickhouse: "{encoding}")\n    spanId <- s.spanId'
        )
    root = _workspace(tmp_path / encoding, source)

    result = convert_wire(root, "telemetry", "SpanRow", 1, targets=WIRE_CONTRACT_TARGETS)

    assert result.mapping.targets
