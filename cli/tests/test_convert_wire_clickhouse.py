"""`modelable migrate` converts clickhouse `@wire` hints (M02c).

The last conversion `@wire` retirement needs. M02b translated `rust.type` and
`postgres.type` and recorded why `clickhouse` could not follow: one annotation
feeds two consumers. C19 built the missing half -- the clickhouse-rs codec as a
`using` value -- so each encoding can now be judged on what it actually affects:

- `uuid`  the SQL column type is already `UUID` for a uuid field, so the hint's
          only real effect is the rust codec; it converts to a `rust` block.
- `u8`    forces a non-default column type and is not read by rust at all, so it
          converts to a `sql-clickhouse` `type` entry.
- `string` affects both; it was refused when this slice landed, and converts
          since C20 added the `clickhouse_string` codec value.

Because a clickhouse hint can change SQL output, `sql-clickhouse` joins the
verified target set for such a conversion -- the default set excludes the SQL
dialects, which would have left exactly the output this hint touches unchecked.
"""

from pathlib import Path

import pytest
from helpers import legacy_intake_errors

from modelable.compiler.workspace import load_workspace
from modelable.emitters.sql import emit_sql
from modelable.refactor.convert_wire import WIRE_CONTRACT_TARGETS, ConvertWireError, convert_wire

_BINDINGS = """binding ch-conn {
  adapter: clickhouse
}

binding span-row-binding {
  model: telemetry.Span @ 1
  adapter: ch-conn
  table: "spans"
}
"""


def _source(hint: str, field: str = "tenantId", kind: str = "uuid") -> str:
    return f"""domain telemetry {{
  owner: "test-team"

  entity Span @ 1 (additive) {{
    @key spanId: uuid
    tenantId: uuid
    attempts: int
  }}

  projection SpanRow @ 1
    from telemetry.Span @ 1 as s
  {{
    spanId <- s.spanId
    {hint}
    {field} <- s.{field}
    {"attempts <- s.attempts" if field != "attempts" else "tenantId <- s.tenantId"}
  }}
}}
"""


def _workspace(root: Path, source: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "model.mdl").write_text(source, encoding="utf-8")
    (root / "bindings.mdl").write_text(_BINDINGS, encoding="utf-8")
    return root


def test_a_uuid_hint_converts_to_the_rust_codec(tmp_path: Path) -> None:
    _workspace(tmp_path, _source('@wire(clickhouse: "uuid")'))

    result = convert_wire(tmp_path, "telemetry", "SpanRow", 1, targets=WIRE_CONTRACT_TARGETS)

    blocks = {block.target: block for block in result.mapping.targets}
    assert list(blocks) == ["rust"]
    assert blocks["rust"].fields[0].using == "clickhouse_uuid"
    assert "@wire(clickhouse" not in result.candidate_text


def test_a_u8_hint_converts_to_a_clickhouse_column_type(tmp_path: Path) -> None:
    """`u8` forces a non-default column type and rust never reads it, so the
    whole effect is the SQL column."""
    _workspace(tmp_path, _source('@wire(clickhouse: "u8")', field="attempts"))

    result = convert_wire(tmp_path, "telemetry", "SpanRow", 1, targets=WIRE_CONTRACT_TARGETS)

    blocks = {block.target: block for block in result.mapping.targets}
    assert list(blocks) == ["sql-clickhouse"]
    assert blocks["sql-clickhouse"].fields[0].physical_type == "UInt8"


_JSON_PAYLOAD = """domain telemetry {
  owner: "test-team"

  entity Span @ 1 (additive) {
    @key spanId: uuid
    payload: json
  }

  projection SpanRow @ 1
    from telemetry.Span @ 1 as s
  {
    spanId <- s.spanId
    @wire(clickhouse: "string")
    payload <- s.payload
  }
}
"""


def test_a_string_hint_converts_once_its_codec_exists(tmp_path: Path) -> None:
    """Refused when this slice landed, because the rust half had no codec value.
    C20 added `clickhouse_string`, so a json field's encoding now converts into
    both the codec and the column entry its two consumers need."""
    _workspace(tmp_path, _JSON_PAYLOAD)

    result = convert_wire(tmp_path, "telemetry", "SpanRow", 1, targets=WIRE_CONTRACT_TARGETS)

    blocks = {block.target: block for block in result.mapping.targets}
    assert sorted(blocks) == ["rust", "sql-clickhouse"]


def test_the_clickhouse_column_type_is_verified_not_assumed(tmp_path: Path) -> None:
    """A clickhouse hint can change SQL output, and the default verified set
    excludes the SQL dialects -- so this conversion adds `sql-clickhouse` rather
    than leaving exactly the output it touches unchecked."""
    root = _workspace(tmp_path / "mapped", _source('@wire(clickhouse: "u8")', field="attempts"))
    before = _ddl(root)

    result = convert_wire(root, "telemetry", "SpanRow", 1, targets=WIRE_CONTRACT_TARGETS)
    for path, text in result.changes.items():
        path.write_text(text, encoding="utf-8", newline="\n")

    assert _ddl(root) == before


def test_a_declaration_with_no_clickhouse_hint_is_unaffected(tmp_path: Path) -> None:
    _workspace(tmp_path, _source(""))

    with pytest.raises(ConvertWireError, match="nothing to convert"):
        convert_wire(tmp_path, "telemetry", "SpanRow", 1, targets=WIRE_CONTRACT_TARGETS)


def _ddl(root: Path) -> str:
    workspace = load_workspace(root)
    assert not legacy_intake_errors(workspace), workspace.errors
    return "\n".join(
        artifact.content
        for artifact in emit_sql(workspace, Path("preview"), "clickhouse")
        if isinstance(artifact.content, str)
    )
