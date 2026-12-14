# Modelable v2.0.0 (`9a36c4a3`) — Adversarial Re-Review Against Original Review (`70ea1f1f`)

- **Baseline Review:** `70ea1f1f` (`modelable v1.16.0`, [review-report.md](review-report.md), [findings-ledger.md](findings-ledger.md))
- **Re-Reviewed Commit:** `9a36c4a3` (`modelable v2.0.0`, post-PRs `#935`, `#936`, `#937`)
- **Evaluation Harness:** Isolated scratch workspace re-running original scripts (`01b`, `02`, `03`, `04`, `05`, `06`, `07`, `07b`) against untouched `main` (`9a36c4a3`) paired with static & empirical code audits across `F-001`–`F-024`.

---

## 1. Executive Re-Assessment

- **Gap Coverage Verdict:** **Not all gaps are closed.** Across the 24 original findings (`F-001`–`F-024`):
  - **1 Closed:** `F-004` (embedded LLM/AI stack and `workspace.mdl` `ai` block removed; pre-decompression zip size/ratio caps added).
  - **22 Partially Closed:** Substantive progress in path confinement, blocking governance, C#/Go/Python/TS/Avro/SQL emitters, directional compatibility, hash-based registry IDs, single-version SemVer backtracking, LALR parsing, and Plan IR normalization speed (`73.73s` -> `0.252s`), alongside remaining bypasses and regressions documented below.
  - **1 Still Open:** `F-015` (target admission fragmentation still rejects `workspace/full` on **18/20** targets and `enum projection` on **12/20** targets via `EMIT007`).
- **Enterprise Adoption Verdict at `9a36c4a3`:** Improved from outright rejection at `v1.16.0`, yet **still not ready for unguarded multi-team enterprise rollout** until remaining P0 security/governance/schema/solver defects (`F-001`, `F-002`, `F-003`, `F-005`, `F-007`, `F-016`, `F-017`) and P1 evolution/LSP scalability defects (`F-010`, `F-011`, `F-012`, `F-013`, `F-014`, `F-020`) are resolved.

---

## 2. Finding-by-Finding Status & Remaining Gaps (`F-001`–`F-024`)

