"""A mapping selects the clickhouse-rs serde codec (C19).

Third and last destination `@wire` needs before it can be rejected rather than
warned about. Unlike C17's SQL physical type and C18's native Rust type, this
one is `using`-shaped: a closed vocabulary, not an open string, so it extends
the per-target `using` vocabulary instead of reusing `type`.

`@wire(clickhouse: ...)` feeds two consumers. The `sql-clickhouse` column type
is already expressible with C17's `type`; what had no home is
`emitters/rust.py`'s clickhouse-rs codec selection, which is what this adds.

Found while building it: the projection emission path resolved no mapping
options at all, so C18's `type` silently did not apply to a projection field
either. Both are fixed here, since the clickhouse hint lives on projection
fields in practice.
"""

import re
from pathlib import Path

import pytest
from helpers import legacy_intake_errors

from modelable.compiler.workspace import load_workspace
from modelable.emitters.rust import emit_rust

_BINDINGS = """binding ch-conn {
  adapter: clickhouse
}

binding span-row-binding {
  model: telemetry.Span @ 1
  adapter: ch-conn
  table: "spans"
}
"""

_MAPPED = """domain telemetry {
  owner: "test-team"

  entity Span @ 1 (additive) {
    @key spanId: uuid
    tenantId: uuid
    name: string
  }

  projection SpanRow @ 1
    from telemetry.Span @ 1 as s
  {
    spanId <- s.spanId
    tenantId <- s.tenantId
    name <- s.name
  }

  mapping RowCodec for telemetry.SpanRow @ 1 {
    rust {
      tenantId using clickhouse_uuid
    }
  }
}
"""

_LEGACY = """domain telemetry {
  owner: "test-team"

  entity Span @ 1 (additive) {
    @key spanId: uuid
    tenantId: uuid
    name: string
  }

  projection SpanRow @ 1
    from telemetry.Span @ 1 as s
  {
    spanId <- s.spanId
    @wire(clickhouse: "uuid")
    tenantId <- s.tenantId
    name <- s.name
  }
}
"""


_SIGNATURE_ROW = re.compile(r"^\s+0x[0-9a-f]{2},.*$", re.MULTILINE)


def _without_signature(rendered: str) -> str:
    return _SIGNATURE_ROW.sub("        <signature>", rendered)


def _row(root: Path, source: str) -> str:
    root.mkdir(parents=True, exist_ok=True)
    (root / "model.mdl").write_text(source, encoding="utf-8")
    (root / "bindings.mdl").write_text(_BINDINGS, encoding="utf-8")
    workspace = load_workspace(root)
    assert not legacy_intake_errors(workspace), workspace.errors
    artifact = next(a for a in emit_rust(workspace, root / "out") if a.ref == "telemetry.SpanRow@1")
    assert isinstance(artifact.content, str)
    return artifact.content


def test_a_mapped_codec_reaches_the_generated_row_struct(tmp_path: Path) -> None:
    row = _row(tmp_path, _MAPPED)

    assert '#[serde(with = "clickhouse::serde::uuid")]' in row


def test_a_mapped_codec_matches_the_legacy_wire_hint(tmp_path: Path) -> None:
    """Modulo the embedded `SCHEMA_CONTENT_SIGNATURE`, which necessarily differs
    because the legacy signature counts a wire annotation as schema identity --
    the D5 split M02a and C18 already work around."""
    mapped = _row(tmp_path / "mapped", _MAPPED)
    legacy = _row(tmp_path / "legacy", _LEGACY)

    assert '#[serde(with = "clickhouse::serde::uuid")]' in legacy
    assert _without_signature(mapped) == _without_signature(legacy)


def test_an_unmapped_field_keeps_the_default_codec(tmp_path: Path) -> None:
    row = _row(tmp_path, _MAPPED)

    # Only tenantId is mapped; spanId keeps whatever the default is.
    assert row.count('#[serde(with = "clickhouse::serde::uuid")]') == 1


def test_an_unknown_codec_value_is_rejected(tmp_path: Path) -> None:
    source = _MAPPED.replace("using clickhouse_uuid", "using clickhouse_nonsense")
    (tmp_path / "model.mdl").write_text(source, encoding="utf-8")
    (tmp_path / "bindings.mdl").write_text(_BINDINGS, encoding="utf-8")

    errors = [d.message for d in load_workspace(tmp_path).errors if d.severity == "error"]

    assert any("clickhouse_nonsense" in message for message in errors)


def test_the_codec_vocabulary_is_scoped_to_the_rust_target(tmp_path: Path) -> None:
    """`using clickhouse_uuid` means a clickhouse-rs codec, which only the rust
    target understands; the same value in a json block is not a representation
    json can select."""
    source = _MAPPED.replace("    rust {", "    json {")
    (tmp_path / "model.mdl").write_text(source, encoding="utf-8")
    (tmp_path / "bindings.mdl").write_text(_BINDINGS, encoding="utf-8")

    errors = [d.message for d in load_workspace(tmp_path).errors if d.severity == "error"]

    assert any("clickhouse_uuid" in message for message in errors)


def test_a_projection_field_resolves_a_mapped_native_type(tmp_path: Path) -> None:
    """C18 wired the model path only, so a mapping's `type` was silently ignored
    on a projection field. Recorded and fixed here, since the clickhouse hint
    this slice replaces lives on projection fields."""
    source = _MAPPED.replace("tenantId using clickhouse_uuid", 'name type "String"')

    row = _row(tmp_path, source)

    assert "name: String" in row


@pytest.mark.parametrize("value", ["clickhouse_uuid"])
def test_the_vocabulary_round_trips_through_render(tmp_path: Path, value: str) -> None:
    from modelable.compiler.render import render_mdl

    (tmp_path / "model.mdl").write_text(_MAPPED, encoding="utf-8")
    (tmp_path / "bindings.mdl").write_text(_BINDINGS, encoding="utf-8")
    workspace = load_workspace(tmp_path)

    rendered = render_mdl(next(s for s in workspace.sources if s.path and s.path.name == "model.mdl").mdl)

    assert f"tenantId using {value}" in rendered
