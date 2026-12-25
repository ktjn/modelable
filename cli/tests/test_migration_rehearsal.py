"""Q01 migration rehearsal: inject an interrupted multi-file conversion
into M01's/M02's appliers and confirm recovery, unrelated-edit survival,
and idempotent repetition (Modelable 3.0 qualification track, D6/D8).

M02's apply_convert_overlay already writes two files (the mdl source and
modelable.toml) with a recovery try/except; M01's apply_convert_projection_source
writes one file with the same pattern. Neither had a regression test
exercising the recovery path itself -- only the happy path. Both converters
recompute from current disk state on every call (no captured "preview"
object is reused across a convert/apply pair), so there is no staleness
window between preview and apply to inject a stale-source scenario against,
unlike CompilationService's preview/apply pair (test_apply_rejects_stale_source)."""

from __future__ import annotations

from pathlib import Path

import pytest

from modelable.compiler.workspace import load_workspace
from modelable.refactor.convert_overlay import ConvertOverlayError, apply_convert_overlay, convert_overlay
from modelable.refactor.convert_projection_source import (
    ConvertProjectionSourceError,
    apply_convert_projection_source,
)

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

[fields."warehouse.StockItem@1#quantityOnHand"]
column = "qty_on_hand"
"""

_MODELABLE_TOML = """
[[target]]
name = "sql-postgres"
overlay = "postgres.toml"
"""

_BLOCK_SOURCE_TEXT = """domain orders {
  owner: "test-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    status: string
  }
  projection OrderView @ 1
  {
    from orders.Order @ 1 as o
  }
  {
    orderId <- o.orderId
  }
}
"""


def _write_overlay_workspace(tmp_path: Path) -> Path:
    (tmp_path / "warehouse.mdl").write_text(_WAREHOUSE_MDL, encoding="utf-8")
    (tmp_path / "postgres.toml").write_text(_WAREHOUSE_OVERLAY_TOML, encoding="utf-8")
    (tmp_path / "modelable.toml").write_text(_MODELABLE_TOML, encoding="utf-8")
    return tmp_path


def test_apply_convert_overlay_recovers_an_interrupted_multi_file_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _write_overlay_workspace(tmp_path)
    mdl_path = root / "warehouse.mdl"
    config_path = root / "modelable.toml"
    original_mdl_bytes = mdl_path.read_bytes()
    original_config_bytes = config_path.read_bytes()

    real_write_text = Path.write_text

    def interrupted_write_text(self: Path, data: str, *args: object, **kwargs: object) -> int:
        if self == config_path:
            raise OSError("simulated crash mid-conversion")
        return real_write_text(self, data, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", interrupted_write_text)

    with pytest.raises(OSError, match="simulated crash mid-conversion"):
        apply_convert_overlay(root, "sql-postgres")

    assert mdl_path.read_bytes() == original_mdl_bytes
    assert config_path.read_bytes() == original_config_bytes


def test_apply_convert_overlay_preserves_unrelated_edits_on_recovery_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _write_overlay_workspace(tmp_path)
    unrelated = root / "unrelated.mdl"
    unrelated.write_text(
        'domain billing {\n  owner: "billing-team"\n  entity Invoice @ 1 (additive) {\n    @key id: uuid\n  }\n}\n',
        encoding="utf-8",
    )
    original_unrelated_bytes = unrelated.read_bytes()

    def failing_load_workspace(*args: object, **kwargs: object) -> object:
        raise ValueError("simulated reload failure")

    monkeypatch.setattr("modelable.refactor.convert_overlay.load_workspace", failing_load_workspace)

    with pytest.raises(ValueError, match="simulated reload failure"):
        apply_convert_overlay(root, "sql-postgres")

    assert unrelated.read_bytes() == original_unrelated_bytes


def test_recovered_workspace_reopens_under_2x_after_an_interrupted_conversion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _write_overlay_workspace(tmp_path)

    def failing_load_workspace(*args: object, **kwargs: object) -> object:
        raise ValueError("simulated reload failure")

    monkeypatch.setattr("modelable.refactor.convert_overlay.load_workspace", failing_load_workspace)
    with pytest.raises(ValueError):
        apply_convert_overlay(root, "sql-postgres")

    monkeypatch.undo()
    reopened = load_workspace(root)
    assert not [d for d in reopened.errors if d.severity == "error"]
    assert "StockItem" in reopened.mdl.domains[0].models


def test_repeating_a_successful_overlay_conversion_twice_produces_no_second_diff(tmp_path: Path) -> None:
    root = _write_overlay_workspace(tmp_path)
    apply_convert_overlay(root, "sql-postgres")
    mdl_after_first = (root / "warehouse.mdl").read_bytes()
    config_after_first = (root / "modelable.toml").read_bytes()

    with pytest.raises(ConvertOverlayError, match="no configured overlay"):
        convert_overlay(root, "sql-postgres")

    assert (root / "warehouse.mdl").read_bytes() == mdl_after_first
    assert (root / "modelable.toml").read_bytes() == config_after_first


def test_apply_convert_projection_source_recovers_an_interrupted_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "orders.mdl"
    source.write_text(_BLOCK_SOURCE_TEXT, encoding="utf-8")
    original_bytes = source.read_bytes()

    def failing_load_workspace(*args: object, **kwargs: object) -> object:
        raise ValueError("simulated reload failure")

    monkeypatch.setattr("modelable.refactor.convert_projection_source.load_workspace", failing_load_workspace)

    with pytest.raises(ValueError, match="simulated reload failure"):
        apply_convert_projection_source(tmp_path, "orders", "OrderView", 1)

    assert source.read_bytes() == original_bytes


def test_repeating_a_successful_projection_source_conversion_twice_produces_no_second_diff(
    tmp_path: Path,
) -> None:
    source = tmp_path / "orders.mdl"
    source.write_text(_BLOCK_SOURCE_TEXT, encoding="utf-8")
    apply_convert_projection_source(tmp_path, "orders", "OrderView", 1)
    converted_bytes = source.read_bytes()

    with pytest.raises(ConvertProjectionSourceError, match="no legacy block source form found"):
        apply_convert_projection_source(tmp_path, "orders", "OrderView", 1)

    assert source.read_bytes() == converted_bytes
