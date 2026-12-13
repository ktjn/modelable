# Modelable v1.16.0 — Consolidated Findings Ledger

**Target Repository:** `C:\git\modelable`  
**Reviewed Commit:** `70ea1f1f62aa194051772e01be1cad436c9b55f9` (`modelable 1.16.0`)  
**Evaluation Harness:** [scratch/inventory-eval/](./)  
**Severity Counts:** 9 Critical · 14 High · 1 Medium · 0 Low (**24 Total Root-Cause Findings**)

> **Note:** Every finding consolidates related symptoms by root cause, cites directly observed code paths or execution outputs from `results/*.json`, and satisfies all 15 Section 19 ledger fields.

---

## Summary Index

| ID | Category | Severity | Summary |
|---|---|---|---|
| [F-001](#f-001) | Security / Path Traversal | **Critical** | `registry` imports and quoted domain names escape sandbox & output roots |
| [F-002](#f-002) | Security / Filesystem Safety | **Critical** | Journal recovery unlinks arbitrary filesystem paths outside workspace |
| [F-003](#f-003) | Security / Code & SQL Injection | **Critical** | Unsanitized `binding.table` and Rust `@wire` strings inject executable SQL/Rust |
| [F-004](#f-004) | Security / Supply Chain & AI | **High** | `workspace.mdl` `ai` block hijacks LLM provider/model; weak regex redaction; zip size unguarded |
| [F-005](#f-005) | Governance & Privacy | **Critical** | Advisory-only governance, `where` & multi-hop PII blind spots, fail-open `auto` replies, unsigned PoR |
| [F-006](#f-006) | Polyglot Semantics / Wire | **Critical** | Cross-language JSON round-trips fail silently or crash (TS `i64`/`BigInt`, C# casing, Go `null`, Python `UUID`) |
| [F-007](#f-007) | Polyglot Emitters / Schemas | **Critical** | JSON Schema emits dangling `$defs` `$ref` & omits decimal precision; Avro emits duplicate fixed types & invalid defaults |
| [F-008](#f-008) | Polyglot Emitters / Compilers | **High** | Generated TS, Rust, Java, Python, and Protobuf artifacts fail native compilers on valid models |
| [F-009](#f-009) | Persistence & DDL | **High** | Postgres emits `TEXT` FKs to `UUID` PKs; ClickHouse emits `ORDER BY tuple()`; no expand-contract migration |
| [F-010](#f-010) | Compatibility False Negatives | **Critical** | Breaking CEL, Protobuf reorder, projection logic, API request, `ref<>`, and default changes pass as `compatible` |
| [F-011](#f-011) | Compatibility False Positives | **High** | Safe widenings/required+default/enum adds fail; `fwd_check`/`full_check` directions are inverted |
| [F-012](#f-012) | Impact & Lineage Graph | **High** | Single-hop `find_dependents` misses transitive consumers and non-structural/governance diffs |
| [F-013](#f-013) | Compiler / Parser Correctness | **Critical** | Silent drop of top-level `projection`; `version=0` headers; `nullable` name collision; `fixed_binary` hash collision |
| [F-014](#f-014) | CEL Lexer & Facet Crash | **High** | CEL tokenizer truncates URL string literals at `//`; hyphenated identifiers crash `validate` with `FacetError` |
| [F-015](#f-015) | Target Admission Fragmentation | **High** | 19/21 targets reject keys/constraints/unions and 13/21 reject `enum projection` via `EMIT007` |
| [F-016](#f-016) | Distributed Collaboration | **High** | Sequential lockfiles (`registry-ids.lock`, `enum-numbers.lock`, SQLite `.db`) collide across parallel branches |
| [F-017](#f-017) | Dependency & Semver Resolution | **High** | Diamond dual-selection, broken `^0.x` & prerelease semver matching, and comma-whitespace range rejection |
| [F-018](#f-018) | Resolver / Stubs / Cycles | **High** | Open version ranges error instead of clamping; cyclic projections raise `RecursionError`; OCI push unimplemented |
| [F-019](#f-019) | Performance / Planner | **Critical** | `O(subjects * workspace)` facet re-normalization stalls 5 plans to `73.73s` and times out JSON Schema/OpenAPI |
| [F-020](#f-020) | Performance / Parser & LSP | **High** | Earley parser, `O(N^2)` validation, and full-workspace LSP sync fail interactive & enterprise scale |
| [F-021](#f-021) | Domain Modeling Expressiveness | **High** | Missing UoM conversion, bitemporality, state transitions, and bounded-context translation; canonical coupling |
| [F-022](#f-022) | Compiler Architecture | **High** | Target dispatch duplicated across CLI and browser (11/21 parity gap); projections coupled to canonical locks |
| [F-023](#f-023) | Scope & Complexity Bloat | **Medium** | Unrelated subsystems (AI assistant, FHIR, MCP, 44 CLI commands) consume core reliability budget |
| [F-024](#f-024) | Verification & Test Strategy | **High** | Test suite lacks cross-language execution, differential compatibility checks, grammar fuzzing, and scale gates |

---

## Detailed Findings

### <a id="f-001"></a>F-001 — Registry Import & Emitted Output Path Traversal
- **Unique finding ID:** `F-001`
- **Category:** Security & Supply Chain / Path Traversal
- **Severity:** **Critical**
- **Description:** Neither registry import path resolution (`from registry "..."`) nor emitter artifact filename construction confines joined paths within the expected mirror or target output directory. `..` segments escape both read boundaries (reading external `.mdl` files) and write boundaries (writing `.ts`/artifact files into parent directories).
- **Evidence:**
  - Code: [registry/sources.py](../../cli/src/modelable/registry/sources.py#L47-L50).
  - Measured in [results/06_security_results.json](results/06_security_results.json#L2-L21):
    - `1_import_registry_traversal`: `"escaped_mirror": true`, `"loaded_domains": ["app", "leaked_dom"]`, `"errors": []`.
    - `2_quoted_domain_path_traversal`: `"errors": []`, emitted `...\sub\..\escaped_dom.BadStatus.ts` resolving outside `out_sub` (`"escapes_out_sub": [true]`).
- **Reproduction steps:** Run [scripts/06_security_adversarial.py](scripts/06_security_adversarial.py) cases `1` and `2`, or compile a workspace containing `domain "../escaped_dom"` and `import domain x from registry "../../outside_secret"`.
- **Affected requirements:** Section 14 (Path traversal, untrusted model definitions), Section 11 (Safe CI/CD artifact emission).
- **Affected implementation files:** [registry/sources.py](../../cli/src/modelable/registry/sources.py), emitters writing `<domain>.<Name>.<ext>` under [emitters/](../../cli/src/modelable/emitters), CLI output writer paths.
- **Failure conditions:** Any untrusted `.mdl` file from an external domain, partner repo, PR, or compromised registry containing relative `..` segments in `registry` paths or quoted domain names.
- **Business and technical consequences:** Arbitrary `.mdl` disclosure outside a sandboxed workspace mirror and arbitrary file overwrite outside `--output` during CI/CD builds or developer IDE auto-sync.
- **Recommended remediation:** Canonicalize (`Path.resolve(strict=False)`) all source, import, and output artifact paths and enforce `.is_relative_to(confined_root)`; reject quoted domain names containing `/`, `\`, `..`, NUL, or drive letters at semantic validation time.
- **Credible alternatives:** Restrict domain identifiers strictly to `[a-z][a-z0-9_]*` in grammar/validation and require registry coordinates (`pkg@ver`) rather than arbitrary filesystem strings.
- **Acceptance criteria:** `100%` of `..`, symlink, UNC, and drive-prefixed paths in imports and domain names fail validation before filesystem I/O; emitted artifact paths are proven strictly inside `output_dir`.
- **Required regression tests:** Path-confinement property tests across all 21 emitters and registry resolver, including symlinks, Windows `\`, and URL-encoded `..` segments.
- **Dependencies on other findings:** Related to [F-002](#f-002), [F-003](#f-003).

---

### <a id="f-002"></a>F-002 — Arbitrary File Deletion via `FileTransaction.promote()` Journal Recovery
- **Unique finding ID:** `F-002`
- **Category:** Security / Filesystem Transaction Safety
- **Severity:** **Critical**
- **Description:** `FileTransaction` recovery/promotion trusts paths recorded in `.modelable/locks/compilation.journal` without confining targets to the workspace or build output root, allowing a crafted journal file inside an untrusted repository to unlink arbitrary files readable/writable by the user or CI runner.
- **Evidence:**
  - Code: [operations/file_transaction.py](../../cli/src/modelable/operations/file_transaction.py#L285-L330).
  - Measured in [results/06_security_results.json](results/06_security_results.json#L53-L56): `"victim_existed_before": true`, `"victim_exists_after_recover": false` (a sibling file outside the workspace root was deleted when recovery ran).
- **Reproduction steps:** Run `6_journal_arbitrary_unlink` in [scripts/06_security_adversarial.py](scripts/06_security_adversarial.py).
- **Affected requirements:** Section 14 (Untrusted model definitions/workspaces, supply chain integrity).
- **Affected implementation files:** [operations/file_transaction.py](../../cli/src/modelable/operations/file_transaction.py).
- **Failure conditions:** Opening or compiling an untrusted repo/workspace containing a pre-seeded `.modelable/locks/compilation.journal`.
- **Business and technical consequences:** Arbitrary file deletion on developer workstations or CI agents (e.g., deleting SSH keys, dotfiles, build scripts, or lockfiles outside the repo).
- **Recommended remediation:** Bind every journal entry exclusively to workspace-relative paths verified via `is_relative_to(workspace_root)` and store journals in OS temp/user state directories or ignore pre-existing unauthenticated lock journals from `.modelable/locks/` unless explicitly initiated in-process.
- **Credible alternatives:** Use staging directories cleanly swapped atomically inside `out_dir` without cross-invocation unlink journals.
- **Acceptance criteria:** Any journal entry pointing outside `confined_root` or through a symlink raises a security error and performs zero filesystem mutations.
- **Required regression tests:** Crafted journal traversal test covering parent directories, Windows drive roots, and symlinks.
- **Dependencies on other findings:** Related to [F-001](#f-001).

---

### <a id="f-003"></a>F-003 — SQL DDL Injection & Raw Polyglot Code Injection via Metadata Strings
- **Unique finding ID:** `F-003`
- **Category:** Security / Code & SQL Injection
- **Severity:** **Critical**
- **Description:** Emitters interpolate arbitrary strings from `binding { table: "..." }` and `@wire(rust.type: "...")` verbatim into executable SQL statements and Rust source files without identifier quoting or syntax validation.
- **Evidence:**
  - Measured in [results/06_security_results.json](results/06_security_results.json#L22-L29):
    - `3_sql_binding_injection`: `binding { table: "orders; DROP TABLE audit_log; --" }` emitted verbatim `"CREATE TABLE IF NOT EXISTS orders; DROP TABLE audit_log; -- (\n    id UUID NOT NULL PRIMARY KEY\n);"` with `"errors": []`.
    - `4_rust_wire_injection`: `@wire(rust.type: "String, pub injected_backdoor: u8 //")` emitted verbatim `"pub payload: String, pub injected_backdoor: u8 //,"` with `"errors": []`.
- **Reproduction steps:** Run cases `3` and `4` in [scripts/06_security_adversarial.py](scripts/06_security_adversarial.py).
- **Affected requirements:** Section 14 (Generated code injection, SQL injection through generated artifacts).
- **Affected implementation files:** [emitters/sql.py](../../cli/src/modelable/emitters/sql.py), [emitters/sql_plan.py](../../cli/src/modelable/emitters/sql_plan.py), [emitters/rust.py](../../cli/src/modelable/emitters/rust.py), plus peer emitters consuming `@wire` or `binding` strings.
- **Failure conditions:** Compiling `.mdl` definitions from untrusted/compromised domains or downstream teams that supply crafted SQL bindings or `@wire` overrides.
- **Business and technical consequences:** Arbitrary DDL execution in migration pipelines and arbitrary code injection into generated backend services that compile and deploy generated Rust/Java/TS/Go/Python sources.
- **Recommended remediation:** Enforce strict identifier regexes/AST validation on `binding` table/column names and `@wire` type tokens (allowing only validated type paths, never spaces/punctuation/comments/delimiters) and properly quote SQL identifiers per dialect.
- **Credible alternatives:** Replace free-form `@wire` strings with structured target-type descriptors or closed allowlists checked at semantic validation.
- **Acceptance criteria:** Strings containing `;`, `--`, `//`, `/*`, newlines, commas, or unquoted delimiters in `binding` or `@wire` fail semantic validation; SQL identifiers are quoted safely across dialects.
- **Required regression tests:** Fuzz/injection corpus targeting `binding` and `@wire` across all SQL and code emitters.
- **Dependencies on other findings:** Related to [F-001](#f-001), [F-008](#f-008), [F-009](#f-009).

---

### <a id="f-004"></a>F-004 — Untrusted Workspace LLM Config Hijack, Weak Secret Redaction & Uncapped Package Archives
- **Unique finding ID:** `F-004`
- **Category:** Security & Supply Chain / AI Trust Boundary
- **Severity:** **High**
- **Description:** Opening an untrusted `workspace.mdl` allows its `ai { ... }` configuration block to redirect `resolve_llm_config` to arbitrary LLM providers/models (`anthropic`, `claude-opus-4-7`), while the AI redactor (`llm/redaction.py`) only uses 3 crude regexes matching literal `password|secret|token|api_key=` patterns rather than schema `@pii`/`@classification("secret")` values. Additionally, `package_artifact.py` decompresses package zip payloads before checking uncompressed byte limits (only failing later on missing `package_digest` fields in our `5 MB` zip-bomb probe).
- **Evidence:**
  - Code: [llm/redaction.py](../../cli/src/modelable/llm/redaction.py#L5-L19), [package_artifact.py](../../cli/src/modelable/package_artifact.py#L74-L152).
  - Measured in [results/06_security_results.json](results/06_security_results.json#L57-L66): `8_llm_config_hijack` resolved `"provider": "anthropic"`, `"model": "claude-opus-4-7"`; `7_zip_bomb_no_size_cap` expanded `5,940` compressed bytes into `5,242,880` decompressed bytes before raising `ValueError` for missing metadata rather than a decompression quota.
- **Reproduction steps:** Run cases `7` and `8` in [scripts/06_security_adversarial.py](scripts/06_security_adversarial.py).
- **Affected requirements:** Section 14 (External AI integrations, resource exhaustion, registry/artifact tampering).
- **Affected implementation files:** [llm/redaction.py](../../cli/src/modelable/llm/redaction.py), LLM config resolver under [cli/src/modelable/llm/](../../cli/src/modelable/llm), [package_artifact.py](../../cli/src/modelable/package_artifact.py).
- **Failure conditions:** Loading untrusted workspaces with AI assistants enabled, or unpacking malicious `.pkg.zip` artifacts.
- **Business and technical consequences:** Exfiltration of proprietary schemas to unauthorized external AI endpoints, credential/PII leakage if instance values reach prompts, and zip-bomb memory/disk exhaustion during package unpack.
- **Recommended remediation:** Strip or lock workspace-level `ai` endpoint/provider overrides behind user-level trust confirmation; inspect zip central-directory `file_size` headers and enforce strict cumulative byte/ratio limits prior to `read()`; or remove the embedded LLM stack from the core compiler entirely (see [F-023](#f-023)).
- **Credible alternatives:** Move AI tooling into an optional, explicitly sandboxed external plugin outside `.mdl` syntax.
- **Acceptance criteria:** Untrusted `workspace.mdl` cannot select external AI endpoints or models; zip unpack aborts on central-directory header overrun before allocating decompressed buffers.
- **Required regression tests:** Archive bomb header test (>size cap without inflating bytes) and untrusted workspace AI endpoint override denial test.
- **Dependencies on other findings:** Strongly tied to [F-023](#f-023).

---

### <a id="f-005"></a>F-005 — Systemic Governance & Privacy Leakage Across Projections, Filters, Auto-APIs & PoR
- **Unique finding ID:** `F-005`
- **Category:** Governance, Privacy & Lineage
- **Severity:** **Critical**
- **Description:** Five compounding flaws make governance enforcement illusory: (1) governance checks emit non-blocking `GovernanceFinding` items so `modelable validate` exits `0` (`workspace_errors: []`) on downgraded or omitted PII/secret fields; (2) when `Hop1Omitted` drops `@pii` / `@classification("secret")`, `Hop2Public` downstream receives zero governance findings; (3) `pv.where` filters referencing `@pii`/`secret` fields (`where s.taxId == "US-999"`) are never inspected (`governance/checker.py:30-255`), letting sensitive records leak cleanly; (4) `auto projections { reply }` fails open (`planner/planner.py:114-125`), excluding only `@server` on `request` while publishing `@pii` and `secret` fields (`taxId`, `contactEmail`, `bankAccount`) directly into REST OpenAPI/JSON Schema contracts unless manually excluded; (5) `_has_entity_permission` (`governance/checker.py:133-135`) ignores `grant.principal`, and `x-modelable-por` (`governance/por.py:5-46`) is unsigned (`"issuer": "modelable-registry.local"`, `"issuedAt": "1970-01-01T00:00:00Z"`).
- **Evidence:**
  - Code: [governance/checker.py](../../cli/src/modelable/governance/checker.py#L30-L255), [planner/planner.py](../../cli/src/modelable/planner/planner.py#L114-L125), [governance/por.py](../../cli/src/modelable/governance/por.py#L5-L46).
  - Measured in [results/05_governance_results.json](results/05_governance_results.json#L1-L1354): `workspace_errors: []`; `Hop1Omitted.maskedTax` has `"pii": false, "classification": null` across plan, JSON Schema (`{}`), OpenAPI (`{}`), ODCS (`modelableType: unknown`), OpenMetadata; `Hop2Public` has 0 governance findings; `DowngradedView` emits `"classification": "open"`; `SecretFiltered` has 0 findings; `SupplierReply@1` exposes `taxId`, `contactEmail`, `bankAccount`.
- **Reproduction steps:** Run [scripts/05_governance_lineage_leakage.py](scripts/05_governance_lineage_leakage.py).
- **Affected requirements:** Section 8 (Sensitive fields in projections), Section 10 (Data classification, access propagation, preventing confidential data in public contracts).
- **Affected implementation files:** [governance/checker.py](../../cli/src/modelable/governance/checker.py), [planner/planner.py](../../cli/src/modelable/planner/planner.py), [governance/por.py](../../cli/src/modelable/governance/por.py), [compiler/workspace.py](../../cli/src/modelable/compiler/workspace.py).
- **Failure conditions:** Any enterprise team using `auto projections`, multi-hop projections (`pick`/`omit`/computed), or projection `where` predicates on domains containing `@pii` or `@classification("restricted"|"secret")`.
- **Business and technical consequences:** Silent regulatory/GDPR/PCI/SOC2 exposure of tax IDs, bank accounts, and personal data in public APIs and analytics schemas, plus easily forged local proof-of-record headers.
- **Recommended remediation:** Fail open -> fail closed (`auto projections` must exclude `@pii` and `>= confidential` from `reply`/`event` by default unless explicitly opted in); propagate taint from source fields AND `where` predicates through all projection hops automatically; escalate classification downgrades/omissions to blocking workspace validation errors (configurable only per policy); validate grant `principal` matching; cryptographically sign PoR envelopes with real key identity and timestamps.
- **Credible alternatives:** Require explicit projection allowlists (`pick`) instead of wildcard `auto projections` for external contracts, and compute security tags purely bottom-up from lineage graph roots.
- **Acceptance criteria:** `Hop2Public`, `DowngradedView`, `SecretFiltered`, and default `SupplierReply` all either inherit upper-bound classification/PII taint or fail `modelable validate` strictly.
- **Required regression tests:** Multi-hop taint, `where`-predicate taint, principal-mismatch access checks, and `auto projections` exclusion invariants verified in CI across JSON Schema, OpenAPI, ODCS, and OpenMetadata.
- **Dependencies on other findings:** Linked to [F-012](#f-012), [F-022](#f-022).

---

### <a id="f-006"></a>F-006 — Cross-Language JSON Wire Incompatibility & Silent Data Corruption
- **Unique finding ID:** `F-006`
- **Category:** Polyglot Generation / Runtime Serialization Conformance
- **Severity:** **Critical**
- **Description:** Language emitters make mutually incompatible runtime serialization choices over canonical JSON payloads without shared conformance tests: (1) TypeScript emits `number` for `i64` (corrupting `9007199254740995` to `9007199254740996` above `Number.MAX_SAFE_INTEGER`) and fails `JSON.stringify` with `TypeError` on `BigInt` fields (`epochNanoseconds`); (2) C# `System.Text.Json` expects `PascalCase` (`MovementId`) when `JsonPropertyName` canonical `camelCase` (`movementId`) arrives, raising `JsonException`; (3) Go uses pointer fields with `json:",omitempty"` (`*string`), silently dropping explicit `null` values on re-serialization; (4) Python dataclasses store native `uuid.UUID` objects so `json.dumps(dataclasses.asdict(obj))` raises `TypeError: Object of type UUID is not JSON serializable`.
- **Evidence:**
  - Code: [emitters/typescript.py](../../cli/src/modelable/emitters/typescript.py), [emitters/csharp.py](../../cli/src/modelable/emitters/csharp.py), [emitters/go.py](../../cli/src/modelable/emitters/go.py), [emitters/python.py](../../cli/src/modelable/emitters/python.py), [wire-format-contract.md](../../docs/wire-format-contract.md).
  - Measured in [results/04_polyglot_results.json](results/04_polyglot_results.json) (`cross_language_roundtrips`):
    - Node/TS: `9007199254740995` became `9007199254740996`; `BigInt` threw `TypeError: Do not know how to serialize a BigInt`.
    - C#: `JsonException` on canonical `camelCase` payload.
    - Go: `"note": null` vanished on `json.Marshal` round-trip.
    - Python: `TypeError: Object of type UUID is not JSON serializable`.
- **Reproduction steps:** Run `cross_language_roundtrips` in [scripts/04_polyglot_compile_and_roundtrip.py](scripts/04_polyglot_compile_and_roundtrip.py).
- **Affected requirements:** Section 7 (Numeric precision/overflow, optional/nullable/absent values, UUID representations, JSON round-trip equivalence).
- **Affected implementation files:** [emitters/typescript.py](../../cli/src/modelable/emitters/typescript.py), [emitters/csharp.py](../../cli/src/modelable/emitters/csharp.py), [emitters/go.py](../../cli/src/modelable/emitters/go.py), [emitters/python.py](../../cli/src/modelable/emitters/python.py), [emitters/java.py](../../cli/src/modelable/emitters/java.py), [emitters/rust.py](../../cli/src/modelable/emitters/rust.py).
- **Failure conditions:** Passing any inventory payload containing `i64` counters/timestamps, nullable fields, or UUID keys between services written in TS, C#, Go, and Python.
- **Business and technical consequences:** Silent financial/inventory ID & quantity corruption (`i64` rounding), dropped explicit `null` updates (causing partial-patch/merge bugs), and runtime deserialization outages across polyglot microservices.
- **Recommended remediation:** Standardize one exact JSON wire specification (string-encoded `i64`/`decimal` across JSON targets per IEEE-754 safety, explicit `[JsonPropertyName]`/`serde` field renames, distinct Go three-state wrapper or omission only on absent non-nullable vs explicit `null`, and custom `to_json`/`from_json` serde helpers or Pydantic/annotated serializers in Python).
- **Credible alternatives:** Limit Modelable codegen for wire formats to Protobuf/Avro/OpenAPI schemas and delegate language bindings to mature ecosystem generators (`buf`, `openapi-generator`, `quicktype`).
- **Acceptance criteria:** Every target passes an automated Docker/multi-runtime round-trip matrix testing boundary `i64`, `decimal`, `UUID`, `timestamp`, `duration`, `null`, and omitted optional fields without precision loss or runtime exceptions.
- **Required regression tests:** Cross-language golden payload conformance suite (`Python <-> TS <-> C# <-> Go <-> Java <-> Rust <-> JSON Schema`).
- **Dependencies on other findings:** Tied to [F-007](#f-007), [F-008](#f-008), [F-024](#f-024).

---

### <a id="f-007"></a>F-007 — Broken JSON Schema `$defs` Pointers, Unenforced Decimal Precision & Invalid Avro Output
- **Unique finding ID:** `F-007`
- **Category:** Polyglot Emitters / Schema Targets
- **Severity:** **Critical**
- **Description:** Schema-exchange emitters produce syntactically or semantically broken schemas: (1) `emitters/_schema_mapping.py:250` generates JSON Schema `$ref` values pointing to `/$defs/<domain>.<Model>.v1` instead of matching the generated `$defs` keys (or omits sibling definitions from per-model files), crashing Python `jsonschema.Draft202012Validator` (`PointerToNowhere`); (2) JSON Schema represents `decimal(p, s)` without precision/scale regex or bounds, accepting `"99999999999999999999.123456789"` against `decimal(12, 4)`; (3) `emitters/avro.py` re-emits duplicate named fixed type `ModelableDuration` within a record and emits `"type": ["null", "int"], "default": 5` (violating Avro's rule that a union's default must match the *first* branch `null`).
- **Evidence:**
  - Code: [emitters/_schema_mapping.py](../../cli/src/modelable/emitters/_schema_mapping.py#L250), [emitters/avro.py](../../cli/src/modelable/emitters/avro.py), [emitters/json_schema.py](../../cli/src/modelable/emitters/json_schema.py).
  - Measured in [results/04_polyglot_results.json](results/04_polyglot_results.json):
    - `json_schema`: `StockMovement.v1.json` raised `_WrappedReferencingError: PointerToNowhere: '/$defs/inventory.Warehouse.v1' does not exist`; `Dimensions.v1.json` validated `"99999999999999999999.123456789"` as valid for `decimal(12,4)`.
    - `avro`: `Timers.v1.avsc` contained two `"name": "ModelableDuration"` fixed definitions (`["fixed", ..., 12]`) and `["null", "int"]` + `"default": 5`.
- **Reproduction steps:** Run `json_schema` and `avro` checks in [scripts/04_polyglot_compile_and_roundtrip.py](scripts/04_polyglot_compile_and_roundtrip.py).
- **Affected requirements:** Section 7 (JSON Schema, Avro, decimal precision, validation behavior).
- **Affected implementation files:** [emitters/_schema_mapping.py](../../cli/src/modelable/emitters/_schema_mapping.py), [emitters/json_schema.py](../../cli/src/modelable/emitters/json_schema.py), [emitters/avro.py](../../cli/src/modelable/emitters/avro.py).
- **Failure conditions:** Any model containing nested references compiled to JSON Schema or containing two durations / optional default integer fields compiled to Avro.
- **Business and technical consequences:** JSON Schema validators crash on nested inventory schemas or silently accept overflowing currency/weight decimals; Confluent/Kafka Avro Schema Registry rejects generated `.avsc` files on registration.
- **Recommended remediation:** Bundle all transitively referenced model definitions into `$defs` (or emit valid relative `$ref` filenames matching emitted paths) and enforce decimal `(precision - scale, scale)` pattern constraints in JSON Schema; deduplicate named Avro types (emitting string reference `"ModelableDuration"` after first declaration or logical types) and reorder nullable Avro union branches when a non-null default is present (`[T, "null"]` or reject non-null default on nullable).
- **Credible alternatives:** Use standard Avro `decimal` (`bytes` logicalType) and ISO-8601 duration strings or standard schema validators in CI.
- **Acceptance criteria:** `Draft202012Validator.check_schema` + instance validation pass with zero `PointerToNowhere` errors and reject decimal overflow; `avro`/`fastavro` parses all emitted `.avsc` schemas cleanly.
- **Required regression tests:** Automated validation against real `jsonschema` (`check_schema` + negative overflow tests) and `fastavro.schema.load_schema` in `pytest`.
- **Dependencies on other findings:** Related to [F-006](#f-006), [F-024](#f-024).

---

### <a id="f-008"></a>F-008 — Native Toolchain Compilation Failures in TypeScript, Rust, Java, Python & Protobuf
- **Unique finding ID:** `F-008`
- **Category:** Polyglot Emitters / Compiler Integration
- **Severity:** **High**
- **Description:** Generated code fails native typecheckers/compilers under realistic naming, projection, and keyword conditions: (1) TypeScript `_iface_to_artifact_id` (`emitters/typescript.py:122-135`) splits multi-word domain names incorrectly (`product_catalog` -> `./product.CatalogSku.v1` instead of `./product_catalog.Sku.v1`), failing `tsc`; (2) Rust emits metadata/projection structs requiring `Default` (`#[derive(Default)]` or missing on nested members) causing `cargo check` `E0277` failures; (3) Java & Python emit reserved keywords (`class`) unescaped (`String class,`, `class: str`), failing `javac` and Python syntax compilation; (4) Protobuf fails `protoc` on case-insensitive/camelCase enum collisions (`standard_ship`, `standardShip`) and middle-field tag reservation collisions when deleting field `b` without shifting tags.
- **Evidence:**
  - Code: [emitters/typescript.py](../../cli/src/modelable/emitters/typescript.py#L122-L135), [emitters/rust.py](../../cli/src/modelable/emitters/rust.py), [emitters/java.py](../../cli/src/modelable/emitters/java.py), [emitters/python.py](../../cli/src/modelable/emitters/python.py), [emitters/protobuf.py](../../cli/src/modelable/emitters/protobuf.py).
  - Measured in [results/04_polyglot_results.json](results/04_polyglot_results.json):
    - `probe_compile`: `tsc` `rc=1` (`TS2307: Cannot find module './product.CatalogSku.v1'`); `cargo check --offline` `rc=101` (4 `E0277` errors on `InventoryStockMovementDbV1Metadata: Default`); `protoc` middle-field deletion `rc=1` (`field b uses reserved protobuf field number 2`).
    - `keyword_edge`: `javac` `rc=1` (`String class,`), `py_compile` `rc=1` (`class: str`), `protoc` `rc=1` (duplicate case/snake enum symbol).
- **Reproduction steps:** Run [scripts/04_polyglot_compile_and_roundtrip.py](scripts/04_polyglot_compile_and_roundtrip.py).
- **Affected requirements:** Section 7 (Build/compile generated artifacts, reserved keywords, naming collisions, wire/enum evolution).
- **Affected implementation files:** [emitters/typescript.py](../../cli/src/modelable/emitters/typescript.py), [emitters/rust.py](../../cli/src/modelable/emitters/rust.py), [emitters/java.py](../../cli/src/modelable/emitters/java.py), [emitters/python.py](../../cli/src/modelable/emitters/python.py), [emitters/protobuf.py](../../cli/src/modelable/emitters/protobuf.py), [emitters/naming.py](../../cli/src/modelable/emitters/naming.py).
- **Failure conditions:** Multi-word `snake_case` domains (standard in enterprise inventory like `product_catalog`), Rust metadata structs, fields named `class`/`type`/`import`, and deleting non-trailing fields in Protobuf.
- **Business and technical consequences:** Generated contract packages fail CI builds immediately unless teams rename domain concepts around compiler quirks.
- **Recommended remediation:** Carry structured `(domain, name, version)` symbol IDs directly to TS import resolution instead of heuristic identifier string splitting; emit valid Rust `Default` bounds or remove uncompilable derives; maintain complete per-language keyword-escaping tables (`@JsonProperty("class")` + `class_`/`clazz`) and preserve explicit stable field tag numbers rather than positional indexing in Protobuf.
- **Credible alternatives:** Restrict generated language targets to interfaces/types backed by established schema compilers (`protoc`, `openapi-typescript`, `pydantic-datamodel-codegen`).
- **Acceptance criteria:** `tsc --noEmit`, `cargo check`, `javac`, `python -m py_compile`, `dotnet build`, `go build`, and `protoc` all exit `0` across multi-word domains, keyword-edge suites, and mid-struct deletion evolution tests.
- **Required regression tests:** Native compiler invocation CI gate for every language target on every golden fixture + adversarial identifier corpus.
- **Dependencies on other findings:** Related to [F-006](#f-006), [F-011](#f-011), [F-024](#f-024).

---

### <a id="f-009"></a>F-009 — Persistence DDL Defects & Absence of Safe Data Migration Support
- **Unique finding ID:** `F-009`
- **Category:** Persistence & Migrations
- **Severity:** **High**
- **Description:** SQL generation fails both relational type consistency and real database evolution: (1) `sql-postgres` emits `warehouse_id TEXT NOT NULL` with `FOREIGN KEY (warehouse_id) REFERENCES warehouse_db (warehouse_id)` even when `warehouse_db.warehouse_id` is `UUID`, which PostgreSQL rejects at DDL execution; (2) `sql-clickhouse` emits `ORDER BY tuple()` when clustering/key overlay clauses are omitted, which fails or degrades severely on `MergeTree`; (3) DDL emission only covers `CREATE TABLE IF NOT EXISTS` (initial schema creation), while cross-domain model moves cannot even be planned (`ERROR migration plan requires refs from the same model`) and there is no expand-and-contract DDL sequencing, backfill orchestration, or lock-safe `ALTER TABLE` analysis.
- **Evidence:**
  - Code: [emitters/sql.py](../../cli/src/modelable/emitters/sql.py), [emitters/sql_plan.py](../../cli/src/modelable/emitters/sql_plan.py).
  - Measured in [results/04_polyglot_results.json](results/04_polyglot_results.json) (`sql-postgres`, `sql-clickhouse`) and [results/02_evolution_matrix.json](results/02_evolution_matrix.json#L181-L185) (`4_move_entity_migration`). *(Note: live Postgres/ClickHouse daemon execution was blocked because Docker/DB services were not run.)*
- **Reproduction steps:** Run `wire_probe_compile` in [scripts/04_polyglot_compile_and_roundtrip.py](scripts/04_polyglot_compile_and_roundtrip.py) and `4_move_entity_migration` in [scripts/02_evolution_matrix.py](scripts/02_evolution_matrix.py).
- **Affected requirements:** Section 9 (Primary/foreign keys, database types, schema evolution, expand-and-contract migrations, mixed-version deployments).
- **Affected implementation files:** [emitters/sql.py](../../cli/src/modelable/emitters/sql.py), [emitters/sql_plan.py](../../cli/src/modelable/emitters/sql_plan.py), migration planner modules.
- **Failure conditions:** Generating Postgres DDL for `ref<Target>` relationships, generating ClickHouse DDL without explicit `ORDER BY` overlays, or upgrading production relational schemas across versions.
- **Business and technical consequences:** DDL scripts fail on real PostgreSQL clusters; mixed-version deployments risk table locks, dropped columns, or broken foreign keys unless DBAs manually author and govern migrations outside Modelable.
- **Recommended remediation:** Resolve referenced target PK column types for `ref<>` FKs (emitting `UUID` when target PK is `UUID`), require explicit `ORDER BY` keys or emit PK-based `ORDER BY` in ClickHouse, and scope SQL support explicitly to initial/reference DDL + Liquibase/Flyway/Atlas diff integration rather than claiming migration automation.
- **Credible alternatives:** Use Atlas, Flyway, Liquibase, or Alembic as the sole owner of relational schema diffs and online expand/contract migrations.
- **Acceptance criteria:** Generated Postgres and ClickHouse DDL execute cleanly against containerized PostgreSQL and ClickHouse instances in CI, with matching PK/FK column types.
- **Required regression tests:** Live database container tests (`postgres`, `clickhouse`) validating generated DDL + foreign keys + inserts.
- **Dependencies on other findings:** Related to [F-003](#f-003), [F-023](#f-023).

---

### <a id="f-010"></a>F-010 — Critical False-Negative Compatibility Assessments Across Contracts, Constraints & Wire Layout
- **Unique finding ID:** `F-010`
- **Category:** Model & Contract Evolution / False Negatives
- **Severity:** **Critical**
- **Description:** `check_model_version_compatibility` and `modelable diff` silently report **`compatible` (`rc=0`)** on changes that break producers, wire decoders, consumers, or business invariants:
  1. Tightening CEL invariants (e.g., `check(self.qty >= 0)` -> `check(self.qty >= 10)`).
  2. Reordering fields in Protobuf (`a, b` -> `b, a`) when positional tag assignment shifts wire field numbers `1` and `2`.
  3. Changing projection `source` mapping (`s.id -> s.legacyId`) or computed expression logic (`qty * 1` -> `qty * 100`).
  4. Adding a **required** field to an API request contract (`CreateReq`).
  5. Keeping a `ref<Target>` referencing a `Target` whose new version introduces breaking changes.
  6. Changing field `default` values silently (consumers/producers disagree on omitted values).
- **Evidence:**
  - Code: [compat/diff.py](../../cli/src/modelable/compat/diff.py#L56-L455).
  - Measured in [results/02_evolution_matrix.json](results/02_evolution_matrix.json): `8_default_changed` (`status: compatible`, `- no changes`), `12_ref_to_breaking_target` (`compatible`), `14a_constraint_tightened` (`compatible`), `14b_protobuf_field_reorder` (`compatible`), `14c` `OrderView` (`source_remapped` + `expression_changed` -> `compatible`) & `CreateReq` (required field added -> `api_compat: compatible`).
- **Reproduction steps:** Run [scripts/02_evolution_matrix.py](scripts/02_evolution_matrix.py).
- **Affected requirements:** Section 5 (False-negative compatibility checks, semantic/behavioral breaking detection, wire/consumer/request vs response directionality).
- **Affected implementation files:** [compat/diff.py](../../cli/src/modelable/compat/diff.py), [compat/checker.py](../../cli/src/modelable/compat/checker.py).
- **Failure conditions:** Any independent team trusting `modelable validate` / `modelable diff` in CI as an automated compatibility gate.
- **Business and technical consequences:** Silent wire corruption (swapped Protobuf fields), 100x quantity miscalculations (silent projection expression edits), rejected API requests/stored events, and outages across uncoordinated microservices.
- **Recommended remediation:** Model directional compatibility explicitly by contract role (request vs reply vs event vs persistence); fail on constraint tightening for write/request/storage contracts and constraint loosening for read contracts; track explicit field IDs instead of source declaration order in Protobuf; flag projection expression/source changes as semantic breaking; flag default mutations and transitive target breaks.
- **Credible alternatives:** Rely on `buf breaking` for Protobuf wire rules, OpenAPI diff tools for HTTP request/response asymmetry, and explicit contract version bumps (`@v2`) for semantic/expression changes.
- **Acceptance criteria:** Every one of the 6 scenarios above is flagged as `breaking` (or `warn`/role-specific error) in `diff`, `validate`, and CI compat gates.
- **Required regression tests:** Automated directional compatibility matrix covering read/write/full/protobuf/json/avro profiles on all 6 categories.
- **Dependencies on other findings:** Paired with [F-011](#f-011), [F-012](#f-012).

---

### <a id="f-011"></a>F-011 — Compatibility False Positives & Inverted `fwd_check`/`full_check` Gate Profiles
- **Unique finding ID:** `F-011`
- **Category:** Model & Contract Evolution / False Positives
- **Severity:** **High**
- **Description:** Simultaneously, Modelable falsely blocks valid non-breaking evolutions AND inverts check directions: (1) adding a required field **with a default**, lossless widening (`i32 -> i64`, `binary(16) -> binary`, `decimal(10,2) -> decimal(12,2)`), additive inline or nested-array enum additions, and removing `@pii` metadata all trigger `breaking` errors under `(additive)`; (2) `commands/validate_compat.py:130-140` swaps check direction for `fwd_check`/`full_check`, causing an additive optional Protobuf field (`note?: string`) to fail with `rc=1` reporting bogus `removed_field` + `removed_field_not_reserved` findings.
- **Evidence:**
  - Code: [commands/validate_compat.py](../../cli/src/modelable/commands/validate_compat.py#L130-L140), [compat/diff.py](../../cli/src/modelable/compat/diff.py#L56-L455).
  - Measured in [results/02_evolution_matrix.json](results/02_evolution_matrix.json): `1c_add_required_with_default` (`validate_rc=1`, `breaking`), `5a_type_widen_i32_i64` (`validate_rc=1`, `breaking`), `5b_binary_fixed_to_var` (`validate_rc=1`, `breaking`), `6a_decimal_widen` (`validate_rc=1`, `breaking`), `9a_inline_enum_add` (`validate_rc=1`, `breaking`), `9c_nested_array_semantic_enum_add` (`validate_rc=1`, `breaking`), `16a` (`@pii` removal = `breaking`), and `15` (`fwd_check` & `full_check` rejected additive `note?: string` with `rc=1`, `removed_field` / `removed_field_not_reserved`).
- **Reproduction steps:** Run `1c`, `5a`, `5b`, `6a`, `9a`, `9c`, `15`, and `16a` in [scripts/02_evolution_matrix.py](scripts/02_evolution_matrix.py).
- **Affected requirements:** Section 5 (Backward/forward compatibility accuracy, avoiding false positives that stall daily evolution).
- **Affected implementation files:** [commands/validate_compat.py](../../cli/src/modelable/commands/validate_compat.py), [compat/diff.py](../../cli/src/modelable/compat/diff.py).
- **Failure conditions:** Routine schema growth (widening quantities/decimals, extending enum states inside collections, checking forward/full compatibility in CI).
- **Business and technical consequences:** False `breaking` errors force unnecessary major version proliferation across teams or train developers to label every release `(breaking)` and ignore compatibility tooling.
- **Recommended remediation:** Fix `old`/`new` argument order for `fwd_check` and `full_check` in `validate_compat.py`; distinguish read-compatibility vs write-compatibility per numeric/decimal/enum change and target wire rules (e.g., `i32 -> i64` backward-readable in Protobuf/JSON, non-breaking open-enum handling, format-specific default rules for Avro vs Protobuf).
- **Credible alternatives:** Adopt format-native compatibility engines (Avro Schema Registry modes, Protobuf `buf breaking`) wrapped in target-specific profiles.
- **Acceptance criteria:** Additive optional fields pass `backward`, `forward`, and `full` checks; format-specific safe widenings and container-nested additive enums match a documented target compatibility truth table.
- **Required regression tests:** Exhaustive matrix tests over `old -> new` and `new -> old` checks for Avro, Protobuf, JSON Schema, and OpenAPI.
- **Dependencies on other findings:** Paired with [F-010](#f-010).

---

### <a id="f-012"></a>F-012 — Single-Hop Dependency Impact Analysis & Missing Non-Structural Diff Propagation
- **Unique finding ID:** `F-012`
- **Category:** Lineage & Impact Analysis
- **Severity:** **High**
- **Description:** `find_dependents` / `analyze_impact` (`compat/checker.py:554-629`) only walks immediate 1-hop dependents (`Hop1`), failing to traverse transitive projections (`Hop2`) or detect impact when PII classification or field presence changes without a structural type break.
- **Evidence:**
  - Code: [compat/checker.py](../../cli/src/modelable/compat/checker.py#L554-L629).
  - Measured in [results/02_evolution_matrix.json](results/02_evolution_matrix.json) (`17_transitive_impact`): `find_dependents` returned only `Hop1`, omitting `Hop2`; `analyze_impact` labeled the impact `affected` rather than `broken` and missed `pii_changed` and `presence_changed`.
- **Reproduction steps:** Run case `17_transitive_impact` in [scripts/02_evolution_matrix.py](scripts/02_evolution_matrix.py).
- **Affected requirements:** Section 10 (Field-level lineage, transitive lineage, impact analysis, consumer discovery).
- **Affected implementation files:** [compat/checker.py](../../cli/src/modelable/compat/checker.py), [registry/resolver.py](../../cli/src/modelable/registry/resolver.py), [planner/lineage.py](../../cli/src/modelable/planner/lineage.py).
- **Failure conditions:** Multi-hop derived views, cross-domain read models, and analytical pipelines layered over upstream projections.
- **Business and technical consequences:** Downstream teams several hops away are not notified of breaking upstream changes, nullable relaxations, or PII additions.
- **Recommended remediation:** Compute transitive reverse-dependency closure (with cycle detection) across models, projections, and APIs, propagating severity and governance diffs hop-by-hop to all downstream leaves.
- **Credible alternatives:** Build one unified workspace DAG over `(domain, declaration, version, field)` edges powering both lineage and impact queries.
- **Acceptance criteria:** Given `Src -> Hop1 -> Hop2 -> Api`, breaking or governance mutations in `Src` identify `Hop1`, `Hop2`, and `Api` with exact propagated severity and field-level path.
- **Required regression tests:** Multi-hop DAG impact test (3+ hops including diamond joins and governance flag mutations).
- **Dependencies on other findings:** Connected to [F-005](#f-005), [F-010](#f-010), [F-018](#f-018).

---

### <a id="f-013"></a>F-013 — Silent Syntax Drops, Header `version=0`, `nullable` Field Collision & Signature Collision
- **Unique finding ID:** `F-013`
- **Category:** Compiler / Grammar & IR Correctness
- **Severity:** **Critical**
- **Description:** Four fundamental parser/transformer/hashing defects corrupt IR and contract identity without failing loudly: (1) top-level `projection` declarations outside `domain { ... }` are silently dropped (`errors: [], warnings: []`); (2) `entity Foo @ 1` omitting `(additive)|(breaking)` parses with `version = 0` before semantic rejection; (3) a field named `nullable` (`nullable: string`) unintentionally sets `field.nullable = True` due to transformer token collision; (4) SHA-256 contract signatures (`registry/signature.py:8-34`) collapse `fixed_binary(16)`, `fixed_binary(32)`, and `string` to identical digests (`b3c3b20a3a4c643aa807f1e130b831eb5349d616e3a3e48e360aa044d6d4410f`).
- **Evidence:**
  - Code: [grammar/modelable.lark](../../cli/src/modelable/grammar/modelable.lark#L1-L377), [registry/signature.py](../../cli/src/modelable/registry/signature.py#L8-L34).
  - Measured in [results/06_security_results.json](results/06_security_results.json#L30-L48):
    - `5a_top_level_projection_dropped`: `"errors": [], "warnings": [], "projections_in_ir": {"d": []}`.
    - `5b_header_version0_and_nullable_name`: `"parsed_version": 0`, `"nullable_field_is_nullable": true`.
    - `5c_fixed_binary_signature_collision`: `Bin16_sig == Bin32_sig == StrF_sig == "b3c3b20a3a4c643aa807f1e130b831eb5349d616e3a3e48e360aa044d6d4410f"`.
- **Reproduction steps:** Run `5a`, `5b`, `5c` in [scripts/06_security_adversarial.py](scripts/06_security_adversarial.py).
- **Affected requirements:** Section 12 (Grammar, AST/IR, type system, determinism, diagnostics), Section 14 (Artifact integrity & canonical digest).
- **Affected implementation files:** [grammar/modelable.lark](../../cli/src/modelable/grammar/modelable.lark), transformer module under `parser/`, [registry/signature.py](../../cli/src/modelable/registry/signature.py).
- **Failure conditions:** Common author mistakes (top-level projection, field named `nullable`), or hashing models using `fixed_binary(N)` vs `string` / differing fixed lengths.
- **Business and technical consequences:** Silent loss of authored API/event contracts (`5a`), bogus nullability (`5b`), and cryptographic digest collisions masking breaking binary-length changes (`5c`).
- **Recommended remediation:** Reject top-level declarations outside `domain` in grammar (or fail parse cleanly); disambiguate transformer node children explicitly by rule rather than string/child scanning; serialize full type AST discriminators and lengths (`fixed_binary`, `length`, `decimal`, `precision`, `scale`) deterministically in canonical signatures.
- **Credible alternatives:** Replace ad-hoc Lark tree walking with typed parser combinators or a recursive-descent parser directly building typed AST nodes.
- **Acceptance criteria:** Top-level `projection` raises a parse error; `nullable: string` parses `nullable=False`; `Bin16`, `Bin32`, and `StrF` produce three distinct canonical SHA-256 digests.
- **Required regression tests:** Grammar round-trip + negative parse corpus + distinct-digest invariant tests over every primitive & parameterized type constructor.
- **Dependencies on other findings:** Related to [F-014](#f-014), [F-020](#f-020).

---

### <a id="f-014"></a>F-014 — CEL Comment Truncation Bug & Hyphenated Identifier `FacetError` Crash
- **Unique finding ID:** `F-014`
- **Category:** Compiler / Expressions & Facet Normalization
- **Severity:** **High**
- **Description:** Two runtime bugs break valid expressions and identifiers: (1) `expressions/cel.py:59-62` strips inline comments with naive `expr.find("//")`, truncating string literals containing URLs such as `e.url == "https://example.com"` into invalid CEL (`CEL001: parse error: unexpected token ':'`); (2) `modelable validate` throws an unhandled `FacetError` exception (exit crash, not diagnostic) on hyphenated domain or field names (e.g., `multi-word.KeywordEntity@1#stock-qty`) even when no `modelable.facets.json` exists.
- **Evidence:**
  - Code: [expressions/cel.py](../../cli/src/modelable/expressions/cel.py#L58-L62), [facets.py](../../cli/src/modelable/facets.py#L370-L435).
  - Measured in [results/06_security_results.json](results/06_security_results.json#L49-L52) (`5d_cel_url_string_stripped`: `"CEL001: parse error: unexpected token ':'"`) and [results/01_compile_matrix.json](results/01_compile_matrix.json#L230-L246) (`hyphen_crash`: `FacetError: invalid field facet subject reference: 'multi-word.KeywordEntity@1#stock-qty'`).
- **Reproduction steps:** Run `01b_compile_all_targets.py` (`hyphen-crash` workspace) and case `5d` in `06_security_adversarial.py`.
- **Affected requirements:** Section 11 (Error recovery, diagnostics), Section 4/8 (CEL business constraints & computed projections).
- **Affected implementation files:** [expressions/cel.py](../../cli/src/modelable/expressions/cel.py), [facets.py](../../cli/src/modelable/facets.py).
- **Failure conditions:** Any constraint/projection comparing URLs (`"https://..."`) or any workspace using hyphens in quoted domain/field names.
- **Business and technical consequences:** Valid webhook/API URL constraints cannot compile, and quoted hyphenated identifiers crash compiler/CLI workflows instead of producing structured diagnostics.
- **Recommended remediation:** Tokenize comments as a lexer rule *after* string literal matching in `cel.py`; align facet subject regex validation with legal quoted MDL identifiers (or disallow hyphens at parse time) and catch `FacetError` cleanly into `Diagnostic`.
- **Credible alternatives:** Embed a spec-compliant CEL runtime (`cel-python` / ANTLR CEL) rather than maintaining a custom regex tokenizer.
- **Acceptance criteria:** URL strings `"https://..."` and `"a // b"` parse cleanly inside CEL string tokens; hyphenated names either parse cleanly through facets/plan compilation or report line-numbered `Diagnostic` errors without tracebacks.
- **Required regression tests:** CEL string-literal edge tests (`//`, escaped quotes) + hyphenated identifier end-to-end validation/plan test.
- **Dependencies on other findings:** Related to [F-013](#f-013), [F-019](#f-019).

---

### <a id="f-015"></a>F-015 — Target Admission Gate Excludes Core Enterprise Constructs (19/21 & 13/21 Rejections)
- **Unique finding ID:** `F-015`
- **Category:** Compiler & Polyglot Emitters / Feature Support
- **Severity:** **High**
- **Description:** Realistic enterprise inventory models using composite keys, CEL constraints, unions, and `enum projection` fail admission gates across almost all targets: 19/21 targets rejected `workspace/full` (`composite-keys`, `constraints`, `unions`), and 13/21 targets (`sql-*`, `protobuf`, `grpc`, `avro`, `odcs`, `dbt-yaml`, `openlineage`, `openmetadata`, `markdown`, `fhir-profile`, `registry`, `event-sink`) failed `EMIT007` even on the minimal `polyglot-probe` workspace because of a single `enum projection` field (`product_catalog.Sku@1.state`).
- **Evidence:**
  - Code: [emitters/targets.py](../../cli/src/modelable/emitters/targets.py#L38-L230).
  - Measured in [results/01_compile_matrix.json](results/01_compile_matrix.json#L5-L442): `full_compile` had 19/21 `rc=1` admission errors (the remaining 2 timed out >45s); `probe_compile` failed 13/21 with `ERROR EMIT007: ... does not support enum-projection-typed fields ('product_catalog.PublicItemState@1')`.
- **Reproduction steps:** Run [scripts/01b_compile_all_targets.py](scripts/01b_compile_all_targets.py).
- **Affected requirements:** Section 3 (Do not simplify domain model; composite keys, constraints, unions, enum projections), Section 7 (Equivalent contracts across all targets).
- **Affected implementation files:** [emitters/targets.py](../../cli/src/modelable/emitters/targets.py), lowering/planner passes prior to emission.
- **Failure conditions:** Compiling non-trivial multi-domain workspaces across Postgres, Kafka/Avro, gRPC/Protobuf, analytics, and language SDK targets simultaneously.
- **Business and technical consequences:** Teams cannot maintain a single model for both APIs, DBs, and streams; either they strip keys/unions/constraints/enum-projections down to lowest-common-denominator structs or abandon Modelable for half their stack.
- **Recommended remediation:** Lower higher-level constructs in planner IR prior to emission (e.g., materialize `enum projection` as an explicit target enum, lower `union` to discriminated wrappers/`oneof` in Protobuf/`serde` tagged enums in Rust/TS, emit composite `PRIMARY KEY (a, b)` cleanly in SQL, and downgrade un-expressible runtime CEL checks to warnings or target validators rather than hard admission failure).
- **Credible alternatives:** Explicitly declare target-feature compatibility profiles (wire vs DB vs domain) and filter projection targets rather than blocking whole-workspace compilation.
- **Acceptance criteria:** `workspace/full` compiles cleanly without admission rejection on all core API, event, SQL, and language targets.
- **Required regression tests:** Full reference workspace compilation gate across all supported core targets.
- **Dependencies on other findings:** Related to [F-007](#f-007), [F-019](#f-019), [F-022](#f-022).

---

### <a id="f-016"></a>F-016 — Git Merge Conflicts & ID/Enum Number Collisions in Concurrent Branch Development
- **Unique finding ID:** `F-016`
- **Category:** Concurrent & Distributed Evolution
- **Severity:** **High**
- **Description:** Modelable allocates sequential integer registry IDs (`registry-ids.lock`), enum member numbers (`enum-numbers.lock`), and binary state (`.modelable/registry.db`) globally inside the workspace. When two independent teams add concepts on parallel branches, both allocate the same next integer (`2` for both `team_a.WarehouseCode` and `team_b.LotCode`; `3` for both `quarantined` and `damaged` on `inventory.StockState`), causing non-trivial 4-file `git merge` conflicts including an unmergeable binary `.modelable/registry.db`.
- **Evidence:**
  - Measured in [results/03_distributed_concurrency.json](results/03_distributed_concurrency.json#L2-L13):
    - `team-a`: `"team_a.WarehouseCode": 2`, enum `quarantined: 3`.
    - `team-b`: `"team_b.LotCode": 2`, enum `damaged: 3`.
    - `git merge`: `rc=1` with `CONFLICT` in `.modelable/registry.db`, `enum-numbers.lock`, `inventory.mdl`, `registry-ids.lock`.
- **Reproduction steps:** Run `parallel_git_lock_collisions` in [scripts/03_distributed_concurrency.py](scripts/03_distributed_concurrency.py).
- **Affected requirements:** Section 6 (Independent release schedules, git merge conflicts, avoiding centralized bottlenecks).
- **Affected implementation files:** Registry ID allocator, enum lock generator, SQLite `.modelable/registry.db` persistence under `registry/` and CLI compile command.
- **Failure conditions:** Two or more teams compiling/evolving models concurrently on separate Git branches or repos.
- **Business and technical consequences:** Silent wire tag collisions if manually resolved badly (both `quarantined` and `damaged` assigned enum value `3`), constant merge contention on central lockfiles, and binary SQLite files checked into source control.
- **Recommended remediation:** Replace workspace-wide sequential integers with domain-scoped hashes or explicit author-declared field/enum numbers; never commit `.modelable/registry.db` to Git (treat `.modelable/` as derived cache or canonical text JSON sorted by key, allocated via a central CI merge gate or per-domain ID namespace).
- **Credible alternatives:** Adopt Protobuf explicit field numbers (owned in source `.proto` files) and UUID/URN content hashes for entity identity.
- **Acceptance criteria:** Concurrent additions across disjoint domains never touch shared lock files or allocate colliding integer IDs.
- **Required regression tests:** Automated parallel two-branch Git merge simulation across domains.
- **Dependencies on other findings:** Related to [F-017](#f-017), [F-018](#f-018).

---

### <a id="f-017"></a>F-017 — Broken Semver Constraint Matching & Dual-Version Diamond Selection
- **Unique finding ID:** `F-017`
- **Category:** Dependency Resolution & Distribution
- **Severity:** **High**
- **Description:** `resolve_package_manifests` (`package_manifest.py`) exhibits three dependency resolution bugs unsuitable for multi-team package distribution: (1) on a diamond (`app` -> `pkg-a` -> `pkg-c@^1.5.0`, `pkg-b` -> `pkg-c@~1.3.0`), it selects **both `pkg-c@1.3.0` and `pkg-c@1.5.0`** rather than detecting an incompatible diamond or unifying when compatible; (2) caret `^0.2.3` matches `helper@0.9.0` (violating SemVer `0.y.z` breaking-minor rules); (3) `>=1.0.0-alpha` selects `pre@1.0.0-alpha` instead of higher `pre@1.0.0`, and `package_manifest.py:304` rejects standard comma-separated ranges containing whitespace (`>=1.0.0, <1.4.0`).
- **Evidence:**
  - Code: [package_manifest.py](../../cli/src/modelable/package_manifest.py#L280-L330).
  - Measured in [results/03_distributed_concurrency.json](results/03_distributed_concurrency.json#L14-L44): `"diamond_selected": ["app@1.0.0", "pkg-a@1.0.0", "pkg-b@1.0.0", "pkg-c@1.3.0", "pkg-c@1.5.0"]`, `"zero_major_caret_selected": ["helper@0.9.0", "zero-major@1.0.0"]`, `"prerelease_selected": ["pre@1.0.0-alpha", "pre-consumer@1.0.0"]`.
- **Reproduction steps:** Run `diamond_and_semver` in [scripts/03_distributed_concurrency.py](scripts/03_distributed_concurrency.py).
- **Affected requirements:** Section 6 (Diamond dependencies, version ranges, transitive compatibility, reproducible resolution).
- **Affected implementation files:** [package_manifest.py](../../cli/src/modelable/package_manifest.py).
- **Failure conditions:** Multi-repo dependency graphs with shared utility packages (`common`, `money`, `uom`) across teams.
- **Business and technical consequences:** Duplicate conflicting type definitions emitted into shared graphs, unintended `0.x` breaking upgrades, and downgraded prerelease selection.
- **Recommended remediation:** Replace custom string-splitting SemVer logic with a battle-tested PubGrub / `packaging.version` SAT/MVS resolver adhering strictly to SemVer 2.0.0 (`^0.y.z` pinned to minor, prerelease precedence, whitespace stripping in constraints, explicit single-version diamond unification or conflict error).
- **Credible alternatives:** Pin exact versions + SHA-256 lockfiles only (`MVS` / Go module semantics) instead of supporting complex SemVer ranges.
- **Acceptance criteria:** Conflicting diamond constraints either select one satisfying version or fail with an actionable conflict graph; `^0.2.3` rejects `0.3.0+`; `>=1.0.0-alpha` prefers `1.0.0` over `1.0.0-alpha`.
- **Required regression tests:** Full SemVer 2.0.0 & diamond-conflict test suite modeled after Cargo/npm/PubGrub test vectors.
- **Dependencies on other findings:** Related to [F-016](#f-016), [F-018](#f-018).

---

### <a id="f-018"></a>F-018 — Open Range Breaking Barriers, Unbounded Cycle `RecursionError` & Stubbed OCI Registry
- **Unique finding ID:** `F-018`
- **Category:** Dependency Resolution & Distribution
- **Severity:** **High**
- **Description:** Three resolver and distribution weaknesses block multi-version and multi-repo workflows: (1) open references (`catalog.Product @ >=1` or unversioned `ref<catalog.Product>`) error out completely as soon as upstream publishes `@3 (breaking)`, rather than clamping resolution to `@2`; (2) cyclic projection graphs crash `load_workspace` with an unhandled `RecursionError: maximum recursion depth exceeded` instead of emitting a semantic cycle diagnostic; (3) `OCIRegistry.push` (`registry/oci.py:1-30`) is an unimplemented stub raising `OCIRegistryError`.
- **Evidence:**
  - Code: [registry/resolver.py](../../cli/src/modelable/registry/resolver.py#L360-L380), [registry/oci.py](../../cli/src/modelable/registry/oci.py#L1-L30).
  - Measured in [results/03_distributed_concurrency.json](results/03_distributed_concurrency.json#L45-L72):
    - `version_range_workspace_errors`: `"breaking change at version 3 blocks automatic resolution"`.
    - `cyclic_projection`: `"crashed": true`, `"exc_type": "RecursionError"`.
    - `oci_push`: `"exc_type": "OCIRegistryError"`, `"OCI registry support is not implemented for oci://ghcr.io/acme/inv..."`.
- **Reproduction steps:** Run `version_range_cycles_and_snapshots` in [scripts/03_distributed_concurrency.py](scripts/03_distributed_concurrency.py).
- **Affected requirements:** Section 6 (One team's changes blocking unrelated teams, circular dependencies, cross-repo model distribution), Section 12 (Unbounded recursion).
- **Affected implementation files:** [registry/resolver.py](../../cli/src/modelable/registry/resolver.py), [registry/oci.py](../../cli/src/modelable/registry/oci.py), [planner/lineage.py](../../cli/src/modelable/planner/lineage.py), [compiler/workspace.py](../../cli/src/modelable/compiler/workspace.py).
- **Failure conditions:** An upstream domain releases `@3 (breaking)` while consumers rely on open `>=1` references; two teams accidentally introduce a mutual projection dependency; or organizations attempt standard OCI container-registry contract distribution.
- **Business and technical consequences:** Upstream breaking releases immediately break compilation in unrelated consumer teams (`version_range_barrier`); mutual projection typos crash compilers/LSP servers; standard OCI artifact pipelines are non-functional.
- **Recommended remediation:** Clamp open ranges (`>=1`) at the highest compatible version prior to `@breaking` (or require explicit upper bounds / lockfiles); enforce cycle detection (`visited`/`visiting` sets) across projection lineage and reference resolution to emit clear cycle diagnostics; either implement ORAS/OCI transport cleanly or remove `oci://` claims from docs/CLI until built.
- **Credible alternatives:** Pin consumer `ref<>` declarations explicitly to major compatible versions or resolve exclusively against immutable lockfiles (`registry.lock`).
- **Acceptance criteria:** Publishing `@3 (breaking)` leaves `@>=1` consumers resolving cleanly to `@2` (with warning); cyclic projections report structured `SEM` cycle diagnostics; `oci://` either passes integration tests or is removed from documented capabilities.
- **Required regression tests:** Upstream `@3 (breaking)` non-breakage test for `@>=1` consumers; 2-node and 3-node projection cycle tests.
- **Dependencies on other findings:** Related to [F-016](#f-016), [F-017](#f-017).

---

### <a id="f-019"></a>F-019 — `O(subjects * workspace)` Plan Normalization Causes 88-Minute Extrapolated Build Times & CLI Timeouts
- **Unique finding ID:** `F-019`
- **Category:** Performance & Scalability / Algorithmic Complexity
- **Severity:** **Critical**
- **Description:** Inside plan generation, `_facet_documents_for_subject` (`planner/plans.py:307-311`) invokes `facets_for_subject` (`facets.py:413-418`), which re-runs `normalize_workspace_facets(workspace)` across the entire workspace **for every individual plan subject**. On the 16-domain reference workspace (`workspace/full`, 361 projection versions), normalizing facets once takes `0.92s`, yet generating just 5 plans takes `73.731s` (`14.75s`/plan), causing full `json-schema` and `openapi` CLI compilation to time out after `45s`.
- **Evidence:**
  - Code: [planner/plans.py](../../cli/src/modelable/planner/plans.py#L307-L311), [facets.py](../../cli/src/modelable/facets.py#L413-L418).
  - Measured in [results/01_compile_matrix.json](results/01_compile_matrix.json#L4-L38): `normalize_facets_once_s: 0.92s`, `first_5_plans_total_s: 73.731s` (`[24.139, 12.691, 14.027, 13.105, 9.769]` s); `json-schema` (`45.159s`) and `openapi` (`45.136s`) killed at `rc=-9`. (Linear extrapolation: 361 projections -> ~88 minutes!)
- **Reproduction steps:** Run [scripts/01b_compile_all_targets.py](scripts/01b_compile_all_targets.py) on `workspace/full`.
- **Affected requirements:** Section 13 (Full workspace rebuild times, compilation performance, scaling to 100–300+ projections).
- **Affected implementation files:** [planner/plans.py](../../cli/src/modelable/planner/plans.py), [facets.py](../../cli/src/modelable/facets.py), [compiler/workspace.py](../../cli/src/modelable/compiler/workspace.py).
- **Failure conditions:** Any workspace with >=100 projections compiled to `json-schema`, `openapi`, or target emitters relying on `build_plan_documents`.
- **Business and technical consequences:** Completely unusable CI/CD codegen times on modest enterprise workspaces (~300 projections); builds time out before emitting schemas.
- **Recommended remediation:** Normalize and index workspace facets **once** on `Workspace` (in `O(subjects)` map lookup `dict[subject_key, Facet...]`) and pass the indexed table into `build_plan_documents` and `facets_for_subject`.
- **Credible alternatives:** Compute facets lazily per queried subject without scanning unrelated domains.
- **Acceptance criteria:** Generating plans for all 361 projections on `workspace/full` completes in `< 5s` total on baseline desktop hardware.
- **Required regression tests:** Performance benchmark CI gate verifying sub-linear per-plan amortized cost (`5 plans` vs `300 plans` scaling ratio).
- **Dependencies on other findings:** Compounds [F-020](#f-020).

---

### <a id="f-020"></a>F-020 — Pure-Python Earley Parser, `O(N^2)` Validation & Full-Workspace LSP Re-Sync Bottlenecks
- **Unique finding ID:** `F-020`
- **Category:** Performance & Scalability / Compiler & IDE
- **Severity:** **High**
- **Description:** `parser/parse.py:16-20` parses every `.mdl` file with Lark's pure-Python `parser="earley", ambiguity="resolve"` (~`22 KB/s` measured throughput), `load_workspace` exhibits super-linear `O(N^2)` cross-file lookup overhead during semantic validation, and `LanguageWorkspace.synchronize` re-loads and re-validates the **entire workspace** on every single keystroke (`_DEBOUNCE_DELAY = 0.2s` in `lsp/server.py:53`, `language/workspace.py:106-132`).
- **Evidence:**
  - Code: [parser/parse.py](../../cli/src/modelable/parser/parse.py#L13-L20), [lsp/server.py](../../cli/src/modelable/lsp/server.py#L53), [language/workspace.py](../../cli/src/modelable/language/workspace.py#L106-L132).
  - Measured in [results/07b_benchmarks_clean.json](results/07b_benchmarks_clean.json#L1-L104) (Windows 11, AMD64 Family 25 Model 97 / Ryzen 7 7800X3D, no `tracemalloc`):
    - `small` (100 decls): `parse=0.718s`, `load_validate=0.6926s`, `lsp_single_edit=0.6655s`, `73.94 MB` RSS.
    - `medium` (1,000 decls): `parse=4.1803s`, `load_validate=5.6092s`, `lsp_single_edit=6.0012s`, `111.76 MB` RSS.
    - `probe_2500` (2,500 decls): `parse=9.507s`, `load_validate=15.3553s`, `lsp_single_edit=18.243s`, `229.69 MB` RSS.
    - `large` (10,000 decls): `parse=37.5364s`, timed out at `90.138s` inside `load_validate`.
    - `stress` (50,000 decls): timed out at `90.13s` inside initial `parse`.
- **Reproduction steps:** Run [scripts/07b_bench_notracemalloc.py](scripts/07b_bench_notracemalloc.py).
- **Affected requirements:** Section 11 (Editor/LSP responsiveness), Section 13 (Benchmarks up to 50,000 declarations, single-model edit latency).
- **Affected implementation files:** [parser/parse.py](../../cli/src/modelable/parser/parse.py), [compiler/workspace.py](../../cli/src/modelable/compiler/workspace.py), [registry/resolver.py](../../cli/src/modelable/registry/resolver.py), [language/workspace.py](../../cli/src/modelable/language/workspace.py), [lsp/server.py](../../cli/src/modelable/lsp/server.py).
- **Failure conditions:** Workspaces exceeding ~500–1,000 model declarations in IDE editing, and workspaces >= 10,000 declarations in CLI builds.
- **Business and technical consequences:** `6s`–`18s` IDE lag per edit makes the VS Code / LSP workflow unusable above ~1,000 declarations; the compiler cannot physically load 10k–50k declaration enterprise workspaces inside CI step budgets.
- **Recommended remediation:** Replace ambiguous Earley grammar with an unambiguous LALR(1) or hand-written recursive-descent parser (or Rust/tree-sitter parser binding); index domain/model symbol tables with `dict` O(1) lookups instead of linear list scans; make `LanguageWorkspace` incremental per changed file/dependency subgraph so single-file edits avoid re-parsing and re-validating untouched domains.
- **Credible alternatives:** Enforce domain-isolated workspaces where each team compiles only its own domain plus lightweight pre-compiled lockfile interface stubs from upstream dependencies.
- **Acceptance criteria:** `< 50ms` incremental single-edit LSP latency at `medium`/`probe_2500`; `< 10s` full parse+validate at `large` (10,000 declarations).
- **Required regression tests:** Automated timing budgets in CI on `medium` and `large` synthetic workspaces.
- **Dependencies on other findings:** Compounds [F-019](#f-019).

---

### <a id="f-021"></a>F-021 — Domain Modeling Gaps & Enterprise Canonical Coupling Tension
- **Unique finding ID:** `F-021`
- **Category:** Domain Modeling & Semantic Correctness
- **Severity:** **High**
- **Description:** Evaluating the 16-domain inventory system exposed fundamental domain-modeling mismatches: (1) core inventory semantics cannot be natively modeled cleanly without ad-hoc workarounds—no unit-of-measurement conversion/dimension safety (each/case/pallet, kg/lb conversions exist only as unvalidated semantic labels), no bitemporal/effective-dated history or SCD Type-2 primitives, and no state transition machine (`Allocated -> Picked -> Shipped`) beyond flat enums + stateless CEL invariants; (2) `@server`/`db`/`request`/`reply`/`event` conflate bounded-context domain entities with persistence rows and public wire contracts, encouraging a shared canonical enterprise model (`product_catalog.Sku`, `inventory.StockPosition`) with direct `ref<>` coupling instead of explicit anti-corruption layers and context-specific representations.
- **Evidence:**
  - Inspected language spec [docs/language-reference.md](../../docs/language-reference.md#L1-L1381) and [grammar/modelable.lark](../../cli/src/modelable/grammar/modelable.lark#L1-L377).
  - Demonstrated across [workspace/full/](workspace/full) (16 domains, 117 unique models / 129 versions, 305 unique projections / 361 versions), including physical vs available vs reserved stock, serial/lot expiry, multi-UoM, warehouse hierarchy, adjustments, and historical valuation.
- **Reproduction steps:** Inspect domain `.mdl` files under [workspace/full/](workspace/full).
- **Affected requirements:** Section 4 (Bounded contexts, aggregates, UoM conversions, temporal semantics, state transitions, canonical-model trap).
- **Affected implementation files:** [grammar/modelable.lark](../../cli/src/modelable/grammar/modelable.lark), IR and semantic validation modules.
- **Failure conditions:** Large multi-team DDD systems where Product/Warehouse mean different things in Procurement, WMS, and Accounting.
- **Business and technical consequences:** Teams fall back to raw strings/unconstrained primitives for transitions, UoM math, and temporal history—or build brittle cross-domain dependencies via shared canonical entities that block independent releases ([F-018](#f-018)).
- **Recommended remediation:** Clarify Modelable's scope strictly as **integration/wire contract & DTO modeling** rather than internal domain behavior/persistence; forbid cross-domain `ref<>` on internal `entity`/`aggregate` concepts by default and encourage domain-owned published integration contracts + explicit adapter mappings.
- **Credible alternatives:** Model internal aggregates and state machines directly in each bounded context's host language (Java/C#/Rust/TS) and manage only public AsyncAPI/Protobuf/OpenAPI boundary contracts centrally.
- **Acceptance criteria:** Clear architectural separation between internal domain models, persistence schemas, and published versioned boundary contracts, plus documented/enforced cross-domain boundary rules.
- **Required regression tests:** Validation tests enforcing cross-domain boundary rules (internal entities non-referencable outside owning domain unless exported via published contract).
- **Dependencies on other findings:** Related to [F-015](#f-015), [F-018](#f-018).

---

### <a id="f-022"></a>F-022 — Target Logic Duplication & Browser vs CLI Parity Drift
- **Unique finding ID:** `F-022`
- **Category:** Compiler Architecture & Extensibility
- **Severity:** **High**
- **Description:** Compiler responsibilities leak across boundaries: (1) adding a new codegen target requires editing centralized tuples and dispatch switches across `emitters/targets.py:38-230`, CLI commands, AND `browser/api.py:522-568`—where the browser playground hardcodes an `if/elif` over only **11 targets** (`jsonSchema`, `typescript`, `sql-postgres`, `sql-clickhouse`, `protobuf`, `rust`, `java`, `go`, `csharp`, `markdown`, `python`), omitting 10 CLI targets (`openapi`, `avro`, `grpc`, `odcs`, `dbt-yaml`, `openlineage`, `openmetadata`, `fhir-profile`, `registry`, `event-sink`); (2) projections inherit compatibility locking from source declarations when expanded in place, lacking independent compatibility lifecycles across arbitrary multi-source compositions.
- **Evidence:**
  - Code: [emitters/targets.py](../../cli/src/modelable/emitters/targets.py#L38-L230), [browser/api.py](../../cli/src/modelable/browser/api.py#L522-L568), [planner/planner.py](../../cli/src/modelable/planner/planner.py#L155-L175).
- **Reproduction steps:** Compare `CODEGEN_TARGETS` in `emitters/targets.py` (21 targets) with `BrowserCompilerSession.compile` in `browser/api.py` (11 targets).
- **Affected requirements:** Section 7 (Adding a new generation target cleanly), Section 8 (Independent projection lifecycles), Section 11 (Browser playground parity), Section 12 (Extensibility, missing extension points).
- **Affected implementation files:** [emitters/targets.py](../../cli/src/modelable/emitters/targets.py), [browser/api.py](../../cli/src/modelable/browser/api.py), `emitters/*.py`.
- **Failure conditions:** Adding custom internal company codegen targets or validating non-trivial schemas (Avro/OpenAPI/ODCS) in the browser playground.
- **Business and technical consequences:** High maintenance drag when adding targets, inconsistent UX between browser playground and CLI, and tight coupling between target plugins and core compiler code.
- **Recommended remediation:** Define one unified target plugin interface (plan IR -> artifacts) registered dynamically via Python entry points or `CODEGEN_TARGETS` without hardcoded `if/elif` chains in `browser/api.py`, and elevate all codegen exclusively to lower-level normalized Plan IR.
- **Credible alternatives:** Out-of-process JSON Plan IR (`PLAN_V1_SCHEMA`) piping to standalone external generator binaries.
- **Acceptance criteria:** Adding a new target requires registering one descriptor/emitter pair without editing `browser/api.py` or unrelated compiler passes.
- **Required regression tests:** Plugin-registration test verifying a dynamically added target works identically via CLI and `BrowserCompilerSession` from Plan IR.
- **Dependencies on other findings:** Related to [F-015](#f-015), [F-023](#f-023).

---

### <a id="f-023"></a>F-023 — Scope & Feature Bloat Diluting Core Compiler Reliability
- **Unique finding ID:** `F-023`
- **Category:** Architecture / Scope & Maintainability
- **Severity:** **Medium**
- **Description:** Modelable maintains **44 CLI commands/groups**, **21 codegen targets** (including niche `fhir-profile`, `dbt-yaml`, `openlineage`, `openmetadata`, `odcs`), an embedded multi-provider LLM/WebLLM chat assistant (`cli/src/modelable/llm/*`, `lsp/conversation_service.py`, `web/src/ai/*`), an MCP subsystem, and a partial OCI registry stub—even while core Earley parsing crashes/times out at scale ([F-020](#f-020)), JSON Schema/Rust/TS emitters fail basic validation ([F-006](#f-006), [F-007](#f-007), [F-008](#f-008)), and compatibility analysis misses critical breaking edits ([F-010](#f-010), [F-011](#f-011)).
- **Evidence:**
  - CLI surface observed in `00_env` / CLI inspection (`modelable 1.16.0`: 44 commands/groups, 21 targets), [lsp/server.py](../../cli/src/modelable/lsp/server.py#L17-L27) (`TURN_METHOD`/`APPLY_METHOD`), [llm/redaction.py](../../cli/src/modelable/llm/redaction.py#L1-L19), [registry/oci.py](../../cli/src/modelable/registry/oci.py#L1-L30).
- **Reproduction steps:** Inspect CLI `--help` and compare feature breadth against defects in `01_compile_matrix.json`..`07b_benchmarks_clean.json`.
- **Affected requirements:** Section 18 Q10 ("Which existing features increase complexity without providing sufficient value?"), Review Rule ("Challenge unnecessary features and recommend removal where justified").
- **Affected implementation files:** `cli/src/modelable/llm/`, `cli/src/modelable/mcp/`, `emitters/{fhir*,openlineage*,openmetadata*,dbt*}`, [registry/oci.py](../../cli/src/modelable/registry/oci.py).
- **Failure conditions:** Every compiler upgrade or grammar change ripples through 44 commands and unverified niche adapters.
- **Business and technical consequences:** High cognitive load, larger security/maintenance surface ([F-004](#f-004)), and chronic starvation of core correctness, compatibility, and performance engineering.
- **Recommended remediation:** Decouple/remove embedded LLM chat (`llm/*`, `workspace.mdl` `ai` block), `fhir-profile`, experimental MCP bindings, and unimplemented `oci://` stubs from core Modelable; freeze niche catalog targets (`openlineage`, `openmetadata`, `dbt-yaml`) until core compiler, Plan IR, compat engine, and the ~7 primary polyglot targets pass full runtime conformance tests.
- **Credible alternatives:** Move non-core exporters and AI helpers into separate downstream packages consuming `modelable plan` JSON output.
- **Acceptance criteria:** Core compiler package reduces surface area to strict parsing, validation, Plan IR, compatibility/lineage, and primary wire/code targets.
- **Required regression tests:** Core CLI smoke + Plan IR schema contract tests remain stable when auxiliary extensions are isolated.
- **Dependencies on other findings:** Mitigates [F-004](#f-004), [F-022](#f-022).

---

### <a id="f-024"></a>F-024 — Test Suite Lacks Cross-Language Conformance, Fuzzing & Compatibility Differential Oracles
- **Unique finding ID:** `F-024`
- **Category:** Test Strategy & Correctness
- **Severity:** **High**
- **Description:** Although `cli/tests/` has extensive unit/golden coverage, existing tests do not execute generated TypeScript, Rust, Java, C#, Go, Python, Protobuf, Avro, JSON Schema, and SQL artifacts together against real compilers/validators/wire round-trips, nor do they fuzz the Lark grammar, check cross-language behavioral equivalence, or gate `O(N)` scaling. Every Critical/High compiler, emitter, round-trip, security, and performance defect in `F-001`–`F-020` slipped past the existing test suite unnoticed.
- **Evidence:**
  - Directly proven by `pytest`-invisible failures measured in our evaluation scripts: [results/04_polyglot_results.json](results/04_polyglot_results.json), [results/05_governance_results.json](results/05_governance_results.json), [results/06_security_results.json](results/06_security_results.json), and [results/07b_benchmarks_clean.json](results/07b_benchmarks_clean.json). Note also `AGENTS.md` states GitHub Actions runs only the browser build, not full Python/polyglot runtime validation, and WebLLM E2E tests are manual (`Not verified` here).
- **Reproduction steps:** Run `04_polyglot_compile_and_roundtrip.py` and `06_security_adversarial.py` against untouched `v1.16.0` (`HEAD 70ea1f1f62aa194051772e01be1cad436c9b55f9`).
- **Affected requirements:** Section 15 (Property-based testing, grammar fuzzing, differential testing, cross-language conformance, serialization round-trips, performance regression).
- **Affected implementation files:** `cli/tests/`, `.github/workflows/`.
- **Failure conditions:** Any emitter refactor, grammar update, or compatibility rule change shipping without cross-runtime execution checks.
- **Business and technical consequences:** False confidence from green golden-snapshot diffs (`tests/golden/artifacts/`) that canonize broken generated Rust, TS, Java, JSON Schema, Avro, and SQL outputs.
- **Recommended remediation:** Add CI gates running (1) native compiler checks (`tsc`, `cargo check`, `javac`, `dotnet build`, `go build`, `protoc`, `jsonschema`, `fastavro`), (2) cross-language JSON/Protobuf/Avro serialization round-trips over boundary `i64`/`decimal`/`UUID`/`null` vectors, (3) Hypothesis property/fuzz tests for grammar and compatibility rules against format oracles (`buf`, `oasdiff`), and (4) scaling time/memory budgets.
- **Credible alternatives:** Contract conformance harness borrowed from `protobuf` conformance test runners.
- **Acceptance criteria:** Zero PR merges without passing polyglot compile + round-trip conformance + negative security tests + scaling assertions.
- **Required regression tests:** Integrate all harnesses from `scratch/inventory-eval/scripts/` (`02`, `04`, `05`, `06`, `07b`) directly into Modelable's CI verification suite.
- **Dependencies on other findings:** Enables verification closure of **F-001 through F-022**.
