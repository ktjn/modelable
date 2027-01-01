"""A mapping's `naming <case>` value comes from a closed vocabulary.

The grammar is `"naming" IDENT` with no vocabulary check, and
`apply_case_style` returns its input unchanged for anything it does not
recognise. So a typo -- `snake-case` for `snake_case`, or any other near miss
-- was accepted at domain scope and silently converted nothing, leaving the
built-in camelCase names in place with no diagnostic. That is the same
construct-without-behaviour the declaration-scope rejection closed, except on
the scope that works today.

`preserve` is a named member of the vocabulary rather than the unnamed default,
so asking for no conversion is expressible and a typo is not mistaken for it.
"""

import json
from pathlib import Path

import pytest

from modelable.compiler.workspace import load_workspace
from modelable.emitters.json_schema import emit_json_schema

_TEMPLATE = """domain shop {{
  owner: "team"
  entity Order @ 1 (additive) {{
    @key orderId: uuid
    totalAmount: int
  }}
  mapping ShopDefaults {{
    json {{
      naming {case}
    }}
  }}
}}
"""


def _workspace(root: Path, case: str):
    root.mkdir(parents=True, exist_ok=True)
    (root / "shop.mdl").write_text(_TEMPLATE.format(case=case), encoding="utf-8")
    return load_workspace(root)


def _property_names(workspace, out: Path) -> set[str]:
    artifact = next(art for art in emit_json_schema(workspace, out) if art.path.name == "shop.Order.v1.json")
    content = artifact.content
    if isinstance(content, str):
        content = json.loads(content)
    return set(content["properties"])


@pytest.mark.parametrize("case", ["nonsense_case", "snake-kase", "SnakeCase", "Snake_Case"])
def test_an_unknown_case_is_rejected(tmp_path: Path, case: str) -> None:
    workspace = _workspace(tmp_path / case, case)

    errors = [str(error) for error in workspace.errors if "MAP-002" in str(error)]
    assert errors, f"expected {case!r} to be rejected, got: {workspace.errors}"
    assert case in errors[0]


def test_the_rejection_lists_the_accepted_vocabulary(tmp_path: Path) -> None:
    """A near miss is the likely case, so the message has to show the spelling
    the author meant."""
    workspace = _workspace(tmp_path / "message", "snake-kase")

    message = next(str(error) for error in workspace.errors if "MAP-002" in str(error))
    for accepted in ("snake_case", "camelCase", "PascalCase", "SCREAMING_SNAKE_CASE", "kebab-case", "preserve"):
        assert accepted in message


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("snake_case", {"order_id", "total_amount"}),
        ("camelCase", {"orderId", "totalAmount"}),
        ("PascalCase", {"OrderId", "TotalAmount"}),
        ("SCREAMING_SNAKE_CASE", {"ORDER_ID", "TOTAL_AMOUNT"}),
        ("kebab-case", {"order-id", "total-amount"}),
    ],
)
def test_every_accepted_case_converts(tmp_path: Path, case: str, expected: set[str]) -> None:
    workspace = _workspace(tmp_path / case.lower(), case)
    assert not workspace.errors, workspace.errors

    assert _property_names(workspace, tmp_path / f"{case.lower()}-out") == expected


def test_preserve_is_accepted_and_converts_nothing(tmp_path: Path) -> None:
    """The behaviour an unknown value used to have, now reachable on purpose."""
    workspace = _workspace(tmp_path / "preserve", "preserve")
    assert not workspace.errors, workspace.errors

    assert _property_names(workspace, tmp_path / "preserve-out") == {"orderId", "totalAmount"}