| ID | Orig. Sev. | Status at `9a36c4a3` | Verified Improvements | Remaining Gaps / Regressions |
|---|---|---|---|---|
| **F-001** | Critical | **Partially Closed** | `LocalSourceAdapter` confines `registry` paths ([sources.py](../../cli/src/modelable/registry/sources.py)); `_VALID_DOMAIN_NAME_RE` rejects `../` domains ([semantic.py](../../cli/src/modelable/validation/semantic.py)) | Symlinks escape `discover_mdl_files` ([workspace.py](../../cli/src/modelable/compiler/workspace.py)); `registry "."` loads mirror root; `_write_artifact` / direct `emit_*` / `emit_plan_target` lack `out_dir` confinement; `validate_plan` allows `/` & `..` in `domain`/`projection`. |
| **F-002** | Critical | **Partially Closed** | Out-of-workspace journal entries rejected ([file_transaction.py](../../cli/src/modelable/operations/file_transaction.py)) and modeled in [CompilationProtocol.tla](../../docs/superpowers/specs/system-spec/evidence/formal/CompilationProtocol.tla) | CWD-relative `.modelable/plans` included in `confined_roots`; pre-seeded journal can unlink/overwrite arbitrary files **inside** `workspace_root` (no `.modelable-tmp-`/`.modelable-backup-` validation); journal symlink unchecked. |
| **F-003** | Critical | **Partially Closed** | `binding.table` validated against `_SAFE_SQL_TABLE_RE`; original Rust `@wire` payload blocked | TS JSDoc `*/` breakout in `description`/`owner`/`contact`/`where` injects executable TS ([typescript.py](../../cli/src/modelable/emitters/typescript.py)); greedy `<.*>` in `_is_safe_rust_wire_type` permits `"Option<u8> #[allow(unused)] <u8>"` and `rust.py` lacks defense-in-depth; unvalidated `@wire(postgres.type)` in [sql.py](../../cli/src/modelable/emitters/sql.py) & [sql_plan.py](../../cli/src/modelable/emitters/sql_plan.py). |
| **F-004** | High | **Closed** | Embedded `llm/*`, `web/src/ai/*`, `vscode/src/conversation/*`, and `workspace.mdl ai` removed; zip entry/size/ratio caps added ([package_artifact.py](../../cli/src/modelable/package_artifact.py)) | Minor hardening: cumulative actual decompressed bytes across spoofed headers and verify-to-unpack TOCTOU; dead `CompilationPolicy.conversation()` helper remains. |
| **F-005** | Critical | **Partially Closed** | Blocking `GOV` errors; recursive `Hop1->Hop2->Hop3` taint; `where` PII check; `grant.principal` check; fail-closed `auto projections { reply, event }` | Self-granted `redact` in `pv.access` silences `where` check ([checker.py](../../cli/src/modelable/governance/checker.py)); `join ... on` & `group by` unchecked; nested `object` PII leaks through `auto projections` & projections ([planner.py](../../cli/src/modelable/planner/planner.py)); [json_schema_plan.py](../../cli/src/modelable/emitters/json_schema_plan.py) & [openapi_plan.py](../../cli/src/modelable/emitters/openapi_plan.py) drop propagated `pii`/`classification`; `sign_por_record()` ([por.py](../../cli/src/modelable/governance/por.py)) has zero callers. |
| **F-006** | Critical | **Partially Closed** | Default string JSON wire for `i64`/`u64`/`i128`/`u128`/`decimal` across TS, C#, Go, Python, Rust, JSON Schema; C# `[JsonPropertyName]`; Go `null` preservation on non-optional `T?`; Python `to_json_dict`/`from_json_dict` | [wire-format-contract.md](../../docs/wire-format-contract.md) states `int` defaults to JSON string, yet emitters emit integer/number; Java ([java.py](../../cli/src/modelable/emitters/java.py)) lacks Jackson annotations (`class_` serializes as `"class_"`); semantic wrappers over `i64`/`decimal` lose string wire in C#/Go/Rust/TS-plan; `duration`/`binary`/`i128`/3-state `field?: T?` diverge across languages. |
| **F-007** | Critical | **Partially Closed** | Model `RefType` bundled into `$defs`; decimal regex rejects overflow; Avro deduplicates `ModelableDuration` & orders `["int","null"]` default | Projection `ref<>` (`SkuReply`) still fails `Draft202012Validator` (`PointerToNowhere`); `json_schema_plan.py:107` marks all projection fields `required` even when optional; non-enum semantic types emit `{"type": "object"}`; string `i64` pattern `^-?\d+$` unbounded; Avro `"null"` default + enum-projection loss; no `fastavro` test oracle. |
| **F-008** | High | **Partially Closed** | `tsc`, `dotnet`, `javac`, `py_compile`, `go build`, `cargo check --offline`, and `protoc` pass on valid probes & `keyword-edge`; Protobuf enum collision fails pre-emit | Protobuf middle-field delete with `reserved` still broken by positional numbering ([protobuf.py](../../cli/src/modelable/emitters/protobuf.py)); Rust `Option<SrcEnum>.into()` fails `cargo check` ([rust.py](../../cli/src/modelable/emitters/rust.py)); TS hyphenated props unquoted; Java `Object` method names (`toString`, `hashCode`) & keyword package segments unescaped; Python `self` field crashes `@dataclass`. |
| **F-009** | High | **Partially Closed** | Postgres `ref<>` resolves target PK `UUID` type; ClickHouse emits `ORDER BY (movement_id)` | Cross-domain migration plan still errors ([transforms.py](../../cli/src/modelable/commands/transforms.py)); DDL remains `CREATE TABLE IF NOT EXISTS` only; `sql_plan.py:128` ignores `nullable` (emits `NOT NULL` for `field: string?`); zero live Postgres/ClickHouse container tests. |
| **F-010** | Critical | **Partially Closed** | Tightened constraints, default edits, common-field reorder, projection remap/expr, API request required field, and `diff` `ref<>` breaking bump detected | Middle optional insert silently shifts Protobuf wire tags ([diff.py](../../cli/src/modelable/compat/diff.py)); `validate` skips `_check_ref_target_compatibility`; projection source model swap with matching alias/fields (`Order -> Invoice`) passes as `compatible`; projection field constraints unchecked; constraint loosening passes `forward` compat. |
| **F-011** | High | **Partially Closed** | `fwd_check`/`full_check` argument swap fixed ([validate_compat.py](../../cli/src/modelable/commands/validate_compat.py)); lossless widenings & `@pii` removal pass in `diff`/`validate` | Required+default & inline enum adds still `breaking`; `diff` vs `validate` mismatch on semantic enum add (`9b`/`9c`: `diff=compatible`, `validate_rc=1`); target `validate-compat` still rejects `i32->i64` & optional `json-schema`/`openapi` fields; `array<ref<T@1>> -> array<ref<T@2>>` falsely breaks. |
| **F-012** | High | **Partially Closed** | `find_dependents` traverses transitively with cycle guard ([resolver.py](../../cli/src/modelable/registry/resolver.py)); `analyze_impact` detects field/governance/presence diffs | Asymmetric diamond in `_trace_transitive_source_fields` (`visited` skips expanded `wanted` sets) drops breaking field dependencies; downstream `api` & `ref<>` models omitted; non-field breaks (`field_order_changed`, `identity_order_changed`) downgraded to `affected`. |
| **F-013** | Critical | **Partially Closed** | `nullable: string` parses `nullable=False`; `Foo @ 1` parses `version=1` + rejects missing change kind; `Bin16`/`Bin32`/`StrF` hashes distinct | Top-level `projection` still warning-only (`validate` exits `0`); `entity NoVer (additive)` and `@ 0` still parse with `version=0` & 0 errors; signatures omit `uuid(7)`, `ref` version, `default`, `@wire`, `where`, `left join` ([render.py](../../cli/src/modelable/compiler/render.py)). |
| **F-014** | High | **Partially Closed** | CEL URL `"https://..."` parses cleanly ([cel.py](../../cli/src/modelable/expressions/cel.py)); hyphenated domains/fields pass validation | Hyphenated model/projection names (`entity my-order`) still crash `load_workspace` with unhandled `ValueError` ([identity.py](../../cli/src/modelable/identity.py)); CEL tokenizer silently drops unrecognized chars (`@#;`). |
| **F-015** | High | **Still Open** | `fhir-profile` removed (`21 -> 20` targets) | **18/20** targets still reject `workspace/full` (`constraints`: 18/20 reject; `unions`: 17/20 reject; `composite-keys`: 11/20 reject incl. all 6 languages); **12/20** still reject `enum projection` (`EMIT007`). Zero planner lowering passes added. |
| **F-016** | High | **Partially Closed** | Hash-based deterministic IDs ([ids.py](../../cli/src/modelable/registry/ids.py), [enum_numbers.py](../../cli/src/modelable/registry/enum_numbers.py)) & `.modelable/.gitignore` avoid Git lock conflicts on new workspaces | CWD-relative cache resolution in [compile.py](../../cli/src/modelable/commands/compile.py) pollutes caller CWD `.modelable/registry-ids.lock` & breaks subsequent compiles (`orphaned id(s)`); `--registry ./registry.db` writes `*\n` to `./.gitignore`; gitignoring `.modelable/` drops enum reservations across CI checkouts. |
| **F-017** | High | **Partially Closed** | Single-version diamond, `^0.y.z`, prerelease preference, and comma-whitespace fixed in [package_manifest.py](../../cli/src/modelable/package_manifest.py) | Unsound `nogoods` memoization (missing `selected_map`) causes false-UNSAT on valid graphs; missing dep aborts backtracking; `+build` crashes `_version_key`; `^1.0.0` wrongly matches `1.1.0-alpha.1`; `>=1.0.0-alpha, <1.0.0` falsely rejected. |
| **F-018** | High | **Partially Closed** | Open ranges clamp before `@breaking`; `load_workspace` reports `SEM` cycle error; `registry/oci.py` removed | `build_plan_documents` & `check_projection_version_compatibility` still raise `RecursionError` on cyclic workspaces ([projection_fields.py](../../cli/src/modelable/compat/projection_fields.py), [plans.py](../../cli/src/modelable/planner/plans.py)); clamping emits no warning; dead `oci://` code remains. |
| **F-019** | Critical | **Partially Closed** | `index_workspace_facets` hoisted once (`plans.py:508`); `workspace/full` dropped from `73.73s` (5 plans) to **`0.40s` (5 plans) / `0.252s` (all 361 plans)** | [browser/api.py](../../cli/src/modelable/browser/api.py) `_with_browser_graph_facets` still calls `facets_for_subject` in a loop when facets exist; `_projected_facets` re-parses dependencies per field. |
| **F-020** | High | **Partially Closed** | LALR parser (`37.54s -> 1.29s` at 10k), `_domain_map_cache`, per-file parse cache; `large` passes validation in `4.50s` | Real LSP `lsp_single_edit_sync_s` on `07b` is still `177ms` (1k), `906ms` (2.5k), `4.47s` (10k); `O(N^2)` `NamedType` check (`270ms`/edit at 2.5k); uncached `ParseError` re-validation (`443ms`); synchronous `did_change` sync before debounce; `O(F^2)` startup scan. |
| **F-021** | High | **Partially Closed** | Strict cross-domain `ref<>` boundary enforcement enabled by default (`semantic.py:1403-1417`) | Bypassed via `union`/`map` keys (`_iter_ref_types`), direct cross-domain `NamedType` embedding, and cross-domain `projection from/join`. UoM math, bitemporality, state machines absent. |
| **F-022** | High | **Partially Closed** | `browser/api.py` & `compilation.py` both call `emit_target`; Plan-IR registration/dispatch added ([targets.py](../../cli/src/modelable/emitters/targets.py)) | Browser UI (`web/src/client.ts`) still exposes only **11/20** targets; `_CUSTOM_PLAN_EMITTERS` disconnected from `emit_target`/CLI/browser; duplicate switches (`emit_plan_target` missing `grpc`/`registry`/`event-sink`); frozen `click.Choice`. |
| **F-023** | Medium | **Partially Closed** | AI/LLM, `fhir-profile`, `mcp`, `oci.py`, 4 CLI commands removed | Still **33** top-level CLI groups/commands (**70** entries) & **20** targets (`dbt-yaml`, `openmetadata`, `openlineage`, `odcs`) + residual `oci://`/conversation code. |
| **F-024** | High | **Partially Closed** | Native compiler smoke test, Python/Node/Go/C# JSON round-trip test, and 10k perf gate added | Toolchains silently skip when absent; Rust & Java missing from JSON round-trips; zero `fastavro`, zero Hypothesis fuzzing, zero `buf`/`oasdiff` external oracles, zero live Postgres/ClickHouse tests; GitHub Actions (`validate.yml`) runs web build only. |

