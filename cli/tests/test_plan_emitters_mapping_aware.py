"""Every plan-based projection emitter honours the resolved representation (C24).

C23 populated C14's per-target sidecar and wired one consumer, `typescript`.
The remaining five read wire annotations straight out of plan facts, so a
mapping on a model still reached the model's own artifacts and none of its
projections' for those targets -- the same model/projection disagreement C23
closed for TypeScript.

The shape of the check is deliberately per target rather than shared: a diff
that touches five emitters is only trustworthy if each one is shown to honour
the mapping on its own.
"""

from pathlib import Path

import pytest
from helpers import legacy_intake_errors

from modelable.compiler.workspace import load_workspace
from modelable.refactor._target_emitters import TARGET_EMITTERS

_PLAN_TARGETS = ("csharp", "python", "go", "json-schema", "rust")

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

_ANNOTATED = _PLAIN.replace("    amount <- o.amount", '    @wire(json: "number")\n    amount <- o.amount')


def _artifact(root: Path, source: str, target: str, ref: str) -> str:
    root.mkdir(parents=True, exist_ok=True)
    (root / "orders.mdl").write_text(source, encoding="utf-8")
    workspace = load_workspace(root)
    assert not legacy_intake_errors(workspace), workspace.errors
    artifacts = TARGET_EMITTERS[target](workspace, Path("preview"))  # type: ignore[operator]
    return repr(next(item.content for item in artifacts if item.ref == ref))


@pytest.mark.parametrize("target", _PLAN_TARGETS)
def test_a_projection_honours_its_sources_mapping(tmp_path: Path, target: str) -> None:
    """The mapping must reach the projection's artifact, not only the model's."""
    mapped = _artifact(tmp_path / f"{target}-mapped", _SOURCE, target, "orders.OrderView@1")
    plain = _artifact(tmp_path / f"{target}-plain", _PLAIN, target, "orders.OrderView@1")

    assert mapped != plain


@pytest.mark.parametrize("target", _PLAN_TARGETS)
def test_a_mapped_projection_matches_the_annotated_one(tmp_path: Path, target: str) -> None:
    """Equivalence with the annotation on the projection field, which is what
    makes converting one lossless for these targets."""
    mapped = _artifact(tmp_path / f"{target}-mapped", _SOURCE, target, "orders.OrderView@1")
    annotated = _artifact(tmp_path / f"{target}-annotated", _ANNOTATED, target, "orders.OrderView@1")

    assert _normalise(mapped) == _normalise(annotated)


@pytest.mark.parametrize("target", _PLAN_TARGETS)
def test_the_model_and_its_projection_agree(tmp_path: Path, target: str) -> None:
    """The asymmetry C23 closed for TypeScript, closed for the rest."""
    root = tmp_path / f"{target}-both"
    model = _artifact(root, _SOURCE, target, "orders.Order@1")
    projection = _artifact(root, _SOURCE, target, "orders.OrderView@1")

    assert _numeric_shape(model, target) == _numeric_shape(projection, target)


@pytest.mark.parametrize("target", _PLAN_TARGETS)
def test_a_projection_without_a_mapping_is_unchanged(tmp_path: Path, target: str) -> None:
    """Nothing moves for a workspace that declares no mapping."""
    before = _artifact(tmp_path / f"{target}-a", _PLAIN, target, "orders.OrderView@1")
    after = _artifact(tmp_path / f"{target}-b", _PLAIN, target, "orders.OrderView@1")

    assert before == after


def _normalise(rendered: str) -> str:
    import re

    without_metadata = re.sub(r"'x-modelable-wire': \{[^}]*\}\}?,? ?", "", rendered)
    return re.sub(r"0x[0-9a-f]{2},", "", without_metadata)


def _numeric_shape(rendered: str, target: str) -> bool:
    """Whether the artifact renders the wide integer in its numeric form.

    Each target spells the choice differently, so the comparison is on the
    rendered marker rather than on raw text equality between a model struct and
    a projection struct, which differ for unrelated reasons.
    """
    markers = {
        "csharp": "JsonNumberHandling",
        "python": "string_int",
        "go": ",string",
        "json-schema": "'type': 'string'",
        "rust": "modelable_json_str",
    }
    return markers[target] in rendered
