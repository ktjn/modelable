"""``@wire(json: "number")`` on a semantic declaration (#950)."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from helpers import legacy_intake_errors

from modelable.compiler.workspace import load_workspace
from modelable.emitters.python import emit_python
from modelable.emitters.rust import emit_rust
from modelable.emitters.typescript import emit_typescript
from modelable.parser.parse import parse_text_to_ir
from modelable.validation.semantic import validate

PROBE = """
domain wiretest {
  owner: "x"
  description: "wire hint probe"

  @wire(json: "number") semantic Hinted : u64
  semantic Plain : u64
  semantic Chained : Hinted

  aggregate Probe @ 1 (additive) {
    @key id: uuid(7)
    a: Hinted
    b: Plain
    c: Chained
    d: Hinted?
  }
}
"""


def _workspace(tmp_path: Path, text: str = PROBE):
    (tmp_path / "t.mdl").write_text(text, encoding="utf-8")
    return load_workspace(tmp_path)


def _artifact(artifacts, suffix: str):
    return next(a for a in artifacts if a.path.name.endswith(suffix))


def test_semantic_json_number_validates_on_64_bit_integer_declarations() -> None:
    mdl = parse_text_to_ir(PROBE)
    assert validate(mdl) == []


@pytest.mark.parametrize(
    ("declaration", "fragment"),
    [
        ('@wire(json: "string") semantic S : u64', 'only supports @wire(json: "number")'),
        ('@wire(json: "number") semantic S : string', "directly on an int, i64, u64, i128, or u128"),
        ('@wire(json: "number") semantic S : u32', "directly on an int, i64, u64, i128, or u128"),
        ('@wire(json: "number") semantic S : decimal(18, 4)', "directly on an int, i64, u64, i128, or u128"),
        ('@wire(json: "number") semantic S : Base', "directly on an int, i64, u64, i128, or u128"),
        ('@wire(clickhouse: "uuid") semantic S : u64', "only supports @wire(rust.type: ...) and"),
    ],
)
def test_semantic_json_number_rejects_unsupported_declarations(declaration: str, fragment: str) -> None:
    mdl = parse_text_to_ir(
        f"""
domain d {{
  owner: "x"
  semantic Base : u64
  {declaration}
}}
"""
    )
    errors = validate(mdl)
    assert any(fragment in error for error in errors), errors


def test_field_level_json_hint_on_semantic_typed_field_points_at_the_declaration() -> None:
    mdl = parse_text_to_ir(
        """
domain d {
  owner: "x"
  semantic Plain : u64
  aggregate A @ 1 (additive) {
    @key id: uuid
    @wire(json: "number") c: Plain
  }
}
"""
    )
    errors = validate(mdl)
    assert any('put @wire(json: "number") on the semantic declaration' in error for error in errors), errors


def test_hint_is_copied_onto_fields_that_use_the_semantic_type(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)
    assert not legacy_intake_errors(workspace)
    fields = {f.name: f for f in workspace.mdl.domains[0].models["Probe"][0].fields}
    assert {name: "json" in fields[name].wire_targets() for name in "abcd"} == {
        "a": True,
        "b": False,
        "c": True,
        "d": True,
    }
    assert fields["a"].wire_targets()["json"].encoding == "number"


def test_lowering_leaves_the_pristine_parse_untouched_so_cached_reloads_stay_correct(tmp_path: Path) -> None:
    # Cached sources are re-cloned from raw_mdl; the hint must only exist on the merged copy.
    workspace = _workspace(tmp_path)
    raw = workspace.sources[0].raw_mdl
    assert raw is not None
    assert all("json" not in f.wire_targets() for f in raw.domains[0].models["Probe"][0].fields)


def test_semantic_mdl_excludes_the_json_wire_lowering(tmp_path: Path) -> None:
    """3.0 semantic identity must not depend on the 2.x json-wire lowering (C05, D5)."""
    workspace = _workspace(tmp_path)
    assert not legacy_intake_errors(workspace)
    semantic_fields = {f.name: f for f in workspace.semantic_mdl.domains[0].models["Probe"][0].fields}
    assert all("json" not in field.wire_targets() for field in semantic_fields.values())
    # The legacy mdl view keeps the lowering unchanged -- no regression.
    legacy_fields = {f.name: f for f in workspace.mdl.domains[0].models["Probe"][0].fields}
    assert legacy_fields["a"].wire_targets()["json"].encoding == "number"


def test_semantic_with_hint_inside_collection_is_rejected(tmp_path: Path) -> None:
    workspace = _workspace(
        tmp_path,
        """
