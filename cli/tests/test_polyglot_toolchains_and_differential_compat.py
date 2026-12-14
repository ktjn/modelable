from __future__ import annotations

import json
import py_compile
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator, ValidationError

from modelable.compat.targets import (
    compare_json_schema_artifacts,
    compare_protobuf_manifests,
)
from modelable.compiler.workspace import WorkspaceDocumentSource, load_workspace, load_workspace_from_sources
from modelable.emitters.avro import emit_avro
from modelable.emitters.json_schema import emit_json_schema_artifacts
from modelable.emitters.targets import emit_target

RUST_FIXTURE = Path(__file__).parent / "fixtures" / "offline-rust-consumer"

MULTI_FEATURE_MDL = """
domain warehouse {
  owner: "warehouse-platform"
  entity StockEvent @ 1 (additive) {
    @key eventId: uuid
    sequence: i64
    counter: u64
    delta: decimal(18, 4)
    class: string
    optionalNote?: string
    nullableTag: string?
    kind: enum(inbound, outbound)
    location: object {
      aisle: string
      binCode?: string
    }
  }
}
"""


def _write_artifacts(artifacts: list[Any], out_dir: Path) -> None:
    for art in artifacts:
        target = art.path if art.path.is_absolute() else out_dir / art.path
        target.parent.mkdir(parents=True, exist_ok=True)
        content = json.dumps(art.content, indent=2) + "\n" if isinstance(art.content, dict) else str(art.content)
        target.write_text(content, encoding="utf-8")


