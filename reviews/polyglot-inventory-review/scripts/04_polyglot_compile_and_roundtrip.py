from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

from jsonschema import Draft202012Validator

BASE_DIR = Path(
    r"C:\Users\ktjn\.gemini\antigravity-cli\brain\9e944e3a-69a4-4d54-8dd2-a421e7290713\scratch\inventory-eval"
)
GEN_PROBE = BASE_DIR / "generated" / "polyglot-probe"
PROBE_WIRE_DIR = BASE_DIR / "workspace" / "polyglot-probe-wire"
GEN_PROBE_WIRE = BASE_DIR / "generated" / "polyglot-probe-wire"
KW_DIR = BASE_DIR / "workspace" / "keyword-edge"
GEN_KW = BASE_DIR / "generated" / "keyword-edge"
TMP_POLY = BASE_DIR / "tmp" / "poly"
RESULTS_PATH = BASE_DIR / "results" / "04_polyglot_results.json"
MODELABLE_EXE = r"C:\git\modelable\cli\.venv\Scripts\modelable.exe"


def _prepare_wire_probe() -> dict[str, object]:
    if PROBE_WIRE_DIR.exists():
        shutil.rmtree(PROBE_WIRE_DIR)
    if GEN_PROBE_WIRE.exists():
        shutil.rmtree(GEN_PROBE_WIRE)
    shutil.copytree(BASE_DIR / "workspace" / "polyglot-probe", PROBE_WIRE_DIR)
    for lock in PROBE_WIRE_DIR.glob("*.lock*"):
        lock.unlink(missing_ok=True)
    if (PROBE_WIRE_DIR / ".modelable").exists():
        shutil.rmtree(PROBE_WIRE_DIR / ".modelable")
    cat = PROBE_WIRE_DIR / "product_catalog.mdl"
    text = cat.read_text(encoding="utf-8")
    text = text.replace(
        "  enum projection PublicItemState @ 1 (additive)\n    from ItemState @ 1\n    omit(draft)\n\n",
        "",
    ).replace("state: PublicItemState @ 1", "state: ItemState @ 1")
    cat.write_text(text, encoding="utf-8")
    wire_results: dict[str, object] = {}
    for tgt in ["protobuf", "grpc", "avro", "sql-postgres", "sql-clickhouse", "odcs", "dbt-yaml", "openlineage", "openmetadata"]:
        wire_results[tgt] = _run([MODELABLE_EXE, "compile", str(PROBE_WIRE_DIR), "--target", tgt, "--out", str(GEN_PROBE_WIRE / tgt)])
    return wire_results


def _run(cmd: list[str], cwd: Path | None = None, shell: bool = False, timeout: int = 90) -> dict[str, object]:
    proc = subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True, text=True, shell=shell, timeout=timeout)
    return {"rc": proc.returncode, "stdout": proc.stdout.strip()[:4000], "stderr": proc.stderr.strip()[:4000]}


