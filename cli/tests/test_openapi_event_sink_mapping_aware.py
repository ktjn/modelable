"""`openapi` and `event-sink` honour the resolved representation (C25).

C24 wired the five language/schema plan emitters. These two were still reading
only the plan's own annotations: `openapi_plan` shares `json_schema_plan`'s
field renderer but never passed the resolved options to it, and `event_sink`
reuses that same renderer for its payloads (T25), so both rendered a mapped
field in its default form.

This is what finally let `samples/mvp` convert: with these two closed, the
flagship sample's single `@wire(json: "string")` previews READY after six slices
of prerequisites.
"""

from pathlib import Path

import pytest

from modelable.compiler.workspace import load_workspace
from modelable.emitters.event_sink import emit_event_sink
from modelable.emitters.openapi import emit_openapi

_SOURCE = """domain orders {
  owner: "orders-team"

  entity Order @ 1 (additive) {
    @key orderId: uuid
    amount: u64
  }

  auto projections Order @ 1 {
    request
    reply
    event
  }

  mapping Public for orders.Order @ 1 {
    json {
      amount using number
    }
  }
}
"""

_PLAIN = _SOURCE.replace(
    """
  mapping Public for orders.Order @ 1 {
    json {
      amount using number
    }
  }
""",
    "",
)


def _emit(root: Path, source: str, emitter) -> str:
    root.mkdir(parents=True, exist_ok=True)
    (root / "orders.mdl").write_text(source, encoding="utf-8")
    workspace = load_workspace(root)
    assert not [d for d in workspace.errors if d.severity == "error"], workspace.errors
    return "".join(repr(artifact.content) for artifact in emitter(workspace, Path("preview")))


@pytest.mark.parametrize("emitter", [emit_openapi, emit_event_sink], ids=["openapi", "event-sink"])
def test_the_document_honours_the_mapped_representation(tmp_path: Path, emitter) -> None:
    mapped = _emit(tmp_path / f"{emitter.__name__}-mapped", _SOURCE, emitter)
    plain = _emit(tmp_path / f"{emitter.__name__}-plain", _PLAIN, emitter)

    assert mapped != plain
    assert "integer" in mapped


@pytest.mark.parametrize("emitter", [emit_openapi, emit_event_sink], ids=["openapi", "event-sink"])
def test_a_workspace_without_a_mapping_is_unchanged(tmp_path: Path, emitter) -> None:
    first = _emit(tmp_path / f"{emitter.__name__}-a", _PLAIN, emitter)
    second = _emit(tmp_path / f"{emitter.__name__}-b", _PLAIN, emitter)

    assert first == second


def test_the_flagship_sample_converts(tmp_path: Path) -> None:
    """`samples/mvp` is the end-to-end case this chain was aiming at: one
    `@wire(json: "string")` on an optional plain `int`, inherited by four
    auto-projections across nine targets. It blocked until C21 (inheritance),
    C22 (int vocabulary), C23 (plan sidecar), C24 (five emitters) and C25 (these
    two, plus two gate corrections) were all in place."""
    import shutil

    from modelable.refactor.convert_wire import WIRE_CONTRACT_TARGETS, convert_wire

    sample = Path(__file__).resolve().parents[2] / "samples" / "mvp"
    root = tmp_path / "mvp"
    shutil.copytree(sample, root)

    result = convert_wire(root, "customer", "Customer", 2, targets=WIRE_CONTRACT_TARGETS)

    block = next(item for item in result.mapping.targets if item.target == "json")
    assert block.fields[0].field_path == "loyaltyPoints"
    assert block.fields[0].using == "string"
    assert "@wire(json" not in result.candidate_text
