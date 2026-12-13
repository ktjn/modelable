# Modelable v1.16.0 — Complex Polyglot System Architectural Review

**Reviewed Repository:** `C:\git\modelable` ([github.com/ktjn/modelable](https://github.com/ktjn/modelable))  
**Reviewed Commit:** `70ea1f1f62aa194051772e01be1cad436c9b55f9` (`modelable 1.16.0`)  
**Companion Findings Ledger:** [findings-ledger.md](findings-ledger.md) (`F-001`–`F-024`)  
**Evaluation Workspace & Harnesses:** [scratch/inventory-eval/](./)

> **Epistemic Standard:** Every claim separates **observed facts & measurements** (`results/*.json`, cited source lines) from **interpretations** and **unverified/blocked checks**. Production repository `C:\git\modelable` remained strictly read-only throughout the review.

---

## 1. Executive Assessment & Adoption Verdict

- **Production Readiness:** **Not Production Ready (Reject for enterprise core adoption at v1.16.0).**
- **Architectural Viability:** **Conditionally viable only if narrowed** from an all-in-one enterprise canonical domain/persistence/AI platform into a focused cross-team boundary contract compiler backed by standard wire formats (`Protobuf`, `JSON Schema`, `OpenAPI`, `Avro`).
- **Principal Strengths:**
  - Explicit first-class modeling of versioned declarations (`@ 1`, `evolves @ 1`), projection lineage (`Plan IR v1`), classification annotations (`@pii`, `@classification`), and deterministic workspace canonicalization intent.
  - Built-in concept of additive vs breaking evolution gates and lockfile-oriented reproducible snapshot/package digests (`package_artifact`).
  - Clean separation attempt around normalized JSON plans (`PLAN_V1_SCHEMA`) as an intended compiler IR.
- **Fatal Flaws & Production Adoption Blockers:**
  1. **Critical Security & Trust Boundary Failures ([F-001](findings-ledger.md#f-001)–[F-004](findings-ledger.md#f-004)):** Unconfined registry & output paths (`..` traversal), arbitrary file deletion via `.modelable/locks/compilation.journal`, unescaped SQL DDL & Rust `@wire` code injection, and untrusted workspace `ai` block provider hijack.
  2. **Systemic Privacy & Governance Leakage ([F-005](findings-ledger.md#f-005)):** Advisory-only governance diagnostics (`validate` exits `0`), missing taint tracking in `where` clauses & multi-hop projections, fail-open `auto projections { reply }` exposing `@pii`/`secret` tax IDs & bank accounts, principal-ignoring entity checks, and unsigned PoR headers.
  3. **Broken Polyglot Wire Equivalence ([F-006](findings-ledger.md#f-006)–[F-009](findings-ledger.md#f-009)):** TS corrupts `i64` (`9007199254740995 -> 9007199254740996`) and crashes on `BigInt` JSON; C# fails `camelCase` JSON; Go drops explicit `null`; Python fails JSON serialization of `UUID`; JSON Schema crashes (`PointerToNowhere`) and skips decimal precision bounds; Avro emits invalid duplicate fixed types & union defaults; generated TS/Rust/Java/Python/Protobuf fail native compilers under realistic names/keywords; Postgres emits `TEXT` FKs against `UUID` PKs.
  4. **Untrustworthy Evolution Engine ([F-010](findings-ledger.md#f-010)–[F-012](findings-ledger.md#f-012)):** Reports `compatible` on tightened CEL checks, Protobuf field reorders, projection expression edits, required request fields, breaking `ref<>` targets, and default mutations—while rejecting safe widenings (`i32->i64`, `decimal(10,2)->decimal(12,2)`), required-with-default, additive enums in arrays, and swapping CLI `fwd_check`/`full_check` directions.
  5. **Distributed Coordination & Scaling Collisions ([F-016](findings-ledger.md#f-016)–[F-020](findings-ledger.md#f-020)):** Git merge conflicts and colliding sequential IDs (`registry-ids.lock`, `enum-numbers.lock`, binary `.db`); diamond dependency dual-selection (`pkg-c@1.3.0` + `1.5.0`); open-range breaking barriers; `O(subjects * workspace)` plan generation (`73.73s` for 5 plans; `~88 min` extrapolated for 361); `6.00s`–`18.24s` single-edit LSP lag at 1,000–2,500 declarations; >90s timeouts at 10k–50k declarations.

### Enterprise Adoption Verdict

- **Should a large organization adopt Modelable right now?** **No.** Deploying v1.16.0 as the system of record for contracts in a multi-team inventory platform would create immediate CI failures, silent wire/JSON data corruption, privacy leaks, and severe scaling bottlenecks.
- **Under what constraints could an early evaluation continue?** Strictly in an **isolated, single-team pilot** for simple JSON Schema/OpenAPI/Protobuf boundary contracts (<500 total declarations), without `@wire`/untrusted `.mdl` inputs, without `auto projections` on sensitive domains, without cross-team Git shared lockfiles, and with native compiler + round-trip checks wrapped around its output.
- **What must change before enterprise adoption?** Completion of all **P0 and P1 roadmap items** (`F-001`–`F-020`): sandboxed path/injection hardening, fail-closed governance propagation, fixed cross-language serialization & compiler output, directional compatibility oracle parity, decentralized/Git-safe ID allocation + PubGrub SemVer, `O(N)` plan/validation performance (<100ms LSP edit), and parser/IR soundness (`F-013`).
- **When should the organization choose an alternative instead?** Immediately if the organization already runs multi-team production services needing reliable cross-language builds, schema-registry compatibility today, or genuine DDD bounded-context autonomy—prefer **Protobuf + Buf** (gRPC/events), **Avro + Confluent/Apicurio Schema Registry** (streaming), **OpenAPI/TypeSpec + oasdiff** (REST), paired with **Atlas/Flyway/Liquibase** for DB migrations.

---

## 2. Baseline, Compiler Pipeline & Spec Traceability

- **Commit & Version:** `70ea1f1f62aa194051772e01be1cad436c9b55f9` (`modelable 1.16.0`), recorded in [results/00_env.json](results/00_env.json).
- **Actual 7-Stage Compiler Pipeline (Observed):**
  1. Discovery & Config (`discover_mdl_files`, `modelable.toml`, overlays, facet/lifecycle/migration JSONs).
  2. Pure-Python Lark Earley Parse (`grammar/modelable.lark`, `parser/parse.py:13-20`, `ambiguity="resolve"`) -> `MdlTransformer` -> `MdlFile` IR.
  3. Workspace Merge & Projection Expansion (`expand_auto_projections`, `expand_projection_selections` mutating `DomainDef.projections` in place in `planner/planner.py`).
  4. Semantic, Reference, CEL & Additive Compatibility Validation (`validate_diagnostics`, `validate_references`, `parse_cel`/`validate_cel_expr`, `check_model_version_compatibility` via `compiler/workspace.py`).
  5. Auxiliary Planning / Governance / Lineage (`facets.normalize_workspace_facets`, `governance/checker.py`, `planner/lineage.py`, `planner/plans.py`).
  6. Target Admission Gate (`emitters/targets.py:38-230` checking capability tuples per target).
  7. Target Emitter Dispatch (21 CLI targets vs 11 hardcoded browser targets in `browser/api.py:522-568`).
- **Spec vs Reality Traceability:**

| Capability Claimed in Docs (`README.md`, `ROADMAP.md`, `architecture.md`, CLI) | Actual Implementation Status | Evidence |
|---|---|---|
| 21 polyglot & catalog targets via `compile` | **Incomplete / Broken on realistic models** | 19/21 rejected `workspace/full` at admission; 13/21 rejected `enum projection` (`EMIT007`); TS/Rust/Java/Python/JSON Schema/Avro failed validation/builds (`01_compile_matrix.json`, `04_polyglot_results.json`) |
| Automated backward/forward/full compat & impact | **Incorrect rules & 1-hop limit** | 6 false-negative categories, 6 false-positive categories, inverted `fwd_check`/`full_check`, 1-hop `find_dependents` (`02_evolution_matrix.json`) |
| Package & OCI registry distribution (`oci://`) | **Local packages work; OCI stubbed; SemVer broken** | `pack_package_artifact` passes; `OCIRegistry.push` raises `OCIRegistryError`; diamond selects two versions (`03_distributed_concurrency.json`) |
| PII/classification governance & lineage | **Advisory-only; bypassed easily** | `validate` exits `0` on stripped PII/secret downgrades; `where` & `auto reply` leak (`05_governance_results.json`) |
| Interactive LSP & Browser Playground parity | **LSP O(N) whole-workspace; Browser 11/21 targets** | `6.00s` LSP edit at 1,000 decls; `browser/api.py:522-568` supports 11 of 21 CLI targets |
| Embedded AI / WebLLM assistant (`llm/*`, `web/src/ai/*`) | **Present; security hazard; E2E unverified** | `workspace.mdl` `ai` block hijacks provider (`06_security_results.json`); WebGPU chat E2E `Not verified` |

---

## 3. Reference Inventory Model & Domain Modeling Evaluation

- **Reference Workspace Built:** [workspace/full/](workspace/full) models all 16 business domains without simplifying domain complexity:
  - **16 domains:** `product_catalog`, `product_classification`, `suppliers`, `procurement`, `inventory`, `stock_reservations`, `warehouse_management`, `stock_movements`, `order_management`, `fulfilment`, `returns`, `pricing`, `inventory_valuation`, `reconciliation`, `reporting_analytics`, `audit_compliance`.
  - **Counts (measured on load):** **117 unique models (`129` versioned model declarations:** 86 `entity`, 26 `value`, 11 `event`, 6 `aggregate`), **305 unique projections (`361` versioned projections)**, **17 semantic types**, `1` enum projection, `1` API, `5` indexes, plus `overlays/{postgres,clickhouse}.toml`, `compat-policy.yaml`, `modelable.{facets,lifecycle,migration}.json`.
  - **`modelable validate --strict`:** Exited `0` (`OK 17 files valid.`, 5 `WARNING ENUMREF` on `product_catalog.product_catalog.UomCode@2`; `load_workspace` = `5.355s`).
- **Complex Inventory Semantics Stress Test ([F-021](findings-ledger.md#f-021)):**
  - *Physical vs available vs reserved vs allocated stock:* Expressible as structural fields + single-entity CEL checks (e.g. `available == physical - reserved`), **not** as cross-aggregate transactional invariants across `inventory`, `stock_reservations`, and `fulfilment`.
  - *Serial/batch-tracked & expiration dates:* Representable structurally, though polymorphism/unions (`StockLot | SerializedUnit`) and composite keys (`(warehouseId, skuId, lotId)`) cause **19/21 targets** to reject the workspace at admission ([F-015](findings-ledger.md#f-015)).
  - *Multiple units of measurement:* `semantic UomCode` captures nominal codes/enums, **not** dimensional analysis or deterministic conversion factors (`1 case = 12 each`).
  - *Warehouse hierarchies:* Recursive self-references (`parentLocationId: ref<Location>`) compile in parser, yet crash/fail across JSON Schema (`PointerToNowhere`) and projection recursion ([F-007](findings-ledger.md#f-007), [F-018](findings-ledger.md#f-018)).
  - *Historical valuation & adjustments / reconciliation:* No native bitemporal/effective-dated semantics (`valid_from`/`valid_to`, ledger immutability) or state transition graphs (`Reserved -> Allocated -> Picked -> Shipped`); teams must hand-encode raw columns and hope applications enforce transition order.
- **Architectural Conflation Critique:** Modelable conflates **domain entities**, **persistence rows** (`@server`, `db` bindings), **wire DTOs** (`request`/`reply`/`event`), and **validation invariants** (`check`) in one shared `.mdl` file, and its canonical model + direct cross-domain `ref<>` incentivizes enterprise-wide coupling that undermines DDD bounded contexts.

---

## 4. Model & Contract Evolution (Measured Matrix)

Source: [results/02_evolution_matrix.json](results/02_evolution_matrix.json) (`compat/diff.py:56-455`, `commands/validate_compat.py:130-140`).

| Evolution Test Case | Expected Reality | Modelable Result | Assessment |
|---|---|---|---|
| `1a_add_optional` (`note?: string`) | Compatible | `compatible` (`validate_rc=0`) | Correct |
| `1b_add_required_no_default` (`note: string`) | Breaking | `breaking` (`diff_rc=1`) | Correct |
| `1c_add_required_with_default` (`= "none"`) | Avro/Protobuf reader-safe; JSON/API nuanced | `breaking` (`validate_rc=1` COMPAT error) | **False positive** ([F-011](findings-ledger.md#f-011)) |
| `2_remove_field_proto` (with reserved tag) | Wire compatible | `wire_compatible` (`protobuf`) / `read_compatible` (`json-schema`, `avro`) | Correct (when reserved manually) |
| `3a_rename_evolves` / `3b_rename_unannotated` | Breaking over JSON wire | `breaking` | Correct |
| `4_move_entity_migration` | Cross-domain move plan | `ERROR migration plan requires refs from the same model` | **Missing / blocked** ([F-009](findings-ledger.md#f-009)) |
| `5a_type_widen` (`i32 -> i64`) | Protobuf/JSON backward-readable; language source varies | `breaking` (`validate_rc=1` COMPAT error) | **False positive** (no wire vs source distinction) |
| `5b_binary_fixed_to_var` (`binary(16) -> binary`) | Safe widening | `breaking` (`validate_rc=1`) | **False positive** ([F-011](findings-ledger.md#f-011)) |
| `6a_decimal_widen` (`10,2 -> 12,2`) / `6b_narrow` | Widen safe for readers; narrow breaks | Both `breaking` (`6a` fails additive `rc=1`) | **False positive on widen** |
| `7a_nonnull_to_nullable` / `7b_nullable_to_nonnull` | Relax/tighten | `7a compatible`, `7b breaking` | Correct |
| `8_default_changed` | Semantic/behavior change | `compatible` (`- no changes`) | **False negative** ([F-010](findings-ledger.md#f-010)) |
| `9a_inline_enum_add` & `9c_nested_array_semantic_enum_add` | Non-breaking for open/unknown-tolerant consumers | `breaking` (`validate_rc=1`) | **False positive** |
| `9b_semantic_enum_add` (`Status@1 -> Status@2`) | Mixed (`exhaustive_match` vs open) | `compat_status: compatible` in `diff`, yet `validate_rc=1` `COMPAT` | **Internal contradiction** (`diff` vs `validate`) |
| `12_ref_to_breaking_target` | Downstream breaking risk | `compatible` | **False negative** ([F-010](findings-ledger.md#f-010)) |
| `14a_constraint_tightened` (CEL) | Breaks previously valid writes/events | `compatible` | **False negative** |
| `14b_protobuf_field_reorder` | Shifts positional proto tags `1<->2`! | `compatible` in core `diff` | **Critical false negative** |
| `14c` Projection `OrderView` remap/expr + `CreateReq` required field | Completely changes semantics / breaks callers | `compatible` (`source_remapped`, `expression_changed`, `api_compat`) | **Critical false negative** |
| `15` Additive `note?: string` under `--profile fwd_check`/`full_check` | Valid additive field | Rejected (`rc=1`: bogus `removed_field` + `not_reserved`) | **Inverted CLI direction bug** ([F-011](findings-ledger.md#f-011)) |
| `16a` Model `@pii` removed | Governance breach | `breaking` (structural error) | **False positive / conflated** |
| `17` Transitive 2-hop impact (`Hop1 -> Hop2`) | `Hop2` impacted; `pii_changed`/`presence_changed` flagged | `find_dependents` omitted `Hop2`; labeled `affected`, missed diffs | **1-hop blind spot** ([F-012](findings-ledger.md#f-012)) |

**Root Judgment:** Compatibility analysis in v1.16.0 cannot be trusted as an automated release gate: it misses behavioral/semantic, directional-request, projection-logic, and Protobuf-reorder breakages while stalling teams on safe additive evolutions.

---

## 5. Concurrent & Distributed Evolution

Source: [results/03_distributed_concurrency.json](results/03_distributed_concurrency.json).

- **Git Merge Conflicts & ID Collisions ([F-016](findings-ledger.md#f-016)):** Parallel branches `team-a` and `team-b` independently allocated ID `2` (`team_a.WarehouseCode` vs `team_b.LotCode`) in `registry-ids.lock` and enum number `3` (`quarantined` vs `damaged`) in `enum-numbers.lock`, colliding across **4 files** including binary `.modelable/registry.db` (`git merge rc=1`).
- **Diamond & SemVer Bugs ([F-017](findings-ledger.md#f-017)):** `resolve_package_manifests` selected **both `pkg-c@1.3.0` and `pkg-c@1.5.0`** in a diamond graph, matched `^0.2.3` against `helper@0.9.0`, selected `pre@1.0.0-alpha` on `>=1.0.0-alpha`, and crashes/rejects spaces after commas (`package_manifest.py:304`).
- **Upstream Blocking & Cycles ([F-018](findings-ledger.md#f-018)):** Publishing upstream `@3 (breaking)` immediately fails unrelated consumers using open `ref<catalog.Product>` or `@>=1` (`"breaking change at version 3 blocks automatic resolution"`) rather than clamping to `@2`. Cyclic projections crash `load_workspace` with `RecursionError`.
- **Distribution & Portability:** Local portable `registry.lock` snapshots verified cleanly before and after moving directories, and `package_artifact` HMAC/SHA-256 pack/verify/unpack succeeded—however `OCIRegistry.push` (`registry/oci.py:1-30`) is an unimplemented stub (`OCIRegistryError`). Multi-team independent releases currently require either implicit Git lockfile coordination or manual conflict resolution over shared integer IDs.

---

## 6. Polyglot Generation & Cross-Language Conformance

Sources: [results/04_polyglot_results.json](results/04_polyglot_results.json), [results/01_compile_matrix.json](results/01_compile_matrix.json).

### Target Build & Semantic Audit Matrix

| Target | Compile / Validate (`probe` / `wire` / `edge`) | Observed Failures & Semantic Defects |
|---|---|---|
| **TypeScript** (`tsc`) | `probe`: **FAIL (`rc=1`)** · `edge`: PASS | `_iface_to_artifact_id` (`typescript.py:122-135`) breaks multi-word domains (`Cannot find module './product.CatalogSku.v1'`). **JSON:** `i64` silently loses precision (`9007199254740995 -> 9007199254740996`); `BigInt` throws on `JSON.stringify` ([F-006](findings-ledger.md#f-006), [F-008](findings-ledger.md#f-008)). |
| **C#** (`dotnet build`) | `probe`: PASS (`rc=0`) · `edge`: PASS | `System.Text.Json` **fails `JsonException`** on canonical `camelCase` JSON expecting `PascalCase` (`MovementId`, etc.) ([F-006](findings-ledger.md#f-006)). |
| **Java** (`javac`) | `probe`: PASS (`rc=0`) · `edge`: **FAIL (`rc=1`)** | Unescaped reserved keywords (`String class,`) fail compilation ([F-008](findings-ledger.md#f-008)). |
| **Python** (`py_compile`/import) | `probe`: PASS (`20` loaded) · `edge`: **FAIL (`rc=1`)** | Unescaped keyword `class: str` is a `SyntaxError`. `json.dumps(dataclasses.asdict(m))` throws `TypeError: Object of type UUID is not JSON serializable` ([F-006](findings-ledger.md#f-006), [F-008](findings-ledger.md#f-008)). |
| **Rust** (`cargo check --offline`) | `probe`: **FAIL (`rc=101`, 4 `E0277`)** · `edge`: `WARN EMIT006` | `InventoryStockMovementDbV1Metadata` does not implement `Default`; raw `@wire` injection accepted (`F-003`, `F-008`). |
| **Go** (`go build`) | `probe`: PASS (`rc=0`) · `edge`: PASS | `*string` + `json:",omitempty"` silently drops explicit `"note": null` on JSON round-trip ([F-006](findings-ledger.md#f-006)). |
| **JSON Schema** (`jsonschema`) | `probe`: emit PASS · **Runtime FAIL** | `_schema_mapping.py:250` emits dangling `/$defs/inventory.Warehouse.v1` (`PointerToNowhere` crash); `decimal(12,4)` accepts `"99999999999999999999.123456789"`; full workspace times out >45s ([F-007](findings-ledger.md#f-007), [F-019](findings-ledger.md#f-019)). |
| **OpenAPI** | `probe`: emit PASS · `full`: **TIMEOUT (`45.14s`)** | Inherits schema/plan bottleneck ([F-019](findings-ledger.md#f-019)) and `auto reply` PII leaks ([F-005](findings-ledger.md#f-005)). |
| **Protobuf / gRPC** (`protoc`) | `probe`: `EMIT007` fail · `wire`: PASS · **Evo & Edge FAIL** | Rejects `enum projection` (`EMIT007`); `protoc` fails middle-field delete/reserve (`field b uses reserved field number 2`); `edge` fails duplicate camelCase enum (`standard_ship`/`standardShip`) ([F-008](findings-ledger.md#f-008), [F-015](findings-ledger.md#f-015)). |
| **Avro** | `probe`: `EMIT007` fail · `wire`: emit PASS · **Schema Invalid** | Duplicate `"ModelableDuration"` fixed definitions in one record; invalid nullable `["null", "int"]` union with `"default": 5` ([F-007](findings-ledger.md#f-007)). |
| **SQL** (`postgres`, `clickhouse`) | `probe`: `EMIT007` fail · `wire`: emit PASS · **DDL Invalid** | Postgres emits `TEXT` FKs referencing `UUID` PKs + unescaped table SQL injection; ClickHouse emits `ORDER BY tuple()` ([F-003](findings-ledger.md#f-003), [F-009](findings-ledger.md#f-009)). *Note: live PostgreSQL/ClickHouse runtime execution was not verified (no DB daemon).* |

- **Extensibility Assessment:** Targets are **not cleanly decoupled**. Adding a target requires modifying `CODEGEN_TARGETS` in [emitters/targets.py](../../cli/src/modelable/emitters/targets.py#L38-L230), CLI option maps, and hardcoded `if/elif` chains in [browser/api.py](../../cli/src/modelable/browser/api.py#L522-L568) ([F-022](findings-ledger.md#f-022)).

---

## 7. Projections & Integration Contracts

- **Declarative vs Executable Mismatch:** Projections mix structural field selection (`pick`/`omit`/`join`), filter expressions (`where`), and computed derivations (`= ...`) using an underspecified CEL subset (`expressions/cel.py`, broken on `"https://..."` URL strings, [F-014](findings-ledger.md#f-014)) that has no portable runtime execution semantics across API gateways, Kafka Streams, Flink, or ClickHouse.
- **Accidental Coupling & Lifecycle Defects:**
  - `auto projections { db, request, reply, event }` binds public wire DTOs directly to internal entity shapes, **failing open** on `@pii` / `secret` fields in `reply` (`SupplierReply@1`, [F-005](findings-ledger.md#f-005)).
  - Remapping a projection's `from` source or rewriting its derived expression (`qty * 1 -> qty * 100`) yields `compatible` in compatibility analysis ([F-010](findings-ledger.md#f-010)), giving zero protection to API/event consumers when projection logic changes.

---

## 8. Persistence & Migrations

- **Initial DDL vs Production Migrations:** Generated `sql-postgres` / `sql-clickhouse` emits `CREATE TABLE IF NOT EXISTS` snapshot DDL only. Cross-domain moves fail immediately (`4_move_entity_migration` -> `ERROR migration plan requires refs from the same model`, [F-009](findings-ledger.md#f-009)).
- **Missing Operational Realities:** There is no lock-safe expand-and-contract DDL generation (dual-write columns, `CONCURRENTLY` index builds, nullable-first backfills, shadow tables), no online data migration verification, and no mixed-version blue/green rolling-deploy compatibility verification between N-1 code and N schema.
- **Human-Decision Operations Modelable Cannot Automate:** Splitting/merging tables across services, backfilling non-null defaults on multi-hundred-million-row inventory ledgers, rewriting composite primary keys, and archiving/purging historical partitions safely.

---

## 9. Governance, Ownership & Lineage

Source: [results/05_governance_results.json](results/05_governance_results.json).

- **Measured Enforcement Failures ([F-005](findings-ledger.md#f-005)):**
  - `Hop1Omitted` omitted `@pii`/`@classification("secret")` from derived `maskedTax` -> Plan JSON, JSON Schema (`{}`), OpenAPI (`{}`), ODCS (`modelableType: unknown`), and OpenMetadata all emitted `"pii": false, "classification": null`. `Hop2Public` downstream got **0 governance findings**, and `modelable validate` exited **`0`** (`workspace_errors: []`).
  - `SecretFiltered` filtered `where s.taxId == "US-999"` and returned `legalName` -> **0 governance findings**, zero facets propagated to `legalName` (`[]`).
  - `DowngradedView` explicitly marked a `secret` source field `@classification("open")` -> OpenAPI, ODCS, OpenMetadata, and Plan emitted `"classification": "open"`.
  - `SupplierReply@1` auto-projection leaked `taxId`, `contactEmail`, `bankAccount` straight into public OpenAPI/JSON Schema contracts.
  - `x-modelable-por` in Plan metadata emitted unsigned fixed boilerplate (`"issuer": "modelable-registry.local"`, `"issuedAt": "1970-01-01T00:00:00Z"`).
- **Governance Metadata vs Runtime Enforcement:** Modelable confuses **author-maintained metadata tags** with enforceable security guarantees; without blocking CI gates, multi-hop taint propagation, and runtime gateway/DB enforcement, governance annotations give teams false assurance of GDPR/PCI compliance.

---

## 10. Developer Experience, CLI, LSP & Browser Playground

- **Surface & Cognitive Load:** **44 CLI commands/groups** create high surface area and configuration sprawl (`workspace.mdl`, `modelable.toml`, `overlays/*.toml`, `compat-policy.yaml`, `modelable.{facets,lifecycle,migration}.json`), while basic tasks still fail inconsistently between CLI `validate`, `diff`, `compat`, and `compile`.
- **Interactive IDE Latency ([F-020](findings-ledger.md#f-020)):** LSP synchronizes the entire workspace on every edit (`lsp_single_edit_sync_s`: `0.67s` at 100 decls, **`6.00s` at 1,000 decls**, **`18.24s` at 2,500 decls**). Above ~500 declarations, interactive autocomplete/hover/diagnostics degrade sharply.
- **Browser Parity ([F-022](findings-ledger.md#f-022)):** Browser session API exposes only **11 of 21 targets** (lacking OpenAPI, Avro, gRPC, ODCS, dbt-yaml, OpenLineage, OpenMetadata); WebGPU real-model chat conformance (`npm run test:e2e:manual`) was **not verified** here (no WebGPU harness run).
- **Incremental Adoption & Escape Hatches:** Because `.mdl` uses proprietary syntax (`evolves`, `ref<...>`, custom `@wire`), adopting Modelable incrementally forces existing Java/C#/TS/Proto teams to translate models into `.mdl` before verifying compatibility, and **legacy apps that cannot use generated code** have poor escape hatches (diverging runtime JSON wire behavior in TS/C#/Go/Python makes hand-written DTO alignment error-prone).

---

## 11. Compiler Architecture & Implementation Critique

- **Ambiguous Pure-Python Earley Parser:** Using `Lark(..., parser="earley", ambiguity="resolve")` (`parser/parse.py:16-20`) buys syntax flexibility at the cost of slow parse throughput (~`22 KB/s`), hidden grammar ambiguities (`nullable` field name stealing nullability, silent drop of top-level `projection`, version `0` headers, [F-013](findings-ledger.md#f-013)), and unrecoverable latency >2,500 declarations.
- **Hidden Quadratic Paths & In-Place IR Mutation:** `expand_auto_projections` and `expand_projection_selections` mutate `DomainDef.projections` in place during workspace load, while `planner/plans.py:307-311` calls `facets_for_subject` -> `normalize_workspace_facets` per subject (`O(subjects * workspace)` -> `73.73s` for 5 plans, [F-019](findings-ledger.md#f-019)).
- **Unhandled Exceptions & Missing Determinism Guarantees:** Unhandled `FacetError` crashes on hyphenated fields (`multi-word.KeywordEntity@1#stock-qty`, [F-014](findings-ledger.md#f-014)), unhandled `RecursionError` on cyclic projections ([F-018](findings-ledger.md#f-018)), and duplicate `ModelableDuration` emissions break Avro/JSON Schema/signature invariants (`Bin16 == Bin32 == StrF`, [F-013](findings-ledger.md#f-013)).

---

## 12. Performance & Scalability Benchmarks (Measured)

- **Hardware & Environment:** Windows 11 (`10.0.26300-SP0`), `AMD Ryzen 7 7800X3D` (8 cores / 16 logical processors, `AMD64 Family 25 Model 97 Stepping 2`), `63.16 GB RAM`, Python `3.14.5`, isolated subprocesses without `tracemalloc` overhead ([scripts/07b_bench_notracemalloc.py](scripts/07b_bench_notracemalloc.py)). Peak RSS measured via `psapi.GetProcessMemoryInfo` (`PeakWorkingSetSize`).
- **Declaration Count Definition:** In all scenarios below, "Model declarations" denotes **total versioned `entity` declarations** (`domains * models_per_domain * versions_per_model`), matching the Section 13 table structure.
- **Clean Subprocess Results ([results/07b_benchmarks_clean.json](results/07b_benchmarks_clean.json)) + Plan Profile (`results/01_compile_matrix.json`) + CLI `validate` (`results/07_benchmarks.json`):**

| Scenario | Domains | Model Decls | Versions/Model | Projections | Parse (s) | Load+Validate (s) | Resolve All (s) | Compat All (s) | Lineage All (s) | Facets Once (s) | Single Impact (s) | LSP 1-Edit Sync (s) | Peak RSS (MB) | Outcome |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| **Small** | 5 | 100 | 2 | 20 | `0.718` | `0.693` (`CLI: 2.016s`) | `0.008` | `0.002` | `0.006` | `0.009` | `0.001` | `0.666` | `73.9` | Pass (`3.15s` wall) |
| **Medium** | 20 | 1,000 | 5 | 100 | `4.180` | `5.609` (`CLI: 7.353s`) | `0.261` | `0.050` | `0.265` | `0.201` | `0.007` | **`6.001`** | `111.8` | Pass (`23.01s` wall) |
| **Probe 2.5k** | 25 | 2,500 | 10 | 200 | `9.507` | `15.355` | `0.768` | `0.187` | `1.230` | `0.834` | `0.025` | **`18.243`** | `229.7` | Pass (`62.68s` wall) |
| **Large** | 100 | 10,000 | 10 | 500 | **`37.536`** | **>52.6s (Timeout)** | — | — | — | — | — | — | `81.2` *(at parse)* | **TIMEOUT @ `90.14s`** (`rc=-9`) |
| **Stress** | 500 | 50,000 | 20 | 1,000 | **>90.1s (Timeout)** | — | — | — | — | — | — | — | `44.8` *(at timeout)* | **TIMEOUT @ `90.13s`** (`rc=-9`) |

- **Additional Critical Bottleneck Measured (`workspace/full`, 16 domains, 129 model versions, 361 projection versions):**
  - `load_workspace` = `5.355s`; `normalize_workspace_facets` once = `0.92s`; all 361 lineages = `0.751s`; building **only 5 plans** = **`73.731s`** (`[24.139, 12.691, 14.027, 13.105, 9.769]` s), causing `json-schema` (`45.159s`) and `openapi` (`45.136s`) CLI compiles to time out (`rc=-9`).
- **First Practical Bottlenecks & Organizational Scaling Ceiling:**
  1. **Codegen Plan Generation:** Breaks above **~5–20 projections** when plans run (`~14.7s` per plan on a 16-domain workspace due to [F-019](findings-ledger.md#f-019)).
  2. **Interactive LSP Editing:** Unusable above **~500–1,000 declarations** (`6.00s`–`18.24s` freeze per keystroke).
  3. **Batch Validation/Parsing:** Semantic validation (`load_validate - parse`: `~0s -> 1.43s -> 5.85s` from `100 -> 1,000 -> 2,500`) exhibits quadratic growth alongside linear ~`22 KB/s` Earley parsing, pricing out single-workspace compilation entirely at **10,000–50,000 declarations**.

---

## 13. Security & Supply Chain Audit

Source: [results/06_security_results.json](results/06_security_results.json).

- **Verified Exploits in `v1.16.0`:**
  - **Read traversal ([F-001](findings-ledger.md#f-001)):** `import domain ... from registry "../../outside_secret"` loaded `leaked_dom` cleanly outside `mirror/`.
  - **Write traversal ([F-001](findings-ledger.md#f-001)):** `domain "../escaped_dom"` emitted `escaped_dom.BadStatus.ts` into parent directory outside `--output`.
  - **Arbitrary file deletion ([F-002](findings-ledger.md#f-002)):** Crafted `.modelable/locks/compilation.journal` caused `FileTransaction.promote()` recovery to unlink `victim_outside_workspace.txt`.
  - **SQL & Rust code injection ([F-003](findings-ledger.md#f-003)):** Raw SQL (`orders; DROP TABLE audit_log; --`) and Rust (`String, pub injected_backdoor: u8 //`) emitted verbatim with 0 diagnostics.
  - **AI Config Hijack & Redaction ([F-004](findings-ledger.md#f-004)):** Untrusted `workspace.mdl` redirected `resolve_llm_config` to `anthropic` / `claude-opus-4-7`; `llm/redaction.py:5-19` only masks 3 literal regex key strings.
  - **Archive Expansion ([F-004](findings-ledger.md#f-004)):** `5,940` zipped bytes decompressed to `5,242,880` bytes before failing metadata validation.
  - **Tampered PoR & Signature Collision ([F-005](findings-ledger.md#f-005), [F-013](findings-ledger.md#f-013)):** `x-modelable-por` lacks cryptographic signing (`1970-01-01T00:00:00Z`), and `fixed_binary(16)`/`fixed_binary(32)`/`string` collide on identical SHA-256 `b3c3b20a...`.
- **Trust Boundary Judgment:** Compiling models or opening LSP workspaces from another team's repository is **currently equivalent to untrusted code execution** on developer and CI machines.

---

## 14. Test Strategy & Correctness Assessment

- **Existing Suite Gap ([F-024](findings-ledger.md#f-024)):** Golden text comparison (`tests/golden/artifacts/`) verifies byte stability, **not semantic validity**: broken TS imports, missing Rust `Default` derives, Go `null`-dropping tags, broken JSON Schema `$defs`, invalid Avro unions, and Postgres FK mismatches all pass golden checks.
- **Required Verification Architecture Before Production:**
  1. **Cross-Language Round-Trip Suite:** Canonical boundary payloads (`i64` > $2^{53}$, high-precision decimals, `UUID`, UTC timestamps, explicit `null`, absent optional fields) serialized/deserialized through live Node/TS, .NET C#, Java, Go, Python, Rust, and Protobuf runtimes.
  2. **Grammar & CEL Fuzzing + Property Tests:** Hypothesis/grammar-based fuzzing enforcing parse round-trips, distinct structural SHA-256 digests per distinct AST, and zero unhandled exceptions (`FacetError`, `RecursionError`).
  3. **Differential Compatibility Oracles:** Validate Modelable compatibility verdicts directly against `buf breaking`, `oasdiff`, `fastavro`/Confluent compat rules, and `jsonschema Draft202012Validator`.
  4. **Performance & Security CI Gates:** Enforced latency ceilings (`small`/`medium`/`large`) and adversarial path/injection regression suites.

---

## 15. Alternative Solutions & Deliberate Removals

### Comparison Against Established Industry Alternatives

| Criterion | **Modelable v1.16.0** | **Protobuf + Buf** | **Avro + Schema Registry** | **TypeSpec / OpenAPI + oasdiff** | **Smithy** | **CUE** | **LinkML** | **Lang-Native + Pact (CDCT)** |
|---|---|---|---|---|---|---|---|---|
| **Semantic Expressiveness** | High intent (entities, CEL, facets), weak runtime parity | Wire-first; rich options, no domain logic | Streaming records/unions; weak constraints | Strong HTTP/REST/versioning | Strong AWS/API shapes & traits | Unified types + lattice constraints | Strong ontology/scientific schemas | Native domain richness; poor polyglot sync |
| **Evolution Safety** | **Broken** (false neg/pos, inverted CLI) | **Very Strong** (`buf breaking`, explicit tags) | **Strong** (BACKWARD/FORWARD/FULL tested) | **Strong** (`oasdiff`, explicit versions) | **Strong** (model/wire validators) | Structural subsumption only | Basic | Behavioral consumer-verified |
| **Polyglot Interop** | **Broken** across TS/Rust/C#/Go/JSON Schema | **Gold standard** RPC/wire | **Gold standard** Kafka/analytical | Mature HTTP/SDK ecosystem | Strong Java/TS/Rust/Python AWS SDKs | Go/JSON/YAML focus | Python/JSON Schema/SQL focus | Native runtime + Pact broker |
| **Governance & Privacy** | **Fails open** (`where`/`reply` leaks) | Protobuf custom options + Buf lint | Registry metadata + external RBAC | OpenAPI extensions + spectral lint | Trait-based auth/classification | Lattice policy checks | Slot/metadata annotations | Decentralized |
| **Operational Lock-In** | High (custom `.mdl`, 44 commands, buggy toolchain) | Low (standard protobuf ecosystem) | Low (Apache standard) | Low (Microsoft/OSS + OpenAPI standard) | Moderate (AWS ecosystem) | Moderate | Moderate | Low (per-language tools) |

### Features Modelable Should Deliberately Remove or Freeze ([F-023](findings-ledger.md#f-023))

1. **Remove embedded LLM/WebLLM assistant stack from compiler core** (`cli/src/modelable/llm/*`, `workspace.mdl` `ai` block, LSP conversation RPCs) — security boundary hazard ([F-004](findings-ledger.md#f-004)) and massive maintenance distraction.
2. **Remove or extract niche targets & unfinished stubs** (`fhir-profile`, unimplemented `oci://` push, premature `openlineage`/`openmetadata`/`dbt-yaml`/`mcp`) into independent downstream consumers of Plan IR JSON (`PLAN_V1_SCHEMA`).
3. **Stop trying to replace Flyway/Atlas/Liquibase** — limit SQL emitters to schema/type mapping contracts rather than full migration execution.

---

## 16. Failure Scenarios Simulation & Impact Analysis

| # | Scenario | Detection (Current v1.16.0) | Propagation & Blast Radius | Mitigation & Recovery |
|---|---|---|---|---|
| **1** | **Producer introduces misclassified compatible change** (e.g., tightens CEL check, reorders Protobuf fields, alters projection expression, [F-010](findings-ledger.md#f-010)) | **Undetected** (`modelable diff`/`validate` returns `compatible`, `rc=0`) | Silent field-swap wire corruption or `100x` quantity calc errors across all downstream consumers & analytics | Revert producer release; run format-native wire diffs (`buf`/`oasdiff`); deploy backward-compatible dual-field `@v2` adapter; backfill corrupted events |
| **2** | **Consumer stays 5 versions behind** | Open `ref<>` / `@>=1` fails loudly *if* `@3 (breaking)` exists ([F-018](findings-ledger.md#f-018)), or fails silently across non-monotonic JSON/default edits ([F-010](findings-ledger.md#f-010)) | Consumer crashes deserializing JSON (`C# PascalCase` / `Python UUID`) or drops fields (`Go omitempty`) | Maintain explicit pinned multi-version endpoints (`@1..@5`) via lockfiles & consumer-driven Pact tests; freeze retirement windows |
| **3** | **Two teams create incompatible changes in parallel** | Git merge conflicts across shared `registry-ids.lock`, `enum-numbers.lock`, `.db` ([F-016](findings-ledger.md#f-016)) | Binary conflict or silent tag collision if manually merged (two enum labels bound to number `3`) | Eliminate global sequential integer allocators; scope numeric tags per-domain & validate uniqueness in merge CI |
| **4** | **Domain changes ownership / entity moves domains** | Fails `migration plan requires refs from the same model` ([F-009](findings-ledger.md#f-009)) | Every cross-domain `ref<old.Entity>` breaks simultaneously | Introduce deprecated alias views in old domain delegating to new domain while consumers migrate asynchronously |
| **5** | **Shared semantic type changes meaning** (e.g., `Quantity` units switch or `decimal` widens) | Widening falsely blocked ([F-011](findings-ledger.md#f-011)); semantic unit shift **undetected** ([F-021](findings-ledger.md#f-021)) | Valuation, reconciliation & fulfilment compute incompatible units under identical field names | Never mutate semantics in place; create explicit `QuantityV2` / explicit UoM tuple `{amount, uom}` |
| **6** | **Generated artifact differs semantically across languages** | Missed by golden tests; manifests only at polyglot runtime ([F-006](findings-ledger.md#f-006)) | TS rounds `i64` IDs, Go drops `null`, C# rejects `camelCase`, Python crashes dumping `UUID` | Halt polyglot release; patch emitters + enforce cross-language wire round-trip matrix in CI ([F-024](findings-ledger.md#f-024)) |
| **7** | **Historical events cannot be deserialized** | Runtime consumer crash or silent default overwrite when old Avro/Protobuf/JSON payload arrives | Event replay, audit & inventory valuation rebuilds halt | Archive immutable historical versions + explicit schema registry upcasters (`v1 -> v2 -> vN`) before deserializing |
| **8** | **Registry or external dependency unavailable** | Unpacked portable `registry.lock` snapshots continue verifying locally ([`03_distributed_concurrency.json`](results/03_distributed_concurrency.json)), unless OCI (`OCIRegistryError`) or uncached remote fetch is needed | Fresh CI runners without vendored caches fail builds | Vendor verified `registry.lock` + `.pkg.zip` bundles in internal artifact mirror / Git LFS cache |
| **9** | **Generated contract exposes confidential information** | **Silent** (`validate` exits `0` on `Hop1Omitted`, `SecretFiltered`, `SupplierReply`, [F-005](findings-ledger.md#f-005)) | Public REST/Kafka streams expose `taxId`, `bankAccount`, PII | Revoke API keys/flush topic retention; replace `auto reply` with explicit `pick` allowlists; fail closed in CI |
| **10** | **Compiler upgrade changes previously generated artifacts** | Golden diffs trigger if checked; silent ABI/wire break otherwise | Unplanned package rebuild churn across all microservices | Pin exact compiler version in `modelable.toml` / container + gate upgrades on deterministic generated-diff CI |
| **11** | **Projection depends on deprecated model** | Lifecycle/deprecation warnings (or missed transitive impact beyond 1 hop, [F-012](findings-ledger.md#f-012)) | Scheduled upstream sunset breaks downstream read models & reporting | Enforce multi-hop reverse-dependency deprecation sunset window gates before permitting upstream deletion |
| **12** | **Deployment rolled back after schema migration** | DDL lacks expand/contract safety ([F-009](findings-ledger.md#f-009)); Postgres FK/column mismatch causes runtime SQL errors | Application N-1 fails querying N database schema | Enforce strict expand-and-contract rules (additive-only schema during N/N-1 window; contract in N+1 via Atlas/Flyway) |
| **13** | **Modelable discontinued and must be removed** | Easy *only* for generated `.proto` / `.avsc` / `.json` schemas; hard if business logic relies on `.mdl` semantics/CEL/AI | Teams must maintain generated artifacts directly | Keep checked-in generated `.proto` / `openapi.json` / `.avsc` as portable off-ramps; never leak `.mdl`-specific runtime libraries into services |

---

## 17. Twelve Fundamental Architectural Questions

1. **Is Modelable solving the correct problem?** **Partially.** Cross-polyglot contract governance and lineage are real enterprise pains, but trying to combine domain modeling, persistence DDL, wire codegen, workflow rules, data-catalog metadata, and an LLM assistant in one custom DSL overreaches far beyond what a single small compiler can make trustworthy.
2. **Is the canonical model concept compatible with genuine domain autonomy?** **No, as implemented.** Encouraging cross-domain `ref<>` against shared versioned entities plus global workspace sequential lockfiles creates a tightly coupled enterprise schema monolith unless restricted strictly to published domain-boundary contracts.
3. **Is its type system sufficiently expressive and precise?** **No.** While basic primitives, `decimal(p,s)`, `semantic`, `union`, and `enum projection` exist syntactically, precision/semantic rules vanish in targets (JSON Schema ignores `decimal(12,4)`, TS corrupts `i64`, `fixed_binary` hashes collide, 13–19/21 targets reject core constructs) and UoM/bitemporality/state machines are missing.
4. **Is compatibility analysis trustworthy across languages and serialization formats?** **No.** Both critical false negatives (CEL tightening, Protobuf reorder, projection expression edits, required requests, `ref<>`, defaults) and critical false positives (widening, required+default, nested enums, swapped `fwd_check`/`full_check`) make it unsafe as a production gate.
5. **Can teams evolve contracts independently?** **Not without friction and breakage.** Shared Git sequential lockfiles collide on parallel branches (`F-016`), open ranges break unrelated consumers when upstream cuts `@3 (breaking)` (`F-018`), and diamond SemVer resolution selects conflicting dual versions (`F-017`).
6. **Can Modelable handle semantic changes rather than merely structural changes?** **No.** Default mutations, projection expression rewrites, CEL rule tightening, and UoM/meaning shifts all pass structural diffing as `compatible`.
7. **Does Modelable reduce complexity or relocate it into a proprietary DSL?** **It relocates and amplifies complexity.** Teams must learn a 44-command CLI, 6 config/lock file formats, Lark grammar quirks, and still debug target-specific build failures in `tsc`, `cargo`, `javac`, `protoc`, JSON Schema, Avro, and PostgreSQL.
8. **Does it introduce an unacceptable dependency into the development lifecycle?** **Yes, at >1,000 declarations.** Full-workspace Earley parsing + `O(N^2)` validation + `O(subjects * workspace)` planning + 6–18s LSP freezes turn a single compiler into an organizational bottleneck, compounded by security risks if run across shared repos.
9. **Can organizations adopt and remove it incrementally?** **Adopt partially; remove moderately easily if constrained.** If confined to emitting standard `.proto`/OpenAPI/JSON Schema artifacts checked into consumer repos, Modelable can be unplugged cleanly; if teams adopt `.mdl`-native projections, facets, migrations, and workspace workflows everywhere, extraction cost becomes high.
10. **Which existing features increase complexity without providing sufficient value?** Embedded LLM/WebLLM chat (`llm/*`, `workspace.mdl` `ai`), `fhir-profile`, experimental `mcp`, unimplemented `oci://` registry stubs, speculative multi-DB DDL migration promises, and premature catalog/lineage wrappers (`dbt-yaml`, `openlineage`, `openmetadata`) before core targets work.
11. **Which missing capabilities prevent production adoption?** Path/injection/journal security confinement; fail-closed multi-hop privacy/classification enforcement; cross-language JSON/wire serialization equivalence & compiler fixes; directionally accurate format-specific compatibility rules; Git-safe decentralized IDs + real SemVer/diamond resolution; incremental parsing/LSP and `O(N)` plan caching.
12. **At what system size or organizational complexity does the current architecture become unsuitable?** **~1,000–2,500 model declarations or >3–5 independent concurrent teams**: at `1,000` declarations LSP single-edit lag hits `6.0s` (`18.2s` at `2,500`), plan generation takes `14.7s/plan`, at `10,000` declarations validation times out `>90s`, and multi-team concurrency already collides on lockfiles at **2 teams**.

---

## 18. Capability Matrix

*Classification Legend (strict prompt taxonomy): `Verified` · `Partially supported` · `Incorrectly implemented` · `Missing` · `Planned` · `Not applicable` · `Not verified`.*

| Capability Area | Classification | Grounded Evidence Summary |
|---|---|---|
| Core `.mdl` schema parsing & strict workspace validation (`small`/`medium`) | **Partially supported** | Works cleanly on simple workspaces, but drops top-level `projection`, hits `version=0` / `nullable` collision, crashes on hyphenated facet IDs, and fails >2.5k–10k scale (`F-013`, `F-014`, `F-020`) |
| Bounded contexts & cross-domain contract isolation | **Partially supported** | Domain blocks & ownership exist, but canonical `ref<>`, `auto projections`, and shared global locks couple domains (`F-005`, `F-016`, `F-021`) |
| Semantic types, UoM conversion & bitemporal inventory primitives | **Partially supported** | `semantic` declarations exist; UoM math, state machines, and bitemporal history semantics are missing (`F-021`) |
| Backward / forward / full compatibility & impact analysis | **Incorrectly implemented** | 6 false-negative & 6 false-positive classes, inverted `fwd_check`/`full_check`, 1-hop `find_dependents` (`F-010`, `F-011`, `F-012`) |
| Multi-team parallel Git workflow & ID locking | **Incorrectly implemented** | Sequential lockfiles and binary `.db` collide on parallel branches (`F-016`) |
| Package dependency resolution (diamond / SemVer) | **Incorrectly implemented** | Dual diamond version selection, broken `^0.x` & prerelease rules (`F-017`) |
| Portable offline workspace snapshots & signed `.pkg.zip` artifacts | **Partially supported** | `registry.lock` & `.pkg.zip` pack/verify work locally; missing decompression byte cap (`F-004`, `03_distributed_concurrency.json`) |
| OCI container registry artifact distribution (`oci://`) | **Planned** (Stub) | `OCIRegistry.push` raises unimplemented `OCIRegistryError` (`registry/oci.py:1-30`) |
| Polyglot codegen: Go & C# native build | **Partially supported** | `go build` & `dotnet build` pass on simple probes, but JSON round-trips break (`omitempty` drops `null`, `PascalCase` mismatch, `F-006`) |
| Polyglot codegen: TS, Rust, Java, Python native build & JSON | **Incorrectly implemented** | `tsc`, `cargo check`, `javac`, and `py_compile` fail on valid multi-word domains, metadata `Default`, `class` keywords, and runtime JSON (`F-006`, `F-008`) |
| Schema emitters: JSON Schema, OpenAPI, Protobuf, Avro | **Incorrectly implemented** | Dangling `$defs` `$ref` crash, unvalidated decimal, duplicate Avro fixed type, invalid Avro union default, Protobuf enum/tag bugs, `EMIT007`, timeouts (`F-007`, `F-008`, `F-015`, `F-019`) |
| Relational/Analytical DDL (`postgres`, `clickhouse`) & migrations | **Incorrectly implemented** | Postgres `TEXT` FK to `UUID` PK mismatch, `ORDER BY tuple()`, no cross-domain moves or expand/contract migrations (`F-009`); live DB execution `Not verified` |
| PII / classification governance & multi-hop lineage propagation | **Incorrectly implemented** | Non-blocking findings, `where` & 2-hop blind spots, fail-open `auto reply`, unsigned `x-modelable-por` (`F-005`) |
| Path confinement, injection resistance & journal safety | **Incorrectly implemented** | Registry/output `..` traversal, SQL/Rust injection, arbitrary journal unlink, LLM config hijack (`F-001`–`F-004`) |
| LSP incremental responsiveness & CLI large-scale builds | **Incorrectly implemented** | Full-workspace re-sync (`6s–18s` edit lag) & `O(subjects * workspace)` plans (`73.7s`/5 plans, timeouts >=10k decls, `F-019`, `F-020`) |
| Browser playground 21-target parity & WebGPU AI chat E2E | **Partially supported / Not verified** | Browser supports only 11/21 CLI targets (`browser/api.py`); manual WebGPU chat E2E `Not verified` (no WebGPU harness run) |

---

## 19. Architecture Assessment Scorecard (0–5)

| Review Area | Score (0–5) | Justification & Critical Defect Callout |
|---|---:|---|
| 1. Security & Supply Chain | **0.5 / 5** | **CRITICAL DEFECTS (`F-001`–`F-004`):** Path traversal read/write, arbitrary unlink via journal, raw SQL/Rust injection, LLM provider hijack. Unsafe on multi-team/untrusted repos. |
| 2. Polyglot Codegen & Wire Interop | **1.0 / 5** | **CRITICAL DEFECTS (`F-006`–`F-008`, `F-015`):** Cross-language JSON round-trips corrupt `i64`, crash on `BigInt`/`UUID`/C# casing, drop `null`; TS/Rust/Java/Python/JSON Schema/Avro/Proto fail on realistic models; 13–19/21 targets reject core features. |
| 3. Model & Contract Evolution | **1.0 / 5** | **CRITICAL DEFECTS (`F-010`–`F-012`):** False negatives on behavioral/wire/request breaks combined with false positives and inverted `fwd_check`/`full_check`. Cannot serve as CI gate. |
| 4. Governance, Privacy & Lineage | **1.0 / 5** | **CRITICAL DEFECT (`F-005`):** Fails open on `auto reply`, ignores `where` filters, loses taint after 1 omitted hop, non-blocking diagnostics, unsigned `x-modelable-por`. |
| 5. Performance & Scalability | **1.0 / 5** | **CRITICAL DEFECT (`F-019`, `F-020`):** `73.7s` for 5 plans (`O(subjects * workspace)`), `6s–18s` LSP edit freeze at 1k–2.5k decls, >90s timeouts at 10k–50k decls. |
| 6. Compiler & Grammar Soundness | **1.5 / 5** | **CRITICAL DEFECT (`F-013`, `F-014`):** Silent drop of top-level `projection`, `version=0` parse, `nullable` collision, `fixed_binary` hash collision, CEL `//` URL bug, hyphen `FacetError` crash. |
| 7. Persistence & Migrations | **1.0 / 5** | `TEXT` FK -> `UUID` PK bug, `ORDER BY tuple()`, no expand/contract or cross-domain move support (`F-009`). |
| 8. Distributed Evolution & Dependencies | **1.5 / 5** | Local snapshots/package hashes work (`03_distributed_concurrency`), but Git lock collisions (`F-016`), broken diamond/SemVer (`F-017`), open-range blocking & OCI stub (`F-018`) block multi-team autonomy. |
| 9. Domain Modeling Expressiveness | **2.5 / 5** | Strong declarative vocabulary (`domain`, `semantic`, `evolves`, projections), yet missing UoM math, bitemporal history, state transitions, and bounded-context boundaries (`F-021`). |
| 10. DX, LSP & Playground | **2.0 / 5** | Helpful diagnostics & playground idea undermined by 44-command bloat (`F-023`), 11/21 browser target drift (`F-022`), and multi-second LSP edit lag (`F-020`). |
| 11. Test Strategy & Verification | **1.5 / 5** | Golden snapshot tests miss compilation, runtime serialization, security, compatibility, and scaling defects (`F-024`). |

---

## 20. Improvement Roadmap, Reference Index & Review Ledger

### Prioritized Roadmap

- **P0 — Correctness & Security (Mandatory Pre-Condition Before Any External/CI Use):**
  1. Confine all import, domain output, and `FileTransaction` journal paths (`F-001`, `F-002`).
  2. Strictly validate/quote SQL `binding` & `@wire` tokens (`F-003`), cap zip decompression before buffering, and disable workspace-controlled AI overrides (`F-004`).
  3. Fix parser/IR silent failures: reject top-level projections, fix `nullable` & header collisions, include parameterized type lengths in SHA-256 signatures, fix CEL URL tokenizer, catch hyphen `FacetError` (`F-013`, `F-014`).
  4. Make PII/classification propagation fail-closed across `where` clauses, multi-hop projections, and `auto projections` (`F-005`).
- **P1 — Production Adoption Blockers:**
  1. Unify and fix cross-language JSON/wire serialization (`i64`, `BigInt`, `UUID`, `null`, C# casing) and make `tsc`, `cargo`, `javac`, `py_compile`, `protoc`, `jsonschema`, `fastavro`, and Postgres/ClickHouse DDL pass natively (`F-006`–`F-009`).
  2. Fix `validate_compat.py` profile direction swap, close the 6 false-negative compatibility holes, refine widening/enum rules, and make impact traversal transitive (`F-010`–`F-012`).
  3. Replace global sequential Git lockfiles with domain-scoped/explicit IDs, adopt strict SemVer/PubGrub single-version diamond resolution, clamp open ranges on upstream breaks, and add cycle checks (`F-016`–`F-018`).
  4. Fix `O(subjects * workspace)` facet re-normalization in `planner/plans.py` (`F-019`) and build the automated polyglot runtime round-trip + differential oracle test suite (`F-024`).
- **P2 — Scalability & Evolution:**
  - Replace Earley parser with deterministic LALR(1)/recursive-descent parser, index symbol lookups in `O(1)`, implement incremental file-level LSP validation (`<100ms` edits), and allow domain-isolated builds over lockfile stubs (`F-020`).
- **P3 — Developer Experience & Architecture Hygiene:**
  - Unify CLI/browser emitter dispatch around normalized Plan IR (`F-022`), lower `enum projection`/`union`/composite keys cleanly (`F-015`), and shrink config/command bloat.
- **P4 — Optional Capabilities & Removals:**
  - Remove embedded LLM stack, `fhir-profile`, `mcp`, and unimplemented `oci://` stubs from core compiler (`F-023`); isolate optional catalog exporters downstream of Plan IR.

### Architectural Decisions Requiring Explicit Approval Before Remediation

1. **Contract Compiler vs Enterprise Canonical Platform:** Approve narrowing Modelable to **domain-boundary integration & wire contracts** (forbidding cross-domain internal entity `ref<>` coupling) vs retaining enterprise canonical modeling ([F-021](findings-ledger.md#f-021)).
2. **Feature Deprecation / Removal:** Approve removing `llm/*` / `workspace.mdl` `ai`, `fhir-profile`, `mcp`, and unimplemented `oci://` stubs from core Modelable (`F-023`).
3. **Wire Representation Standard (`i64` & `decimal` over JSON):** Approve changing TypeScript/JSON wire encoding of `i64`/`decimal` to canonical precision-safe strings (breaking change for existing JS numeric consumers, [F-006](findings-ledger.md#f-006)).
4. **Decentralized Wire Field/Enum Tagging:** Approve replacing shared sequential lockfiles (`registry-ids.lock`, `enum-numbers.lock`) with explicit author tags or domain-hashed namespaces ([F-016](findings-ledger.md#f-016)).
5. **Governance Enforcement Default:** Approve upgrading omitted/downgraded classification, `where` PII taint, and `auto reply` `@pii` exposure from non-blocking findings to blocking validation errors ([F-005](findings-ledger.md#f-005)).

### Reference Implementation Index

- **Companion Reports & System-Spec Feedback:** [findings-ledger.md](findings-ledger.md), [system-spec-feedback.md](system-spec-feedback.md)
- **Inventory Workspaces:** [workspace/full/](workspace/full) (16 domains, 117 unique models / 129 versions, 305 projections / 361 versions), [workspace/polyglot-probe/](workspace/polyglot-probe), [workspace/polyglot-probe-wire/](workspace/polyglot-probe-wire), [workspace/keyword-edge/](workspace/keyword-edge), [workspace/hyphen-crash/](workspace/hyphen-crash).
- **Reproducible Evaluation Scripts:** [scripts/01_generate_reference_workspace.py](scripts/01_generate_reference_workspace.py), [01b_compile_all_targets.py](scripts/01b_compile_all_targets.py), [02_evolution_matrix.py](scripts/02_evolution_matrix.py), [03_distributed_concurrency.py](scripts/03_distributed_concurrency.py), [04_polyglot_compile_and_roundtrip.py](scripts/04_polyglot_compile_and_roundtrip.py), [05_governance_lineage_leakage.py](scripts/05_governance_lineage_leakage.py), [06_security_adversarial.py](scripts/06_security_adversarial.py), [07_benchmarks.py](scripts/07_benchmarks.py), [07b_bench_notracemalloc.py](scripts/07b_bench_notracemalloc.py).
- **Evidence JSONs:** [results/00_env.json](results/00_env.json), [01_compile_matrix.json](results/01_compile_matrix.json), [02_evolution_matrix.json](results/02_evolution_matrix.json), [03_distributed_concurrency.json](results/03_distributed_concurrency.json), [04_polyglot_results.json](results/04_polyglot_results.json), [05_governance_results.json](results/05_governance_results.json), [06_security_results.json](results/06_security_results.json), [07_benchmarks.json](results/07_benchmarks.json), [07b_benchmarks_clean.json](results/07b_benchmarks_clean.json).

### Review Activity Ledger

| Activity | Status | Notes |
|---|---|---|
| Baseline spec, architecture, grammar, compiler, CLI, registry, emitter & test audits | **Completed** | Read-only repo at commit `70ea1f1f62aa194051772e01be1cad436c9b55f9` |
| 16-domain enterprise inventory model + 21-target compilation matrix | **Completed** | Validated cleanly (`0` errors); `19/21` admission-rejected & `2` timed out on full workspace |
| 17-category evolution matrix + explicit `--profile` CLI runs | **Completed** | Verified all false-negative/false-positive & inverted-profile findings |
| Distributed concurrency (Git locks, SemVer diamond, cycles, snapshots, packages, OCI) | **Completed** | Verified all conflicts, bugs, and `OCIRegistryError` stub |
| Polyglot compiler builds & cross-language JSON round-trips | **Completed** | Verified across `tsc`, `dotnet`, `javac`, `python`, `cargo`, `go`, `protoc`, `jsonschema`, `avro` inspect |
| Governance, multi-hop lineage & PII/classification leakage probes | **Completed** | Verified advisory findings, `where`/`Hop2`/`auto reply` leaks, unsigned PoR |
| Security & adversarial tests (traversal, injection, journal unlink, LLM hijack, CEL, signatures) | **Completed** | All Critical/High exploits reproduced empirically |
| Clean scalability benchmarks (`small` -> `stress`, RSS, LSP single-edit latency) | **Completed** | `large` & `stress` timed out at `90s` boundary as measured limits |
| Live PostgreSQL / ClickHouse database container execution of generated SQL DDL | **Blocked / Unverified** | Local Postgres/ClickHouse DB daemons not running; DDL inspected statically only (`F-009`) |
| Manual WebGPU real-model WebLLM chat E2E conformance (`npm run test:e2e:manual`) | **Not verified** | Out-of-scope manual WebGPU hardware run (`AGENTS.md`) |