def compile_probe_targets() -> dict[str, object]:
    out: dict[str, object] = {}

    # 1. TypeScript via tsc --noEmit --strict
    ts_dir = GEN_PROBE / "typescript"
    tsconfig = ts_dir / "tsconfig.json"
    tsconfig.write_text(
        json.dumps(
            {
                "compilerOptions": {
                    "target": "ES2022",
                    "module": "ESNext",
                    "moduleResolution": "bundler",
                    "strict": True,
                    "noEmit": True,
                    "skipLibCheck": True,
                },
                "include": ["*.ts"],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    out["typescript_tsc"] = _run(["cmd", "/c", "tsc", "-p", str(tsconfig)], cwd=ts_dir)

    # 2. C# via dotnet build
    cs_build = TMP_POLY / "cs_build"
    if cs_build.exists():
        shutil.rmtree(cs_build)
    cs_build.mkdir(parents=True)
    for f in (GEN_PROBE / "csharp").glob("*.cs"):
        shutil.copy2(f, cs_build / f.name)
    (cs_build / "Probe.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk">\n  <PropertyGroup>\n    <TargetFramework>net11.0</TargetFramework>\n    <Nullable>enable</Nullable>\n    <ImplicitUsings>enable</ImplicitUsings>\n  </PropertyGroup>\n</Project>\n',
        encoding="utf-8",
    )
    out["csharp_dotnet_build"] = _run(["dotnet", "build", "--nologo"], cwd=cs_build)

    # 3. Java via javac
    java_dir = GEN_PROBE / "java"
    java_out = TMP_POLY / "java_classes"
    if java_out.exists():
        shutil.rmtree(java_out)
    java_out.mkdir(parents=True)
    java_files = [str(p) for p in sorted(java_dir.rglob("*.java"))]
    out["java_javac"] = _run(["javac", "-d", str(java_out), *java_files])

    # 4. Python dataclass import & instantiation
    py_dir = GEN_PROBE / "python"
    py_script = f"""
import sys, uuid, datetime, decimal
sys.path.insert(0, {str(py_dir)!r})
import importlib
errors = []
loaded = []
for p in sorted({str(py_dir)!r} and __import__('pathlib').Path({str(py_dir)!r}).rglob('*.py')):
    if p.name == '__init__.py':
        continue
    rel = p.relative_to({str(py_dir)!r}).with_suffix('')
    mod_name = '.'.join(rel.parts)
    try:
        importlib.import_module(mod_name)
        loaded.append(mod_name)
    except Exception as exc:
        errors.append(f"{{mod_name}}: {{type(exc).__name__}}: {{exc}}")
print("LOADED:", len(loaded), "ERRORS:", errors)
"""
    out["python_import"] = _run([sys.executable, "-c", py_script])

    # 5. Go via go build ./...
    go_dir = GEN_PROBE / "go"
    go_orig = _run(["go", "build", "./..."], cwd=go_dir)
    # Also test adjusting go.mod if go 1.26 is rejected/supported
    out["go_build"] = go_orig

    # 6. Protobuf via protoc --descriptor_set_out (using polyglot-probe-wire without enum projection)
    pb_dir = GEN_PROBE_WIRE / "protobuf"
    proto_files = [str(p) for p in sorted(pb_dir.rglob("*.proto"))]
    desc_out = TMP_POLY / "probe.pb"
    out["protobuf_protoc"] = _run(
        ["protoc", f"-I{pb_dir}", f"--descriptor_set_out={desc_out}", "--include_imports", *proto_files]
    ) if proto_files else {"rc": -1, "stderr": "no proto files"}

    # 6b. Protobuf field deletion + reservation check
    proto_res_dir = TMP_POLY / "proto_res"
    if proto_res_dir.exists():
        shutil.rmtree(proto_res_dir)
    proto_res_dir.mkdir(parents=True)
    (proto_res_dir / "item.mdl").write_text(
        """
domain inv {
  owner: "t"
  entity Item @ 1 (additive) {
    @key id: uuid
    a: string
    b: string
  }
  entity Item @ 2 (breaking) {
    @key id: uuid
    b: string
    reserved protobuf {
      numbers: [2]
      names: ["a"]
    }
  }
}
""".strip()
        + "\n",
        encoding="utf-8",
    )
    out["protobuf_delete_middle_field_with_reservation"] = _run(
        [MODELABLE_EXE, "compile", str(proto_res_dir), "--target", "protobuf", "--out", str(proto_res_dir / "out")]
    )

    # 7. Rust via cargo check (offline) on generated files + rustc parse/edition check
    rust_dir = GEN_PROBE / "rust"
    rs_files = [str(p) for p in sorted(rust_dir.rglob("*.rs"))]
    rust_pkg = TMP_POLY / "rust_pkg"
    if rust_pkg.exists():
        shutil.rmtree(rust_pkg)
    rust_pkg_compile = _run([MODELABLE_EXE, "compile", str(BASE_DIR / "workspace" / "polyglot-probe"), "--target", "rust", "--package", "--out", str(rust_pkg)])
    # Also create a standalone Cargo workspace wrapping generated rust files and test `cargo check --offline`
    rust_standalone = TMP_POLY / "rust_standalone"
    if rust_standalone.exists():
        shutil.rmtree(rust_standalone)
    (rust_standalone / "src").mkdir(parents=True)
    for f in rust_dir.rglob("*.rs"):
        shutil.copy2(f, rust_standalone / "src" / f.name)
    (rust_standalone / "Cargo.toml").write_text(
        '[package]\nname = "probe"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\nserde = { version = "1", features = ["derive"] }\nuuid = { version = "1", features = ["serde"] }\nchrono = { version = "0.4", features = ["serde"] }\nserde_json = "1"\n',
        encoding="utf-8",
    )
    (rust_standalone / "src" / "lib.rs").write_text(
        "\n".join(f'pub mod {p.stem};' for p in sorted((rust_standalone / "src").glob("*.rs")) if p.name != "lib.rs") + "\n",
        encoding="utf-8",
    )
    cargo_offline = _run(["cargo", "check", "--offline"], cwd=rust_standalone)
    out["rust_package_flag_compile"] = rust_pkg_compile
    out["rust_cargo_check_offline"] = cargo_offline
    out["rust_file_count"] = len(rs_files)

    # 8. JSON Schema Draft 2020-12 validation + decimal/nullable defects
    js_dir = GEN_PROBE / "json-schema"
    js_errors = []
    js_checked = 0
    for p in sorted(js_dir.glob("*.json")):
        if p.name == "modelable-artifact-manifest.json":
            continue
        doc = json.loads(p.read_text(encoding="utf-8"))
        try:
            Draft202012Validator.check_schema(doc)
            js_checked += 1
        except Exception as exc:
            js_errors.append(f"{p.name}: {exc}")
    # Test ref<> JSON Schema $defs PointerToNowhere AND decimal(18,4) over-precision
    mov_schema = json.loads((js_dir / "inventory.StockMovement.v1.json").read_text(encoding="utf-8"))
    v_mov = Draft202012Validator(mov_schema)
    try:
        mov_errs = [
            e.message
            for e in v_mov.iter_errors(
                {
                    "movementId": "01936a4a-0000-7000-8000-000000000001",
                    "warehouseId": "wh-1",
                    "skuId": "sku-1",
                    "quantity": "999999999999999999999999999.123456789",
                    "sequenceNo": 1,
                    "smallCount": 1,
                    "hugeCounter": 1,
                    "unitCost": 1.5,
                    "note": None,
                    "occurredAt": "2026-12-13T10:00:00Z",
                    "metadata": {"operatorId": "op1", "sourceSystem": "wms"},
                    "bucketMap": {"1": "a"},
                }
            )
        ]
        mov_ref_crash = None
    except Exception as exc:
        mov_errs = None
        mov_ref_crash = f"{type(exc).__name__}: {exc}"

    dim_schema = json.loads((js_dir / "product_catalog.Dimensions.v1.json").read_text(encoding="utf-8"))
    dim_errs = [
        e.message
        for e in Draft202012Validator(dim_schema).iter_errors(
            {"weightKg": "99999999999999999999.123456789", "volumeLiters": "1.234567"}
        )
    ]
    out["json_schema"] = {
        "checked_count": js_checked,
        "schema_errors": js_errors,
        "stock_movement_ref_validation_crash": mov_ref_crash,
        "decimal_12_4_accepts_20_9_digits": len(dim_errs) == 0,
        "decimal_over_errors": dim_errs,
    }

    # 9. Avro validation (duplicate fixed type names & union default ordering)
    avro_dir = GEN_PROBE_WIRE / "avro"
    sku_avro = json.loads((avro_dir / "product_catalog" / "Sku.v1.avsc").read_text(encoding="utf-8"))
    # Test duplicate ModelableDuration or fixed names when two duration fields exist
    dup_avro_dir = TMP_POLY / "avro_dup"
    if dup_avro_dir.exists():
        shutil.rmtree(dup_avro_dir)
    dup_avro_dir.mkdir(parents=True)
    (dup_avro_dir / "dup.mdl").write_text(
        'domain inv {\n  owner: "t"\n  entity Timers @ 1 (additive) {\n    @key id: uuid\n    a: duration\n    b: duration\n    optInt?: int = 5\n  }\n}\n',
        encoding="utf-8",
    )
    _run([MODELABLE_EXE, "compile", str(dup_avro_dir), "--target", "avro", "--out", str(dup_avro_dir / "out")])
    timers_avsc = json.loads((dup_avro_dir / "out" / "inv" / "Timers.v1.avsc").read_text(encoding="utf-8"))
    out["avro"] = {
        "sku_v1_fields": sku_avro.get("fields"),
        "timers_v1_fields": timers_avsc.get("fields"),
    }

    # 10. SQL Postgres & ClickHouse DDL inspection
    pg_sql = (GEN_PROBE_WIRE / "sql-postgres" / "inventory.StockMovementDb.v1.sql").read_text(encoding="utf-8")
    ch_sql = (GEN_PROBE_WIRE / "sql-clickhouse" / "inventory.StockMovementDb.v1.sql").read_text(encoding="utf-8")
    out["sql"] = {"postgres_stock_movement": pg_sql, "clickhouse_stock_movement": ch_sql}

    return out


def test_keyword_escaping() -> dict[str, object]:
    if GEN_KW.exists():
        shutil.rmtree(GEN_KW)
    res: dict[str, object] = {}
    targets = ["typescript", "csharp", "java", "python", "rust", "go", "protobuf", "sql-postgres"]
    for tgt in targets:
        t_out = GEN_KW / tgt
        comp = _run([MODELABLE_EXE, "compile", str(KW_DIR), "--target", tgt, "--out", str(t_out)])
        res[f"compile_{tgt}"] = comp

    # Run native compilers on keyword-edge output
    ts_dir = GEN_KW / "typescript"
    (ts_dir / "tsconfig.json").write_text('{"compilerOptions":{"strict":true,"noEmit":true},"include":["*.ts"]}', encoding="utf-8")
    res["tsc_keyword_edge"] = _run(["cmd", "/c", "tsc", "-p", str(ts_dir / "tsconfig.json")], cwd=ts_dir)

    cs_dir = TMP_POLY / "kw_cs"
    if cs_dir.exists():
        shutil.rmtree(cs_dir)
    cs_dir.mkdir(parents=True)
    for f in (GEN_KW / "csharp").glob("*.cs"):
        shutil.copy2(f, cs_dir / f.name)
    (cs_dir / "Kw.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net11.0</TargetFramework><Nullable>enable</Nullable></PropertyGroup></Project>',
        encoding="utf-8",
    )
    res["dotnet_keyword_edge"] = _run(["dotnet", "build", "--nologo"], cwd=cs_dir)

    java_files = [str(p) for p in sorted((GEN_KW / "java").rglob("*.java"))]
    jout = TMP_POLY / "kw_java"
    if jout.exists():
        shutil.rmtree(jout)
    jout.mkdir(parents=True)
    res["javac_keyword_edge"] = _run(["javac", "-d", str(jout), *java_files])

    py_files = [str(p) for p in sorted((GEN_KW / "python").rglob("*.py")) if p.name != "__init__.py"]
    res["python_syntax_keyword_edge"] = _run([sys.executable, "-m", "py_compile", *py_files])

    res["go_build_keyword_edge"] = _run(["go", "build", "./..."], cwd=GEN_KW / "go")

    pb_files = [str(p) for p in sorted((GEN_KW / "protobuf").rglob("*.proto"))]
    res["protoc_keyword_edge"] = _run(["protoc", f"-I{GEN_KW / 'protobuf'}", f"--descriptor_set_out={TMP_POLY / 'kw.pb'}", *pb_files])

    return res


def test_cross_language_roundtrips() -> dict[str, object]:
    """Serialize canonical StockMovement vector in Python/JSON and deserialize/re-serialize across Python, Node, C#, Java, Go."""
    rt_dir = TMP_POLY / "roundtrip"
    if rt_dir.exists():
        shutil.rmtree(rt_dir)
    rt_dir.mkdir(parents=True)

    # Canonical JSON wire payload matching StockMovement @ 1
    canonical_json = {
        "movementId": "01936a4a-0000-7000-8000-000000000001",
        "warehouseId": "01936a4a-0000-7000-8000-000000000002",
        "skuId": "01936a4a-0000-7000-8000-000000000003",
        "quantity": "12345.6789",
        "sequenceNo": 5000000000,
        "smallCount": 42,
        "hugeCounter": 9007199254740995,  # > 2^53 (unsafe JS float)
        "unitCost": 19.75,
        "note": None,
        "occurredAt": "2026-12-13T10:15:30.123456Z",
        "metadata": {"operatorId": "op-7", "sourceSystem": "wms"},
        "bucketMap": {"1": "bin-a"},
    }
    in_json_path = rt_dir / "input.json"
    in_json_path.write_text(json.dumps(canonical_json), encoding="utf-8")

    # 1. Node.js JSON.parse round-trip (proves >2^53 precision loss on JSON numbers, and BigInt serialization failure)
    node_res = _run(
        [
            "node",
            "-e",
            (
                f"const fs = require('fs'); const d = JSON.parse(fs.readFileSync({str(in_json_path)!r}, 'utf8'));"
                "let bigintFail = null; try { JSON.stringify({hugeCounter: 9007199254740995n}); } catch (e) { bigintFail = e.message; }"
                "console.log(JSON.stringify({parsedHugeCounter: d.hugeCounter, exactMatch: String(d.hugeCounter) === '9007199254740995', bigintFail}));"
            ),
        ]
    )

    # 2. C# System.Text.Json deserialization against generated InventoryStockMovementV1
    cs_rt = rt_dir / "cs_rt"
    cs_rt.mkdir()
    shutil.copy2(GEN_PROBE / "csharp" / "inventory.StockMovement.v1.cs", cs_rt / "Model.cs")
    cs_path_lit = json.dumps(str(in_json_path))
    (cs_rt / "Program.cs").write_text(
        f"""
using System.Text.Json;
using Modelable.Inventory;

var raw = File.ReadAllText({cs_path_lit});
try {{
    var obj = JsonSerializer.Deserialize<InventoryStockMovementV1>(raw);
    Console.WriteLine("DESER_OK:" + JsonSerializer.Serialize(obj));
}} catch (Exception ex) {{
    Console.WriteLine("DESER_FAIL:" + ex.GetType().Name + ":" + ex.Message);
}}
""",
        encoding="utf-8",
    )
    (cs_rt / "CsRt.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType><TargetFramework>net11.0</TargetFramework><Nullable>enable</Nullable><ImplicitUsings>enable</ImplicitUsings></PropertyGroup></Project>',
        encoding="utf-8",
    )
    cs_res = _run(["dotnet", "run", "--nologo"], cwd=cs_rt)

    # 3. Go encoding/json round-trip against generated InventoryStockMovementV1
    go_rt = rt_dir / "go_rt"
    shutil.copytree(GEN_PROBE / "go", go_rt)
    go_main_dir = go_rt / "cmd"
    go_main_dir.mkdir()
    go_path_lit = json.dumps(str(in_json_path))
    (go_main_dir / "main.go").write_text(
        f"""
package main

import (
    "encoding/json"
    "fmt"
    "os"
    "modelable/inventory_polyglot_probe/inventory"
)

func main() {{
    raw, err := os.ReadFile({go_path_lit})
    if err != nil {{ panic(err) }}
    var m inventory.InventoryStockMovementV1
    if err := json.Unmarshal(raw, &m); err != nil {{
        fmt.Println("UNMARSHAL_FAIL:", err)
        return
    }}
    out, err := json.Marshal(m)
    if err != nil {{
        fmt.Println("MARSHAL_FAIL:", err)
        return
    }}
    fmt.Println("GO_OUT:", string(out))
}}
""",
        encoding="utf-8",
    )
    go_res = _run(["go", "run", "./cmd"], cwd=go_rt)

    # 4. Python generated dataclass round-trip with json.dumps
    py_rt_script = f"""
import sys, json, decimal, datetime, uuid
sys.path.insert(0, {str(GEN_PROBE / 'python')!r})
from inventory.inventory_stock_movement_v1 import InventoryStockMovementV1, InventoryStockMovementV1Metadata
m = InventoryStockMovementV1(
    movementId=uuid.UUID("01936a4a-0000-7000-8000-000000000001"),
    warehouseId="01936a4a-0000-7000-8000-000000000002",
    skuId="01936a4a-0000-7000-8000-000000000003",
    quantity=decimal.Decimal("12345.6789"),
    sequenceNo=5000000000,
    smallCount=42,
    hugeCounter=9007199254740995,
    unitCost=19.75,
    occurredAt=datetime.datetime.fromisoformat("2026-12-13T10:15:30.123456+00:00"),
    metadata=InventoryStockMovementV1Metadata(operatorId="op-7", sourceSystem="wms"),
    bucketMap={{"1": "bin-a"}},
    note=None,
)
import dataclasses
try:
    s = json.dumps(dataclasses.asdict(m))
    print("PY_JSON_OK:", s)
except Exception as exc:
    print("PY_JSON_FAIL:", type(exc).__name__, exc)
"""
    py_res = _run([sys.executable, "-c", py_rt_script])

    return {
        "node_json_roundtrip": node_res,
        "csharp_stj_roundtrip": cs_res,
        "go_encoding_json_roundtrip": go_res,
        "python_dataclass_json_roundtrip": py_res,
    }


def main() -> None:
    TMP_POLY.mkdir(parents=True, exist_ok=True)
    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    wire_compile = _prepare_wire_probe()
    payload = {
        "wire_probe_compile": wire_compile,
        "probe_compile": compile_probe_targets(),
        "keyword_edge": test_keyword_escaping(),
        "cross_language_roundtrips": test_cross_language_roundtrips(),
    }
    RESULTS_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print("Wrote", RESULTS_PATH)
    print("TS tsc rc:", payload["probe_compile"]["typescript_tsc"]["rc"])
    print("C# build rc:", payload["probe_compile"]["csharp_dotnet_build"]["rc"])
    print("Java javac rc:", payload["probe_compile"]["java_javac"]["rc"])
    print("Python import:", payload["probe_compile"]["python_import"]["stdout"])
    print("Go build rc:", payload["probe_compile"]["go_build"]["rc"])
    print("Protoc rc:", payload["probe_compile"]["protobuf_protoc"]["rc"])
    print("Rust cargo offline rc:", payload["probe_compile"]["rust_cargo_check_offline"]["rc"])


if __name__ == "__main__":
    main()
