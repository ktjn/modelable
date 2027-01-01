"""Configuring a TOML overlay is rejected in Modelable 3.0 (M07, D2).

Representation rules live in an MDL `mapping` declaration; M02's
`refactor.convert_overlay` turns an existing overlay into exactly that, and
T13/T14 made the SQL targets resolve a mapping's `as` natively. What remains is
to stop the compiler accepting an overlay at all, through any of its three entry
points: `[[target]].overlay` in `modelable.toml`, `modelable compile --overlay`
and the browser compiler's `overlay` argument.

Legacy intake stays available to migration: `overlays.load_overlay` and the
overlay schemas still read a 2.x overlay so the converter can translate it, and
`modelable migrate --prepare --overlay` still fingerprints one.
"""

from pathlib import Path

from click.testing import CliRunner

from modelable.browser.api import BrowserCompiler, BrowserSource
from modelable.cli import cli
from modelable.config import load_config
from modelable.emitters.sql import emit_sql
from modelable.overlays import load_overlay
from modelable.refactor.convert_overlay import apply_convert_overlay

_WORKSPACE = """domain warehouse {
  owner: "warehouse-team"

  entity StockItem @ 1 (additive) {
    @key
    stockItemId: uuid
    quantityOnHand: int
  }

  auto projections StockItem @ 1 {
    db
  }
}
"""

_OVERLAY = """target = "sql-postgres"
version = 1

[models."warehouse.StockItem@*"]
table = "warehouse_stock"

[fields."warehouse.StockItem@1#quantityOnHand"]
column = "qty_on_hand"
"""


def _workspace(root: Path, *, with_overlay: bool = True) -> Path:
    (root / "warehouse.mdl").write_text(_WORKSPACE, encoding="utf-8")
    (root / "modelable.extensions").mkdir(exist_ok=True)
    (root / "modelable.extensions" / "postgres.toml").write_text(_OVERLAY, encoding="utf-8")
    config = '[[target]]\nname = "sql-postgres"\n'
    if with_overlay:
        config += 'overlay = "modelable.extensions/postgres.toml"\n'
    (root / "modelable.toml").write_text(config, encoding="utf-8")
    return root


def test_a_configured_overlay_is_rejected_with_guidance(tmp_path: Path) -> None:
    """Rejected where it would have applied -- at compilation -- not at
    configuration load: `refactor.convert_overlay` has to keep reading the same
    workspace to translate the overlay it carries."""
    _workspace(tmp_path)

    result = CliRunner().invoke(
        cli,
        ["compile", str(tmp_path), "--target", "sql-postgres", "--out", str(tmp_path / "out")],
    )

    assert result.exit_code != 0
    assert "modelable migrate" in result.output
    assert "mapping" in result.output


def test_a_workspace_without_an_overlay_key_still_loads(tmp_path: Path) -> None:
    _workspace(tmp_path, with_overlay=False)

    config = load_config(tmp_path)

    assert config.path == tmp_path / "modelable.toml"
    assert not [key for key in config.values if key.endswith(".overlay")]


def test_compile_no_longer_accepts_an_overlay_flag(tmp_path: Path) -> None:
    _workspace(tmp_path, with_overlay=False)

    result = CliRunner().invoke(
        cli,
        [
            "compile",
            str(tmp_path),
            "--target",
            "sql-postgres",
            "--out",
            str(tmp_path / "out"),
            "--overlay",
            str(tmp_path / "modelable.extensions" / "postgres.toml"),
        ],
    )

    assert result.exit_code != 0
    assert "--overlay" in result.output


def test_the_browser_compiler_rejects_an_overlay() -> None:
    sources = (BrowserSource(uri="inmemory:///warehouse.mdl", text=_WORKSPACE, version=1),)

    result = BrowserCompiler().compile(sources, "sql-postgres", overlay=_OVERLAY)

    assert result.diagnostics
    assert any("mapping" in diagnostic.message for diagnostic in result.diagnostics)
    assert not result.artifacts


def test_the_converted_mapping_reproduces_the_overlay_naming(tmp_path: Path) -> None:
    """The removal is only safe because the conversion is equivalent: the
    renamed table and column must still appear in the generated DDL once the
    overlay is a `mapping` instead."""
    _workspace(tmp_path)
    overlay_document = load_overlay(tmp_path / "modelable.extensions" / "postgres.toml")
    original = emit_sql(_load(tmp_path), Path("preview"), "postgres", overlay_document)
    original_sql = "\n".join(artifact.content for artifact in original)

    apply_convert_overlay(tmp_path, "sql-postgres")

    converted = emit_sql(_load(tmp_path), Path("preview"), "postgres", None)
    converted_sql = "\n".join(artifact.content for artifact in converted)
    assert "warehouse_stock" in converted_sql
    assert "qty_on_hand" in converted_sql
    assert converted_sql == original_sql


def test_migrate_prepare_still_fingerprints_an_overlay(tmp_path: Path) -> None:
    """Migration keeps its legacy intake: capturing a 2.3.0 manifest for a
    workspace that still has an overlay is the evidence the conversion is
    compared against."""
    _workspace(tmp_path)

    result = CliRunner().invoke(
        cli,
        [
            "migrate",
            str(tmp_path),
            "--prepare",
            "--target",
            "sql-postgres",
            "--overlay",
            str(tmp_path / "modelable.extensions" / "postgres.toml"),
        ],
    )

    assert result.exit_code == 0, result.output
    assert (tmp_path / ".modelable" / "migration").exists()


def _load(root: Path):
    from modelable.compiler.workspace import load_workspace

    return load_workspace(root)