---

## 3. Measured Scalability Benchmarks (`v1.16.0` -> `v2.0.0`)

Measured with `07b_bench_notracemalloc.py` (Windows 11, AMD Ryzen 7 7800X3D, 63.16 GB RAM, Python 3.14.5, no `tracemalloc`):

| Scenario | Decls / Projs | Parse (`1.16 -> 2.0`) | Load+Validate (`1.16 -> 2.0`) | LSP 1-Edit (`1.16 -> 2.0`) | Peak RSS (`2.0`) |
|---|---:|---:|---:|---:|---:|
| **Small** | 100 / 20 | `0.718s -> 0.194s` | `0.693s -> 0.052s` | `0.666s -> 0.014s` | `55.3 MB` |
| **Medium** | 1,000 / 100 | `4.180s -> 0.282s` | `5.609s -> 0.330s` | `6.001s -> 0.177s` | `100.1 MB` |
| **Probe 2.5k** | 2,500 / 200 | `9.507s -> 0.435s` | `15.355s -> 1.000s` | `18.243s -> 0.906s` | `214.7 MB` |
| **Large** | 10,000 / 500 | `37.536s -> 1.287s` | `TIMEOUT -> 4.504s` | `TIMEOUT -> 4.467s` | `702.7 MB` |
| **Stress** | 50,000 / 1,000 | `TIMEOUT -> 6.080s` | `TIMEOUT -> 32.685s` | `TIMEOUT` (`lsp_init=34.11s`) | `3,395.2 MB` |

