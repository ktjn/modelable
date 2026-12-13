from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from modelable.cli import cli
from modelable.compat.checker import (
    analyze_impact,
    check_api_version_compatibility,
    check_model_version_compatibility,
    check_projection_version_compatibility,
)
from modelable.compiler.workspace import load_workspace
from modelable.registry.resolver import find_dependents


def test_compat_false_negatives_defaults_constraints_order_projection_api_and_ref_target(tmp_path: Path) -> None:
    (tmp_path / "app.mdl").write_text(
        """
domain catalog {
  owner: "catalog-team"
  entity Supplier @ 1 (additive) {
    @key supplierId: uuid
    code: string
  }
  entity Supplier @ 2 (breaking) {
    @key supplierId: uuid
  }
}

domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    qty: int constraint { min: 0 }
    priority: int = 0
    alpha: string
    beta: string
    supplier: ref<catalog.Supplier@1>
  }
  entity Order @ 2 (additive) {
    @key orderId: uuid
    qty: int constraint { min: 10 }
    priority: int = 1
    beta: string
    alpha: string
    supplier: ref<catalog.Supplier@2>
  }

  projection OrderSummary @ 1 from orders.Order @ 1 as o {
    orderId <- o.orderId
    code <- o.alpha
    total = o.qty * 1
  }
  projection OrderSummary @ 2 from orders.Order @ 1 as o {
    orderId <- o.orderId
    code <- o.beta
    total = o.qty * 100
  }

  projection CreateOrderReq @ 1 from orders.Order @ 1 as o {
    orderId <- o.orderId
  }
  projection CreateOrderReq @ 2 from orders.Order @ 1 as o {
    orderId <- o.orderId
    priority <- o.priority
  }

  api Order @ 1 {
    operation "createOrder" {
      method: POST
      path: "/orders"
      request: CreateOrderReq @ 1
      responses {
        201: OrderSummary @ 1
      }
    }
  }
  api Order @ 2 {
    operation "createOrder" {
      method: POST
      path: "/orders"
      request: CreateOrderReq @ 2
      responses {
        201: OrderSummary @ 1
      }
    }
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)

    model_report = check_model_version_compatibility(workspace.mdl, "orders", "Order", 1, 2)
    kinds = {change.kind for change in model_report.changes}
    assert model_report.status == "breaking"
    assert "constraint_changed" in kinds
    assert "default_changed" in kinds
    assert "field_order_changed" in kinds
    assert "ref_target_breaking" in kinds

    proj_report = check_projection_version_compatibility(workspace.mdl, "orders", "OrderSummary", 1, 2)
    assert proj_report.status == "breaking"
    assert any(c.kind == "source_remapped" and c.breaking for c in proj_report.changes)
    assert any(c.kind == "expression_changed" and c.breaking for c in proj_report.changes)

    api_report = check_api_version_compatibility(workspace.mdl, "orders", "Order", 1, 2)
    assert api_report.status == "breaking"
    assert any(c.kind == "request_changed" and c.breaking for c in api_report.changes)


def test_compat_false_positives_default_widenings_enums_and_pii_removal(tmp_path: Path) -> None:
    (tmp_path / "inventory.mdl").write_text(
        """
domain inventory {
  owner: "inv-team"
  semantic State @ 1 (additive): enum(available, reserved)
  semantic State @ 2 (additive): enum(available, reserved, damaged)

  entity Stock @ 1 (additive) {
    @key stockId: uuid
    qty: i32
    amount: decimal(10, 2)
    digest: binary(16)
    tags: array<State@1>
    @pii
    handlerNote: string
  }
  entity Stock @ 2 (additive) {
    @key stockId: uuid
    qty: i64
    amount: decimal(12, 2)
    digest: binary
    tags: array<State@2>
    handlerNote: string
    retryLimit?: int = 3
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    report = check_model_version_compatibility(workspace.mdl, "inventory", "Stock", 1, 2)
    assert report.status == "compatible", report.findings


def test_validate_compat_forward_and_full_allow_additive_optional_fields(tmp_path: Path) -> None:
    old = tmp_path / "old.mdl"
    old.write_text(
        'domain billing { owner: "billing" entity Invoice @ 1 (additive) { @key id: uuid } }',
        encoding="utf-8",
    )
    new = tmp_path / "new.mdl"
    new.write_text(
        'domain billing { owner: "billing" entity Invoice @ 1 (additive) { @key id: uuid note?: string } }',
        encoding="utf-8",
    )
    policy = tmp_path / "policy.yml"
    policy.write_text(
        """
profiles:
  fwd:
    targets: [protobuf, json-schema, avro]
    requirement: forward
  full_prof:
    targets: [protobuf, json-schema, avro]
    requirement: full
""",
        encoding="utf-8",
    )

    runner = CliRunner()
    for profile in ("fwd", "full_prof"):
        for target in ("protobuf", "json-schema", "avro"):
            result = runner.invoke(
                cli,
                [
                    "validate-compat",
                    "--from",
                    str(old),
                    "--to",
                    str(new),
                    "--target",
                    target,
                    "--policy",
                    str(policy),
                    "--profile",
                    profile,
                    "--format",
                    "json",
                ],
            )
            payload = json.loads(result.output)
            assert result.exit_code == 0, f"{profile}/{target}: {payload}"


def test_transitive_find_dependents_and_impact_propagation(tmp_path: Path) -> None:
    (tmp_path / "pipeline.mdl").write_text(
        """
domain core {
  owner: "core-team"
  entity Item @ 1 (additive) {
    @key itemId: uuid
    sku: string
    price: i32
    label?: string
  }
  entity Item @ 2 (breaking) {
    @key itemId: uuid
    sku: i64
    price: decimal(8, 2)
    @pii
    label: string
  }

  projection Hop1 @ 1 from core.Item @ 1 as i {
    itemId <- i.itemId
    sku <- i.sku
    label <- i.label
  }
  projection Hop2 @ 1 from core.Hop1 @ 1 as h1 {
    itemId <- h1.itemId
    sku <- h1.sku
    label <- h1.label
  }
  projection Hop3 @ 1 from core.Hop2 @ 1 as h2 {
    itemId <- h2.itemId
    label <- h2.label
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    dependents = find_dependents(workspace.mdl, "core", "Item", 1)
    assert ("core", "Hop1", 1) in dependents
    assert ("core", "Hop2", 1) in dependents
    assert ("core", "Hop3", 1) in dependents

    report = check_model_version_compatibility(workspace.mdl, "core", "Item", 1, 2)
    hop2_impact = analyze_impact(workspace.mdl, report, ("core", "Hop2", 1))
    assert hop2_impact.status == "broken"

    hop3_impact = analyze_impact(workspace.mdl, report, ("core", "Hop3", 1))
    assert hop3_impact.status == "broken"
    assert hop3_impact.reason is not None
    assert "pii_changed" in hop3_impact.reason
    assert "presence_changed" in hop3_impact.reason
