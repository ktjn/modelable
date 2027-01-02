"""A mapping carries a semantic declaration's representation (D1/D7, C27).

`@wire` attaches to four declaration scopes. Three have a mapping destination:
a field's options (C17-C20), and a model's or projection's `json.fieldCase`
(the mapping's `naming`, T06a-T08a). The fourth does not -- a `semantic`
declaration accepts exactly two options,

    @wire(rust.type: "jiff::Timestamp") semantic When: timestamp
    @wire(json: "number")               semantic Big: int

and neither has anywhere to go, so rejecting the annotation (M07f) would
strand a workspace that uses the documented form with nowhere to move it.

Both are declaration-scope rather than per-field, which is new: a target block
has carried a whole-declaration `as` since C03a, and now carries a
whole-declaration `type` and `using` the same way. The annotation's own
validation rules apply unchanged to the mapped form -- a mapping must not be a
way around them -- and are reported when the workspace loads.
"""

import re
from pathlib import Path

import pytest
from helpers import legacy_intake_errors

from modelable.compiler.render import render_mdl
from modelable.compiler.workspace import load_workspace
from modelable.emitters.rust import emit_rust
from modelable.refactor._target_emitters import TARGET_EMITTERS

_MAPPED_RUST = """domain events {
  owner: "events-team"

  semantic When: timestamp

  entity Span @ 1 (additive) {
    @key
    spanId: uuid
    startedAt: When
  }

  mapping Native for events.When @ 0 {
    rust {
      type "jiff::Timestamp"
    }
  }
}
"""

_LEGACY_RUST = """domain events {
  owner: "events-team"

  @wire(rust.type: "jiff::Timestamp")
  semantic When: timestamp

  entity Span @ 1 (additive) {
    @key
    spanId: uuid
    startedAt: When
  }
}
"""

_MAPPED_JSON = """domain events {
  owner: "events-team"

  semantic Big: int

  entity Span @ 1 (additive) {
    @key
    spanId: uuid
    total: Big
  }

  mapping Public for events.Big @ 0 {
    json {
      using number
    }
  }
}
"""

_LEGACY_JSON = """domain events {
  owner: "events-team"

  @wire(json: "number")
  semantic Big: int

  entity Span @ 1 (additive) {
    @key
    spanId: uuid
    total: Big
  }
}
"""

_PLAIN_JSON = _MAPPED_JSON.replace(
    """
  mapping Public for events.Big @ 0 {
    json {
      using number
    }
  }
""",
    "",
)


_SIGNATURE_ROW = re.compile(r"^\s+0x[0-9a-f]{2},.*$", re.MULTILINE)


def _without_signature(rendered: str) -> str:
    return _SIGNATURE_ROW.sub("        <signature>", rendered)


def _rust(root: Path, source: str) -> str:
    root.mkdir(parents=True, exist_ok=True)
    (root / "events.mdl").write_text(source, encoding="utf-8")
    workspace = load_workspace(root)
    assert not legacy_intake_errors(workspace), workspace.errors
    return "\n".join(
        artifact.content for artifact in emit_rust(workspace, Path("preview")) if isinstance(artifact.content, str)
    )


def _errors(root: Path, source: str) -> list[str]:
    root.mkdir(parents=True, exist_ok=True)
    (root / "events.mdl").write_text(source, encoding="utf-8")
    return [d.message for d in load_workspace(root).errors if d.severity == "error"]


def test_a_mapped_rust_type_reaches_the_generated_newtype(tmp_path: Path) -> None:
    rust = _rust(tmp_path, _MAPPED_RUST)

    assert "jiff::Timestamp" in rust


def test_a_mapped_rust_type_matches_the_legacy_wire_hint(tmp_path: Path) -> None:
    """The equivalence that makes retiring the annotation possible, modulo the
    embedded `SCHEMA_CONTENT_SIGNATURE`: the legacy signature counts a wire
    annotation as part of schema identity, so moving the option out of one
    changes it. That is the identity split D5 anticipated."""
    mapped = _rust(tmp_path / "mapped", _MAPPED_RUST)
    legacy = _rust(tmp_path / "legacy", _LEGACY_RUST)

    assert "jiff::Timestamp" in legacy
    assert _without_signature(mapped) == _without_signature(legacy)