Reference workspace `workspace/full` (`16` domains, `129` model versions, `361` projections): `load_workspace` `5.355s -> 0.483s`, `5` plans `73.731s -> 0.400s`, all `361` plans `0.252s`.

---

## 4. Updated Scorecard (`0`–`5`)

| Review Area | `v1.16.0` | `v2.0.0` (`9a36c4a3`) | Summary |
|---|---:|---:|---|
| 1. Security & Supply Chain | `0.5` | **`2.5`** | AI/zip-bomb/registry-traversal fixed; TS JSDoc injection, Rust regex bypass, in-workspace journal unlink, and symlink/Plan-IR escapes remain. |
| 2. Polyglot Codegen & Wire Interop | `1.0` | **`2.5`** | Native compilers pass probes; `F-015` (18/20 admission), projection `$defs` crash, `json_schema_plan` `required`, and `int`/Java/duration/3-state drift remain. |
| 3. Model & Contract Evolution | `1.0` | **`2.5`** | `fwd_check`, constraints, defaults, reorder, projection logic & transitive impact added; middle-insert Protobuf shift, `diff` vs `validate`, target widenings & asymmetric diamond remain. |
| 4. Governance, Privacy & Lineage | `1.0` | **`3.0`** | Fail-closed `auto reply`/`event`, multi-hop & `where` work; self-`redact`, `join`/`group by`, nested `object` PII, JSON Schema/OpenAPI drop, and unused PoR signing remain. |
| 5. Performance & Scalability | `1.0` | **`3.5`** | LALR (`29x`), planner (`184x`), and 10k cold validation (`4.5s`); multi-version LSP edits (`177ms`–`4.47s`), `NamedType`/`ParseError`, and startup `O(F^2)` remain. |
| 6. Compiler & Grammar Soundness | `1.5` | **`3.0`** | LALR, `nullable`, `FixedBinaryType` digest & CEL URL fixed; top-level `projection` warning-only, `version=0`, hyphenated model crashes & CEL `@#;` drop remain. |
| 7. Persistence & Migrations | `1.0` | **`2.0`** | Postgres `UUID` FKs & ClickHouse `ORDER BY` fixed; `sql_plan` drops `nullable`, cross-domain moves fail, no expand-contract DDL or live DB tests. |
| 8. Distributed Evolution & Dependencies | `1.5` | **`2.5`** | Hash IDs, single-version diamond & cycle check landed; `nogoods` false-UNSAT, CWD lockfile pollution, `+build` crash & `.gitignore` footgun remain. |
| 9. Domain Modeling Expressiveness | `2.5` | **`3.0`** | Strict cross-domain `ref<>` default landed; `union`/`NamedType`/`projection` bypasses & missing UoM/bitemporal/state constructs remain. |
| 10. DX, LSP & Playground | `2.0` | **`2.5`** | AI/FHIR/MCP trimmed & `browser/api.py` unified; `web/src/client.ts` still shows 11/20 targets, 33 CLI groups remain, LSP lags on edits. |
| 11. Test Strategy & Verification | `1.5` | **`2.5`** | Native compile & partial round-trips added; toolchains silently skip; Rust/Java round-trips, `fastavro`, Hypothesis, `buf`/`oasdiff`, live SQL, and Python CI remain missing. |

