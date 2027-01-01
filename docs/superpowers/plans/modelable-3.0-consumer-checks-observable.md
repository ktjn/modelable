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
| 2 · Compare against the manifest | `modelable migrate --compare` | yes | complete and clean on 2.3.2; drifts under 3.0 (see [step 3](#step-3-results)) |
| 2a · Preview inline `@wire` conversions | `modelable migrate --preview` | yes | complete, 0 blocked |
| 3 · Apply and verify against a 3.0 build | `modelable migrate --apply` | yes | **rehearsed on a copy**, clean |
| 3 · Return against the consumer's own gate | `cargo`, `check-generated-drift.sh`, `npm` | yes | **complete** — Rust half against the 3.0.0 candidate, frontend half at `9a42feee` |

Every step has now been executed at least once against a copy of the real
workspace, including a return against Observable's own Rust build and tests —
see [step 3 results](#step-3-results). The frontend half is returned too, so
nothing in this entry is outstanding. Scalable's run is recorded in
[its own file](modelable-3.0-consumer-checks-scalable.md).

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

**No longer blocked.** It has been run against a `next` build and again against
the 3.0.0 candidate wheel; see [step 3 results](#step-3-results). What it
requires: apply the migration, run Observable's own build and tests against the
candidate, and record Q01 recovery and Q02 compatibility results per entry. On
failed qualification, stop promotion, preserve the failed revision and its
evidence, and keep the last stable artifacts available.

Point `MODELABLE_BIN` at the candidate explicitly rather than relying on
`models/pyproject.toml` — the scripts resolve `uv run --project models
modelable`, which is the pinned 2.3.2 until that pin moves with the migration
commit.

The apply itself is runnable against 2.3.x to size the work and surface blocked
entries:

```bash
modelable migrate . --preview
modelable migrate . --apply --accept <key> [--accept <key> ...]
```

Review each printed diff before passing its key. `--apply` writes nothing until
every discovered entry is both ready and accepted.

## Step 3 results

Rehearsed against a local `next` build carrying the full retirement (M07f), from
a copy of each workspace under a temporary directory. Neither consumer
repository was written to.

| | Observable |
|---|---|
| revision | `79421003` |
| workspace | `models/` (11 `.mdl`) |
| inline `@wire` annotations | 52 |
| rejected before migrating | 52 `MIGRATE` errors |
| `--preview` | 29 ready, 0 blocked, 0 needing review |
| `--apply` | 29 conversions written |
| `validate` afterwards | `OK 11 files valid` |

### Four defects this found

None was reachable from the in-repo samples, which carry none of these shapes.
Each was fixed before M07f shipped:

1. The clickhouse-rs codec was dropped when converting
   `@wire(clickhouse: "string")` on a `map<string, json>` field, silently
   changing three of Observable's storage-bound projections from `String` to
   `HashMap<String, serde_json::Value>` against an unchanged ClickHouse
   `String` column (C29).
2. An annotation on a declaration written without a version header was never
   discovered — six of Observable's, reported by nothing (M02f).
3. An annotation whose options already match the 3.0 default was refused rather
   than removed — four of Observable's (M02f).
4. `migrate --preview` aborted with `UnicodeEncodeError` when its output was
   redirected on Windows and the source contained a non-cp1252 character, which
   is exactly how preview evidence gets captured.

### The one intentional difference, recorded

Observable's `migrate --compare` reports drift in `resolved_semantics` and
`artifact_fingerprints` under a 3.0 build. Attributing each generated file to
its cause — 2.3.2's own build of the pristine workspace, a 3.0 build of the same
source, and a 3.0 build of the migrated source:

| target | changed by the 2.3.2 → 3.0 compiler | changed by the migration |
|---|---|---|
| rust | 0 | 0 |
| typescript | 0 | 0 |
| json-schema | 22 files | 0 |

**The migration is byte-faithful on every target.** The json-schema change is
T06a (`#986`), which fixed a cross-target inconsistency: 2.3.2's json-schema
ignored a declaration-level `@wire(json.fieldCase: "snake_case")` that
typescript, csharp and rust all honoured. For `admin.Member@1`, 2.3.2 emitted

```
typescript   user_id, joined_at
json-schema  userId,  joinedAt
```

from one declaration — a JSON Schema contradicting the TypeScript types
generated beside it, for 22 of Observable's declarations. The 3.0 output is the
corrected one. Recorded here as an intentional difference against that exact
comparison, per the roadmap's consumer-check step 2; the consumer's own return
should confirm no runtime consumer depended on the camelCase spelling the
schema previously published.

### Return against Observable's own build and tests

Run on 2026-12-30 natively on Windows, against a `git worktree` of `79421003`
with the migration applied (30 conversions) and `MODELABLE_BIN` pointed at a
`next` build (`b32d9d87`, M04b). `scripts/check-generated-drift.sh` and
`scripts/regenerate-models.sh` were invoked through `MODELABLE_BIN` instead of
their `uv run --project models modelable` line, which would have resolved 2.3.2.

| Command | Result |
|---|---|
| `check-generated-drift.sh` | 10 files drift: 6 rust, 4 json-schema, **0 typescript** |
| `regenerate-models.sh` | rewrites exactly those 10, nothing else |
| `cargo build -p observable-storage-contracts` | passes |
| `cargo test -p observable-storage-contracts` | passes |
| `cargo build --workspace --locked` | **passes**, whole workspace |
| `cargo test --workspace --locked --no-fail-fast` | 4 model-coupled failures, below; 6 pre-existing; 1 flake |

All six rust drifts are the embedded `SCHEMA_CONTENT_SIGNATURE` and nothing
else — 6 changed lines each, 0 outside the signature bytes. Struct fields, serde
attributes and clickhouse codecs are untouched.

The four json-schema drifts are the whole committed set under
`contracts/schemas/`, all of them the snake_case correction. The "22 files"
above counts affected declarations in a full compile; Observable commits only
four schemas, and each is affected.

### Repeated against the 3.0.0 candidate

Q03 requires the return against the release candidate, not a `next` build. Run
on 2027-01-01 against the wheel `run_release_preflight.py` produced at
`ac2c7f69` (`modelable, version 3.0.0`), installed into a clean venv, on a fresh
worktree of `79421003`.

Every figure is identical: 30 conversions, the same 10 drifted files, 6 rust
drifts still signature-only (0 non-signature changed lines), the 4 json-schema
drifts still the snake_case correction, regeneration touching exactly those 10,
`cargo build --workspace --locked` passing, and the 4 contract-schema tests
passing once the camelize workaround below is dropped.

### The camelCase question, answered by the consumer's own code

The open question above — whether any runtime consumer depended on the camelCase
property names 2.3.2 published — is answered in Observable's repository, and the
answer is no. `libs/domain/src/contract_schema_test.rs` carries a workaround with
this header:

> Field names are converted to camelCase before validation because the
> json-schema emitter does not honor `@wire(json.fieldCase: "snake_case")` …
> declare camelCase property names; our real wire JSON is snake_case.

So Observable's real wire JSON was already snake_case, the published schema
contradicted it, and the consumer compensated in its test rather than in its
runtime. Confirmed by the generated TypeScript, which declares `tenant_id` where
the committed schema declared `tenantId`.

The consequence is a **required consumer follow-up, not a modelable defect**:
those four tests fail after migration because they camelize instances to match a
schema that is now correctly snake_case. Dropping the four
`camelize_top_level(&value)` calls makes all four pass against the 3.0 schemas,
verified in the worktree. That is the only source change the migration requires
of Observable.

### Pre-existing failures, not attributable here

`cargo test --workspace` fails 7 integration targets on the migrated worktree
and **6 on pristine `79421003`**, verified by restoring the worktree and
re-running the whole suite. Attribution of the difference:

- The 6 common to both (`admin-service postgres_tenants_integration`,
  `auth-service`/`catalog-service`/`health-service` `tenant_purge_integration`,
  `catalog-service catalog_asset_sync_integration`, `query-api it`) are
  pre-existing. `health-service`'s `every_tenant_table_is_purged_or_retained`
  asserts a tenant-table list missing four tables that exist in the schema
  (`dependency_contribution_rules`, `evidence_qualifications`,
  `segment_assessments`, `shared_infrastructure_health`) — a purge-coverage gap
  in that repository, reached without any generated model code.
- The seventh, `admin-service shared_views_integration`, is a **flake**: run on
  its own it passes on both the pristine and the migrated worktree, and its test
  binary hashes identically across the migration, so it does not link any
  regenerated file. These targets are container-backed and run in parallel.

### The frontend half, returned

Run on 2027-01-01 against Observable's `main` at `9a42feee`, which carries both
the 3.0 migration and the workspace-scope collapse. The earlier runs skipped it
only because a fresh `git worktree` has no `node_modules`; the repository itself
has them, so `scripts/local-ci.sh`'s `lane_frontend` steps run directly.

| step | result |
|---|---|
| `npm run typecheck` (`tsc --noEmit`) | pass |
| `npm run lint` | pass — 407 files, 33 warnings, 0 errors |
| `npm run build` | pass |
| `npm run test -- --run` | **144 files, 1285 passed**, 11 skipped |

Nothing was wrong with it; it was unverified, which is not the same thing. The
argument recorded earlier -- generated TypeScript does not drift, so no
generated input to the frontend changed -- held, but it is now a return rather
than an argument.

**Both consumers' gates are therefore complete**, closing the two environmental
gaps the 3.0.0 release acceptance deferred. Scalable's full `local-ci.sh` passed
in WSL, recorded in [its own file](modelable-3.0-consumer-checks-scalable.md).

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

3. **`next` exists and step 3 has been rehearsed.** Both workspaces were
   migrated against a local build of `next` from a copy; see
   [Step 3 results](#step-3-results). Nothing was written to either consumer
   repository.

4. **Manifest comparison now has a CLI surface**: `modelable migrate --compare`
   (M06a). The Python invocation above still works and remains useful for
   reading `drifted_fields` programmatically.

Steps 1 and 2 are unaffected by all four.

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
