from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from uuid import UUID

from click.testing import CliRunner
from jsonschema import Draft202012Validator

from modelable.cli import cli
from modelable.compiler.workspace import load_workspace
from modelable.emitters.csharp import emit_csharp
from modelable.emitters.go import emit_go
from modelable.emitters.json_schema import emit_json_schema_artifacts
from modelable.emitters.openapi import emit_openapi
from modelable.emitters.python import emit_python
from modelable.emitters.rust import emit_rust
from modelable.emitters.typescript import emit_typescript


def test_i64_u64_i128_u128_default_to_string_wire_across_json_schema_openapi_ts_go_csharp_rust(
    tmp_path: Path,
) -> None:
    (tmp_path / "ledger.mdl").write_text(
        """
domain ledger {
  owner: "ledger-team"
  entity Posting @ 1 (additive) {
    @key postingId: uuid
    sequence: i64
    nonce: u64
    bigSigned: i128
    bigUnsigned: u128
    amount: decimal(18, 4)
    legacySeq: i64
  }
  mapping PostingJson for Posting @ 1 {
    json {
      legacySeq using number
    }
  }
  projection PostingEvent @ 1 from ledger.Posting @ 1 as p {
    postingId <- p.postingId
    sequence <- p.sequence
    nonce <- p.nonce
    amount <- p.amount
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)

    js_artifacts = {a.artifact_id: a for a in emit_json_schema_artifacts(workspace)}
    js_props = js_artifacts["ledger.Posting.v1"].content["properties"]
    assert js_props["sequence"]["type"] == "string"
    assert js_props["nonce"]["type"] == "string"
    assert js_props["bigSigned"]["type"] == "string"
    assert js_props["bigUnsigned"]["type"] == "string"
    assert js_props["legacySeq"]["type"] == "integer"

    ev_props = js_artifacts["ledger.PostingEvent.v1"].content["properties"]
    assert ev_props["sequence"]["type"] == "string"
    assert ev_props["nonce"]["type"] == "string"

    Draft202012Validator(js_artifacts["ledger.Posting.v1"].content).validate(
        {
            "postingId": "11111111-1111-4111-8111-111111111111",
            "sequence": "9007199254740993",
            "nonce": "18446744073709551615",
            "bigSigned": "-170141183460469231731687303715884105728",
            "bigUnsigned": "340282366920938463463374607431768211455",
            "amount": "123456789012.3456",
            "legacySeq": 42,
        }
    )

    oa_artifacts = emit_openapi(workspace, tmp_path / "oa")
    oa_props = oa_artifacts[0].content["components"]["schemas"]["ledger.PostingEvent.v1"]["properties"]
    assert oa_props["sequence"]["type"] == "string"
    assert oa_props["nonce"]["type"] == "string"

    ts_artifacts = {a.ref: str(a.content) for a in emit_typescript(workspace, tmp_path / "ts")}
    ts_posting = ts_artifacts["ledger.Posting@1"]
    assert "sequence: string;" in ts_posting
    assert "nonce: string;" in ts_posting
    assert "bigSigned: string;" in ts_posting
    assert "bigUnsigned: string;" in ts_posting
    assert "amount: string;" in ts_posting
    assert "legacySeq: number;" in ts_posting
    assert "sequence: string;" in ts_artifacts["ledger.PostingEvent@1"]

    legacy_ts = {
        a.ref: str(a.content) for a in emit_typescript(workspace, tmp_path / "ts_legacy", legacy_numeric_json=True)
    }
    assert "sequence: number;" in legacy_ts["ledger.Posting@1"]
    assert "nonce: number;" in legacy_ts["ledger.Posting@1"]
    assert "sequence: number;" in legacy_ts["ledger.PostingEvent@1"]

    go_artifacts = {a.ref: str(a.content) for a in emit_go(workspace, tmp_path / "go")}
    go_posting = go_artifacts["ledger.Posting@1"]
    assert '`json:"sequence,string"`' in go_posting
    assert '`json:"nonce,string"`' in go_posting
    assert '`json:"sequence,string"`' in go_artifacts["ledger.PostingEvent@1"]

    cs_artifacts = {a.ref: str(a.content) for a in emit_csharp(workspace, tmp_path / "cs")}
    cs_posting = cs_artifacts["ledger.Posting@1"]
    assert "using System.Text.Json.Serialization;" in cs_posting
    assert '[JsonPropertyName("sequence")]' in cs_posting
    assert "JsonNumberHandling.AllowReadingFromString" in cs_posting
    assert "JsonNumberHandling.WriteAsString" in cs_posting

    rs_artifacts = {a.ref: str(a.content) for a in emit_rust(workspace, tmp_path / "rs")}
    rs_posting = rs_artifacts["ledger.Posting@1"]
    assert "modelable_json_str" in rs_posting
    assert '#[serde(with = "modelable_json_str")]' in rs_posting


def test_cli_compile_supports_legacy_ts_numbers_flag(tmp_path: Path) -> None:
    (tmp_path / "ledger.mdl").write_text(
        """
domain ledger {
  owner: "ledger-team"
  entity Posting @ 1 (additive) {
    @key postingId: uuid
    sequence: i64
  }
}
""",
        encoding="utf-8",
    )
    runner = CliRunner()
    out_dir = tmp_path / "out-ts"
    result = runner.invoke(
        cli,
        ["compile", str(tmp_path), "--target", "typescript", "--legacy-ts-numbers", "--out", str(out_dir)],
    )
    assert result.exit_code == 0, result.output
    generated = (out_dir / "ledger.Posting.v1.ts").read_text(encoding="utf-8")
    assert "sequence: number;" in generated


def test_cross_language_json_roundtrip_preserves_precision_nullability_and_keywords(tmp_path: Path) -> None:
    (tmp_path / "warehouse.mdl").write_text(
        """
domain warehouse {
  entity StockEvent @ 1 (additive) {
    @key eventId: uuid
    sequence: i64
    counter: u64
    delta: decimal(18, 4)
    recordedAt: timestamp
    class: string
    optionalNote?: string
    optionalCounter?: u64
    nullableTag: string?
    location: object {
      aisle: string
      binCode?: string
    }
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)

    js_schema = next(a for a in emit_json_schema_artifacts(workspace) if a.ref == "warehouse.StockEvent@1").content

    py_dir = tmp_path / "py"
    for art in emit_python(workspace, py_dir):
        target = py_dir / art.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(str(art.content), encoding="utf-8")

    # Import generated Python dataclass dynamically cleanly from py_dir
    sys.path.insert(0, str(py_dir))
    try:
        mod_path = py_dir / "warehouse" / "warehouse_stock_event_v1.py"
        spec = importlib.util.spec_from_file_location("warehouse_stock_event_v1", mod_path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules["warehouse_stock_event_v1"] = module
        spec.loader.exec_module(module)

        from datetime import UTC, datetime

        cls = module.WarehouseStockEventV1
        loc_cls = module.WarehouseStockEventV1Location
        original = cls(
            eventId=UUID("11111111-1111-4111-8111-111111111111"),
            sequence=9007199254740993,
            counter=18446744073709551615,
            delta=Decimal("123456789012.3456"),
            recordedAt=datetime(2026, 12, 13, 15, 30, 0, tzinfo=UTC),
            class_="hazard-a",
            location=loc_cls(aisle="A1"),
            nullableTag=None,
        )
        wire_dict = original.to_json_dict()
        wire_json = json.dumps(wire_dict)
    finally:
        sys.path.remove(str(py_dir))
        sys.modules.pop("warehouse_stock_event_v1", None)

    assert wire_dict["sequence"] == "9007199254740993"
    assert wire_dict["counter"] == "18446744073709551615"
    assert wire_dict["delta"] == "123456789012.3456"
    assert wire_dict["class"] == "hazard-a"
    assert "optionalNote" not in wire_dict
    assert "nullableTag" in wire_dict and wire_dict["nullableTag"] is None
    Draft202012Validator(js_schema).validate(wire_dict)

    current_json = wire_json

    # Node / TypeScript JSON pass
    node = shutil.which("node")
    if node is not None:
        ts_dir = tmp_path / "ts"
        for art in emit_typescript(workspace, ts_dir):
            target = ts_dir / art.path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(str(art.content), encoding="utf-8")
        ts_src = (ts_dir / "warehouse.StockEvent.v1.ts").read_text(encoding="utf-8")
        assert "sequence: string;" in ts_src
        assert "counter: string;" in ts_src
        assert "nullableTag: string | null;" in ts_src
        proc = subprocess.run(
            [
                node,
                "-e",
                (
                    "const obj = JSON.parse(process.argv[1]);"
                    "if (obj.sequence !== '9007199254740993') throw new Error('sequence mismatch');"
                    "if (obj.nullableTag !== null) throw new Error('nullableTag mismatch');"
                    "process.stdout.write(JSON.stringify(obj));"
                ),
                current_json,
            ],
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        current_json = proc.stdout

    # Go round-trip
    go = shutil.which("go")
    if go is not None:
        go_dir = tmp_path / "go"
        for art in emit_go(workspace, go_dir):
            target = go_dir / art.path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(str(art.content), encoding="utf-8")
        go_src = (go_dir / "warehouse" / "warehouse_stock_event_v1.go").read_text(encoding="utf-8")
        assert '`json:"nullableTag"`' in go_src
        assert "omitempty" not in go_src.split("NullableTag")[1].splitlines()[0]
        main_go = go_dir / "main.go"
        main_go.write_text(
            """package main

import (
\t"encoding/json"
\t"fmt"
\t"os"
\t"modelable/generated/warehouse"
)

func main() {
\tvar item warehouse.WarehouseStockEventV1
\tif err := json.Unmarshal([]byte(os.Args[1]), &item); err != nil {
\t\tpanic(err)
\t}
\tif item.Sequence != 9007199254740993 || item.Counter != 18446744073709551615 {
\t\tpanic("64-bit integer precision lost in Go")
\t}
\tout, err := json.Marshal(item)
\tif err != nil {
\t\tpanic(err)
\t}
\tfmt.Print(string(out))
}
""",
            encoding="utf-8",
        )
        proc = subprocess.run([go, "run", ".", current_json], cwd=go_dir, capture_output=True, text=True)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        current_json = proc.stdout

    # C# round-trip
    dotnet = shutil.which("dotnet")
    if dotnet is not None:
        cs_dir = tmp_path / "cs"
        for art in emit_csharp(workspace, cs_dir):
            target = cs_dir / art.path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(str(art.content), encoding="utf-8")
        (cs_dir / "Roundtrip.csproj").write_text(
            """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <OutputType>Exe</OutputType>
    <TargetFramework>net10.0</TargetFramework>
    <Nullable>enable</Nullable>
    <ImplicitUsings>enable</ImplicitUsings>
  </PropertyGroup>
</Project>
""",
            encoding="utf-8",
        )
        (cs_dir / "Program.cs").write_text(
            """using System.Text.Json;
using Modelable.Warehouse;

var input = args[0];
var obj = JsonSerializer.Deserialize<WarehouseStockEventV1>(input) ?? throw new Exception("null");
if (obj.Sequence != 9007199254740993L || obj.Counter != 18446744073709551615UL)
    throw new Exception("64-bit int mismatch in C#");
if (obj.Delta != 123456789012.3456m)
    throw new Exception($"decimal mismatch in C#: {obj.Delta}");
Console.Write(JsonSerializer.Serialize(obj));
""",
            encoding="utf-8",
        )
        proc = subprocess.run(
            [dotnet, "run", "--project", str(cs_dir / "Roundtrip.csproj"), "--", current_json],
            cwd=cs_dir,
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        current_json = proc.stdout

    # Final Python decode + JSON Schema check
    final_payload = json.loads(current_json)
    Draft202012Validator(js_schema).validate(final_payload)

    sys.path.insert(0, str(py_dir))
    try:
        mod_path = py_dir / "warehouse" / "warehouse_stock_event_v1.py"
        spec = importlib.util.spec_from_file_location("warehouse_stock_event_v1_back", mod_path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules["warehouse_stock_event_v1_back"] = module
        spec.loader.exec_module(module)
        roundtripped = module.WarehouseStockEventV1.from_json_dict(final_payload)
    finally:
        sys.path.remove(str(py_dir))
        sys.modules.pop("warehouse_stock_event_v1_back", None)

    assert roundtripped.sequence == 9007199254740993
    assert roundtripped.counter == 18446744073709551615
    assert roundtripped.delta == Decimal("123456789012.3456")
    assert roundtripped.class_ == "hazard-a"
    assert roundtripped.optionalNote is None
    assert roundtripped.nullableTag is None
