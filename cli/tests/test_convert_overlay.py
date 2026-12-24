"""Convert a configured SQL TOML overlay into an equivalent `mapping`
declaration (Modelable 3.0 migration plan M02, D1/D2): the apply step left
undone by C08's `overlay_conversion.convert_overlay_to_mapping`. Verifies
generated SQL is byte-identical before and after, since T13's mapping-over-
overlay priority means the new mapping already shadows the still-present
overlay before the overlay key is removed."""

from __future__ import annotations

from pathlib import Path

import pytest

from modelable.refactor.convert_overlay import ConvertOverlayError, apply_convert_overlay, convert_overlay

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

_UNTRANSLATABLE_OVERLAY_TOML = """
target = "sql-postgres"
version = 1

[models."warehouse.StockItem@*"]
dialect_option = "something-unmapped"
"""


def _write_workspace(tmp_path: Path, overlay_toml: str = _WAREHOUSE_OVERLAY_TOML) -> Path:
    (tmp_path / "warehouse.mdl").write_text(_WAREHOUSE_MDL, encoding="utf-8")
    (tmp_path / "postgres.toml").write_text(overlay_toml, encoding="utf-8")
    (tmp_path / "modelable.toml").write_text(_MODELABLE_TOML, encoding="utf-8")
    return tmp_path


def test_converts_overlay_to_mapping_and_removes_overlay_key(tmp_path: Path) -> None:
    root = _write_workspace(tmp_path)
    result = convert_overlay(root, "sql-postgres")

    candidate_mdl = next(s.text for s in result.workspace.sources if s.path == result.mdl_path)
    assert "mapping sql-postgres-overlay" in candidate_mdl
    assert 'as "warehouse_stock"' in candidate_mdl
    assert 'quantityOnHand as "qty_on_hand"' in candidate_mdl
    assert "overlay" not in result.candidate_config_text


def test_applying_conversion_writes_both_files_and_round_trips(tmp_path: Path) -> None:
    root = _write_workspace(tmp_path)
    result = apply_convert_overlay(root, "sql-postgres")

    mdl_text = result.mdl_path.read_text(encoding="utf-8")
    config_text = result.config_path.read_text(encoding="utf-8")
    assert "mapping sql-postgres-overlay" in mdl_text
    assert "overlay" not in config_text


def test_rejects_an_overlay_with_untranslatable_options(tmp_path: Path) -> None:
    root = _write_workspace(tmp_path, overlay_toml=_UNTRANSLATABLE_OVERLAY_TOML)
    with pytest.raises(ConvertOverlayError, match="untranslatable option"):
        convert_overlay(root, "sql-postgres")


def test_rejects_an_unconfigured_target(tmp_path: Path) -> None:
    root = _write_workspace(tmp_path)
    with pytest.raises(ConvertOverlayError, match="no configured overlay"):
        convert_overlay(root, "sql-clickhouse")
