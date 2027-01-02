"""A direct-mapped projection field inherits its source field's representation.

Consumer report #981: after retyping an entity field to `u64` asking for a
`number` JSON representation, the TypeScript for the entity was `number` but for
a projection direct-mapping the same value it was `string`, silently, until the
choice was repeated on every projection field. Same bug class as T02 (shape
chain) and T20 (default inheritance): a resolution that works one hop from a
model but is not applied on the projection path at all.

`test_mapping_projection_inheritance` pins the resolution itself; this pins what
an emitter renders from it, one and two hops out.
"""

from pathlib import Path

from modelable.compiler.workspace import load_workspace
from modelable.emitters.typescript import emit_typescript

_DIRECT = """domain tracing {
  owner: "obs-team"
  entity Span @ 1 (additive) {
    @key spanId: uuid
    startTimeUnixNano: u64
  }
  projection SpanRow @ 1 from tracing.Span @ 1 as s {
    spanId <- s.spanId
    startTimeUnixNano <- s.startTimeUnixNano
  }
  mapping Public for tracing.Span @ 1 {
    json {
      startTimeUnixNano using number
    }
  }
}
"""

_CHAINED = """domain tracing {
  owner: "obs-team"
  entity Span @ 1 (additive) {
    @key spanId: uuid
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
  mapping Public for tracing.Span @ 1 {
    json {
      startTimeUnixNano using number
    }
  }
}
"""

_OVERRIDDEN = """domain tracing {
  owner: "obs-team"
  entity Span @ 1 (additive) {
    @key spanId: uuid
    startTimeUnixNano: u64
  }
  projection SpanRow @ 1 from tracing.Span @ 1 as s {
    spanId <- s.spanId
    startTimeUnixNano <- s.startTimeUnixNano
  }
  mapping Public for tracing.Span @ 1 {
    json {
      startTimeUnixNano using number
    }
  }
  mapping RowPublic for tracing.SpanRow @ 1 {
    json {
      startTimeUnixNano using string
    }
  }
}
"""


def _typescript(root: Path, source: str, ref: str) -> list[str]:
    (root / "tracing.mdl").write_text(source, encoding="utf-8")
    workspace = load_workspace(root)
    assert not [d for d in workspace.errors if d.severity == "error"], workspace.errors
    content = next(item for item in emit_typescript(workspace, root / "out") if item.ref == ref).content
    return [line.strip() for line in content.splitlines() if "startTimeUnixNano" in line]


def test_a_direct_mapped_projection_field_renders_its_sources_representation(tmp_path: Path) -> None:
    assert _typescript(tmp_path, _DIRECT, "tracing.Span@1") == ["startTimeUnixNano: number;"]
    assert _typescript(tmp_path, _DIRECT, "tracing.SpanRow@1") == ["startTimeUnixNano: number;"]


def test_a_projection_of_a_projection_renders_it_too(tmp_path: Path) -> None:
    assert _typescript(tmp_path, _CHAINED, "tracing.SpanExport@1") == ["startTimeUnixNano: number;"]


def test_a_projections_own_entry_still_overrides_the_source(tmp_path: Path) -> None:
    assert _typescript(tmp_path, _OVERRIDDEN, "tracing.SpanRow@1") == ["startTimeUnixNano: string;"]


def test_an_unmapped_wide_integer_still_defaults_to_a_string(tmp_path: Path) -> None:
    """Guards the tests above from passing vacuously: `number` is not the
    default a `u64` renders as."""
    plain = _DIRECT.replace(
        """  mapping Public for tracing.Span @ 1 {
    json {
      startTimeUnixNano using number
    }
  }
""",
        "",
    )

    assert _typescript(tmp_path, plain, "tracing.SpanRow@1") == ["startTimeUnixNano: string;"]
