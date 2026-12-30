# Modelable 3.0 consumer checks — Scalable

Execution instructions and results for the Scalable workspace, the second entry
in the known-consumer inventory. Satisfies the
[consumer checks](modelable-3.0-roadmap.md#consumer-checks) that gate Q03's
release-acceptance gate, under
[architecture §14.5](../../architecture.md#145-wire-migration).

Observable's run is recorded in
[its own file](modelable-3.0-consumer-checks-observable.md); the procedure there
applies here unchanged, so this file records only what differs and the results.

## Status summary

| Step | Scalable |
|---|---|
| 1 · Capture baseline manifest | complete, both workspaces |
| 2 · Compare against the manifest | complete, clean under a 3.0 build |
| 2a · Preview inline `@wire` conversions | complete, 0 blocked, 0 needing review |
| 3 · Apply and verify against a 3.0 build | **rehearsed on a copy**, clean |
| 3 · Return against the consumer's own gate | **not run** — see [Not yet done](#not-yet-done) |

## What differs from Observable

- **Two workspaces, not one.** `examples/marketplace-models/` (8 `.mdl`, a
  `modelable.toml` selecting `temporal = "jiff"` for the rust target) and
  `models/runtime/` (1 `.mdl`, no configuration). Each has its own manifest.
- **One target**, rust. Every build script passes `--target rust`; nothing
  generates typescript or json-schema, so the json-schema property-name
  correction (T06a) that drifts for Observable does not apply here.
- **Was pinned to `modelable==2.2.0`**, two minor versions behind the 2.3
  migration diagnostics, so no baseline manifest existed and none could be
  captured: `migrate --prepare` requires 2.3.2. Bumped first, under the repo's
  own documented procedure (`ktjn/scalable#1437`).
- **Ledgers are shared across workspaces.** `models/registry-ids.lock` holds the
  runtime crate's id, so compiling only `examples/marketplace-models` against it
  now reports an orphaned id; the repo's documented verification command points
  at fresh `/tmp` ledgers for exactly that reason.

## Step 0 — The version bump

`2.2.0 → 2.3.2`, following that repository's `AGENTS.md` → "Routine Version
Bumps — Modelable": `pyproject.toml`, `build-support/modelable_binary.rs`
(`REQUIRED_MODELABLE_VERSION`), `.github/workflows/ci.yml` (the version
assertion) and `uv.lock`.

Verified unchanged output across the bump, compiling
`examples/marketplace-models --target rust` under both versions:

- 91 files, 0 added, 0 removed, **1 differing** — the artifact manifest, and
  within it only the compiler version string it reports about itself, twice.
  Every generated `.rs` file is byte-identical.
- Re-run against copies of the committed ledgers, both
  `models/registry-ids.lock` and `models/enum-numbers.lock` are **unchanged in
  content**.

## Steps 1 and 2 — Baseline and comparison

```bash
modelable migrate examples/marketplace-models --prepare --target rust
modelable migrate models/runtime --prepare --target rust
```

| workspace | `receipt_id` | sources | resolved semantics |
|---|---|---|---|
| `examples/marketplace-models` | `2a3d40aad5ac9814…` | 9 | 69 declarations |
| `models/runtime` | `d0d0cd697a54b70a…` | 1 | 10 declarations |

Both record `compiler_revision: 2.3.2`, `target_selections: ['rust']` and no
overlay fingerprint. `migrate --compare` under a local 3.0 build reports
`OK workspace matches its captured migration manifest` for **both** — no drift,
intentional or otherwise.

`--compare` does not exist in 2.3.2; it is an unreleased addition (M06a), so
step 2 necessarily runs against a local 3.0 build.

## Step 3 results

Rehearsed against a local `next` build carrying the full retirement (M07f), from
a copy of each workspace under a temporary directory. The consumer repository
was not written to.

| | `examples/marketplace-models` | `models/runtime` |
|---|---|---|
| revision | `93d7dce5` | `93d7dce5` |
| inline `@wire` annotations | 20 | 15 |
| rejected before migrating | 20 `MIGRATE` errors | 15 `MIGRATE` errors |
| `--preview` | 20 ready, 0 blocked, 0 needing review | 4 ready, 0 blocked |
| `--apply` | 20 conversions written | 4 conversions written |
| `validate` afterwards | `OK 8 files valid` | valid, 0 annotations left |

All 35 annotations are `@wire(json: ...)` field encodings plus two on `semantic`
declarations — the first real-consumer exercise of C27's declaration-scope
destination and M02d's conversion:

```mdl
semantic MoneyMinorUnits : i64

mapping MoneyMinorUnitsJson for MoneyMinorUnits @ 0 {
  json {
    using number
  }
}
```

Scalable carries none of the shapes that produced Observable's four defects: no
`json.fieldCase`, no clickhouse codecs, no storage-bound ClickHouse projections,
no declaration written without a version header.

## Not yet done

- **A return against Scalable's own gate.** `bash scripts/local-ci.sh` could not
  run from the machine this was rehearsed on: it requires `cargo-nextest` and a
  JDK (both absent), and `cargo build --workspace --locked` in WSL fails in the
  `libc`/`serde_core` build scripts with
  `could not exec the linker 'cc': Permission denied` — before any Scalable code
  or `modelable` is reached. Q03 release acceptance still requires that return.
- **The migration itself is not applied** to the consumer repository. Only the
  version bump was committed there; every migration figure above comes from a
  copy.
