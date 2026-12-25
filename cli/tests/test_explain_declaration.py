"""Explain a declaration's semantics and effective per-target mapping
resolution (Modelable 3.0 migration/authoring plan M08a, D1/D5/D8)."""

from __future__ import annotations

from pathlib import Path

import pytest

from modelable.compiler.workspace import load_workspace
from modelable.refactor.explain_declaration import ExplainDeclarationError, explain_declaration

_MDL = """
domain customer {
  owner: "customer-team"

  entity Customer @ 1 (additive) {
    @key customerId: uuid
    legalName: string
    loyaltyPoints: int
  }

  mapping PublicApi for customer.Customer @ 1 {
    json {
      legalName as "legal_name"
    }
  }
}
"""


def _workspace(tmp_path: Path):
    (tmp_path / "customer.mdl").write_text(_MDL, encoding="utf-8")
    return load_workspace(tmp_path)


def test_explains_semantics_and_a_configured_target_when_target_is_given(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)

    result = explain_declaration(workspace, "customer", "Customer", 1, target="json")

    assert result.semantic_signature
    assert len(result.targets) == 1
    target_explanation = result.targets[0]
    assert target_explanation.target == "json"
    values, provenance = target_explanation.fields["legalName"]
    assert values["name"] == "legal_name"
    assert provenance.get("name") == "PublicApi"


def test_discovers_every_configured_target_when_target_is_omitted(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)

    result = explain_declaration(workspace, "customer", "Customer", 1)

    assert [t.target for t in result.targets] == ["json"]


def test_a_declaration_with_no_configured_mapping_reports_semantics_only(tmp_path: Path) -> None:
    (tmp_path / "orders.mdl").write_text(
        """
        domain orders {
          owner: "orders-team"
          entity Order @ 1 (additive) {
            @key orderId: uuid
          }
        }
        """,
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)

    result = explain_declaration(workspace, "orders", "Order", 1)

    assert result.semantic_signature
    assert result.targets == ()


def test_a_representation_only_rename_does_not_change_the_semantic_signature(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)
    renamed_mdl = _MDL.replace('legalName as "legal_name"', 'legalName as "full_legal_name"')
    (tmp_path / "customer.mdl").write_text(renamed_mdl, encoding="utf-8")
    renamed_workspace = load_workspace(tmp_path)

    original = explain_declaration(workspace, "customer", "Customer", 1, target="json")
    renamed = explain_declaration(renamed_workspace, "customer", "Customer", 1, target="json")

    assert original.semantic_signature == renamed.semantic_signature
    assert original.targets[0].fields["legalName"][0]["name"] != renamed.targets[0].fields["legalName"][0]["name"]


def test_rejects_an_unknown_declaration(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)

    with pytest.raises(ExplainDeclarationError, match="unresolved declaration"):
        explain_declaration(workspace, "customer", "Customer", 99)


def test_rejects_an_unknown_domain(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)

    with pytest.raises(ExplainDeclarationError, match="unknown domain"):
        explain_declaration(workspace, "nonexistent", "Customer", 1)
