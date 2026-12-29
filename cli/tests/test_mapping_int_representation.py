"""A mapping can select a plain `int` field's JSON representation (C22).

`@wire(json: "string")` is accepted on `int` as well as the 64/128-bit kinds
(`_JSON_ENCODABLE_INT_KINDS`), and six targets honour it. A mapping's `using`
was accepted only for the wide kinds, so that annotation had no equivalent --
the prerequisite C21 recorded as blocking the `@wire` rejection, and the reason
`samples/mvp/customer.mdl` could not convert.

The two halves have to widen together: accepting the option without the emitter
support would accept a representation no target honours, which is the silent
loss the engineering gates forbid. So this pins both at once -- the vocabulary
accepts it, and every target that honours the annotation produces the same
output from the mapping.
"""

from pathlib import Path

import pytest
from helpers import legacy_intake_errors

from modelable.compiler.workspace import load_workspace
from modelable.refactor._target_emitters import TARGET_EMITTERS

_TARGETS = ("json-schema", "typescript", "csharp", "python", "go", "rust")

_ANNOTATION = """domain orders {
  owner: "orders-team"

  entity Order @ 1 (additive) {
    @key orderId: uuid
    @wire(json: "string")
    amount: int
  }
}
"""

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
    assert not legacy_intake_errors(workspace), workspace.errors
    artifacts = TARGET_EMITTERS[target](workspace, Path("preview"))  # type: ignore[operator]
    return "\n".join(repr(artifact.content) for artifact in artifacts)


@pytest.mark.parametrize("target", _TARGETS)
def test_a_mapping_matches_the_annotation_on_a_plain_int(tmp_path: Path, target: str) -> None:
    """Equivalence per target, which is what makes converting the annotation
    lossless. Compared modulo the echoed `x-modelable-wire` metadata and the
    embedded schema signature, both of which record the annotation itself."""
    annotated = _emit(tmp_path / f"{target}-annotated", _ANNOTATION, target)
    mapped = _emit(tmp_path / f"{target}-mapped", _MAPPED, target)

    assert _normalise(annotated) == _normalise(mapped)


_HONOURING_TARGETS = tuple(target for target in _TARGETS if target != "rust")


@pytest.mark.parametrize("target", _HONOURING_TARGETS)
def test_the_mapping_actually_changes_the_output(tmp_path: Path, target: str) -> None:
    """Guards the test above from passing vacuously: each target that honours the
    choice must render a string-encoded int differently from a plain one.

    `rust` is excluded because it honours neither form -- see
    `test_rust_ignores_a_string_encoded_plain_int`.
    """
    plain = _emit(tmp_path / f"{target}-plain", _PLAIN, target)
    mapped = _emit(tmp_path / f"{target}-mapped", _MAPPED, target)

    assert _normalise(plain) != _normalise(mapped)


def test_an_unsupported_representation_is_still_rejected(tmp_path: Path) -> None:
    source = _MAPPED.replace("using string", "using iso8601")
    (tmp_path / "orders.mdl").write_text(source, encoding="utf-8")

    errors = [d.message for d in load_workspace(tmp_path).errors if d.severity == "error"]

    assert any("iso8601" in message for message in errors)


def test_the_sample_annotation_now_converts(tmp_path: Path) -> None:
    """`samples/mvp/customer.mdl`'s shape: an optional plain `int` carrying
    `@wire(json: "string")`, which blocked `modelable migrate` outright."""
    from modelable.refactor.convert_wire import WIRE_CONTRACT_TARGETS, convert_wire

    source = _ANNOTATION.replace("amount: int", "amount?: int")
    (tmp_path / "orders.mdl").write_text(source, encoding="utf-8")

    result = convert_wire(tmp_path, "orders", "Order", 1, targets=WIRE_CONTRACT_TARGETS)

    block = next(item for item in result.mapping.targets if item.target == "json")
    assert block.fields[0].using == "string"


def _normalise(rendered: str) -> str:
    import re

    without_metadata = re.sub(r"'x-modelable-wire': \{[^}]*\}\}?,? ?", "", rendered)
    return re.sub(r"0x[0-9a-f]{2},", "", without_metadata)


def test_rust_ignores_a_string_encoded_plain_int(tmp_path: Path) -> None:
    """Recorded, not fixed here: `rust` renders a plain `int` the same way
    whether or not a string encoding is requested, while json-schema,
    typescript, csharp, python and go all honour it. The same cross-target
    inconsistency T06a fixed for a declaration-level `fieldCase`. Fixing it
    changes output for workspaces carrying the annotation today, so it needs its
    own slice; what matters here is that the mapping is no worse than the
    annotation it replaces."""
    plain = _emit(tmp_path / "plain", _PLAIN, "rust")
    annotated = _emit(tmp_path / "annotated", _ANNOTATION, "rust")
    mapped = _emit(tmp_path / "mapped", _MAPPED, "rust")

    assert _normalise(plain) == _normalise(annotated)
    assert _normalise(plain) == _normalise(mapped)