---

## 5. Post-fix verification addendum (`fix/2.0-rereview-hardening`)

Re-verification after landing remediation fixes across security, governance, polyglot emitters, compatibility analysis, solver/CLI ergonomics, and compiler/LSP performance:

### Repository validation gates
- **Format & lint:** `uv run ruff format .` (`447 files left unchanged`) and `uv run ruff check .` (`All checks passed!`).
- **Typecheck ratchet:** `check_mypy_baseline.py` passed (`0 current errors, 0 resolved baseline errors`).
- **Full CLI suite:** `uv run pytest --tb=short --cov=modelable --cov-report=xml -q` → **`2629 passed, 58 skipped`** (`52.85s`).
- **Coverage ratchet:** `check_coverage_ratchet.py` passed (`20 files checked, 15 improved`).
- **System-spec checks (`--check-artifacts --root .`):** All 5 specs (`inventory.yaml`, `compilation.yaml`, `compilation-contract-proposal.yaml`, `whole-product.yaml` at `architecture` and `verification`) returned **`VALID` (`EXIT=0`)**.

### Isolated scratch probe re-runs (`scratch/rereview-2.0.0/scripts`)
- **Security (`06_security_adversarial.py`, `EXIT=0`):**
  - Mirror `"."` escape rejected (`ValueError`); quoted traversal domain rejected with `SEM` diagnostic (note: `emit_target` enforces output containment, while direct in-memory `emit_typescript` call still constructs an unvalidated path object); SQL binding table injection blocked (`SEM` + `ValueError`); Rust `rust.type` nested payload injection blocked (`SEM` + `ValueError`); top-level `projection` now fails with `SEM`; `FileTransaction.recover()` rejects external paths cleanly while keeping external files untouched; `.pkg.zip` zip-bomb rejected on compression ratio; removed workspace `ai {}` rejected at parse time.