def test_a_mapped_json_encoding_matches_the_legacy_wire_hint(tmp_path: Path) -> None:
    mapped = _rust(tmp_path / "mapped", _MAPPED_JSON)
    legacy = _rust(tmp_path / "legacy", _LEGACY_JSON)

    assert _without_signature(mapped) == _without_signature(legacy)


def test_a_mapped_json_encoding_keeps_a_wide_int_a_number(tmp_path: Path) -> None:
    mapped = _rust(tmp_path / "mapped", _MAPPED_JSON)
    plain = _rust(tmp_path / "plain", _PLAIN_JSON)

    assert "modelable_json_str" in plain
    assert "modelable_json_str" not in mapped


def test_a_declaration_scope_option_round_trips_through_render(tmp_path: Path) -> None:
    (tmp_path / "events.mdl").write_text(_MAPPED_RUST, encoding="utf-8")
    workspace = load_workspace(tmp_path)

    rendered = render_mdl(workspace.sources[0].mdl)

    assert 'type "jiff::Timestamp"' in rendered
    assert "mapping Native for events.When @ 0" in rendered


def test_a_mapping_wins_over_the_legacy_hint(tmp_path: Path) -> None:
    source = _LEGACY_RUST.removesuffix("}\n") + (
        '\n  mapping Native for events.When @ 0 {\n    rust {\n      type "jiff::Zoned"\n    }\n  }\n}\n'
    )

    rust = _rust(tmp_path, source)

    assert "jiff::Zoned" in rust
    assert "jiff::Timestamp" not in rust


def test_an_unsafe_mapped_rust_type_is_rejected(tmp_path: Path) -> None:
    source = _MAPPED_RUST.replace('type "jiff::Timestamp"', 'type "u64; std::process::exit(1)"')

    errors = _errors(tmp_path, source)

    assert any("unsafe" in message.lower() for message in errors)


def test_a_mapped_rust_type_on_an_unsupported_underlying_is_rejected(tmp_path: Path) -> None:
    """The annotation's own rule, applied to the mapped form: `rust.type` is
    accepted only on an unsized int or a temporal underlying type."""
    source = _MAPPED_RUST.replace("semantic When: timestamp", "semantic When: string")

    errors = _errors(tmp_path, source)

    assert any("int and temporal" in message for message in errors)


@pytest.mark.parametrize("encoding", ["string", "snake_case"])
def test_an_unsupported_mapped_json_encoding_is_rejected(tmp_path: Path, encoding: str) -> None:
    """A semantic declaration supports only `json: "number"`; the mapped form
    is held to the same closed vocabulary."""
    source = _MAPPED_JSON.replace("using number", f"using {encoding}")

    errors = _errors(tmp_path / encoding, source)

    assert errors


def test_a_workspace_without_a_mapping_is_unchanged(tmp_path: Path) -> None:
    plain = _MAPPED_RUST.replace(
        '\n  mapping Native for events.When @ 0 {\n    rust {\n      type "jiff::Timestamp"\n    }\n  }\n', ""
    )

    first = _rust(tmp_path / "a", plain)
    second = _rust(tmp_path / "b", plain)

    assert first == second
    assert "jiff::Timestamp" not in first


_VISIBLE_TARGETS = ("json-schema", "rust")
"""Targets whose output visibly changes for this declaration's representation.

Narrowed when the representation stopped being lowered onto each field as a
synthesised `@wire` annotation: `grpc`, `markdown` and `protobuf` differed only
because that annotation was part of the field's annotation list and so of the
declaration's content signature. A JSON representation has no business changing
Protobuf bytes, so their output is now identical either way and only the targets
that actually render the representation are listed.

The rest render a plain `int` the same either way, so only equivalence is
checkable there -- which is the property that matters for a conversion.
"""