domain wiretest {
  owner: "x"
  @wire(json: "number") semantic Hinted : u64
  aggregate Probe @ 1 (additive) {
    @key id: uuid(7)
    many: array<Hinted>
    lookup: map<string, Hinted>
  }
}
""",
    )
    messages = [e.message for e in workspace.errors]
    assert any("field 'many' uses semantic type 'Hinted'" in m for m in messages), messages
    assert any("field 'lookup' uses semantic type 'Hinted'" in m for m in messages), messages


def test_rust_keeps_hinted_semantic_native_and_unhinted_as_string(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)
    artifacts = emit_rust(workspace, tmp_path / "out")
    hinted = _artifact(artifacts, "hinted.rs").content
    plain = _artifact(artifacts, "plain.rs").content
    chained = _artifact(artifacts, "chained.rs").content
    probe = _artifact(artifacts, "wiretest_probe_v1.rs").content

    assert "pub struct Hinted(pub u64);" in hinted
    assert "modelable_json_str" not in hinted
    assert 'pub struct Plain(#[serde(with = "modelable_json_str")] pub u64);' in plain
    assert "pub struct Chained(pub Hinted);" in chained
    assert "modelable_json_str" not in probe


def test_python_and_typescript_agree_with_rust_on_the_json_form(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)

    python = _artifact(emit_python(workspace, tmp_path / "py"), "wiretest_probe_v1.py").content
    assert "out['a'] = self.a" in python
    assert "out['b'] = str(self.b)" in python
    assert "out['c'] = self.c" in python
    assert "a=data['a']" in python
    assert "b=int(data['b'])" in python

    ts = _artifact(emit_typescript(workspace, tmp_path / "ts"), "Probe.v1.ts").content
    assert "  a: number;" in ts
    assert "  b: string;" in ts
    assert "  c: number;" in ts
    assert "  d: number | null;" in ts


_COMPILE_MDL = """
domain probe {
  owner: "t"
  @wire(json: "number") semantic Hinted : u64
  semantic Plain : u64
  value Sample @ 1 (additive) {
    hinted: Hinted
    plain: Plain
    maybe?: Hinted
  }
}
"""

_COMPILE_MAIN = """
use probe_check::probe::probe_sample_v1::ProbeSampleV1;
fn hex(b: &[u8]) -> String { b.iter().map(|x| format!("{x:02x}")).collect() }
fn main() {
    let value: ProbeSampleV1 = serde_json::from_str(&std::env::args().nth(1).unwrap()).unwrap();
    println!("json={}", serde_json::to_string(&value).unwrap());
    println!("postcard={}", hex(&postcard::to_stdvec(&value).unwrap()));
}
"""


@pytest.mark.skipif(
    os.environ.get("MODELABLE_RUST_COMPILE_TESTS") != "1" or shutil.which("cargo") is None,
    reason="set MODELABLE_RUST_COMPILE_TESTS=1 and install cargo to compile generated Rust",
)
def test_hinted_semantic_is_a_json_number_and_a_native_postcard_integer(tmp_path: Path) -> None:
    model_dir = tmp_path / "model"
    model_dir.mkdir()
    (model_dir / "m.mdl").write_text(_COMPILE_MDL, encoding="utf-8")
    artifacts = emit_rust(load_workspace(model_dir), tmp_path / "out")
    crate = tmp_path / "crate"
    (crate / "src" / "probe").mkdir(parents=True)
    (crate / "src" / "bin").mkdir()
    modules = []
    for artifact in artifacts:
        if isinstance(artifact.content, str) and Path(str(artifact.path)).suffix == ".rs":
            name = Path(str(artifact.path)).name
            (crate / "src" / "probe" / name).write_text(artifact.content, encoding="utf-8")
            modules.append(name.removesuffix(".rs"))
    (crate / "src" / "probe" / "mod.rs").write_text(
        "".join(f"pub mod {m};\n" for m in sorted(modules)), encoding="utf-8"
    )
    (crate / "src" / "lib.rs").write_text("pub mod probe;\n", encoding="utf-8")
    (crate / "src" / "bin" / "check.rs").write_text(_COMPILE_MAIN, encoding="utf-8")
    (crate / "Cargo.toml").write_text(
        '[package]\nname = "probe-check"\nversion = "0.1.0"\nedition = "2021"\n[dependencies]\n'
        'serde = { version = "1", features = ["derive"] }\nserde_json = "1"\n'
        'postcard = { version = "1", features = ["use-std"] }\n',
        encoding="utf-8",
    )
    subprocess.run(["cargo", "build", "-q", "--bin", "check"], cwd=crate, check=True, timeout=900)

    sample = '{"hinted":18446744073709551615,"plain":"18446744073709551615","maybe":7}'
    out = subprocess.run(
        [str(crate / "target" / "debug" / "check"), sample], capture_output=True, text=True, check=True
    ).stdout.splitlines()
    # JSON: the hinted type stays a number and the unhinted one stays a string.
    assert out[0] == 'json={"hinted":18446744073709551615,"plain":"18446744073709551615","maybe":7}'
    # postcard: hinted is a 10-byte varint (u64::MAX); plain is a length-prefixed 20-char string.
    assert out[1].startswith("postcard=" + "ff" * 9 + "01" + "14")
