"""Active spec artifact pins must match the committed bytes, not a worktree copy.

`system-spec --check-artifacts` hashes files as they sit in the working tree. On
a checkout with `core.autocrlf=input` that is normally the same thing as the
committed bytes -- but a tool that writes a file with platform line endings
leaves CRLF behind, and a pin computed from that copy is a hash no clone can
reproduce. Such a pin passes on the machine that wrote it and fails everywhere
else, which is the opposite of what pinning is for.

This guard closes that gap: it compares every pin in the *active* specifications
against `git show HEAD:<path>`. Archived `*-before-*.yaml` snapshots are
excluded by design -- they record the bytes of a past revision and are supposed
to disagree with today's.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SPEC_DIR = REPO_ROOT / "docs" / "superpowers" / "specs" / "system-spec"

ACTIVE_SPECS = (
    # `inventory.yaml` is deliberately absent: it pins no artifacts.
    "compilation.yaml",
    "compilation-contract-proposal.yaml",
    "whole-product.yaml",
)

_PIN = re.compile(r"^\s{6}(?P<path>[\w./-]+\.[\w]+): (?P<sha>[0-9a-f]{64})\s*$")


def _committed_bytes(path: str) -> bytes | None:
    result = subprocess.run(
        ["git", "show", f"HEAD:{path}"],
        cwd=REPO_ROOT,
        capture_output=True,
    )
    return result.stdout if result.returncode == 0 else None


def _pins(spec: str) -> list[tuple[str, str]]:
    text = (SPEC_DIR / spec).read_text(encoding="utf-8")
    return [(m.group("path"), m.group("sha")) for line in text.splitlines() if (m := _PIN.match(line))]


@pytest.mark.parametrize("spec", ACTIVE_SPECS)
def test_active_spec_pins_match_committed_bytes(spec: str) -> None:
    pins = _pins(spec)
    assert pins, f"{spec} declares no artifact pins; the pattern may have drifted"

    mismatched = []
    for path, sha in pins:
        committed = _committed_bytes(path)
        if committed is None:
            # The artifact is not tracked at HEAD -- a removed or generated file.
            # --check-artifacts already reports that; this guard is about bytes.
            continue
        actual = hashlib.sha256(committed).hexdigest()
        if actual != sha:
            mismatched.append(f"{path}: pinned {sha[:12]}, committed {actual[:12]}")

    assert not mismatched, (
        f"{spec} pins bytes that HEAD does not contain -- recompute from "
        "`git show HEAD:<path>`, not the working tree:\n  " + "\n  ".join(mismatched)
    )


def test_archived_snapshots_are_excluded_on_purpose() -> None:
    """A `*-before-*.yaml` snapshot under `evidence/` records a past revision's
    bytes; requiring it to match HEAD would defeat its purpose."""
    archived = sorted(path.name for path in (SPEC_DIR / "evidence").glob("*-before-*.yaml"))

    assert archived
    assert not set(archived) & set(ACTIVE_SPECS)


def _load_refresh_script():
    sys.path.insert(0, str(REPO_ROOT / ".github" / "scripts"))
    try:
        import refresh_spec_pins

        return refresh_spec_pins
    finally:
        sys.path.pop(0)


@pytest.mark.parametrize("crlf", [True, False])
def test_the_refresh_script_preserves_a_specs_line_endings(tmp_path: Path, crlf: bool) -> None:
    """A spec committed with CRLF must stay CRLF through a refresh.

    These paths are `-text` in .gitattributes, so the bytes on disk are the bytes
    committed: normalising one would turn a single-hash refresh into a whole-file
    diff in the one tree whose entire purpose is byte stability. That is exactly
    how 351 lines of line-ending churn reached a review in #993.
    """
    refresh_spec_pins = _load_refresh_script()
    artifact = "cli/src/modelable/__init__.py"
    lines = [
        "subject_bindings:",
        "  example:",
        "    artifacts:",
        f"      {artifact}: {'0' * 64}",
        "",
    ]
    newline = "\r\n" if crlf else "\n"
    spec = tmp_path / f"spec-{int(crlf)}.yaml"
    spec.write_bytes(newline.join(lines).encode("utf-8"))
    expected = hashlib.sha256(_committed_bytes(artifact) or b"").hexdigest()

    stale = refresh_spec_pins.refresh(spec, write=True)

    assert len(stale) == 1
    raw = spec.read_bytes()
    assert (b"\r\n" in raw) is crlf
    assert expected in raw.decode("utf-8")
