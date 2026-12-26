"""Discover and preview every 2.x -> 3.0 source conversion available in a
workspace today (Modelable 3.0 migration plan M06, D6/D8 -- preview half):
orchestrates M01's projection-source-block converter and M02's overlay
converter across the whole workspace, writing nothing."""

from __future__ import annotations

from pathlib import Path

from modelable.refactor.plan_migration import preview_migration

_BLOCK_SOURCE_MDL = """
domain orders {
  owner: "test-team"

  entity Order @ 1 (additive) {
    @key orderId: uuid
  }

  projection OrderWithBlock @ 1
  {
    from orders.Order @ 1 as o
  }
  {
    orderId <- o.orderId
  }

  projection OrderInline @ 1 from orders.Order @ 1 as o {
    orderId <- o.orderId
  }
}
"""

_WAREHOUSE_MDL = """
domain warehouse {
  owner: "scenario-team"

  entity StockItem @ 1 (additive) {
    @key itemId: uuid
    sku: string
    quantityOnHand: int
  }

  auto projections StockItem @ 1 {
    db
  }
}
"""

_WAREHOUSE_OVERLAY_TOML = """
target = "sql-postgres"
version = 1

[models."warehouse.StockItem@*"]
table = "warehouse_stock"
"""

_MODELABLE_TOML = """
[[target]]
name = "sql-postgres"
overlay = "postgres.toml"
"""


def test_discovers_and_previews_a_block_source_projection_leaving_inline_one_alone(tmp_path: Path) -> None:
    (tmp_path / "orders.mdl").write_text(_BLOCK_SOURCE_MDL, encoding="utf-8")

    preview = preview_migration(tmp_path)

    assert len(preview.projection_conversions) == 1
    entry = preview.projection_conversions[0]
    assert (entry.domain, entry.projection, entry.version) == ("orders", "OrderWithBlock", 1)
    assert entry.ready
    assert "from orders.Order @ 1 as o" in (entry.diff_text or "")
    assert preview.ready_count == 1
    assert preview.blocked_count == 0


def test_discovers_and_previews_a_configured_overlay(tmp_path: Path) -> None:
    (tmp_path / "warehouse.mdl").write_text(_WAREHOUSE_MDL, encoding="utf-8")
    (tmp_path / "postgres.toml").write_text(_WAREHOUSE_OVERLAY_TOML, encoding="utf-8")
    (tmp_path / "modelable.toml").write_text(_MODELABLE_TOML, encoding="utf-8")

    preview = preview_migration(tmp_path)

    assert len(preview.overlay_conversions) == 1
    entry = preview.overlay_conversions[0]
    assert entry.target == "sql-postgres"
    assert entry.ready
    assert "warehouse_stock" in (entry.mdl_diff_text or "")
    assert "overlay" not in (entry.config_diff_text or "").split("\n")[-1]


def test_a_workspace_with_nothing_to_convert_reports_no_entries(tmp_path: Path) -> None:
    (tmp_path / "orders.mdl").write_text(
        """
        domain orders {
          owner: "test-team"
          entity Order @ 1 (additive) {
            @key orderId: uuid
          }
          projection OrderInline @ 1 from orders.Order @ 1 as o {
            orderId <- o.orderId
          }
        }
        """,
        encoding="utf-8",
    )

    preview = preview_migration(tmp_path)

    assert preview.projection_conversions == ()
    assert preview.overlay_conversions == ()
    assert preview.ready_count == 0
    assert preview.blocked_count == 0


def test_preview_never_writes_any_file(tmp_path: Path) -> None:
    (tmp_path / "orders.mdl").write_text(_BLOCK_SOURCE_MDL, encoding="utf-8")
    original_bytes = (tmp_path / "orders.mdl").read_bytes()

    preview_migration(tmp_path)

    assert (tmp_path / "orders.mdl").read_bytes() == original_bytes
    assert list(tmp_path.iterdir()) == [tmp_path / "orders.mdl"]


def test_preview_discovers_an_inline_wire_declaration(tmp_path: Path) -> None:
    """M02a: a workspace with neither a block source nor an overlay used to
    report `0 ready, 0 blocked` even when every declaration carried an inline
    `@wire` -- the blind spot the Observable consumer-check record named."""
    (tmp_path / "orders.mdl").write_text(
        """domain orders {
          owner: "orders-team"
          entity Order @ 1 (additive) {
            @key
            orderId: uuid
            @wire(json: "number")
            amount: u64
          }
        }
        """,
        encoding="utf-8",
    )

    preview = preview_migration(tmp_path)

    assert preview.projection_conversions == ()
    assert preview.overlay_conversions == ()
    assert [(entry.domain, entry.declaration, entry.version) for entry in preview.wire_conversions] == [
        ("orders", "Order", 1)
    ]
    assert preview.ready_count + preview.blocked_count == 1