def _emit(root: Path, source: str, target: str) -> str:
    root.mkdir(parents=True, exist_ok=True)
    (root / "events.mdl").write_text(source, encoding="utf-8")
    workspace = load_workspace(root)
    assert not legacy_intake_errors(workspace), workspace.errors
    return "".join(repr(artifact.content) for artifact in TARGET_EMITTERS[target](workspace, Path("preview")))  # type: ignore[operator]


@pytest.mark.parametrize("target", sorted(TARGET_EMITTERS))
def test_a_mapped_json_encoding_is_resolved_for_every_target(tmp_path: Path, target: str) -> None:
    """Every target resolves the representation without raising, and rust and
    json-schema render it.

    This compared the mapped form against the annotated one while the loader
    lowered a semantic declaration's representation onto each field by
    synthesising `@wire`. The annotation is refused on load and the lowering is
    gone, so there is no annotated form left to compare against; what remains
    checkable for every target is that resolution succeeds.
    """
    # Emitting is the check: resolving the representation raises for an
    # unsupported value, and a target with nothing to render for this
    # declaration -- the sql pair, which has no table here -- returns empty
    # text rather than failing.
    assert isinstance(_emit(tmp_path / f"{target}-mapped", _MAPPED_JSON, target), str)


@pytest.mark.parametrize("target", _VISIBLE_TARGETS)
def test_a_mapped_json_encoding_changes_the_targets_that_render_it(tmp_path: Path, target: str) -> None:
    """The equivalence above would also hold if the mapping did nothing at all."""
    mapped = _emit(tmp_path / f"{target}-mapped", _MAPPED_JSON, target)
    plain = _emit(tmp_path / f"{target}-plain", _PLAIN_JSON, target)

    assert mapped != plain


def _emit_markers(root: Path, source: str, target: str) -> str:
    """Generated text for one target, for the cross-target checks below."""
    from modelable.emitters.csharp import emit_csharp
    from modelable.emitters.go import emit_go
    from modelable.emitters.json_schema import emit_json_schema
    from modelable.emitters.python import emit_python
    from modelable.emitters.typescript import emit_typescript

    emitters = {
        "python": emit_python,
        "typescript": emit_typescript,
        "csharp": emit_csharp,
        "go": emit_go,
        "json-schema": emit_json_schema,
    }
    root.mkdir(parents=True, exist_ok=True)
    (root / "events.mdl").write_text(source, encoding="utf-8")
    workspace = load_workspace(root)
    assert not workspace.errors, workspace.errors
    return "\n".join(
        artifact.content
        for artifact in emitters[target](workspace, Path("preview"))
        if isinstance(artifact.content, str)
    )


_WIDE_MAPPED = """domain events {
  owner: "events-team"

  semantic Big: u64

  entity Span @ 1 (additive) {
    @key
    spanId: uuid
    total: Big
  }

  mapping Public for events.Big @ 0 {
    json {
      using number
    }
  }
}
"""

_WIDE_PLAIN = """domain events {
  owner: "events-team"

  semantic Big: u64

  entity Span @ 1 (additive) {
    @key
    spanId: uuid
    total: Big
  }
}
"""


@pytest.mark.parametrize(
    ("target", "mapped_marker", "plain_marker"),
    [
        ("python", "out['total'] = self.total", "out['total'] = str(self.total)"),
        ("typescript", "total: number;", "total: string;"),
    ],
)
def test_a_mapped_semantic_json_encoding_reaches_every_target(
    tmp_path: Path, target: str, mapped_marker: str, plain_marker: str
) -> None:
    """A semantic declaration's mapped `json { using number }` has to reach the
    fields that use it, for every target and not only rust.

    Coverage this file lacked: every existing check here renders rust, which
    reads the declaration directly. The other targets read the representation
    from the *field*, so they depend on the semantic type's choice being
    propagated to it -- and nothing asserted that, which let a removal of that
    propagation emit a string where a number belongs while all 26 golden
    artifacts stayed green.
    """
    mapped = _emit_markers(tmp_path / f"{target}-mapped", _WIDE_MAPPED, target)
    plain = _emit_markers(tmp_path / f"{target}-plain", _WIDE_PLAIN, target)

    assert mapped_marker in mapped
    assert plain_marker in plain
    assert plain_marker not in mapped
