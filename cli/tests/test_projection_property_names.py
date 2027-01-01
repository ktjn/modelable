"""A projection honours its mapping's resolved property name (D1/D7, C28).

A mapping's per-field `as` renames a field for one target. On a *model*,
rust, typescript, csharp and json-schema all honour it and agree with the
equivalent `@wire(json.fieldCase: ...)` annotation. On a *projection*, rust and
typescript honour the annotation but ignore the mapping: their projection paths
derive the wire name from the declaration's own annotations and never consult
the resolved options.

That asymmetry is the same one C21 closed for inherited options and C24 for the
plan emitters, and it has the same consequence -- `convert_wire` refuses to move
a projection's `fieldCase`, reporting `typescript` and `rust` content
differences, so a workspace carrying one cannot migrate at all.
"""

from pathlib import Path

import pytest
from helpers import legacy_intake_errors

from modelable.compiler.workspace import load_workspace
from modelable.refactor._target_emitters import TARGET_EMITTERS

_TARGETS = ("rust", "typescript")
"""The two targets whose projection path honours the annotation but not the mapping.

`csharp` and `json-schema` ignore *both* forms on a projection, so they are
consistent with the annotation's own behaviour and `convert_wire` does not name
them. Changing that is a separate question from this retirement, which only
needs the mapped form to reach wherever the annotation already reached.
"""

_DECLARED_WIRE_NAME = {
    # How each target spells the *declared* camelCase name on the wire. Rust
    # snake_cases its own identifiers either way and expresses the wire name
    # through `rename`, so a snake_case mapping removes the attribute rather
    # than adding one -- the marker has to be the name that disappears.
    "rust": '#[serde(rename = "spanId")]',
    "typescript": "spanId:",
}

_SOURCE = """domain tracing {{
  owner: "tracing-team"

  {annotation}entity Span @ 1 (additive) {{
    @key
    spanId: string
    traceId: string
  }}

  {projection_annotation}projection SpanRow @ 1
    from tracing.Span @ 1 as s
  {{
    spanId <- s.spanId
    traceId <- s.traceId
  }}
{mapping}}}
"""

_MAPPING = """
  mapping SpanRowJson for tracing.SpanRow @ 1 {
    json {
      spanId as "span_id"
      traceId as "trace_id"
    }
  }
"""

_FIELD_CASE = '@wire(json.fieldCase: "snake_case")\n  '

_MAPPED = _SOURCE.format(annotation="", projection_annotation="", mapping=_MAPPING)
_ANNOTATED = _SOURCE.format(annotation="", projection_annotation=_FIELD_CASE, mapping="")
_PLAIN = _SOURCE.format(annotation="", projection_annotation="", mapping="")


def _artifact(root: Path, source: str, target: str) -> str:
    root.mkdir(parents=True, exist_ok=True)
    (root / "tracing.mdl").write_text(source, encoding="utf-8")
    workspace = load_workspace(root)
    assert not legacy_intake_errors(workspace), workspace.errors
    artifacts = TARGET_EMITTERS[target](workspace, Path("preview"))  # type: ignore[operator]
    return "".join(str(item.content) for item in artifacts if item.ref == "tracing.SpanRow@1")


@pytest.mark.parametrize("target", _TARGETS)
def test_a_projection_honours_its_mappings_property_name(tmp_path: Path, target: str) -> None:
    mapped = _artifact(tmp_path / f"{target}-mapped", _MAPPED, target)
    plain = _artifact(tmp_path / f"{target}-plain", _PLAIN, target)

    assert _DECLARED_WIRE_NAME[target] in plain
    assert _DECLARED_WIRE_NAME[target] not in mapped
    assert mapped != plain


@pytest.mark.parametrize("target", _TARGETS)
def test_a_mapped_projection_matches_the_annotated_one(tmp_path: Path, target: str) -> None:
    """The equivalence that makes `convert_wire` able to move a projection's
    `fieldCase` at all: today it refuses, naming rust and typescript."""
    mapped = _artifact(tmp_path / f"{target}-mapped", _MAPPED, target)
    annotated = _artifact(tmp_path / f"{target}-annotated", _ANNOTATED, target)

    assert _normalise(mapped) == _normalise(annotated)


@pytest.mark.parametrize("target", _TARGETS)
def test_a_projection_without_a_mapping_is_unchanged(tmp_path: Path, target: str) -> None:
    first = _artifact(tmp_path / f"{target}-a", _PLAIN, target)
    second = _artifact(tmp_path / f"{target}-b", _PLAIN, target)

    assert first == second
    assert _DECLARED_WIRE_NAME[target] in first


def test_the_projections_field_case_conversion_is_no_longer_blocked(tmp_path: Path) -> None:
    """The conversion this unblocks, exercised end to end rather than asserted:
    `convert_wire` verifies every contract target's bytes itself, so a
    successful call is the proof."""
    from modelable.refactor.convert_wire import WIRE_CONTRACT_TARGETS, convert_wire

    root = tmp_path / "convert"
    root.mkdir()
    (root / "tracing.mdl").write_text(_ANNOTATED, encoding="utf-8")

    result = convert_wire(root, "tracing", "SpanRow", 1, targets=WIRE_CONTRACT_TARGETS)

    block = next(item for item in result.mapping.targets if item.target == "json")
    assert {field.field_path: field.as_name for field in block.fields} == {
        "spanId": "span_id",
        "traceId": "trace_id",
    }


def _normalise(rendered: str) -> str:
    import re

    without_metadata = re.sub(r"'x-modelable-wire': \{[^}]*\}\}?,? ?", "", rendered)
    return re.sub(r"0x[0-9a-f]{2},", "", without_metadata)


_STORAGE_BOUND = """domain tracing {
  owner: "tracing-team"

  entity Span @ 1 (additive) {
    @key
    spanId: string
    traceId: string
  }

  projection SpanRow @ 1
    from tracing.Span @ 1 as s
  {
    spanId <- s.spanId
    traceId <- s.traceId
  }
}
"""

_BINDINGS = """binding ch-observable {
  adapter: clickhouse
}

binding span-binding {
  model: tracing.Span @ 1
  adapter: ch-observable
  table: "spans"
}
"""


def _emit007(root: Path, source: str) -> list[str]:
    from modelable.emitters.rust import emit_rust

    root.mkdir(parents=True, exist_ok=True)
    (root / "tracing.mdl").write_text(source, encoding="utf-8")
    (root / "bindings.mdl").write_text(_BINDINGS, encoding="utf-8")
    workspace = load_workspace(root)
    assert not workspace.errors, workspace.errors
    artifact = next(item for item in emit_rust(workspace, Path("preview")) if item.ref == "tracing.SpanRow@1")
    return [warning for warning in artifact.warnings if "EMIT007" in warning]


def test_a_mapped_name_silences_the_storage_casing_warning(tmp_path: Path) -> None:
    """EMIT007 warns that a storage-bound Rust projection's wire names default
    to their declared casing. Its condition counted only an explicit
    `fieldCase` annotation as an override, so a correctly mapped projection
    kept a warning whose own advice names a form 3.0 rejects."""
    mapped = _STORAGE_BOUND.removesuffix("}\n") + _MAPPING + "}\n"

    assert _emit007(tmp_path / "plain", _STORAGE_BOUND)
    assert _emit007(tmp_path / "mapped", mapped) == []
