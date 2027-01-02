"""A mapping can select a plain `int` field's JSON representation (C22).

A `using` was accepted only for the 64/128-bit kinds, so a plain `int` had no
way to ask for a string encoding -- the prerequisite C21 recorded as blocking
the `@wire` rejection, and the reason `samples/mvp/customer.mdl` could not
convert.

The two halves have to widen together: accepting the option without the emitter
support would accept a representation no target honours, which is the silent
loss the engineering gates forbid. So this pins both at once -- the vocabulary
accepts it, and every target renders it.
"""

from pathlib import Path

import pytest

from modelable.compiler.workspace import load_workspace
from modelable.refactor._target_emitters import TARGET_EMITTERS

_TARGETS = ("json-schema", "typescript", "csharp", "python", "go", "rust")

_MAPPED = """domain orders {
  owner: "orders-team"

  entity Order @ 1 (additive) {
    @key orderId: uuid
    amount: int
  }

  mapping Public for orders.Order @ 1 {
    json {
      amount using string
    }
  }
}
"""

_PLAIN = """domain orders {
  owner: "orders-team"

  entity Order @ 1 (additive) {
    @key orderId: uuid
    amount: int
  }
}
"""


def _emit(root: Path, source: str, target: str) -> str:
    root.mkdir(parents=True, exist_ok=True)
    (root / "orders.mdl").write_text(source, encoding="utf-8")
    workspace = load_workspace(root)
    assert not [d for d in workspace.errors if d.severity == "error"], workspace.errors
    artifacts = TARGET_EMITTERS[target](workspace, Path("preview"))  # type: ignore[operator]
    return "\n".join(repr(artifact.content) for artifact in artifacts)


@pytest.mark.parametrize("target", _TARGETS)
def test_the_mapping_actually_changes_the_output(tmp_path: Path, target: str) -> None:
    """Guards against passing vacuously: every target must render a
    string-encoded int differently from a plain one."""
    plain = _emit(tmp_path / f"{target}-plain", _PLAIN, target)
    mapped = _emit(tmp_path / f"{target}-mapped", _MAPPED, target)

    assert _normalise(plain) != _normalise(mapped)


def test_an_unsupported_representation_is_still_rejected(tmp_path: Path) -> None:
    source = _MAPPED.replace("using string", "using iso8601")
    (tmp_path / "orders.mdl").write_text(source, encoding="utf-8")

    errors = [d.message for d in load_workspace(tmp_path).errors if d.severity == "error"]

    assert any("iso8601" in message for message in errors)


def _normalise(rendered: str) -> str:
    import re

    without_metadata = re.sub(r"'x-modelable-wire': \{[^}]*\}\}?,? ?", "", rendered)
    return re.sub(r"0x[0-9a-f]{2},", "", without_metadata)


def test_rust_honours_a_string_encoded_plain_int(tmp_path: Path) -> None:
    """C22 recorded rust as honouring the choice on none of the wide kinds while
    json-schema, typescript, csharp, python and go honoured it on a plain `int`
    -- the same cross-target inconsistency T06a fixed for a declaration-level
    `fieldCase`. Rust renders the string codec now like every other target."""
    plain = _emit(tmp_path / "plain", _PLAIN, "rust")
    mapped = _emit(tmp_path / "mapped", _MAPPED, "rust")

    assert 'with = "modelable_json_str"' in mapped
    assert "modelable_json_str" not in plain
