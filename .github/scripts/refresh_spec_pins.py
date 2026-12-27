"""Recompute System Specification artifact pins from the committed bytes.

`system-spec --check-artifacts` hashes files as they sit in the working tree, so
a pin computed by hand from a worktree copy carrying CRLF line endings is a hash
no clone reproduces: it passes on the machine that wrote it and fails on a fresh
checkout, where `core.autocrlf=input` materialises LF. This script reads each
pinned artifact with `git show HEAD:<path>` instead, which is exactly what a
clone gets.

Usage, from the repository root:

    uv run --project cli python .github/scripts/refresh_spec_pins.py --check
    uv run --project cli python .github/scripts/refresh_spec_pins.py --write [--spec whole-product.yaml]

`--check` reports stale pins and exits non-zero; `--write` rewrites them. Pass
`--revision` as well to stamp the subject binding revisions that reference a
refreshed artifact.

Only the active specifications are touched. A `*-before-*.yaml` snapshot under
`evidence/` records a past revision's bytes on purpose.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SPEC_DIR = REPO_ROOT / "docs" / "superpowers" / "specs" / "system-spec"
ACTIVE_SPECS = ("compilation.yaml", "compilation-contract-proposal.yaml", "whole-product.yaml")

_PIN = re.compile(r"^(?P<indent>\s{6})(?P<path>[\w./-]+\.[\w]+): (?P<sha>[0-9a-f]{64})\s*$")


def committed_bytes(path: str) -> bytes | None:
    result = subprocess.run(["git", "show", f"HEAD:{path}"], cwd=REPO_ROOT, capture_output=True)
    return result.stdout if result.returncode == 0 else None


def refresh(spec_path: Path, *, write: bool) -> list[str]:
    """Return a report line per stale pin, rewriting the file when `write`.

    The file's existing line endings are preserved. These paths are `-text` in
    .gitattributes, so the bytes on disk are the bytes committed: normalising a
    CRLF-committed spec to LF would turn a one-hash refresh into a whole-file
    diff, in the one tree whose entire purpose is byte stability.
    """
    raw = spec_path.read_bytes()
    crlf = b"\r\n" in raw
    original = raw.decode("utf-8")
    stale: list[str] = []
    out: list[str] = []
    for line in original.splitlines(keepends=True):
        match = _PIN.match(line.rstrip("\n"))
        if match is None:
            out.append(line)
            continue
        blob = committed_bytes(match.group("path"))
        if blob is None:
            out.append(line)
            continue
        actual = hashlib.sha256(blob).hexdigest()
        if actual == match.group("sha"):
            out.append(line)
            continue
        stale.append(
            f"{spec_path.name}: {match.group('path')} pinned {match.group('sha')[:12]}, committed {actual[:12]}"
        )
        out.append(f"{match.group('indent')}{match.group('path')}: {actual}\n")
    if write and stale:
        rewritten = "".join(out).encode("utf-8")
        spec_path.write_bytes(rewritten if crlf else rewritten.replace(b"\r\n", b"\n"))
    return stale


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true", help="report stale pins and exit non-zero")
    group.add_argument("--write", action="store_true", help="rewrite stale pins from the committed bytes")
    parser.add_argument("--spec", action="append", help="limit to one active spec (repeatable)")
    args = parser.parse_args(argv)

    selected = tuple(args.spec) if args.spec else ACTIVE_SPECS
    unknown = sorted(set(selected) - set(ACTIVE_SPECS))
    if unknown:
        parser.error(f"not an active spec: {', '.join(unknown)}")

    stale: list[str] = []
    for name in selected:
        stale += refresh(SPEC_DIR / name, write=args.write)

    if not stale:
        print(f"all pins in {', '.join(selected)} match the committed bytes")
        return 0
    verb = "refreshed" if args.write else "stale"
    print(f"{len(stale)} {verb} pin(s):")
    for line in stale:
        print(f"  {line}")
    if args.write:
        print("\nReview the diff, then stamp the affected subject binding revisions to the commit that changed them.")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
