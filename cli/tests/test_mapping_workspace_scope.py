"""A `workspace` block may carry a `naming` convention for every domain (N02, D1).

D1 approves overriding conventions "at workspace and declaration level", and the
resolver's own docstring recorded the omission: "Semantic-type and workspace
scope have no grammar yet, so only the scopes that exist today are resolved."
The `workspace { }` block already existed, so this is a mapping in its item set
rather than a new top-level construct.

File independence matters here in a way it did not before. `load_workspace`
merged a second file's workspace block by replacing the first
(`merged.workspace = mdl.workspace`), so two files declaring different
conventions silently resolved to whichever file sorted last. D1's rule is
applied instead: accept identical duplicates, reject conflicting ones with both
locations.
"""

import json
from pathlib import Path

from modelable.compiler.workspace import load_workspace
from modelable.emitters.json_schema import emit_json_schema

_WORKSPACE = """workspace {
  name: "shop-workspace"
  mapping WorkspaceDefaults {
    json {
      naming snake_case
    }
  }
}
"""

_DOMAIN = """domain shop {
  owner: "team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    totalAmount: int
  }
}
"""

_SECOND_DOMAIN = """domain billing {
  owner: "team"
  entity Invoice @ 1 (additive) {
    @key invoiceId: uuid
    dueAmount: int
  }
}
"""


def _write(root: Path, files: dict[str, str]):
    root.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (root / name).write_text(text, encoding="utf-8")
    return load_workspace(root)


def _property_names(workspace, out: Path, artifact_name: str) -> set[str]:
    artifact = next(art for art in emit_json_schema(workspace, out) if art.path.name == artifact_name)
    content = artifact.content
    if isinstance(content, str):
        content = json.loads(content)
    return set(content["properties"])


def test_a_workspace_convention_applies_to_every_domain(tmp_path: Path) -> None:
    root = tmp_path / "applies"
    workspace = _write(root, {"ws.mdl": _WORKSPACE, "shop.mdl": _DOMAIN, "billing.mdl": _SECOND_DOMAIN})
    assert not workspace.errors, workspace.errors

    out = tmp_path / "applies-out"
    assert _property_names(workspace, out, "shop.Order.v1.json") == {"order_id", "total_amount"}
    assert _property_names(workspace, out, "billing.Invoice.v1.json") == {"invoice_id", "due_amount"}


def test_a_domain_convention_overrides_the_workspace_one(tmp_path: Path) -> None:
    """Narrower scope wins, which is the existing broadest-to-narrowest order."""
    root = tmp_path / "override"
    domain_with_own = """domain shop {
  owner: "team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    totalAmount: int
  }
  mapping ShopDefaults {
    json {
      naming SCREAMING_SNAKE_CASE
    }
  }
}
"""
    workspace = _write(root, {"ws.mdl": _WORKSPACE, "shop.mdl": domain_with_own, "billing.mdl": _SECOND_DOMAIN})
    assert not workspace.errors, workspace.errors

    out = tmp_path / "override-out"
    assert _property_names(workspace, out, "shop.Order.v1.json") == {"ORDER_ID", "TOTAL_AMOUNT"}
    assert _property_names(workspace, out, "billing.Invoice.v1.json") == {"invoice_id", "due_amount"}


def test_two_files_with_conflicting_workspace_blocks_are_rejected(tmp_path: Path) -> None:
    """Previously the later file silently replaced the earlier one, so the
    convention depended on filename order."""
    other = _WORKSPACE.replace("snake_case", "kebab-case").replace("shop-workspace", "other-workspace")
    workspace = _write(tmp_path / "conflict", {"a-ws.mdl": _WORKSPACE, "b-ws.mdl": other, "shop.mdl": _DOMAIN})

    errors = [str(error) for error in workspace.errors if "WS-001" in str(error)]
    assert errors, f"expected a conflict, got: {workspace.errors}"
    assert "a-ws.mdl" in errors[0]
    assert "b-ws.mdl" in errors[0]


def test_identical_workspace_blocks_in_two_files_are_accepted(tmp_path: Path) -> None:
    """D1: merge independent options and accept identical duplicates."""
    workspace = _write(tmp_path / "identical", {"a-ws.mdl": _WORKSPACE, "b-ws.mdl": _WORKSPACE, "shop.mdl": _DOMAIN})

    assert not workspace.errors, workspace.errors
    assert _property_names(workspace, tmp_path / "identical-out", "shop.Order.v1.json") == {
        "order_id",
        "total_amount",
    }


def test_a_workspace_mapping_may_not_bind_one_declaration(tmp_path: Path) -> None:
    """Workspace scope carries conventions; a mapping bound to one declaration
    belongs in that declaration's domain, where it can be resolved at all."""
    bound = _WORKSPACE.replace("mapping WorkspaceDefaults {", "mapping WorkspaceDefaults for shop.Order @ 1 {")
    workspace = _write(tmp_path / "bound", {"ws.mdl": bound, "shop.mdl": _DOMAIN})

    errors = [str(error) for error in workspace.errors if "MAP-006" in str(error)]
    assert errors, f"expected a MAP-006 error, got: {workspace.errors}"
    assert "workspace" in errors[0].lower()
