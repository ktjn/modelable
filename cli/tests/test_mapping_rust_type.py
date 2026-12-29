"""A mapping carries a field's native Rust type (D1/D7, C18).

C17 gave a storage mapping the `type` clause for SQL physical types. Rust's
native type is the same idea for a different target: `@wire(rust.type: "u64")`
replaces the generated field's Rust type, and that annotation is the second of
the three destinations M07a recorded as missing before `@wire` can be rejected
rather than warned about.

The rule that makes this delicate is C09's: an override to an unsigned or
narrower Rust type is rejected unless an explicit `constraint { min, max }`
proves it lossless. A mapping must not be a way around that check, so the same
validation runs on the mapped type -- at workspace load, where the author sees
it, rather than at emission.
"""

import re
from pathlib import Path

import pytest
from helpers import legacy_intake_errors

from modelable.compiler.render import render_mdl
from modelable.compiler.workspace import load_workspace
from modelable.emitters.rust import emit_rust

_CONSTRAINED = """domain telemetry {
  owner: "telemetry-team"

  entity Reading @ 1 (additive) {
    @key
    readingId: uuid
    observedNanos: int
      constraint { min: 0, max: 9223372036854775807 }
  }

  mapping Native for telemetry.Reading @ 1 {
    rust {
      observedNanos type "u64"
    }
  }
}
"""

_LEGACY = """domain telemetry {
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


_SIGNATURE_ROW = re.compile(r"^\s+0x[0-9a-f]{2},.*$", re.MULTILINE)


def _without_signature(rendered: str) -> str:
    return _SIGNATURE_ROW.sub("        <signature>", rendered)


def _rust(root: Path, source: str) -> str:
    root.mkdir(parents=True, exist_ok=True)
    (root / "telemetry.mdl").write_text(source, encoding="utf-8")
    workspace = load_workspace(root)
    assert not legacy_intake_errors(workspace), workspace.errors
    return "\n".join(
        artifact.content for artifact in emit_rust(workspace, Path("preview")) if isinstance(artifact.content, str)
    )


def test_a_mapped_rust_type_reaches_the_generated_struct(tmp_path: Path) -> None:
    rust = _rust(tmp_path, _CONSTRAINED)

    assert "observed_nanos: u64" in rust


def test_a_mapped_rust_type_matches_the_legacy_wire_hint(tmp_path: Path) -> None:
    """The equivalence that makes retiring the annotation possible.

    Modulo the embedded `SCHEMA_CONTENT_SIGNATURE`, which necessarily differs:
    the legacy signature counts a wire annotation as part of schema identity, so
    moving a representation option out of one changes it. That is the identity
    split D5 anticipated and M02a's conversion gate already works around.
    """
    mapped = _rust(tmp_path / "mapped", _CONSTRAINED)
    legacy = _rust(tmp_path / "legacy", _LEGACY)

    assert "observed_nanos: u64" in legacy
    assert _without_signature(mapped) == _without_signature(legacy)


def test_a_mapped_rust_type_round_trips_through_render(tmp_path: Path) -> None:
    (tmp_path / "telemetry.mdl").write_text(_CONSTRAINED, encoding="utf-8")
    workspace = load_workspace(tmp_path)

    rendered = render_mdl(workspace.sources[0].mdl)

    assert 'observedNanos type "u64"' in rendered


def test_a_narrowing_mapped_type_is_rejected_without_a_constraint(tmp_path: Path) -> None:
    """C09's rule applies to the mapped type too: a mapping is not a way around
    it. Reported at load, where the author can see it."""
    source = _CONSTRAINED.replace("\n      constraint { min: 0, max: 9223372036854775807 }", "")
    (tmp_path / "telemetry.mdl").write_text(source, encoding="utf-8")

    errors = [d.message for d in load_workspace(tmp_path).errors if d.severity == "error"]

    assert any("cannot represent every value" in message for message in errors)
    assert any("u64" in message for message in errors)


def test_an_unsafe_mapped_rust_type_is_rejected(tmp_path: Path) -> None:
    source = _CONSTRAINED.replace('type "u64"', 'type "u64; std::process::exit(1)"')
    (tmp_path / "telemetry.mdl").write_text(source, encoding="utf-8")

    errors = [d.message for d in load_workspace(tmp_path).errors if d.severity == "error"]

    assert any("unsafe" in message.lower() for message in errors)


def test_a_mapped_rust_type_overrides_the_legacy_hint(tmp_path: Path) -> None:
    source = _LEGACY.replace(
        "  }\n}\n",
        '  }\n\n  mapping Native for telemetry.Reading @ 1 {\n    rust {\n      observedNanos type "i64"\n    }\n  }\n}\n',
        1,
    )

    rust = _rust(tmp_path, source)

    assert "observed_nanos: i64" in rust
    assert "observed_nanos: u64" not in rust


def test_a_field_without_a_mapped_type_keeps_its_derived_type(tmp_path: Path) -> None:
    rust = _rust(tmp_path, _CONSTRAINED)

    assert "reading_id: " in rust
    assert "reading_id: u64" not in rust


@pytest.mark.parametrize("native", ["u64", "i64", "u32"])
def test_representative_native_types_are_accepted(tmp_path: Path, native: str) -> None:
    source = _CONSTRAINED.replace('type "u64"', f'type "{native}"').replace(
        "max: 9223372036854775807", "max: 2147483647"
    )

    rust = _rust(tmp_path / native, source)

    assert f"observed_nanos: {native}" in rust
