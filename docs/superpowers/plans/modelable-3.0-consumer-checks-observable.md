# Modelable 3.0 consumer checks — Observable

Execution instructions for the Observable workspace, one of the two entries in
the known-consumer inventory. Satisfies the
[consumer checks](modelable-3.0-roadmap.md#consumer-checks) that gate M07,
Q03's release-acceptance gate and G0, under
[architecture §14.5](../../architecture.md#145-wire-migration).

Scalable needs the same run, recorded separately.

## Status summary

| Step | Command exists | Runnable now | Observable |
|---|---|---|---|
| 1 · Capture baseline manifest | `modelable migrate --prepare` | yes | complete |
| 2 · Compare against the manifest | `modelable migrate --compare` | yes | complete, clean |
| 3 · Apply and verify against a 3.0 build | `modelable migrate --apply` | no — needs a `next` build | not run |
| 2a · Preview inline `@wire` conversions | `modelable migrate --preview` | yes | not run |

Steps 1 and 2 are executable today and produce the evidence M07 requires. Step 3
is blocked only on the absent `next` branch; see [Blockers](#blockers).

Observable's result is recorded in that repository at
`docs/modelable-3.0-consumer-checks.md`, against revision `593784e9`:
11 `.mdl` files, targets `typescript`/`rust`/`json-schema`, no TOML overlay,
52 inline `@wire(...)` annotations, manifest `receipt_id 5d27c775…`,
comparison `clean: True`, and committed generated output byte-identical to
2.3.2 across all three targets. Scalable is outstanding.

## Prerequisites

- Modelable **2.3.2** or later (`pip install 'modelable==2.3.2'`). Earlier 2.3.x
  releases mis-handle this workspace — see [Why 2.3.2](#why-232).
- The workspace on a clean checkout, no uncommitted edits. Record the revision.
- `uv` available, for the step 2 invocation.

The roadmap says prepare "on 2.3.0". Use 2.3.2: it is the same 2.3 line, the
manifest records the exact `compiler_revision` either way, and 2.3.0/2.3.1
contain defects this workspace triggers.

## Step 1 — Capture the baseline manifest

Run once per workspace, before any 3.0 build is installed.

```bash
modelable validate .
modelable migrate . --prepare \
  --target rust --target typescript --target json-schema
```

Add every target the workspace actually emits; `--target` is repeatable and
required for `--prepare`. Restrict with `--domain` only if capturing the whole
workspace is impossible — a partial capture limits what step 2 can compare.

Writes `.modelable/migration/manifest.json` (`modelable.migration-manifest/v1`).
Read-only with respect to destinations and registry state.

Recorded keys:

```
artifact_fingerprints   compiler_revision      config_fingerprint
created_at              dependency_locks       format
overlay_fingerprint     protobuf_assignments   receipt_id
registry_identities     representation_names   resolved_semantics
source_fingerprint      sources                target_selections
workspace_root
```

`dependency_locks` covers `registry_ids`, `enum_numbers` and
`protobuf_numbers`. If a lock file changes after capture, step 2 refuses the
manifest as stale.

**Check which ledger was captured before accepting the manifest.** Paths are
recorded relative to the MDL workspace root and resolved as
`workspace_root / path`, so a canonical ledger kept above the workspace cannot
be referenced — `--registry-ids` does not change the recorded path. Confirm it
points at the ledger the build actually uses:

```bash
uv run python -c "
import json, pathlib
m = json.loads(pathlib.Path('.modelable/migration/manifest.json').read_text(encoding='utf-8'))
for name, entry in m['dependency_locks'].items():
    print(name, '->', (entry or {}).get('path'))
"
```

If it names an ignored or regenerated copy, the baseline is still correct while
that copy and the canonical one agree, but step 2's staleness check watches the
wrong file. Record the discrepancy; see [Known limitations](#known-limitations).

**Commit the manifest.** It is the only admissible baseline; a lost manifest
means re-preparing on 2.3.2 before step 2 can run.

**`--prepare` cannot read a tree the installed compiler rejects.** It loads and
validates the workspace like any other command, so a validation-tightening
upgrade makes the pre-upgrade tree uncapturable: `--prepare` exits non-zero with
the same error `validate` reports. Verified directly against a workspace whose
`@wire(rust.type: "u64")` on an unsized `int` is legal on 2.2.0 and rejected by
C09 today. Two consequences:

- Capture the baseline **while the old compiler is still installed**. There is
  no way to reconstruct it afterwards from the same source tree.
- Tooling that compares two git revisions with one compiler breaks across such
  an upgrade: the base tree no longer loads. To compare across a compiler
  upgrade, run each revision under the compiler it was written for and compare
  the generated artifacts, rather than loading both revisions under the new
  compiler.

Expect `MIGRATE` warnings for each inline `@wire(...)`, each inline
`generate {}` block and each `reserved protobuf {}` block. They are
non-blocking and expected — from 2.3.1 a repeated message prints once with its
remaining locations and a count. Record the count; it is the size of the step 3
work.

### Record for step 1

| Field | Source |
|---|---|
| Workspace revision | `git rev-parse HEAD` on a clean tree |
| Modelable version | `modelable --version` |
| `compiler_revision` | from the manifest |
| `receipt_id` | from the manifest |
| Targets captured | `target_selections` |
| `@wire` / `generate` / `reserved` counts | `modelable validate .` output |
| Commands and full output | verbatim |

## Step 2 — Compare the workspace against its manifest

Detects drift between the captured baseline and current state. Not exposed on
the CLI; call the library directly:

```bash
uv run python -c "
from pathlib import Path
from modelable.refactor.compare_migration_manifest import compare_against_manifest
r = compare_against_manifest(Path('.'))
print('clean:', r.clean)
print('drifted:', r.drifted_fields)
"
```

Compares `resolved_semantics`, `artifact_fingerprints`, `registry_identities`
and `protobuf_assignments`, rebuilding each fresh from the current workspace.

Outcomes:

- `clean: True`, `drifted: ()` — baseline matches. Record and proceed.
- `drifted: ('resolved_semantics', 'artifact_fingerprints', ...)` — the named
  fields differ. Record each intentional difference with the exact comparison,
  the reviewer and the decision. **Block writes on unresolved differences.** No
  blanket bypass.
- `MissingMigrationManifestError` — step 1 was not run here.
- `IncompleteMigrationManifestError` — manifest predates a required key;
  re-prepare.
- `StaleMigrationManifestError` — a referenced dependency lock changed since
  capture; re-prepare on 2.3.2.

Re-run after any change to workspace source, configuration, lock files or the
candidate build. Reopen affected entries rather than reusing an earlier pass.

## Step 3 — Apply and verify against a local 3.0 build

**Still blocked, on the `next` branch only.** The conversion and apply commands
now exist; what is missing is a pinned local 3.0 build to verify against.

When unblocked the step is: apply the migration, run Observable's own build and
tests against a pinned local 3.0 build, and record Q01 recovery and Q02
compatibility results per entry. On failed qualification, stop promotion,
preserve the failed revision and its evidence, and keep the last stable
artifacts available.

The apply itself is runnable today against 2.3.x to size the work and surface
blocked entries:

```bash
modelable migrate . --preview
modelable migrate . --apply --accept <key> [--accept <key> ...]
```

Review each printed diff before passing its key. `--apply` writes nothing until
every discovered entry is both ready and accepted.

## Blockers

Ordered by what they block.

1. **`modelable migrate --apply` now exists** (M06a). Per-difference
   review/acceptance is bound to each entry's exact comparison by an
   acceptance key printed by `--preview`; any drift invalidates it. Nothing is
   written unless every discovered entry is ready and accepted, and any
   mid-batch failure restores every written file's original bytes. There is no
   `--force`.

   `--split-mappings` still refuses: D7 prescribes `<domain>.mappings.mdl`, but
   a `mapping` is a domain body item and the compiler rejects a domain declared
   in two files, so splitting needs a prerequisite that does not exist yet. Use
   the default placement, immediately after each declaration.

2. **Inline `@wire(json: ...)` → `mapping` conversion now exists, partially.**
   `--preview` discovers every declaration carrying an inline `json` wire hint
   (M02a) and previews each conversion, so `0 ready, 0 blocked` is no longer a
   blind spot. A field's `@wire(json: "<encoding>")` and `@wire(json.case: ...)`
   convert and are verified semantically inert with every wire-bearing target's
   representation preserved.

   A declaration-level `@wire(json.fieldCase: ...)` also converts now
   (T06a/T07a/T08a), expanding to one explicit per-field `as`.

   Still blocked: any annotation that also carries a non-`json` target
   (`rust.type`, `clickhouse`, `protobuf`) is refused, since those have no
   mapping representation vocabulary yet. Observable's `rust.type` overrides
   fall here.

   Count Observable's annotations by form before estimating step 3: run
   `modelable migrate . --preview` and record the ready/blocked split with each
   blocked reason.
   The `document` primitive type this was previously said to depend on now
   exists (C16), and the `as`/`using` conversion turned out not to need it.

3. **No `next` branch.** The release sequence requires 3.0 work on `next` with
   no public prereleases. It does not exist yet, so no pinned local 3.0 build
   can be produced for step 3. **This is now the one blocker left on step 3.**

4. **Manifest comparison now has a CLI surface**: `modelable migrate --compare`
   (M06a). The Python invocation above still works and remains useful for
   reading `drifted_fields` programmatically.

Steps 1 and 2 are unaffected by all four. Run them now; they are the evidence
M07 is waiting on.

## Known limitations

Found while running these steps against Observable at `593784e9`. None block
steps 1-2; all three need recording with the result.

1. **A dependency lock outside the MDL workspace cannot be represented.**
   `dependency_locks[].path` is resolved as `workspace_root / path`
   (`compare_migration_manifest.py:89,116`). Observable keeps its canonical,
   committed `registry-ids.lock` at the repository root while the `models/`
   copies are ignored and regenerated, so the manifest records the ignored copy
   and `--registry-ids` does not override it. Harmless while the two agree —
   both are `{}` — but allocating any registry id invalidates such a baseline
   silently.

2. **A workspace can have no committed allocation evidence.** Observable has no
   canonical `enum-numbers.lock`; only the ignored `models/` copy exists. Enum
   numbers are compatibility-critical and the roadmap asks for allocation
   evidence, so there is nothing admissible to commit.

3. **Step 2 has no CLI surface.** `compare_against_manifest` is reachable only
   from Python, as in the invocation above.

4. **The manifest may be gitignored.** Observable ignores `.modelable/` and
   `models/.modelable/` separately, so committing the baseline needed
   `git add -f`. Once tracked the file behaves normally. Whether to carve a
   permanent exception for `.modelable/migration/` is the consumer's decision.

## Why 2.3.2

Defects this workspace triggers, found during its own 2.3.0 run:

- **2.3.0** — a `constraint` on any declaration refused emission to every
  language target, making C09's prescribed remedy unusable. `modelable validate`
  aborted with `UnicodeEncodeError` on a cp1252 console when a diagnostic landed
  on line 100 or 1234 with a relative path. A field-level `@wire(json: ...)`
  dropped its declaration's `@wire(json.fieldCase: ...)`, emitting a camelCase
  `#[serde(rename = ...)]` against a `snake_case` declaration.
- **2.3.1** — fixed the crash, the serde rename and the per-workspace blast
  radius of the capability gate; the constraint deadlock remained.
- **2.3.2** — a target that cannot represent constraints drops them and reports
  `EMIT008` instead of refusing the model.

Regenerating Rust on 2.3.1 or later changes the wire name of any field with its
own `json` hint under a declaration-level `json.fieldCase`. Diff generated
output against the pre-upgrade bytes before accepting the upgrade, and record
the difference as intentional.

## Evidence to return

Per the roadmap, every inventory entry needs a verified result before M07.
Return for Observable:

- Step 1 table above, with commands and verbatim output.
- The committed `.modelable/migration/manifest.json`.
- Step 2 result: `clean`/`drifted_fields`, plus a per-difference record with
  reviewer and decision for anything not clean.
- Generated-output diff across the 2.3.x upgrade, with intentional differences
  marked.
- Step 3: explicitly "not run", citing blocker 3 (no `next` branch). Include the
  `--preview` ready/blocked split, since that is now obtainable on 2.3.x.

Record results against
[`modelable-3.0-roadmap.md`](modelable-3.0-roadmap.md#consumer-checks); the
inventory's results are currently marked pending.
