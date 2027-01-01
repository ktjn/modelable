"""`naming <case>` means nothing on a declaration-scoped mapping, so it is
rejected rather than ignored.

The option resolves at domain scope only: `resolve_field_mapping`'s naming layer
is built from mappings with no `for` clause. A declaration-scoped mapping
carrying one used to validate clean and change no output at all -- the
construct-without-behavior the truthful-capabilities gate forbids, and the same
shape as the json-schema `fieldCase` gap a consumer wrote a workaround for.

The two forms that do work are covered here too, so the rejection cannot be
mistaken for the option not working at all.
"""

from pathlib import Path

from modelable.compiler.workspace import load_workspace
from modelable.emitters.json_schema import emit_json_schema

_DECLARATION_SCOPED = """domain shop {
  owner: "team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    totalAmount: int
  }
  mapping OrderJson for Order @ 1 {
    json {
      naming snake_case
    }
  }
}
"""

_DOMAIN_SCOPED = """domain shop {
  owner: "team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    totalAmount: int
  }
  mapping ShopDefaults {
    json {
      naming snake_case
    }
  }
}
"""

_PER_FIELD = """domain shop {
  owner: "team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    totalAmount: int
  }
  mapping OrderJson for Order @ 1 {
    json {
      orderId as "order_id"
      totalAmount as "total_amount"
    }
  }
}
"""


def _workspace(root: Path, source: str):
    root.mkdir(parents=True, exist_ok=True)
    (root / "shop.mdl").write_text(source, encoding="utf-8")
    return load_workspace(root)


def _property_names(workspace, out: Path) -> set[str]:
    artifact = next(art for art in emit_json_schema(workspace, out) if art.path.name == "shop.Order.v1.json")
    content = artifact.content
    if isinstance(content, str):
        import json

        content = json.loads(content)
    return set(content["properties"])


def test_a_declaration_scoped_naming_is_rejected(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path / "scoped", _DECLARATION_SCOPED)

    errors = [error for error in workspace.errors if "MAP-006" in str(error)]
    assert errors, f"expected a MAP-006 error, got: {workspace.errors}"
    message = str(errors[0])
    assert "naming" in message
    assert "shop.Order@1" in message


def test_the_rejection_names_both_working_forms(tmp_path: Path) -> None:
    """A rejection that does not say where the option belongs would send an
    author looking for a replacement that does not exist."""
    workspace = _workspace(tmp_path / "message", _DECLARATION_SCOPED)

    message = next(str(error) for error in workspace.errors if "MAP-006" in str(error))
    assert "domain" in message
    assert "as" in message


def test_a_domain_scoped_naming_still_applies(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path / "domain", _DOMAIN_SCOPED)
    assert not workspace.errors, workspace.errors

    assert _property_names(workspace, tmp_path / "domain-out") == {"order_id", "total_amount"}


def test_per_field_names_still_apply_at_declaration_scope(tmp_path: Path) -> None:
    """The form `modelable migrate` writes today, and the one the rejection
    points a declaration-scoped author at."""
    workspace = _workspace(tmp_path / "fields", _PER_FIELD)
    assert not workspace.errors, workspace.errors

    assert _property_names(workspace, tmp_path / "fields-out") == {"order_id", "total_amount"}
