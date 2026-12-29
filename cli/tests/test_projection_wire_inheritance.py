"""A direct-mapped projection field inherits its source field's wire hints.

Consumer report #981: after retyping an entity field to `u64` with
`@wire(json: "number")`, the TypeScript for the entity was `number` but for a
projection direct-mapping the same value it was `string`, silently, until the
hint was repeated on every projection field. Same bug class as T02 (shape
chain) and T20 (default inheritance): a resolution that works one hop from a
model but is not applied on the projection path at all.
"""

from pathlib import Path

from helpers import legacy_intake_errors

from modelable.compiler.workspace import load_workspace
from modelable.emitters.rust import emit_rust
from modelable.emitters.typescript import emit_typescript

_DIRECT = """domain tracing {
  owner: "obs-team"
  entity Span @ 1 (additive) {
    @key spanId: uuid
    @wire(json: "number")
    startTimeUnixNano: u64
  }
  projection SpanRow @ 1 from tracing.Span @ 1 as s {
    spanId <- s.spanId
    startTimeUnixNano <- s.startTimeUnixNano
  }
}
"""

_CHAINED = """domain tracing {
  owner: "obs-team"
  entity Span @ 1 (additive) {
    @key spanId: uuid
    @wire(json: "number")
    startTimeUnixNano: u64
  }
  projection SpanRow @ 1 from tracing.Span @ 1 as s {
    spanId <- s.spanId
    startTimeUnixNano <- s.startTimeUnixNano
  }
  projection SpanExport @ 1 from tracing.SpanRow @ 1 as r {
    spanId <- r.spanId
    startTimeUnixNano <- r.startTimeUnixNano
  }
}
"""

_OVERRIDDEN = """domain tracing {
  owner: "obs-team"
  entity Span @ 1 (additive) {
    @key spanId: uuid
    @wire(json: "number")
    startTimeUnixNano: u64
  }
  projection SpanRow @ 1 from tracing.Span @ 1 as s {
    spanId <- s.spanId
    @wire(json: "string")
    startTimeUnixNano <- s.startTimeUnixNano
  }
}
"""


def _typescript(root: Path, source: str, ref: str) -> list[str]:
    (root / "tracing.mdl").write_text(source, encoding="utf-8")
    workspace = load_workspace(root)
    assert not legacy_intake_errors(workspace)
    content = next(item for item in emit_typescript(workspace, root / "out") if item.ref == ref).content
    return [line.strip() for line in content.splitlines() if "startTimeUnixNano" in line]


def test_a_direct_mapped_projection_field_inherits_the_source_json_hint(tmp_path: Path) -> None:
    assert _typescript(tmp_path, _DIRECT, "tracing.Span@1") == ["startTimeUnixNano: number;"]
    assert _typescript(tmp_path, _DIRECT, "tracing.SpanRow@1") == ["startTimeUnixNano: number;"]


def test_inheritance_reaches_through_a_chained_projection(tmp_path: Path) -> None:
    assert _typescript(tmp_path, _CHAINED, "tracing.SpanExport@1") == ["startTimeUnixNano: number;"]


def test_a_projection_field_hint_still_overrides_the_source(tmp_path: Path) -> None:
    assert _typescript(tmp_path, _OVERRIDDEN, "tracing.SpanRow@1") == ["startTimeUnixNano: string;"]


def test_rust_already_inherited_the_hint_and_still_agrees(tmp_path: Path) -> None:
    """rust.py resolved this correctly through its own private chain walk, so
    the two targets disagreed about the same value. They must now agree."""
    (tmp_path / "tracing.mdl").write_text(_DIRECT, encoding="utf-8")
    workspace = load_workspace(tmp_path)
    assert not legacy_intake_errors(workspace)

    artifacts = {item.ref: item.content for item in emit_rust(workspace, tmp_path / "out")}

    assert "modelable_json_str" not in artifacts["tracing.Span@1"]
    assert "modelable_json_str" not in artifacts["tracing.SpanRow@1"]