- **Governance & lineage (`05_governance_lineage_leakage.py`, `EXIT=0`):** Multi-hop `missing_pii_metadata`, `missing_classification_metadata`, `lowered_classification`, and `sensitive_where_filter` all emit blocking `GOV` errors; unit hardening (`test_rereview_hardening.py`) additionally verifies nested `object`/`array`/`map`/`union` PII propagation, target-entity `redact` checks, non-key `sensitive_join_filter`, `sensitive_group_by`, JSON Schema/OpenAPI metadata propagation, and optional `MODELABLE_POR_SIGNING_KEY` signing.
- **Polyglot build & round-trips (`04_polyglot_compile_and_roundtrip.py`, `EXIT=0`):** `tsc`, `dotnet build`, `javac`, `python` import (`20` modules), `go build`, `protoc`, and offline `cargo check` (`21` Rust files) all returned `rc=0`; Node, C# (`System.Text.Json`), Go (`encoding/json`), and Python JSON round-trips all returned `rc=0`.
- **Evolution & concurrency (`02_evolution_matrix.py` & `03_distributed_concurrency.py`, both `EXIT=0`):** `9b`/`9c` enum refinement, `12_ref_to_breaking_target`, `14a` constraints, `14b` Protobuf field reorder, SemVer diamond (`pkg-c@1.3.0`), `^0.2.3` rejection, prerelease resolution, cyclic projection `SEM` diagnostics without recursion crash, and `package` artifact pack/verify/unpack all pass. Middle optional field insertion emits non-breaking `positional_index_shifted` at model level while failing `compare_protobuf_manifests` (`field_number_reused`).
- **Benchmarks (`07b_bench_notracemalloc.py`, `EXIT=0`):**
  - **Small (`100` decls / `20` projs):** parse `0.288s`, validate `0.069s`, LSP edit `0.019s`, RSS `55.48 MB`.
  - **Medium (`1,000` / `100`):** parse `0.420s`, validate `0.452s`, LSP edit `0.282s`, RSS `99.79 MB`.
  - **Probe 2.5k (`2,500` / `200`):** parse `0.630s`, validate `1.556s`, LSP edit `1.249s`, RSS `214.79 MB`.
  - **Large (`10,000` / `500`):** parse `1.820s`, validate `6.052s`, LSP edit `5.938s`, RSS `702.44 MB`.
  - **Stress (`50,000` / `1,000`):** parse `7.897s`, validate `43.149s`, compat `13.893s`, lineage `0.128s`, `errors=0`, RSS `1816.18 MB` (timed out inside `lsp_initial_sync_s` at the `90s` subprocess cap). Note: single-file plain incremental `10k`-declaration LSP edit remains `< 0.5s` (`test_10k_declaration_full_and_incremental_sync_budgets`), while cross-file `ref<>` workspaces still pay full merged compatibility validation on edit.

### Remaining non-blocking / deferred items
- `stress` (`50,000` decls) LSP sync still exceeds the `90s` benchmark cap, and incremental edits on multi-file `ref<>` workspaces (`07b` `large`) still take ~`5.9s`.
- Direct calls to individual emitter functions (`emit_typescript`, etc.) still return un-confined in-memory `EmittedArtifact.path` objects; callers must route through `emit_target` / `emit_plan_target` or `CompilationService` for output confinement.
- `compile` admission (`F-015`: `18`/`20` vs `web/src/client.ts` `11`/`20` UI parity) and Rust/Java native round-trip harnesses / Hypothesis fuzzing remain follow-up work.
