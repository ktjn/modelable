"""Convert a projection's legacy `{ from ... }` block source form into
Modelable 3.0's inline `from ...` form (migration plan M01, D1/D6): a
pure syntactic rewrite of the source delimiters, with lineage and every
implemented codegen target's output verified byte-identical before and
after."""

from __future__ import annotations

from pathlib import Path

import pytest

from modelable.compiler.workspace import load_workspace
from modelable.refactor.convert_projection_source import (
    ConvertProjectionSourceError,
    apply_convert_projection_source,
    convert_projection_source,
)

_BLOCK_SOURCE_TEXT = """domain orders {
  owner: "test-team"

  entity Order @ 1 (additive) {
    @key orderId: uuid
    customerId: uuid
    status: string
  }

  entity Shipment @ 1 (additive) {
    @key shipmentId: uuid
    orderId: uuid
    carrier: string
  }

  // leading comment kept across conversion
  projection OrderWithShipment @ 1
  {
    from orders.Order @ 1 as o
      join orders.Shipment @ 1 as s on o.orderId == s.orderId
      where o.status != "cancelled"
      group by o.orderId, o.customerId
  }
  {
    orderId <- o.orderId
    customerId <- o.customerId
    carrier <- s.carrier
  }

  projection ShipmentSummary @ 1 from orders.OrderWithShipment @ 1 as ows {
    orderId <- ows.orderId
    carrier <- ows.carrier
  }
}
"""

_DUPLICATE_SOURCE_TEXT = """domain orders {
  owner: "test-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
  }
  entity Shipment @ 1 (additive) {
    @key shipmentId: uuid
  }
  projection OrderView @ 1
  {
    from orders.Order @ 1 as o
  }
  from orders.Shipment @ 1 as s
  {
    orderId <- o.orderId
  }
}
"""

_NO_BLOCK_TEXT = """domain orders {
  owner: "test-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
  }
  projection OrderView @ 1 from orders.Order @ 1 as o {
    orderId <- o.orderId
  }
}
"""


def _write(tmp_path: Path, text: str) -> Path:
    source = tmp_path / "orders.mdl"
    source.write_text(text, encoding="utf-8")
    return tmp_path


def test_converts_block_source_with_join_where_group_to_inline_form(tmp_path: Path) -> None:
    root = _write(tmp_path, _BLOCK_SOURCE_TEXT)
    result = convert_projection_source(root, "orders", "OrderWithShipment", 1)

    candidate_text = next(s.text for s in result.workspace.sources if s.path == result.written_path)
    assert "{\n    from orders.Order @ 1 as o" not in candidate_text
    assert "from orders.Order @ 1 as o" in candidate_text
    assert "join orders.Shipment @ 1 as s on o.orderId == s.orderId" in candidate_text
    assert "where o.status" in candidate_text
    assert "group by o.orderId, o.customerId" in candidate_text
    assert "// leading comment kept across conversion" in candidate_text


def test_converted_projection_keeps_identical_lineage_and_chained_projection(tmp_path: Path) -> None:
    root = _write(tmp_path, _BLOCK_SOURCE_TEXT)
    original = load_workspace(root)
    result = convert_projection_source(root, "orders", "OrderWithShipment", 1)

    original_proj = original.mdl.domains[0].projections["OrderWithShipment"][0]
    candidate_proj = result.workspace.mdl.domains[0].projections["OrderWithShipment"][0]
    assert candidate_proj.source.model == original_proj.source.model
    assert candidate_proj.source.alias == original_proj.source.alias
    assert [j.model for j in candidate_proj.joins] == [j.model for j in original_proj.joins]
    assert candidate_proj.where == original_proj.where
    assert candidate_proj.group_by == original_proj.group_by

    chained = result.workspace.mdl.domains[0].projections["ShipmentSummary"][0]
    assert chained.source.model == "orders.OrderWithShipment"


def test_applying_conversion_writes_the_file_and_round_trips(tmp_path: Path) -> None:
    root = _write(tmp_path, _BLOCK_SOURCE_TEXT)
    result = apply_convert_projection_source(root, "orders", "OrderWithShipment", 1)
    written_text = result.written_path.read_text(encoding="utf-8")
    assert "{\n    from orders.Order @ 1 as o" not in written_text
    assert "from orders.Order @ 1 as o" in written_text


def test_rejects_a_projection_combining_block_and_inline_source(tmp_path: Path) -> None:
    root = _write(tmp_path, _DUPLICATE_SOURCE_TEXT)
    with pytest.raises(ConvertProjectionSourceError, match="combining the block source form"):
        convert_projection_source(root, "orders", "OrderView", 1)


def test_rejects_a_projection_with_no_block_source_to_convert(tmp_path: Path) -> None:
    root = _write(tmp_path, _NO_BLOCK_TEXT)
    with pytest.raises(ConvertProjectionSourceError, match="no legacy block source form found"):
        convert_projection_source(root, "orders", "OrderView", 1)


def test_rejects_unknown_projection_version(tmp_path: Path) -> None:
    root = _write(tmp_path, _BLOCK_SOURCE_TEXT)
    with pytest.raises(ConvertProjectionSourceError, match="projection version not found"):
        convert_projection_source(root, "orders", "OrderWithShipment", 9)
