"""No target advertises overlay configuration any more (M07, D2, gate 7).

M07b stopped the compiler accepting an overlay from every entry point, which
left the SQL targets still publishing an `overlay_schema` -- telling a consumer
it may configure something the compiler now rejects. That advertisement is what
this slice removes.

The schema *files* stay: `overlays.load_overlay` validates a 2.x overlay against
them when `refactor.convert_overlay` reads one, which is legacy intake confined
to migration.
"""

from pathlib import Path

from modelable.commands.codegen import list_codegen_targets
from modelable.emitters.targets import CODEGEN_TARGETS, get_codegen_target
from modelable.overlays import load_overlay

_OVERLAY = """target = "sql-postgres"
version = 1

[models."warehouse.StockItem@1"]
table = "warehouse_stock"
"""


def test_no_codegen_target_advertises_a_configuration_schema() -> None:
    for target in CODEGEN_TARGETS:
        assert target.extension_descriptor().configuration_schema is None, target.name


def test_the_sql_targets_no_longer_publish_an_overlay_schema() -> None:
    for name in ("sql-postgres", "sql-clickhouse"):
        assert not hasattr(get_codegen_target(name), "overlay_schema")


def test_the_codegen_target_listing_no_longer_reports_an_overlay_schema() -> None:
    targets = list_codegen_targets()

    assert targets
    assert all("overlay_schema" not in target for target in targets)
    assert all(target["extension"]["configuration_schema"] is None for target in targets)


def test_the_overlay_schemas_still_validate_a_migration_time_overlay(tmp_path: Path) -> None:
    """The files remain, because the converter reads a 2.x overlay through
    `load_overlay`, which validates against them."""
    schema_dir = Path(__file__).resolve().parents[1] / "src" / "modelable" / "schemas" / "overlays"
    assert (schema_dir / "sql-postgres-v1.schema.json").is_file()
    assert (schema_dir / "sql-clickhouse-v1.schema.json").is_file()

    overlay_path = tmp_path / "postgres.toml"
    overlay_path.write_text(_OVERLAY, encoding="utf-8")

    document = load_overlay(overlay_path)

    assert document.target == "sql-postgres"
    assert document.resolve("warehouse.StockItem@1").values["table"] == "warehouse_stock"