def test_native_toolchains_compile_generated_contracts(tmp_path: Path) -> None:
    src_dir = tmp_path / "models"
    src_dir.mkdir()
    (src_dir / "warehouse.mdl").write_text(MULTI_FEATURE_MDL, encoding="utf-8")
    ws = load_workspace(src_dir)
    assert not ws.errors, ws.errors

    # Python py_compile
    py_dir = tmp_path / "py"
    _write_artifacts(emit_target("python", ws, py_dir), py_dir)
    py_file = py_dir / "warehouse" / "warehouse_stock_event_v1.py"
    assert py_file.is_file()
    py_compile.compile(str(py_file), doraise=True)

    # JSON Schema 2020-12 & Avro structural validation
    js_arts = emit_json_schema_artifacts(ws)
    for art in js_arts:
        assert isinstance(art.content, dict)
        Draft202012Validator.check_schema(art.content)

    avro_dir = tmp_path / "avro"
    avro_arts = emit_avro(ws, avro_dir)
    assert avro_arts
    for art in avro_arts:
        assert isinstance(art.content, dict)
        assert art.content["type"] == "record"

    # TypeScript strict typecheck (prefer installed tsc or local web workspace tsc)
    node = shutil.which("node")
    local_tsc = Path(__file__).resolve().parents[2] / "web" / "node_modules" / "typescript" / "bin" / "tsc"
    tsc_cmd: list[str] | None = None
    if node is not None and local_tsc.is_file():
        tsc_cmd = [node, str(local_tsc)]
    elif shutil.which("tsc"):
        tsc_cmd = [str(shutil.which("tsc.cmd") or shutil.which("tsc"))]
    if tsc_cmd is not None:
        ts_dir = tmp_path / "ts"
        _write_artifacts(emit_target("typescript", ws, ts_dir), ts_dir)
        ts_file = ts_dir / "warehouse.StockEvent.v1.ts"
        proc = subprocess.run(
            [*tsc_cmd, "--noEmit", "--strict", "--target", "ES2022", str(ts_file)],
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr

    # Go compilation
    go = shutil.which("go")
    if go is not None:
        go_dir = tmp_path / "go"
        _write_artifacts(emit_target("go", ws, go_dir), go_dir)
        proc = subprocess.run([go, "build", "./..."], cwd=go_dir, capture_output=True, text=True)
        assert proc.returncode == 0, proc.stdout + proc.stderr

    # C# compilation
    dotnet = shutil.which("dotnet")
    if dotnet is not None:
        cs_dir = tmp_path / "cs"
        _write_artifacts(emit_target("csharp", ws, cs_dir), cs_dir)
        (cs_dir / "Smoke.csproj").write_text(
            '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
            "<OutputType>Library</OutputType><TargetFramework>net10.0</TargetFramework>"
            "<Nullable>enable</Nullable><ImplicitUsings>enable</ImplicitUsings>"
            "</PropertyGroup></Project>\n",
            encoding="utf-8",
        )
        proc = subprocess.run(
            [dotnet, "build", str(cs_dir / "Smoke.csproj")], cwd=cs_dir, capture_output=True, text=True
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr

    # Java compilation
    javac = shutil.which("javac")
    if javac is not None:
        java_dir = tmp_path / "java"
        _write_artifacts(emit_target("java", ws, java_dir), java_dir)
        java_file = java_dir / "warehouse" / "StockEventV1.java"
        proc = subprocess.run([javac, str(java_file)], cwd=java_dir, capture_output=True, text=True)
        assert proc.returncode == 0, proc.stdout + proc.stderr

    # Rust offline cargo check
    cargo = shutil.which("cargo")
    if cargo is not None and RUST_FIXTURE.is_dir():
        rust_crate = tmp_path / "rust_smoke"
        shutil.copytree(RUST_FIXTURE, rust_crate, dirs_exist_ok=True)
        for p in (rust_crate / "vendor").rglob("*"):
            if p.is_file():
                raw = p.read_bytes()
                if b"\x00" not in raw and b"\r\n" in raw:
                    p.write_bytes(raw.replace(b"\r\n", b"\n"))
        rust_out = rust_crate / "generated" / "rust"
        _write_artifacts(emit_target("rust", ws, rust_out), rust_out)
        (rust_crate / "src").mkdir(exist_ok=True)
        (rust_crate / "src" / "lib.rs").write_text(
            '#[path = "../generated/rust/warehouse/warehouse_stock_event_v1.rs"]\npub mod warehouse;\n',
            encoding="utf-8",
        )
        proc = subprocess.run(
            [cargo, "check", "--offline", "--locked"],
            cwd=rust_crate,
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr

    # Protoc compilation to compiled FileDescriptorSet
    protoc = shutil.which("protoc")
    if protoc is not None:
        pb_dir = tmp_path / "pb"
        _write_artifacts(emit_target("protobuf", ws, pb_dir), pb_dir)
        proto_file = pb_dir / "warehouse" / "StockEvent.v1" / "StockEvent.v1.proto"
        desc_out = tmp_path / "stock_event.pb"
        proc = subprocess.run(
            [protoc, f"-I{pb_dir}", f"--descriptor_set_out={desc_out}", str(proto_file)],
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert desc_out.is_file() and desc_out.stat().st_size > 0


def _ws(text: str):
    return load_workspace_from_sources([WorkspaceDocumentSource(path=None, uri="file:///m.mdl", text=text)])


def test_differential_json_schema_oracle_matches_compat_directions() -> None:
    v1_mdl = """
domain inv {
  owner: "inv-team"
  entity Item @ 1 (additive) {
    @key id: uuid
    qty: i64
    note?: string
  }
}
"""
    v2_compat_backward = """
domain inv {
  owner: "inv-team"
  entity Item @ 1 (additive) {
    @key id: uuid
    qty: i64
    note?: string
    tag?: string
  }
}
"""
    v2_breaking = """
domain inv {
  owner: "inv-team"
  entity Item @ 1 (additive) {
    @key id: uuid
    qty: i64
    note?: string
    requiredCode: string
  }
}
"""
    ws1 = _ws(v1_mdl)
    ws_back = _ws(v2_compat_backward)
    ws_brk = _ws(v2_breaking)

    arts_v1 = emit_json_schema_artifacts(ws1)
    arts_back = emit_json_schema_artifacts(ws_back)
    arts_brk = emit_json_schema_artifacts(ws_brk)

    # Backward compatible addition: valid v1 payload still validates against v2 schema
    assert compare_json_schema_artifacts(arts_v1, arts_back, direction="backward").status == "read_compatible"
    v1_payload = {"id": "11111111-1111-4111-8111-111111111111", "qty": "42"}
    Draft202012Validator(arts_v1[0].content).validate(v1_payload)
    Draft202012Validator(arts_back[0].content).validate(v1_payload)

    # Forward compatibility flags removed optional 'tag' reading new payload under v1 when additionalProperties=false,
    # whereas additive required field is breaking backward.
    brk_report = compare_json_schema_artifacts(arts_v1, arts_brk, direction="backward")
    assert brk_report.status == "breaking"
    with pytest.raises(ValidationError):
        Draft202012Validator(arts_brk[0].content).validate(v1_payload)


def test_differential_protobuf_oracle_with_protoc_descriptors(tmp_path: Path) -> None:
    protoc = shutil.which("protoc")
    if protoc is None:
        pytest.skip("protoc not installed")

    v1_mdl = """
domain inv {
  owner: "inv-team"
  entity Packet @ 1 (additive) {
    @key id: uuid
    count: i32
    label?: string
  }
}
"""
    v2_compat = """
domain inv {
  owner: "inv-team"
  entity Packet @ 1 (additive) {
    @key id: uuid
    count: i32
    label?: string
    extra?: string
  }
}
"""
    v2_reordered = """
domain inv {
  owner: "inv-team"
  entity Packet @ 1 (additive) {
    @key id: uuid
    extra?: string
    count: i32
    label?: string
  }
}
"""
    arts1 = emit_target("protobuf", _ws(v1_mdl), tmp_path / "pb1")
    arts2 = emit_target("protobuf", _ws(v2_compat), tmp_path / "pb2")
    arts3 = emit_target("protobuf", _ws(v2_reordered), tmp_path / "pb3")

    for idx, (arts, root) in enumerate(
        [(arts1, tmp_path / "pb1"), (arts2, tmp_path / "pb2"), (arts3, tmp_path / "pb3")]
    ):
        _write_artifacts(arts, root)
        proto_path = next(a.path for a in arts if str(a.path).endswith(".proto"))
        pb_out = tmp_path / f"out_{idx}.pb"
        proc = subprocess.run(
            [protoc, f"-I{root}", f"--descriptor_set_out={pb_out}", str(proto_path)],
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert pb_out.stat().st_size > 0

    assert compare_protobuf_manifests(arts1, arts2, direction="backward").status == "wire_compatible"
    assert compare_protobuf_manifests(arts1, arts3, direction="backward").status == "breaking"
