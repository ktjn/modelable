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
| 3 · Return against the consumer's own gate | Rust build **complete**, repeated against the 3.0.0 candidate; full gate needs Linux — see [step 3](#step-3--return-against-scalables-own-build) |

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

## Step 3 — return against Scalable's own build

Run on 2026-12-30 natively on Windows, against a `git worktree` of `ff6f3cd6`
with the migration applied (20 + 4 = 24 conversions) and `MODELABLE_BIN` pointed
at a `next` build (`b32d9d87`, M04b). The earlier WSL blocker was a missing C
toolchain in WSL, not a repository problem: `cc` is absent there. Native Windows
has `cargo`, `rustc`, `cargo-nextest` and a JDK, so the Rust half runs.

| Command | Result |
|---|---|
| `cargo build -p scalable-model` | passes |
| `cargo build -p marketplace-{accounts,ordering,catalog-inventory,ledger,foundation}` | passes |
| `cargo nextest run` on those six crates | 3 tests, all pass |
| `cargo build --workspace --locked` | **passes**, whole workspace |
| `cargo nextest run --workspace --locked` | **test compile fails, platform-only** |

The workspace test compile fails in `crates/scalable-node`'s own test code, on
`std::fs::Permissions::from_mode(0o755)` — a Unix-only API, unavailable on
Windows. It is reached before any generated model code and is independent of the
migration.

Still outstanding: `bash scripts/local-ci.sh` in full. `cargo fmt`/`clippy`, the
dlopen module-artifact steps, the recorded-history checker and the TLC step are
Linux-shaped, so the complete gate needs a Linux host. What a Linux run must
still confirm, beyond the above: clippy warnings, module loading, histories.

## Repeated against the 3.0.0 candidate

Q03 requires the return against the release candidate, not a `next` build. Run
on 2027-01-01 against the wheel `run_release_preflight.py` produced at
`ac2c7f69` (`modelable, version 3.0.0`), installed into a clean venv, on a fresh
worktree of `ff6f3cd6`.

Identical figures: 20 + 4 = 24 conversions, `cargo build --workspace --locked`
passes, and `cargo nextest run` over the six model-consuming crates passes its
3 tests. The migration commit must also carry the pin, so the worktree bumps
`REQUIRED_MODELABLE_VERSION` and `pyproject.toml` to 3.0.0 as that commit will.

**The version-skew hazard below is closed by the bump**, verified rather than
assumed: with the pin at 3.0.0, pointing `MODELABLE_BIN` at 2.3.2 now fails the
build outright —

```
assertion `left == right` failed: Modelable 3.0.0 is required, found 2.3.2
```

— instead of silently string-encoding 64-bit integers. That is the whole reason
the version bump had to precede the consumer migration.

## A version-skew hazard this exposed

`modelable` 2.3.2 **silently generates different JSON encoding from a migrated
workspace**, and nothing in Scalable's build can detect it:

| Source | Build | `capacity: u64`, `*Millis: i64` in JSON |
|---|---|---|
| pre-migration `@wire(json: "number")` | 2.3.2 | number — what the consumer builds against today |
| post-migration `mapping … json { … using number }` | 2.3.2 | **string** |
| post-migration | `next` | number — correct |

2.3.2 parses the `mapping` declaration but its rust emitter does not read the
`json` representation from it, so the 64-bit default (string, for JavaScript
safe-integer range) applies instead. Verified three ways: stripping the mappings
from the migrated file gives 2.3.2 the same string output, and adding an
explicit `[mappings]` selection does not change it either, so this is neither a
selection problem nor a migration defect — the wiring is `next`-only.

`build-support/modelable_binary.rs` asserts `REQUIRED_MODELABLE_VERSION`, but
**the `next` build also reports `2.3.2`**, so the assertion cannot tell the two
apart. Consequences for the release sequence:

- The migration must not be committed to Scalable before a `modelable` whose
  reported version differs from `2.3.2` exists — that is, not before 3.0.0 is
  released and the pin is bumped in the same commit.
- Any rehearsal on a copy must set `MODELABLE_BIN` explicitly, as this one did.

## The complete gate, returned

Run on 2027-01-01 in WSL against `chore/modelable-3.1`, onboarding the repository
to 3.1.0: **exit 0, zero failure markers across 5,952 log lines.** 3339 tests
passed and 35 skipped, plus clippy in both feature configurations with
`-D warnings`, the recorded-history checker, doctests, module and spike crates,
TLC evidence, the release build, `cargo deny` (advisories, bans, licenses,
sources), `cargo machete`, `cargo vet` (290 audited), the ADR-029 unsafe
allowlist, the ADR-056 layering check and the tooling self-tests.

The blocker recorded above was diagnosed wrongly: WSL had **no C toolchain at
all** -- no `gcc`, no `build-essential` -- which is the actual cause of
`could not exec the linker 'cc'`, not a `/mnt/c` permission problem. Two further
conditions, both pre-existing:

- About 23,000 files under `target/` are root-owned from an earlier root-run
  build, and `/mnt/c` is mounted without the `metadata` option, so `chown`
  cannot fix them and a normal-user build cannot write there.
- Six stale root-owned `target-v*`/`target-rival`/`target-runaway` directories
  under the spike and module crates blocked the module-artifact step; all are
  gitignored build output and were removed.

The gate therefore ran from a clean 48 MB clone of the branch into WSL's own
filesystem, which also avoids 9p's I/O penalty. Nothing in the working tree was
modified.

`cargo-machete 0.9.2` matches that repository's pin; `cargo-deny 0.22.3` and
`cargo-vet 0.10.5` are newer than its pinned 0.20.2 and 0.10.2, so the run is
not strictly the pinned tool configuration -- a newer `cargo-deny` carries a
newer advisory database. Both passed.

## Applied to the consumer repository

`ktjn/scalable#1448` bumps the pin to 3.1.0 and applies the migration in one
commit -- 22 conversions in `examples/marketplace-models` and 4 in
`models/runtime`. The pairing is deliberate, per the version-skew hazard above:
splitting them would leave a commit where the build succeeds and the wire format
is wrong.
