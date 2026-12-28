"""A plan carries each target's resolved per-field representation (C23).

The gap T06 first recorded and every target slice since has repeated: the
plan-based projection emitters consult no mapping, so a mapping on a model
reaches the model's own artifacts and none of its projections'. C21 made
resolution inherit correctly; nothing asked for it at emission.

The plan is shared by every target, so a field's resolved name or encoding
cannot be written into its generic `fields` entry -- that would corrupt the plan
for every other target reading the same document. C14 anticipated exactly this
and added a per-target `target_representations` sidecar, which until now carried
only a fingerprint. This extends it with the resolved per-field options and
populates it, so an emitter reads its own target's view without re-resolving the
mapping from raw MDL.
"""

from pathlib import Path

import pytest

from modelable.compiler.workspace import load_workspace
from modelable.emitters.typescript import emit_typescript
from modelable.planner.plans import build_plan_documents
from modelable.planner.protocol import PlanProtocolError, validate_plan

_SOURCE = """domain orders {
  owner: "orders-team"

  entity Order @ 1 (additive) {
    @key orderId: uuid
    amount: u64
  }

  projection OrderView @ 1
    from orders.Order @ 1 as o
  {
    orderId <- o.orderId
    amount <- o.amount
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


def _workspace(root: Path, source: str = _SOURCE):
    root.mkdir(parents=True, exist_ok=True)
    (root / "orders.mdl").write_text(source, encoding="utf-8")
    workspace = load_workspace(root)
    assert not [d for d in workspace.errors if d.severity == "error"], workspace.errors
    return workspace


def _representation(document, target: str) -> dict[str, object] | None:
    entries = document.get("target_representations", [])
    return next((entry for entry in entries if entry["target"] == target), None)


def test_a_plan_carries_the_resolved_representation_for_a_target(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)

    document = next(d for d in build_plan_documents(workspace) if d["projection"] == "OrderView")

    entry = _representation(document, "json")
    assert entry is not None
    assert {"field": "amount", "using": "number"} in entry["fields"]


def test_a_projection_without_any_mapping_carries_no_entry(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path, _PLAIN)

    document = next(d for d in build_plan_documents(workspace) if d["projection"] == "OrderView")

    assert _representation(document, "json") is None


def test_the_generic_field_entry_is_untouched(tmp_path: Path) -> None:
    """The representation lives in the sidecar precisely so the plan's own
    fields stay target-neutral for every other consumer."""
    workspace = _workspace(tmp_path)

    document = next(d for d in build_plan_documents(workspace) if d["projection"] == "OrderView")

    field = next(item for item in document["fields"] if item["name"] == "amount")
    assert "using" not in field
    assert field["name"] == "amount"


def test_the_plan_schema_accepts_and_rejects_the_extended_entry(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)
    document = next(d for d in build_plan_documents(workspace) if d["projection"] == "OrderView")

    assert validate_plan(document)

    broken = {
        **document,
        "target_representations": [
            {**_representation(document, "json"), "fields": [{"field": "amount", "bogus": "x"}]}
        ],
    }
    with pytest.raises(PlanProtocolError, match="bogus"):
        validate_plan(broken)


def test_the_projection_emitter_honours_the_mapped_representation(tmp_path: Path) -> None:
    """The point of the slice: a projection's generated artifact now follows the
    mapping its source declares, which it previously ignored."""
    mapped = _workspace(tmp_path / "mapped")
    plain = _workspace(tmp_path / "plain", _PLAIN)

    mapped_view = next(a.content for a in emit_typescript(mapped, Path("out")) if a.ref == "orders.OrderView@1")
    plain_view = next(a.content for a in emit_typescript(plain, Path("out")) if a.ref == "orders.OrderView@1")

    assert "amount: number" in mapped_view
    assert "amount: string" in plain_view


def test_the_model_and_its_projection_agree(tmp_path: Path) -> None:
    """The asymmetry this closes: the model honoured the mapping, its
    projection did not."""
    workspace = _workspace(tmp_path)

    artifacts = {a.ref: a.content for a in emit_typescript(workspace, Path("out"))}

    assert "amount: number" in artifacts["orders.Order@1"]
    assert "amount: number" in artifacts["orders.OrderView@1"]
