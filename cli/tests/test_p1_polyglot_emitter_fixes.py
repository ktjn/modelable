from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, ValidationError

from modelable.compiler.workspace import load_workspace
from modelable.emitters.avro import emit_avro
from modelable.emitters.java import emit_java
from modelable.emitters.json_schema import emit_json_schema_artifacts
from modelable.emitters.python import emit_python
from modelable.emitters.rust import emit_rust
from modelable.emitters.sql import emit_sql
from modelable.emitters.typescript import emit_typescript


def test_json_schema_ref_populates_defs_and_validates_payload(tmp_path: Path) -> None:
    (tmp_path / "catalog.mdl").write_text(
        """
domain catalog {
  entity Supplier @ 1 (additive) {
    @key supplierId: uuid
    name: string
  }
  entity WarehouseNode @ 1 (additive) {
    @key nodeId: uuid
    parent?: ref<catalog.WarehouseNode@1>
    supplier: ref<catalog.Supplier@1>
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    artifacts = {a.artifact_id: a for a in emit_json_schema_artifacts(workspace)}
    node_schema = artifacts["catalog.WarehouseNode.v1"].content

    assert "catalog.Supplier.v1" in node_schema.get("$defs", {})
    assert "catalog.WarehouseNode.v1" in node_schema.get("$defs", {})

    validator = Draft202012Validator(node_schema)
    valid_payload = {
        "nodeId": "11111111-1111-4111-8111-111111111111",
        "supplier": {
            "supplierId": "22222222-2222-4222-8222-222222222222",
            "name": "Acme",
        },
    }
    validator.validate(valid_payload)


def test_json_schema_decimal_pattern_enforces_precision_and_scale(tmp_path: Path) -> None:
    (tmp_path / "ledger.mdl").write_text(
        """
domain ledger {
  entity Entry @ 1 (additive) {
    @key entryId: uuid
    amount: decimal(12, 4)
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    artifacts = {a.artifact_id: a for a in emit_json_schema_artifacts(workspace)}
    validator = Draft202012Validator(artifacts["ledger.Entry.v1"].content)

    validator.validate({"entryId": "11111111-1111-4111-8111-111111111111", "amount": "12345678.1234"})
    validator.validate({"entryId": "11111111-1111-4111-8111-111111111111", "amount": "-0.5"})
    validator.validate({"entryId": "11111111-1111-4111-8111-111111111111", "amount": "0"})

    for bad in ("99999999999999999999.123456789", "123456789.1", "1.12345"):
        with pytest.raises(ValidationError):
            validator.validate({"entryId": "11111111-1111-4111-8111-111111111111", "amount": bad})


def test_avro_reuses_fixed_primitives_and_orders_union_defaults(tmp_path: Path) -> None:
    (tmp_path / "shipping.mdl").write_text(
        """
domain shipping {
  entity Shipment @ 1 (additive) {
    @key id: uuid
    leadTime: duration
    transitTime: duration
    bigCounterA: i128
    bigCounterB: i128
    retries?: int = 3
    note?: string
  }
  projection ShipmentEvent @ 1 from shipping.Shipment @ 1 as s {
    id <- s.id
    leadTime <- s.leadTime
    transitTime <- s.transitTime
    bigCounterA <- s.bigCounterA
    bigCounterB <- s.bigCounterB
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    artifacts = {a.artifact_id: a for a in emit_avro(workspace, tmp_path / "out")}

    ship = artifacts["shipping.Shipment.v1"].content
    by_name = {f["name"]: f for f in ship["fields"]}
    assert isinstance(by_name["leadTime"]["type"], dict)
    assert by_name["leadTime"]["type"]["name"] == "ModelableDuration"
    assert by_name["transitTime"]["type"] == "ModelableDuration"
    assert isinstance(by_name["bigCounterA"]["type"], dict)
    assert by_name["bigCounterA"]["type"]["name"] == "ModelableI128"
    assert by_name["bigCounterB"]["type"] == "ModelableI128"

    assert by_name["retries"]["type"] == ["int", "null"]
    assert by_name["retries"]["default"] == 3
    assert by_name["note"]["type"] == ["null", "string"]
    assert by_name["note"]["default"] is None

    proj = artifacts["shipping.ShipmentEvent.v1"].content
    proj_fields = {f["name"]: f for f in proj["fields"]}
    assert isinstance(proj_fields["leadTime"]["type"], dict)
    assert proj_fields["transitTime"]["type"] == "ModelableDuration"
    assert isinstance(proj_fields["bigCounterA"]["type"], dict)
    assert proj_fields["bigCounterB"]["type"] == "ModelableI128"


def test_typescript_multi_word_domain_ref_import_matches_filename_and_typechecks(tmp_path: Path) -> None:
    (tmp_path / "workspace.mdl").write_text(
        """
domain product_catalog {
  entity Sku @ 1 (additive) {
    @key skuId: uuid
    code: string
  }
}
domain order_mgmt {
  entity OrderLine @ 1 (additive) {
    @key lineId: uuid
    sku: ref<product_catalog.Sku@1>
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    out_dir = tmp_path / "ts"
    artifacts = emit_typescript(workspace, out_dir)
    for artifact in artifacts:
        target = out_dir / artifact.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(str(artifact.content), encoding="utf-8")

    order_line = (out_dir / "order_mgmt.OrderLine.v1.ts").read_text(encoding="utf-8")
    assert 'from "./product_catalog.Sku.v1"' in order_line

    tsc = shutil.which("tsc")
    if tsc is None:
        pytest.skip("tsc not available")
    tsconfig = {
        "compilerOptions": {
            "strict": True,
            "noEmit": True,
            "target": "ES2022",
            "module": "NodeNext",
            "moduleResolution": "NodeNext",
        },
        "include": ["./*.ts"],
    }
    (out_dir / "tsconfig.json").write_text(json.dumps(tsconfig), encoding="utf-8")
    proc = subprocess.run([tsc, "--noEmit", "-p", str(out_dir / "tsconfig.json")], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_python_java_rust_escape_reserved_keywords(tmp_path: Path) -> None:
    (tmp_path / "keywords.mdl").write_text(
        """
domain keywords {
  entity Payload @ 1 (additive) {
    @key id: uuid
    class: string
    default: string
    from: string
    type: string
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)

    py_out = tmp_path / "py"
    py_artifacts = emit_python(workspace, py_out)
    for art in py_artifacts:
        compile(str(art.content), str(art.path), "exec")
    py_content = str(py_artifacts[0].content)
    assert "class_:" in py_content
    assert "from_:" in py_content

    java_out = tmp_path / "java"
    java_artifacts = emit_java(workspace, java_out)
    for art in java_artifacts:
        target = java_out / art.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(str(art.content), encoding="utf-8")
    java_content = str(java_artifacts[0].content)
    assert "class_" in java_content
    assert "default_" in java_content
    javac = shutil.which("javac")
    if javac is not None:
        proc = subprocess.run(
            [javac, *[str(java_out / a.path) for a in java_artifacts]],
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr

    rust_artifacts = emit_rust(workspace, tmp_path / "rs")
    rs_content = str(next(a for a in rust_artifacts if a.ref == "keywords.Payload@1").content)
    assert "r#type:" in rs_content
    assert '#[serde(rename = "type")]' in rs_content


def test_rust_nested_object_projection_avoids_e0277_default(tmp_path: Path) -> None:
    (tmp_path / "orders.mdl").write_text(
        """
domain orders {
  entity Order @ 1 (additive) {
    @key orderId: uuid
    shipping: object {
      city: string
      postalCode?: string
    }
  }
  projection OrderReply @ 1 from orders.Order @ 1 as o {
    orderId <- o.orderId
    shipping <- o.shipping
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    artifacts = {a.ref: a for a in emit_rust(workspace, tmp_path / "rs")}
    reply_rs = str(artifacts["orders.OrderReply@1"].content)
    assert "Default::default(), // nested struct" not in reply_rs
    assert "impl From<OrdersOrderV1Shipping> for OrdersOrderReplyV1Shipping" in reply_rs
    assert "shipping: src.shipping.into()," in reply_rs


def test_sql_postgres_fk_type_matches_key_and_clickhouse_orders_by_key(tmp_path: Path) -> None:
    (tmp_path / "warehouse.mdl").write_text(
        """
domain warehouse {
  entity Bin @ 1 (additive) {
    @key binId: uuid
    code: string
  }
  entity StockItem @ 1 (additive) {
    @key itemId: uuid
    bin: ref<warehouse.Bin@1>
    qty: i32
  }
  projection BinDb @ 1 from warehouse.Bin @ 1 as b {
    binId <- b.binId
    code <- b.code
  }
  projection StockItemDb @ 1 from warehouse.StockItem @ 1 as s {
    itemId <- s.itemId
    bin <- s.bin
    qty <- s.qty
  }
  projection LogOnly @ 1 from warehouse.StockItem @ 1 as s {
    qty <- s.qty
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    pg_artifacts = {a.ref: str(a.content) for a in emit_sql(workspace, tmp_path / "pg", "postgres")}
    stock_pg = pg_artifacts["warehouse.StockItemDb@1"]
    assert "bin UUID NOT NULL" in stock_pg
    assert "bin TEXT" not in stock_pg

    ch_artifacts = {a.ref: str(a.content) for a in emit_sql(workspace, tmp_path / "ch", "clickhouse")}
    assert "ORDER BY (item_id);" in ch_artifacts["warehouse.StockItemDb@1"]
    assert "ORDER BY tuple();" in ch_artifacts["warehouse.LogOnly@1"]
