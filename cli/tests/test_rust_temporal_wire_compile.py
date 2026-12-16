"""Compile the generated Rust with each temporal crate and compare the encoded bytes (#924).

Needs ``cargo`` and network access to fetch crates, so it only runs when
``MODELABLE_RUST_COMPILE_TESTS=1`` is set.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from modelable.compiler.workspace import load_workspace
from modelable.emitters.rust import emit_rust

pytestmark = pytest.mark.skipif(
    os.environ.get("MODELABLE_RUST_COMPILE_TESTS") != "1" or shutil.which("cargo") is None,
    reason="set MODELABLE_RUST_COMPILE_TESTS=1 and install cargo to compile generated Rust",
)

_MDL = """
domain probe {
  owner: "t"
  semantic Instant @ 1 (additive): timestamp
  value Sample @ 1 (additive) {
    at: timestamp
    maybe?: timestamp
    nullable: timestamp?
    day: date
    clock: time
    span: duration
    wrapped: Instant
  }
}
"""

_DEPENDENCIES = {
    "chrono": 'chrono = { version = "0.4", features = ["serde"] }',
    "jiff": 'jiff = { version = "0.2", features = ["serde"] }',
    "time": 'time = { version = "0.3", features = ["serde-human-readable", "macros"] }',
}

_MAIN = """
use probe_check::probe::probe_sample_v1::ProbeSampleV1;
fn hex(b: &[u8]) -> String { b.iter().map(|x| format!("{x:02x}")).collect() }
fn main() {
    let input = std::env::args().nth(1).unwrap();
    let value: ProbeSampleV1 = serde_json::from_str(&input).unwrap();
    println!("json={}", serde_json::to_string(&value).unwrap());
    println!("postcard={}", hex(&postcard::to_stdvec(&value).unwrap()));
}
"""

# Spellings the crates format differently: short fractions, a non-UTC offset, a pre-epoch instant.
_INPUTS = [
    '{"at":"2023-11-14T22:13:20.5Z","maybe":"2023-11-14T23:13:20+01:00","nullable":"2024-02-29T00:00:00Z",'
    '"day":"2023-11-14","clock":"12:30:00.25","span":"PT1.5S","wrapped":"2023-11-14T22:13:20.123456Z"}',
    '{"at":"1969-12-31T23:59:59.999999999Z","maybe":"2024-02-29T00:00:00Z","nullable":"2023-11-14T22:13:20Z",'
    '"day":"2024-02-29","clock":"00:00:00","span":"-PT0.25S","wrapped":"2262-04-11T23:47:16.854775807Z"}',
]


def _build(tmp_path: Path, backend: str) -> Path:
    model_dir = tmp_path / backend / "model"
    model_dir.mkdir(parents=True)
    (model_dir / "m.mdl").write_text(_MDL, encoding="utf-8")
    artifacts = emit_rust(
        load_workspace(model_dir), tmp_path / backend / "out", temporal=backend, temporal_wire="canonical"
    )
    crate = tmp_path / backend / "crate"
    (crate / "src" / "probe").mkdir(parents=True)
    (crate / "src" / "bin").mkdir()
    for artifact in artifacts:
        if artifact.ref in {"probe.Sample@1", "probe.Instant"} and isinstance(artifact.content, str):
            (crate / "src" / "probe" / Path(str(artifact.path)).name).write_text(artifact.content, encoding="utf-8")
    (crate / "src" / "probe" / "mod.rs").write_text("pub mod instant;\npub mod probe_sample_v1;\n", encoding="utf-8")
    (crate / "src" / "lib.rs").write_text("pub mod probe;\n", encoding="utf-8")
    (crate / "src" / "bin" / "check.rs").write_text(_MAIN, encoding="utf-8")
    (crate / "Cargo.toml").write_text(
        '[package]\nname = "probe-check"\nversion = "0.1.0"\nedition = "2021"\n[dependencies]\n'
        'serde = { version = "1", features = ["derive"] }\nserde_json = "1"\n'
        'postcard = { version = "1", features = ["use-std"] }\n' + _DEPENDENCIES[backend] + "\n",
        encoding="utf-8",
    )
    subprocess.run(["cargo", "build", "-q", "--bin", "check"], cwd=crate, check=True, timeout=900)
    return crate / "target" / "debug" / "check"


def test_canonical_temporal_wire_bytes_do_not_depend_on_the_crate(tmp_path: Path) -> None:
    binaries = {backend: _build(tmp_path, backend) for backend in _DEPENDENCIES}

    for sample in _INPUTS:
        outputs = {
            backend: subprocess.run([str(binary), sample], capture_output=True, text=True, check=True).stdout
            for backend, binary in binaries.items()
        }
        assert len(set(outputs.values())) == 1, outputs
