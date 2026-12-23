"""Representation-vs-semantic compatibility separation for resolved
`mapping` targets (Modelable 3.0 roadmap C13, D5)."""

from __future__ import annotations

from pathlib import Path

from modelable.compat.diff import compare_model_versions, is_field_change_breaking
from modelable.compat.mapping_diff import compare_target_representations, compute_target_representation_fingerprint
from modelable.compiler.workspace import WorkspaceDocumentSource, load_workspace_from_sources
from modelable.registry.signature import compute_semantic_only_signature


def _workspace(source: str):
    workspace = load_workspace_from_sources(
        [WorkspaceDocumentSource(path=Path("orders.mdl"), uri="file:///orders.mdl", text=source)]
    )
    assert not workspace.errors, workspace.errors
    return workspace


def test_renaming_a_representation_field_changes_the_fingerprint_but_not_the_semantic_signature():
    old_workspace = _workspace(
        """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    customerName: string
  }
  mapping Legacy @ 1 for Order @ 1 {
    json { customerName as "customer_name" }
  }
}
"""
    )
    new_workspace = _workspace(
        """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    customerName: string
  }
  mapping Legacy @ 1 for Order @ 1 {
    json { customerName as "customer_full_name" }
  }
}
"""
    )

    changes = compare_target_representations(
        old_workspace.mdl,
        new_workspace.mdl,
        "orders",
        "Order",
        1,
        "json",
        old_mapping_selection="Legacy",
        new_mapping_selection="Legacy",
    )
    assert [change.field_name for change in changes] == ["customerName"]
    assert changes[0].kind == "name_changed"
    assert changes[0].from_value == "customer_name"
    assert changes[0].to_value == "customer_full_name"

    old_fingerprint = compute_target_representation_fingerprint(
        old_workspace.mdl, "orders", "Order", 1, "json", mapping_selection="Legacy"
    )
    new_fingerprint = compute_target_representation_fingerprint(
        new_workspace.mdl, "orders", "Order", 1, "json", mapping_selection="Legacy"
    )
    assert old_fingerprint != new_fingerprint

    old_signature = compute_semantic_only_signature(old_workspace.semantic_mdl, "orders", "Order", 1)
    new_signature = compute_semantic_only_signature(new_workspace.semantic_mdl, "orders", "Order", 1)
    assert old_signature == new_signature


def test_unchanged_representation_has_no_changes_and_a_stable_fingerprint():
    workspace = _workspace(
        """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    customerName: string
  }
  mapping Legacy @ 1 for Order @ 1 {
    json { customerName as "customer_name" }
  }
}
"""
    )

    changes = compare_target_representations(
        workspace.mdl,
        workspace.mdl,
        "orders",
        "Order",
        1,
        "json",
        old_mapping_selection="Legacy",
        new_mapping_selection="Legacy",
    )
    assert changes == []

    first = compute_target_representation_fingerprint(
        workspace.mdl, "orders", "Order", 1, "json", mapping_selection="Legacy"
    )
    second = compute_target_representation_fingerprint(
        workspace.mdl, "orders", "Order", 1, "json", mapping_selection="Legacy"
    )
    assert first == second


def test_removing_a_required_semantic_field_remains_a_visible_breaking_change():
    old_version = next(
        version
        for version in _workspace(
            """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    customerName: string
  }
}
"""
        )
        .mdl.domains[0]
        .models["Order"]
        if version.version == 1
    )
    new_version = next(
        version
        for version in _workspace(
            """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    customerName: string
  }
  entity Order @ 2 (breaking) evolves @ 1 {
    remove customerName
  }
}
"""
        )
        .mdl.domains[0]
        .models["Order"]
        if version.version == 2
    )

    changes = compare_model_versions(old_version, new_version)
    assert any(is_field_change_breaking(change) and change.field_name == "customerName" for change in changes)


def test_representation_fingerprint_also_applies_to_a_derived_projection():
    old_workspace = _workspace(
        """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) { @key orderId: uuid customerName: string }
  projection OrderSummary @ 1 from orders.Order @ 1 as o {
    customerName <- o.customerName
  }
  mapping Legacy @ 1 for OrderSummary @ 1 {
    json { customerName as "customer_name" }
  }
}
"""
    )
    new_workspace = _workspace(
        """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) { @key orderId: uuid customerName: string }
  projection OrderSummary @ 1 from orders.Order @ 1 as o {
    customerName <- o.customerName
  }
  mapping Legacy @ 1 for OrderSummary @ 1 {
    json { customerName as "customer_full_name" }
  }
}
"""
    )

    changes = compare_target_representations(
        old_workspace.mdl,
        new_workspace.mdl,
        "orders",
        "OrderSummary",
        1,
        "json",
        old_mapping_selection="Legacy",
        new_mapping_selection="Legacy",
    )
    assert [change.field_name for change in changes] == ["customerName"]

    old_signature = compute_semantic_only_signature(old_workspace.semantic_mdl, "orders", "OrderSummary", 1)
    new_signature = compute_semantic_only_signature(new_workspace.semantic_mdl, "orders", "OrderSummary", 1)
    assert old_signature == new_signature
