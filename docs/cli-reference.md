# Modelable Tooling Reference

> **Scope:** CLI commands, language-server behavior, AI-assisted authoring, and
> the local development toolchain.

## 1. Purpose

The Modelable CLI (`modelable`) is the primary developer interface for working with Modelable definition files locally. It provides commands for validating, resolving, inspecting, compiling, and exporting domain-owned model and projection definitions.

The CLI is designed as a phased tool: early phases focus on local authoring and compilation; later phases integrate with external registries and governance catalogs.

## 2. Current Surface and Delivery History

| Surface | Status |
|:------|:-------|
| Local compiler, language server, browser, and artifact targets | Supported stable surface |
| Registry, local package, query, lifecycle, migration, facet, and native WASM extension workflows | Implemented local/offline surfaces; use `modelable capabilities` for support status |
| OCI package transport | Active roadmap work; network operations remain explicit |
| Live catalogs, runtime collection/execution, hosted registry, subprocess extensions | Deferred, external, or explicitly not planned; see [architecture](architecture.md) and the [roadmap](https://github.com/ktjn/modelable/blob/main/ROADMAP.md) |

Historical delivery phases are retained in the
[archived roadmap](roadmap-archive-2026-08.md) and archived implementation
plans. The active roadmap contains only forward-looking work.

## 3. Installation and Runtime

- **Language:** Python 3.14+
- **Framework:** Click
- **Package manager:** [uv](https://docs.astral.sh/uv/) — handles virtual environment, dependency resolution, lock file, and CLI installation
- **Build backend:** Hatchling (`pyproject.toml`)
- **Entry point:** `modelable` (installed via `uv tool install cli/` for end users; `uv sync --extra dev` for development)
- **Required dependencies:** `click>=8.1`, `lark>=1.1`, `pydantic>=2.0`, `rich>=13.0`, `jsonschema>=4.23`, `referencing>=0.35`

Development and CI commands are consolidated in section 13 and [maintainers.md](maintainers.md).

AI-assisted commands (`update`, `chat`) and local authoring helpers (`describe`, `generate`, `transform`, `suggest-projection`) are implemented as CLI workflows in the current repo. Provider SDK dependencies and credentials such as `ANTHROPIC_API_KEY` are only needed when a remote provider is configured for `update` or `chat`.

## 4. File Format

Definition files use the Modelable IDL with the `.mdl` extension. The grammar is defined in `cli/src/modelable/grammar/modelable.lark` and parsed by Lark (Earley).

**Syntax summary:**

- Brace-delimited blocks — no significant whitespace, LLM-friendly
- `@decorator` annotations inline before field declarations
- `@` pins a version on a model or projection declaration: `Customer @ 2`
- `(additive)` or `(breaking)` follows the version number
- `?` suffix marks an optional field
- `//` line comments

**Top-level constructs:**

| Keyword | Purpose |
|:--------|:--------|
| `domain` | Owns models, projections, mappings, and ownership declarations |
| `binding` | Wires a model to a concrete adapter instance |
| `workspace` | Workspace name, description, and package declarations |

**Within a domain:**

| Keyword | Purpose |
|:--------|:--------|
| `entity` | Addressable business entity (requires `@key`) |
| `aggregate` | Consistency boundary (requires `@key`) |
| `event` | Immutable fact (no `@key`) |
| `value` | Embedded value object (no `@key`) |
| `projection` | Versioned derived contract |
| `mapping` | Per-target representation rules (`as`, `using`) |

**Projection field operators:**

| Operator | Meaning |
|:---------|:--------|
| `targetField <- alias.sourceField` | Direct mapping — lineage is unambiguous |
| `targetField = expression` | Computed field — compiler extracts source field references from the CEL expression |

**Model references** use the form `domain.ModelName@version` (e.g., `customer.Customer@2`) or a range (`customer.Customer@>=2<3`).

> For the complete type system, grammar, and advanced features, see [language-reference.md](language-reference.md).

## 5. Commands

### 5.0 `impact` — Report change consequences

```text
modelable impact --from OLD --to NEW --path SOURCE [--snapshot DIR]
  [--usage-manifest FILE]... [--format text|json]
```

`impact` compares two model versions, reports compatibility findings, and
classifies direct and per-change source consequences, plus projection
consequences, as actions such as `no_action`, `recompile`, `regenerate`,
`data_backfill`, or `breaking`. JSON
output includes a causal path for each consequence. The command is entirely local and does not
refresh registry snapshots. When supplied, `--snapshot DIR` loads and verifies
the durable local snapshot before composing its contracts with `SOURCE`; this
allows dependent contracts absent from the candidate source to participate in
the consequence graph without network access.
Repeat `--usage-manifest FILE` to include validated compiled-consumer evidence;
matching consumers are reported with a `consumer_update` consequence in both
text and JSON output. Manifest-declared generated artifacts tied to an affected
contract also produce a `regenerate` consequence with the exact target and path.

### 5.0.1 `config explain` — Explain compiler defaults

```text
modelable config explain [REF] [--path PATH] [--target TARGET] [--format text|json]
```

`config explain` reports built-in and `modelable.toml` values with their
provenance. A configured `[defaults] auto_projections = ["db", "request",
"reply", "event"]` setting is lowered into the existing auto-projection
planner for workspaces under that configuration file; explicit IDL
declarations remain authoritative. A `[registry] blocked_actions = [...]`
setting can block matching required consequences during a real registry update;
supported action names are the canonical consequence actions. Use
`config explain` to inspect the setting and its provenance.
External policy rules can be configured under `[registry.policy]`. Set
`pii_changes = "warning"` to report PII changes without blocking, or
`pii_changes = "error"` to retain the candidate and block the update with a
structured governance finding. The default is `"off"`.
Set `lifecycle_references = "warning"` to report new references to deprecated
or retired declarations, or `"error"` to block the update. The default is
`"off"`.

### 5.0.2 `doctor` — Check local toolchain health

```text
modelable doctor [PATH] [--format text|json]
```

`doctor` performs an offline health check for the workspace, resolved compiler
configuration, local registry snapshot, and advertised compiler capabilities.
It exits `0` only when the workspace parses without errors and its registry
snapshot is valid, the derived registry index passes its integrity check, and
all tracked generated artifacts still match their manifest hashes. Use JSON
output for automation and text output for a quick human-readable summary.

```bash
modelable doctor .
modelable doctor . --format json
```

The `capabilities` command reports deterministic consequence-graph analysis and
cross-application consequence aggregation as implemented. Registry updates
support configured action blocks and the external PII policy evaluator.

### 5.1 `validate` — Validate definition files

```text
modelable validate [PATH] [--strict]
```

Validates Modelable `.mdl` definitions at `PATH` (file or directory). Defaults to the current directory.

**Options:**

| Flag | Description |
|:-----|:------------|
| `--strict` | Treat warnings as errors; exits non-zero if any warning is present |

**Checks performed:**

- Syntax: `.mdl` files parse without errors against the Lark grammar
- `entity` and `aggregate` models have exactly one `@key` field
- `event` and `value` models have no `@key` field
- Field types are from the supported type list (section 4 of system spec)
- Field annotations are valid (`@pii`, `@classification`, `@deprecated`, `@owner`)
- Model versions are strictly ascending within a domain block
- Projection fields each have exactly one mapping operator (`<-` or `=`)
- Aggregation functions (`count`, `sum`, `min`, `max`, `avg`) only appear in projections with `group by`
- Version ranges resolve to at least one published version

**Exit codes:** `0` on success (or warnings-only without `--strict`); `1` on validation errors.

**Examples:**

```bash
modelable validate models/customer/Customer.mdl
modelable validate ./my-project/
modelable validate ./my-project/ --strict
```

`--target` is optional. Omit it to build every target listed in
`[generate].targets` in `modelable.toml`:

```toml
[generate]
targets = ["json-schema", "typescript", "rust"]
```

Each target then writes into its own subdirectory of `--out` (default
`./dist`), because every target writes its own
`modelable-artifact-manifest.json` and a flat layout would have them overwrite
each other. An explicit `--target` builds only that target and keeps the flat
layout. With neither `--target` nor a `[generate]` table, `compile` reports
both options and exits non-zero. An unknown or duplicated target name in
`[generate].targets` is rejected when the configuration loads.

`[generate.out]` gives a target its own output directory, relative to the
`modelable.toml` that declares it:

```toml
[generate.out]
json-schema = "./generated/schema/"
markdown = "./generated/docs/"
```

A configured directory applies when `--out` is omitted, for both a bare
`compile` and an explicit `--target`; `--out` always wins. A target with no
entry keeps its subdirectory of `--out`. An unknown target name or an absolute
path is rejected when the configuration loads.

Every `compile` invocation also writes `modelable-artifact-manifest.json` in
the selected output directory. The manifest records the compiler version,
input signatures, registry-lock identity, target profile, generated artifact
hashes, plugin identities, warnings, and semantic loss facts so CI can verify
the generated boundary without parsing human-readable output.

---

### 5.2 `resolve` — Look up a model or projection by reference

```text
modelable resolve REF [--path PATH]
```

Resolves a model or projection by its fully-qualified reference and prints the normalized definition.

**Arguments:**

| Argument | Description |
|:---------|:------------|
| `REF` | Model reference in the form `domain.ModelName@version` (e.g., `customer.Customer@2`) |

**Options:**

| Flag | Default | Description |
|:-----|:--------|:------------|
| `--path`, `-p` | `.` | Directory to search for `.mdl` definitions |

**Examples:**

```bash
modelable resolve customer.Customer@2
modelable resolve billing.BillingCustomer@1 --path ./models
```

---

### 5.3 `lineage` — Show field-level lineage

```text
modelable lineage REF [--path PATH]
```

Shows field-level lineage for a model or projection.

- **For projections:** Shows which source field each output field derives from, including fully-qualified source references (`domain.Model.vVersion.field`) and computed expressions.
- **For models:** Shows each field with its type and classification, labelled as `(canonical)`.

**Arguments:**

| Argument | Description |
|:---------|:------------|
| `REF` | Model or projection reference in the form `domain.ModelName@version` |

**Options:**

| Flag | Default | Description |
|:-----|:--------|:------------|
| `--path`, `-p` | `.` | Directory to search for `.mdl` definitions |

**Examples:**

```bash
modelable lineage billing.BillingCustomer@1
modelable lineage customer.Customer@2
```

---

### 5.4 `diff` — Compare two model or projection versions

```text
modelable diff REF_A REF_B --path PATH
```

Compares two published versions of the same model or the same projection and reports a compatibility finding per change. For models: field additions, removals, renames, nullability changes, identity changes, enum changes, type changes, and discriminated-union changes (`union_discriminator_changed`, `union_variant_added`, `union_variant_removed`, `union_variant_changed` — all breaking). For projections: field shape changes (as for models), lineage changes (remapped source fields, changed computed expressions — always reported, never breaking on their own), access/classification/`@pii` changes, representation changes (a `mapping`'s `as`/`using`/`type`), `where`/`group by`/join changes, and source-version changes (delegated to the same model-compatibility check). Intended to support compatibility review before publishing a new version.
If the comparison is breaking, the command prints the report and exits with code `1`.

**Arguments:**

| Argument | Description |
|:---------|:------------|
| `REF_A` | First model or projection reference (`domain.Name@version`) |
| `REF_B` | Second model or projection reference (`domain.Name@version`) |

**Options:**

| Flag | Default | Description |
|:-----|:--------|:------------|
| `--path`, `-p` | required | Directory to search for `.mdl` definitions |

**Examples:**

```bash
modelable diff customer.Customer@1 customer.Customer@2
```

---

### 5.5 `validate-compat` — Validate target compatibility

```text
modelable validate-compat --from OLD --to NEW --target json-schema|sql-postgres|sql-clickhouse|fhir-profile|odcs|avro|protobuf|grpc|openapi
  [--policy POLICY] [--profile NAME] [--usage-manifest MANIFEST]...
```

Compares generated target artifacts from two Modelable workspaces without
requiring `protoc`. `wire_compatible` and `read_compatible` exit `0`;
`requires_read_rebuild`, `requires_state_migration`, and `breaking` exit
non-zero.
Named profiles in a YAML policy file can require `backward`, `forward`, or
`full` direction evaluation and target-specific severity thresholds; select one
with `--profile NAME`. Repeat `--usage-manifest` to attach known compiled
consumer evidence; consumers covered by blocking profile findings receive
`consumer_update` consequences in JSON output.

For `odcs`, removed properties and contracts, newly required properties,
requiredness changes, type/format changes, and removed enum values are
breaking; optional additions and enum widening remain read-compatible.

**Options:**

| Flag | Required | Description |
|:-----|:---------|:------------|
| `--from` | Yes | Old `.mdl` file or workspace directory |
| `--to` | Yes | New `.mdl` file or workspace directory |
| `--target` | Yes | Target compatibility profile: `json-schema`, `sql-postgres`, `sql-clickhouse`, `fhir-profile`, `odcs`, `avro`, `protobuf`, `grpc`, or `openapi` |
| `--policy` | No | YAML compatibility thresholds and named profiles |
| `--profile` | No | Named profile to evaluate from `--policy` |
| `--usage-manifest` | No | Known compiled-consumer manifest; repeatable for profile consequence analysis |

**Examples:**

```bash
modelable validate-compat --from ./old-models --to ./models --target protobuf
modelable validate-compat --from ./old-models --to ./models --target grpc
modelable validate-compat --from ./old-models --to ./models --target openapi
modelable validate-compat --from ./old-models --to ./models --target avro
modelable validate-compat --from ./old-models --to ./models --target json-schema
modelable validate-compat --from ./old-models --to ./models --target sql-postgres
modelable validate-compat --from ./old-models --to ./models --target sql-clickhouse
modelable validate-compat --from ./old-models --to ./models --target fhir-profile
modelable validate-compat --from ./old-models --to ./models --target odcs
```

---

### 5.6 `compile` — Compile definitions to artifact formats

```text
modelable compile SOURCE --target TARGET [--out DIR] [--registry PATH] [--registry-ids PATH] [--allow-orphaned-registry-ids] [--descriptor-set]
```

Compiles model and projection definitions to a target artifact format. `SOURCE`
is a path to a `.mdl` file or directory.

In addition to the requested artifact format, `compile` always writes a `registry.db` SQLite index and plan documents to `.modelable/` in the current directory. These derived files are build artifacts — not source files — and should be added to `.gitignore`.

`compile` also reads and updates `registry-ids.lock`, a JSON ledger at the
workspace root mapping every `semantic ... { registry: true }` declaration
(keyed `domain.Name`) to its allocated small integer id. New declarations get
the next id after the current maximum; existing ids are never reassigned or
reused, even after a declaration is removed — a removed name becomes an
"orphan" that `compile` refuses to silently drop unless
`--allow-orphaned-registry-ids` is passed, in which case the orphaned id
stays reserved. Unlike `registry.db`, **`registry-ids.lock` must be committed
to git** — it is the durable source of truth for id allocation, not a
disposable build artifact. `registry.db` gains a matching `registry_ids`
table populated as a read-through cache of the lock file for ad hoc SQL
queries; the lock file remains authoritative.

**Options:**

| Flag | Required | Default | Description |
|:-----|:---------|:--------|:------------|
| `--target` | Yes | — | Output format: `json-schema`, `markdown`, `typescript`, `csharp`, `java`, `python`, `rust`, `go`, `sql-postgres`, `sql-clickhouse`, `dbt-yaml`, `fhir-profile`, `openmetadata`, `openlineage`, `odcs`, `protobuf`, `grpc`, `openapi`, `avro`, `registry`, or `event-sink` |
| `--out`, `-o` | No | `./dist/<format>` | Output directory |
| `--registry` | No | `.modelable/registry.db` | Registry index path |
| `--registry-ids` | No | beside `SOURCE` | Registry id allocation ledger path (commit this file) |
| `--allow-orphaned-registry-ids` | No | off | Tolerate ledger entries with no matching `registry: true` declaration instead of erroring |
| `--descriptor-set` | No | disabled | For `protobuf` and `grpc` targets, compile generated `.proto` files into descriptor `.pb` artifacts; requires `protoc` on `PATH` |

**Default output subdirectories:**

| Target | Default output directory |
|:-------|:------------------------|
| `json-schema` | `./dist/jsonschema` |
| `markdown` | `./dist/docs` |
| `typescript` | `./dist/types` |
| `csharp` | `./dist/csharp` |
| `java` | `./dist/java` |
| `python` | `./dist/python` |
| `rust` | `./dist/rust` |
| `go` | `./dist/go` |
| `sql-postgres` | `./dist/sql/postgres` |
| `sql-clickhouse` | `./dist/sql/clickhouse` |
| `dbt-yaml` | `./dist/dbt` |
| `fhir-profile` | `./dist/fhir` |
| `openmetadata` | `./dist/openmetadata` |
| `openlineage` | `./dist/openlineage` |
| `odcs` | `./dist/odcs` |
| `protobuf` | `./dist/protobuf` |
| `grpc` | `./dist/grpc` |
| `openapi` | `./dist/openapi` |
| `registry` | `./dist/registry` |
| `event-sink` | `./dist/event-sink` |

**Artifact ID convention:** `domain.Name.vVersion` (used as filename stem).

**Examples:**

```bash
modelable compile ./models --target json-schema --out ./dist/jsonschema
modelable compile ./models --target typescript
modelable compile ./models --target markdown --out ./dist/docs
modelable compile ./models --target fhir-profile --out ./dist/fhir
modelable compile ./models --target openmetadata --out ./dist/openmetadata
modelable compile ./models --target openlineage --out ./dist/openlineage
modelable compile ./models --target odcs --out ./dist/odcs
modelable compile ./models --target protobuf --out ./dist/protobuf
modelable compile ./models --target grpc --out ./dist/grpc
```

---

### 5.6 `docs` — Generate Markdown documentation

```text
modelable docs SOURCE [--out DIR]
```

Generates Markdown documentation for all definitions in a `.mdl` file or directory. This is a convenience wrapper around `compile --target markdown`.

**Options:**

| Flag | Default | Description |
|:-----|:--------|:------------|
| `--out`, `-o` | `./dist/docs` | Output directory |

**Examples:**

```bash
modelable docs ./models --out ./dist/docs
```

### 5.6.1 `docs-index` — Build a lexical documentation index

```text
modelable docs-index SOURCE [--out DIR] [--base-url URL]
```

Recursively reads Markdown files from `SOURCE`, creates deterministic
heading-aware semantic chunks, and writes a JSON Searchable index. The command
is opt-in and does not call an LLM or change the existing documentation
emitter.

| Option | Default | Description |
| --- | --- | --- |
| `SOURCE` | required | Markdown documentation directory |
| `--out` | `./dist/search-index` | Searchable index output directory |
| `--base-url` | source-relative path | Base URL for chunk source links |

For example:

```bash
modelable docs-index ./docs --out ./dist/search-index --base-url https://ktjn.github.io/modelable/
```

The command reports source document count, chunk count, languages, output path,
and validation errors. Each stored Searchable document retains the complete
chunk content, source path, heading hierarchy, and stable external ID.

### 5.6.2 `docs-eval` — Evaluate lexical documentation retrieval

```text
modelable docs-eval INDEX CORPUS [--limit N] [--json]
```

Runs the deterministic, LLM-free retrieval baseline against a Searchable
`manifest.json` and a YAML evaluation corpus. Each corpus case contains a
`question` and one or more relevant chunk external IDs under
`relevant_chunks`.

| Option | Default | Description |
| --- | --- | --- |
| `INDEX` | required | Searchable `manifest.json` path |
| `CORPUS` | required | YAML question/relevance corpus |
| `--limit` | `10` | Number of ranked results requested per question; minimum `10` |
| `--json` | disabled | Print a machine-readable JSON report |

The report includes Recall@5, Recall@10, MRR, nDCG@10, zero-result rate, and
duplicate-source rate. It also reports those metrics by corpus category and
lists failed queries with their relevant and returned chunk IDs. The committed
baseline corpus separates controlled `lexical` queries from `challenge`
paraphrases. It does not call an LLM or modify the index.

The CLI evaluation and library retriever are lexical-only. Searchable 2.0
removed vector and hybrid retrieval:

```python
from modelable.rag import DocumentationRetriever, evaluate_retrieval_modes
from modelable.rag.evaluation import load_evaluation_cases

retriever = DocumentationRetriever(
    "./dist/search-index/manifest.json",
)
reports = evaluate_retrieval_modes(retriever, load_evaluation_cases("./rag-evaluation.yaml"))
```

For example:

```bash
modelable docs-eval ./dist/search-index/manifest.json ./rag-evaluation.yaml
modelable docs-eval ./dist/search-index/manifest.json ./rag-evaluation.yaml --json
```

### 5.6.3 `docs-ask` — Answer from documentation evidence

```text
modelable docs-ask QUESTION [--docs-index PATH] [--limit N] [--max-context-words N]
                           [--provider NAME] [--model NAME] [--base-url URL] [--json]
```

Retrieves lexical documentation chunks from a Searchable documentation index and
asks the configured LLM provider for an evidence-grounded answer. Defaults to
the bundled documentation index shipped with Modelable. The prompt
contains complete chunks only, labels them as `[S1]`, `[S2]`, and so on, and
the CLI appends a source list using each chunk's stable external ID and URL.
The answer pipeline admits at most two chunks from the same source document by
default, removing duplicate external IDs and content hashes before budgeting
the prompt. Python callers can override that source cap through
`answer_with_retrieval(..., max_chunks_per_source=...)`.
When retrieval returns no usable evidence, the command reports insufficient
evidence without calling an LLM.

| Option | Default | Description |
| --- | --- | --- |
| `QUESTION` | required | Question to answer |
| `--docs-index` | bundled index | Optional documentation search index manifest |
| `--limit` | `8` | Maximum number of retrieved chunks |
| `--max-context-words` | `3000` | Maximum complete evidence words sent to the provider |
| `--provider` | unset | LLM provider name |
| `--model` | unset | Provider model name |
| `--base-url` | unset | Optional provider base URL |
| `--json` | disabled | Print the answer and structured citations as JSON |

For example:

```bash
modelable docs-ask "How do I install it?" --provider ollama --model llama3.2
modelable docs-ask "How do I install it?" --docs-index ./docs-index/manifest.json --json
```

---

### 5.7 `scenario` — Browse and load sample scenarios

```text
modelable scenario list
modelable scenario show SCENARIO_ID
modelable scenario load SCENARIO_ID [--output-dir DIR]
```

Manages the bundled sample scenarios shipped with the CLI.

**Subcommands:**

| Subcommand | Description |
|:-----------|:------------|
| `list` | Print all available scenario IDs and titles |
| `show SCENARIO_ID` | Display the scenario `.mdl` files with syntax highlighting |
| `load SCENARIO_ID` | Copy the scenario `.mdl` files into a working directory |

**Options for `load`:**

| Flag | Default | Description |
|:-----|:--------|:------------|
| `--output-dir`, `-d` | `.` | Destination directory for the copied file |

**Bundled scenario IDs:**

| ID | Title |
|:---|:------|
| `01-ecommerce-data-warehouse` | E-Commerce Data Warehouse |
| `02-realtime-fraud-detection` | Real-Time Fraud Detection |
| `03-order-saga-microservices` | Order Saga Microservices |
| `04-credit-risk-feature-store` | Credit Risk Feature Store |
| `05-partner-marketplace-api` | Partner Marketplace API |
| `06-gdpr-compliance-audit` | GDPR Compliance Audit |
| `07-multi-system-master-data` | Enterprise Multi-System Master Data |
| `08-distributed-multi-registry` | Distributed Multi-Registry |
| `09-auto-projections` | Auto Projections |

**Examples:**

```bash
modelable scenario list
modelable scenario show 01-ecommerce-data-warehouse
modelable scenario load 04-credit-risk-feature-store --output-dir ./my-project
```

---

### 5.8 `create` — Create definitions interactively

```text
modelable create domain [--output-dir DIR]
modelable create model  [--output-dir DIR]
modelable create projection [--output-dir DIR]
```

Walks through an interactive prompt sequence and writes a `.mdl` definition file.

**Subcommands:**

| Subcommand | Description |
|:-----------|:------------|
| `domain` | Create a domain definition |
| `model` | Create a model definition |
| `projection` | Create a projection definition |

**Options:**

| Flag | Default | Description |
|:-----|:--------|:------------|
| `--output-dir`, `-d` | `.` | Directory to write the generated file |

**Examples:**

```bash
modelable create domain --output-dir ./my-project
modelable create model --output-dir ./my-project
modelable create projection --output-dir ./my-project
```

---

### 5.9 `describe` — Explain definitions

```text
modelable describe <target> [--path PATH]
```

Reads a `.mdl` file, directory, or model ref and prints a deterministic summary in plain English, covering:

- What problem the scenario solves
- Which domains are involved and what they own
- What each projection does and why it is designed that way
- Notable design decisions (e.g., why PIT joins, why specific materialisation strategies)

No remote provider is required. When a workspace path is supplied, repeated calls reuse the loaded workspace context.

**Examples:**

```bash
modelable describe models/orders/Order.mdl
modelable describe customer.Customer@1 --path ./my-project/
modelable describe ./my-project/
```

---

### 5.10 `generate` — Generate definitions

```text
modelable generate --from <source> [--format FORMAT] [--domain DOMAIN] [--name NAME] [--output FILE]
```

Generates Modelable `.mdl` definitions from a natural language description or
existing schemas (DDL, JSON Schema, OpenAPI, Avro, Protobuf, SQL, dbt
`schema.yml`/`manifest.json` models or source tables, FHIR R4
`StructureDefinition`, or ODCS YAML)
using the local import or deterministic draft scaffolding path. When `--output`
is provided, the result is automatically validated through the Lark parser
pipeline before writing.
JSON Schema imports preserve Modelable `x-modelable` and `x-modelable-*`
vendor metadata for domain/name/version, keys, PII, classification, field
owner, and `ref<...>` references when those extensions are present.
FHIR imports preserve direct-child optionality from `min`, repeating
cardinality from `max` as `array<...>` fields, and direct slices as fields
named from `sliceName`; direct `extension` slices also surface the extension
profile URL for review. When a direct extension slice declares a simple nested
`value[x]` element, import uses that value type for the draft Modelable field
instead of the generic `Extension` type.
dbt imports preserve column `data_type`, contract `constraints`,
`data_tests`/legacy `tests` `not_null` requiredness, `config.unique_key`
identity, and `modelable_*` column `meta` keys from both `schema.yml` and
`manifest.json` bootstrapping inputs. A dbt `unique` test alone remains
metadata-only and does not become `@key` unless paired with an explicit
`unique_key`, `primary_key` constraint, or `modelable_key` meta flag.
When a dbt model declares `versions`, import selects `latest_version` by
default, or the highest declared version when `latest_version` is omitted. Use
`--name Model@version` to select an older version explicitly.
ODCS imports preserve field `pii`, `classification`, `classificationLevel`,
owner, key, required, version, and type metadata when drafting `.mdl` models.
Modelable ODCS `customProperties` restore exact type hints such as `uuid`,
`enum(...)`, `array<...>`, `ref<...>`, and `decimal(p,s)`, plus PII and owner
metadata emitted by `compile --target odcs`.
Quoted ODCS boolean-like flags such as `"false"` are normalized before import
so disabled metadata does not become `@key`, `@pii`, or required fields.
When `--output` is provided, the command also writes a deterministic `.provenance.json` sidecar next to the generated file.

**Options:**

| Flag | Description |
|:-----|:------------|
| `--from SOURCE` | Natural language prompt, existing source file, or inline source text |
| `--format FORMAT` | Source format for import paths, such as `json-schema`, `openapi`, `avro`, `protobuf`, `sql`, `dbt`, `fhir`, or `odcs` |
| `--domain DOMAIN` | Override the output domain when importing source files |
| `--name NAME` | Override the output model name when drafting from text; selects a named model/source table for dbt, including `Model@version` for versioned dbt models, and a named schema object for ODCS |
| `--output FILE` | Write output to a file and auto-validate (default: print to stdout) |

**Examples:**

```bash
modelable generate --from "customer lifecycle data" --output my-customer.mdl
modelable generate --from ./existing-schema.json --format json-schema --domain customer --output imported.mdl
modelable generate --from ./existing.sql --format sql --domain customer
modelable generate --from ./dbt/schema.yml --domain customer --output customer.mdl
modelable generate --from ./dbt/schema.yml --name customers --domain customer --output customer-source.mdl
modelable generate --from ./dbt/schema.yml --name Customer@1 --domain customer --output customer-v1.mdl
modelable generate --from ./dbt/manifest.json --name customers --domain customer --output customer-source.mdl
modelable generate --from ./fhir/PatientProfile.json --domain clinical --output patient.mdl
modelable generate --from ./contracts/customer.yml --domain customer --output customer.mdl
```

---

### 5.11 `codegen` — Explore artifact formats and type mappings

```text
modelable codegen formats
modelable codegen types [--format FORMAT]
```

Displays supported artifact output formats and the type mapping from Modelable field types to each target format.

**Subcommands:**

| Subcommand | Description |
|:-----------|:------------|
| `formats` | List all supported compilation targets |
| `types` | Show the field-type mapping for a given target format |

**Options for `types`:**

| Flag | Description |
|:-----|:------------|
| `--format FORMAT` | Target format to show type mappings for any implemented target listed by `modelable codegen formats` |

---

### 5.12 `publish apicurio` — Push artifacts to Apicurio Registry

```text
modelable publish apicurio SOURCE --url URL [--group GROUP] [--token TOKEN] [--dry-run]
```

Publishes JSON Schema 2020-12 artifacts generated from `SOURCE` to an
Apicurio Registry 3.x Core Registry API endpoint. Apicurio stores derived
artifacts only; `.mdl` files and the normalized Modelable graph remain the
source of truth for contract semantics, lineage, compatibility, and governance.
Artifact IDs follow the convention `domain.Name.vVersion`.

**Options:**

| Flag | Default | Description |
|:-----|:--------|:------------|
| `--url` | — | Apicurio Registry base URL or `/apis/registry/v3` URL |
| `--group` | `default` | Artifact group ID |
| `--token` | `MODELABLE_APICURIO_TOKEN` | Bearer token for authenticated registries |
| `--dry-run` | `false` | List generated artifact IDs without publishing |

**Example:**

```bash
modelable publish apicurio ./models --url http://localhost:8080 --group contracts
```

---

### 5.13 `pull apicurio` — Pull schema artifacts

```text
modelable pull apicurio REF --url URL [--group GROUP] [--out DIR] [--token TOKEN]
```

Pulls a specific JSON Schema artifact from Apicurio Registry by Modelable
reference, using the same `domain.Name@version` form accepted by local
Modelable commands. The pulled artifact is written to
`DIR/domain/Name.vVersion.json`.

---

### 5.14 `graph export` — Export the normalized model graph

```text
modelable graph export SOURCE [--path PATH] [--focus REF] [--out FILE]
```

Exports deterministic JSON for the normalized model/projection graph. JSON is the canonical first slice for this command, and the output is intended for inspection, demo flows, and later renderers. `SOURCE` can be a workspace path, `.mdl` file, or directory. `--focus` narrows the export to a model or projection and its immediate neighborhood. The command does not mutate source files.

**Options:**

| Flag | Required | Default | Description |
|:-----|:---------|:--------|:------------|
| `--path`, `-p` | No | `.` | Directory to search for definitions when resolving the source workspace |
| `--focus` | No | — | Optional model or projection reference to center the exported graph |
| `--out`, `-o` | No | — | Output JSON file path |

**Examples:**

```bash
modelable graph export ./models --out ./dist/modelable-graph.json
modelable graph export ./models --focus customer.Customer@1 --out ./dist/customer-graph.json
modelable graph export ./models --focus customer.CustomerView@1 --out ./dist/customer-view-graph.json
```

---

### 5.15 `export openmetadata` — Export catalog metadata

```text
modelable export openmetadata [PATH] --out FILE
```

**Command form not implemented.** The shipped local export path is
`modelable compile PATH --target openmetadata --out DIR`. Live catalog publish
remains deferred.

The planned `export openmetadata` command would export domain, model, and
projection metadata to a single JSON file suitable for OpenMetadata catalog
ingestion. The current compile target writes one JSON artifact per domain.

**Modelable → OpenMetadata mapping:**

| Modelable concept | OpenMetadata concept |
|:-------------------|:--------------------|
| Domain | Domain |
| Model | Custom asset |
| Projection | Data product / custom asset |
| Field classification | Tags / Glossary terms |
| Lineage (`from` references) | Lineage edges |

The compile target writes one JSON file per Modelable domain. Each file includes
the domain owner and description, model and projection assets, field-level key /
PII / classification / owner metadata, projection source metadata, and direct
field lineage edges.

**Options:**

| Flag | Required | Description |
|:-----|:---------|:------------|
| `--out`, `-o` | Yes | Output JSON file path |

**Examples:**

```bash
modelable compile ./models --target openmetadata --out ./dist/openmetadata
```

---

### 5.16 `compile --target openlineage` — Export OpenLineage events

```text
modelable compile PATH --target openlineage --out DIR
```

**Implemented as a compile target.**

Exports each model and projection version as a deterministic OpenLineage
`COMPLETE` run event. The event output dataset includes a schema facet, and
projection outputs include an OpenLineage column-lineage facet derived from
Modelable direct and computed projection mappings. These are design-time
artifacts for catalog ingestion; runtime OpenLineage event collection remains
deferred.

**Examples:**

```bash
modelable compile ./models --target openlineage --out ./dist/openlineage
```

---

### 5.17 `sync --lineage marquez` — Push OpenLineage events to Marquez

```text
modelable sync PATH --lineage marquez --url URL [--token TOKEN] [--dry-run]
```

**Implemented for the first live lineage target.**

Generates the same deterministic OpenLineage events as
`compile --target openlineage` and posts each event to a Marquez-compatible
`POST /api/v1/lineage` endpoint. `--url` may be either the Marquez base URL or
the full lineage endpoint URL. `--token` sends a bearer token; when omitted,
the command reads `MODELABLE_OPENLINEAGE_TOKEN`.

`--dry-run` lists the events that would be posted without contacting the
backend. Catalog synchronization is reserved through the same command surface
(`--catalog openmetadata`) but remains unimplemented until the OpenMetadata
target design is accepted.

**Examples:**

```bash
modelable sync ./models --lineage marquez --url http://localhost:5000
modelable sync ./models --lineage marquez --url http://localhost:5000 --dry-run
```

---

### 5.18 `compile --target fhir-profile` — Export FHIR R4 profiles

```text
modelable compile PATH --target fhir-profile --out DIR
```

**Implemented as a local compile target.**

Exports each projection version as a FHIR R4 `StructureDefinition` constraint
profile. The current supported base-resource set is `Patient`, `Observation`,
and `Encounter`, selected from the projection source model name. Other source
models emit a warning and use FHIR `Basic` as the base resource so the artifact
remains explicit about representational loss.

The generated profile includes deterministic root and field
`ElementDefinition` entries, projection lineage under the `modelable` mapping
identity, required/optional cardinality from the source field, primitive type
mapping, enum bindings to Modelable ValueSet URLs, FHIR `Reference` target
profiles, and Modelable classification/PII extensions.

Maintainers can run the external HL7 FHIR Validator smoke when the official
`validator_cli.jar` is available:

```bash
MODELABLE_FHIR_VALIDATOR=1 MODELABLE_FHIR_VALIDATOR_JAR=/path/to/validator_cli.jar uv run pytest tests/test_fhir_validator.py --tb=short -q
```

The current smoke uses a representative FHIR-native Patient profile.
Modelable-only fields that are not legal base-resource child elements are now
mapped to FHIR extension slices with companion Extension StructureDefinitions.

**Examples:**

```bash
modelable compile ./models --target fhir-profile --out ./dist/fhir
```

---

### 5.19 `sync --catalog openmetadata` — Push metadata to OpenMetadata

```text
modelable sync PATH --catalog openmetadata --url URL
```

**Not yet implemented.**

Reserved command surface for pushing the OpenMetadata export document to a live
OpenMetadata instance. Use `compile --target openmetadata` for local export and
`sync --lineage marquez` for the implemented live lineage target.

---

### 5.20 `compile --target odcs` — Export Open Data Contract Standard documents

```text
modelable compile PATH --target odcs --out DIR
```

**Implemented as a compile target.**

Exports each model and projection version as an Open Data Contract Standard
(ODCS) v3.1.0 YAML document. The output preserves Modelable reference,
version, ownership, classification, PII, projection source, and field lineage
metadata under ODCS-native fields and `customProperties`.

**ODCS document structure:**

```yaml
apiVersion: v3.1.0
kind: DataContract
id: modelable://<domain>/<name>/v<version>
name: <domain>.<name>.v<version>
version: "<version>"
domain: <domain>
status: active
description:
  purpose: <domain or generated description>
schema:
  - name: <model_or_projection_name>
    logicalType: object
    physicalName: <model_or_projection_name>
    properties:
      - name: <field_name>
        logicalType: <field_type>
        required: true
        primaryKey: true
        pii: true
        classificationLevel: <classification>
        customProperties:
          modelable_type: <original Modelable type>
          modelable_lineage:
            - <source_ref.field>
```

**Options:**

| Flag | Required | Default | Description |
|:-----|:---------|:--------|:------------|
| `--target` | Yes | — | Must be `odcs` |
| `--out`, `-o` | No | `./dist/odcs` | Output directory |
| `--registry` | No | `.modelable/registry.db` | Registry index path |

**Examples:**

```bash
modelable compile ./models --target odcs --out ./dist/odcs
datacontract lint ./dist/odcs/customer.Customer.v1.odcs.yaml
```

---

### 5.20.1 `compile --target openapi` — Export an OpenAPI 3.1 document

```text
modelable compile PATH --target openapi --out DIR
```

**Implemented as a compile target.**

Writes a single `openapi.json` document — unlike most other targets, this is
one file for the whole workspace, not one file per domain or model version.
`components.schemas` contains one entry per API-facing projection version
(`request`, `reply`, and `event` auto-projection kinds, plus any
hand-authored projection; `db` projections are excluded by default), each
carrying an `x-modelable` block (domain, name, kind, source entity, version)
and an `x-modelable-por` point-of-reference. `paths` is built from declared
`api { }` operations: path parameters from the source model's `@key`
fields, `requestBody` and response bodies as `$ref`s into
`components.schemas`, and an `x-modelable` block per operation (domain, api
model, api version, operation name).

**Options:**

| Flag | Required | Default | Description |
|:-----|:---------|:--------|:------------|
| `--target` | Yes | — | Must be `openapi` |
| `--out`, `-o` | No | `./dist/openapi` | Output directory |
| `--registry` | No | `.modelable/registry.db` | Registry index path |

**Examples:**

```bash
modelable compile ./models --target openapi --out ./dist/openapi
```

---

### 5.21 `compile --target protobuf` — Export Protocol Buffers schemas

```text
modelable compile PATH --target protobuf --out DIR [--descriptor-set]
```

**Modelable 1.1 first slice — implemented as a compile target.**

Exports each model and projection version as a deterministic Protocol Buffers
`.proto` file plus a `schema-manifest.json` companion document. The target is a
generated artifact view of `.mdl`; it is not a source of truth.

The first slice emits:

- one `.proto` file per model or projection version;
- one schema manifest per model or projection version;
- one unversioned `<domain>/semantic-types.proto` bundle per declaring domain;
- fully qualified wrapper imports for semantic model/projection fields;
- `modelable_signature` and deduplicated `semantic_types` manifest metadata;
- allocated `registry_id` values when compilation uses `registry-ids.lock`;
- deterministic package names in the form `modelable.<domain>.v<version>`;
- deterministic message names from the Modelable model or projection name;
- declaration-order field numbers starting at `1`;
- enum declarations with an `_UNSPECIFIED = 0` default value;
- native Protobuf maps for supported `map<K,V>` fields, with clear target
  failures for unsupported map shapes;
- `google.protobuf.Timestamp` imports when timestamp fields are present;
- declared primary/secondary index metadata in model `schema-manifest.json`
  files;
- optional compiled descriptor artifacts when `--descriptor-set` is passed.

Output layout:

```text
dist/protobuf/
  <domain>/semantic-types.proto
  <domain>/<Name>.v<version>/<Name>.v<version>.proto
  <domain>/<Name>.v<version>/<Name>.v<version>.descriptor.pb  # with --descriptor-set
  <domain>/<Name>.v<version>/schema-manifest.json
```

Representative type mapping:

| Modelable | Protobuf |
|:----------|:---------|
| `string`, `uuid`, `date`, `time`, `duration` | `string` |
| `int` | `int64` |
| `float` | `double` |
| `bool` | `bool` |
| `timestamp` | `google.protobuf.Timestamp` |
| `binary` | `bytes` |
| `decimal(p, s)` | `string` |
| `array<T>` | `repeated T` |
| `map<K,V>` | native `map<K,V>` for supported key/value shapes |
| `enum(a,b)` | generated enum |

Generated Protobuf artifacts support `reserved protobuf` declarations for
deleted field numbers and names. `modelable validate-compat --target protobuf`
guards field-number reuse, deleted-field reservations, target type changes,
requiredness changes, and inline enum value reuse. Descriptor-binary diffing,
explicit field-number pinning, and enum reservations remain follow-up work.

**Options:**

| Flag | Required | Default | Description |
|:-----|:---------|:--------|:------------|
| `--target` | Yes | — | Must be `protobuf` |
| `--out`, `-o` | No | `./dist/protobuf` | Output directory |
| `--registry` | No | `.modelable/registry.db` | Registry index path |
| `--registry-ids` | No | beside `SOURCE` | Registry id allocation ledger; allocated semantic IDs are included in schema manifests |
| `--descriptor-set` | No | disabled | Compile generated `.proto` files into per-schema descriptor `.pb` artifacts; requires `protoc` on `PATH` |

**Examples:**

```bash
modelable compile ./models --target protobuf --out ./dist/protobuf
```

---

### 5.22 `compile --target grpc` — Export the Scalable gRPC profile

```text
modelable compile PATH --target grpc --out DIR [--descriptor-set]
```

**Modelable 1.1 first slice — implemented as a compile target.**

Exports the generated Protobuf payload schemas plus a generic Scalable gRPC
service profile for each model or projection version. The service profile is
app-bound and generic; Modelable does not generate domain-specific engine RPC
methods in this slice.

The first slice emits:

- the same `<Name>.v<version>.proto` payload schema generated by
  `compile --target protobuf`;
- one unversioned `<domain>/semantic-types.proto` bundle per declaring domain;
- fully qualified wrapper imports for semantic model/projection fields;
- `modelable_signature` and deduplicated `semantic_types` manifest metadata;
- allocated `registry_id` values when compilation uses `registry-ids.lock`;
- one `<Name>.v<version>.grpc.proto` service profile per model or projection
  version;
- one `schema-manifest.json` and one `service-manifest.json` per version;
- generic `CommandService` and `EntityReadService` service definitions;
- generic command, command-result, read-result, list-result, read-request,
  schema-identity, and index-metadata envelope messages;
- `read_indexes` service-manifest metadata from declared primary/secondary
  indexes, with primary fallback metadata derived from existing `@key` fields
  when no index declaration exists;
- optional compiled service descriptor artifacts when `--descriptor-set` is
  passed.

Output layout:

```text
dist/grpc/
  <domain>/semantic-types.proto
  <domain>/<Name>.v<version>/<Name>.v<version>.proto
  <domain>/<Name>.v<version>/<Name>.v<version>.grpc.proto
  <domain>/<Name>.v<version>/<Name>.v<version>.grpc.descriptor.pb  # with --descriptor-set
  <domain>/<Name>.v<version>/schema-manifest.json
  <domain>/<Name>.v<version>/service-manifest.json
```

Generated gRPC artifacts participate in
`modelable validate-compat --target grpc`; read-index changes are reported as
`requires_read_rebuild`. Scalable-side fixtures that register generated
descriptors and manifests remain follow-up work before treating the generated
service profile as a fully proven runtime integration.

**Options:**

| Flag | Required | Default | Description |
|:-----|:---------|:--------|:------------|
| `--target` | Yes | — | Must be `grpc` |
| `--out`, `-o` | No | `./dist/grpc` | Output directory |
| `--registry` | No | `.modelable/registry.db` | Registry index path |
| `--registry-ids` | No | beside `SOURCE` | Registry id allocation ledger; allocated semantic IDs are included in payload schema manifests |
| `--descriptor-set` | No | disabled | Compile generated service profile into per-service descriptor `.pb` artifacts; requires `protoc` on `PATH` |

**Examples:**

```bash
modelable compile ./models --target grpc --out ./dist/grpc
```

---

### 5.23 `compile --target event-sink` — Export the event-sink contract

```text
modelable compile PATH --target event-sink --out DIR
```

Writes `event-sink.json`, containing the standard change-event envelope,
versioned event payload schemas, normalized operation coverage, and the
transactional outbox/deduplication contract. This is an adapter-neutral
contract artifact; broker delivery and live materialization are runtime
follow-up work.

Changed event-sink artifacts additionally produce target-specific compatibility
consequences for removed event operations and changed payload schemas.

### 5.24 `spec` — Track external specifications

```text
modelable spec add ID --kind <dbt|fhir|odcs> --source PATH_OR_URL --ref Domain.Model@version [--source-name NAME] [--path PATH]
modelable spec status [--path PATH] [--json] [--fail-on drifted,error]
modelable spec diff ID [--path PATH] [--json]
modelable spec sync [ID] [--path PATH] [--preview|--write]
```

Tracks external specification files in `.modelable/specs.yml`, compares their
current content to a bound Modelable model version, and reuses the same
compatibility rules as `diff`/`attach` to classify drift.

- `spec add` records the source path or URL, source kind, target ref, optional
  source object name, and default update policy. The config is intended to be
  source-controlled.
- `spec status` reports `clean`, `drifted`, or `error` for each tracked source.
  `--json` is intended for CI and automation.
- `spec diff` lists field-level changes for one tracked source.
- `spec sync --preview` renders the proposed `.mdl` version update without
  writing; `--write` appends a new model version and records the source hash
  and change set in the `.attachments.json` sidecar.

**Remote sources:** `--source` accepts HTTP/HTTPS URLs in addition to local
file paths. Remote sources are fetched on every `status`, `diff`, or `sync`
invocation and cached under `.modelable/specs-cache/<id>/`. Bearer token
authentication is supported via the `MODELABLE_SPEC_TOKEN` environment
variable.

Live catalog publishing and scheduled polling remain deferred.

**Examples:**

```bash
modelable spec add customer-dbt --kind dbt --source ./dbt/schema.yml --source-name Customer --ref customer.Customer@1
modelable spec add remote-dbt --kind dbt --source https://git.example.com/schema.yml --source-name Customer --ref customer.Customer@1
MODELABLE_SPEC_TOKEN=xxx modelable spec status --json --fail-on drifted,error
modelable spec sync customer-dbt --preview
modelable spec sync customer-dbt --write
```

---

### 5.25 `extract-enum` — Extract a shared semantic enum

```text
modelable extract-enum --name NAME --domain DOMAIN --field domain.Model@version.field [--field ...] [--change-kind additive|breaking] [--path PATH] [--dry-run]
```

Converts two or more identically-shaped `enum(...)` field-type occurrences
(see the `ENUMSHAPE` discovery lint documented in [Language Reference
§3.10](language-reference.md#310-terminology-enum-model-version-and-projection-variants))
into references to a single new `semantic` enum declaration -- the explicit,
human-driven extraction step evolution plan A1 pairs with that lint's purely
informational discovery.

- `--name` / `--domain` name the new declaration and the domain that owns
  it; both are required choices, never inferred.
- `--field` (repeatable, at least two required) selects the exact field
  locations to convert, in `domain.Model@version.field` form -- the same
  format the `ENUMSHAPE` warning's message already lists occurrences in.
  Every selected field must share the *exact* same member set; extraction
  never merges differently-shaped fields on its own.
- `--change-kind` sets the new declaration's own `(additive|breaking)`
  header (default `additive`).
- `--dry-run` prints the unified diff without writing any files.

Every selected field's `enum(...)` type text is rewritten in place via a
surgical, single-line text edit -- every other line in the file, including
comments, is copied through unchanged (the underlying IR has no concept of
comments at all, so a full re-render-based approach would silently drop
them; this command never re-renders a whole file). The new `semantic`
declaration is inserted into the owning domain, right after its
`owner`/`contact`/`description` attributes. Before writing anything, the
candidate result is fully reloaded and validated, and every implemented
codegen target is run against it to catch a target-breaking edit before it
reaches disk; if either check fails, nothing is written.

**Aborts rather than guesses** when: a selected version is declared via
`evolves` (the field's `enum(...)` text isn't present to rewrite -- extract
from the version where it's textually declared instead); a field's type
spans more than one line; the owning domain doesn't exist; the chosen name
collides with an existing declaration; or the selected fields' member sets
don't match exactly.

Strict-subset occurrences can be retyped to an `enum projection` reference
after the projection is declared. The field reference uses the same exact
version and bare-reference rules as semantic-enum references; the compiler
and supported target capability checks then preserve the projection's nominal
identity. Targets without a dedicated subset-enum representation report the
documented structural-loss boundary rather than silently treating it as the
source enum.

**Example:**

```bash
modelable extract-enum \
  --name OrderStatus --domain orders \
  --field orders.Order@1.status --field orders.OrderHistory@1.previousStatus \
  --dry-run
```

---

### 5.26 `compact-version` — Compact a version into an evolves delta

```text
modelable compact-version domain.Model@version [--path PATH] [--dry-run]
```

Proposes an `evolves` delta for an existing full-form model version against
its base (see [Language Reference
§2.7](language-reference.md#27-model-version-evolution-evolves)) -- the
"adopt concise authoring" half of evolution plan A2's expand/compact pair.

- Only proposes `add`, `remove`, and `replace` outright. A `rename` is only
  proposed when the removed field carries `@deprecated(replacedBy:
  "newName")` naming a field the target version added -- the same evidence
  the compatibility checker already recognizes as a rename. Any other
  removed/added pair, however similar, stays a separate `remove` and `add`;
  this command never guesses a rename from name or type similarity.
- Aborts, rather than reorder fields, when the target version's field order
  cannot be reproduced by "base's surviving fields in their original
  relative order, followed by newly-added fields at the end" -- the only
  shape `add` (which always appends) can produce. Reordering would change
  generated field/column order in every codegen target, a real artifact
  change A2 forbids.
- Aborts if the base version's `access` block, or the retired model-level
  `@wire` annotations it may still carry before migration, cannot be
  inherited-or-replaced-whole: `evolves` has no syntax for
  "explicitly none" when the base has some, so a target version that
  genuinely drops all of them cannot be expressed as a delta.
- Aborts if the target version's field block contains any comment, rather
  than risk discarding it.
- Before writing anything, every implemented codegen target is run against
  both the original and the candidate compacted workspace and their output
  is required to be byte-identical.

**Example:**

```bash
modelable compact-version orders.Order@2 --dry-run
```

---

### 5.27 `expand-version` — Expand an evolves-declared version to full form

```text
modelable expand-version domain.Model@version [--path PATH] [--dry-run]
```

The inverse of `compact-version`: renders an `evolves`-declared version's
already-normalized complete field list back out as a full-form declaration,
for review or to stop authoring that version as a delta. Aborts if the
`evolves` block contains any comment, and (like `compact-version`) verifies
every implemented codegen target's output is byte-identical before writing
anything.

**Example:**

```bash
modelable expand-version orders.Order@2 --dry-run
```

---

## 6. AI Integration Details

The `update` command and mutation planning in `chat` use the configured LLM
provider. Deterministic workspace questions in `chat` remain available without
a provider. The model is configurable by command flag, environment variable,
or workspace config; see section 12.

- `describe` and `generate` use local workspace summaries and import/scaffolding logic.
- Generated `.mdl` output is validated through the Lark parser pipeline when `--output` is supplied to `generate`. Malformed output is caught before writing to disk.
- Complex scenario generation may take 10–30 seconds.

## 7. Quick-Start Workflow

```bash
# 1. Create a domain definition
modelable create domain --output-dir ./my-models

# 2. Add a model with local generation
modelable generate --from "order processing model" --output ./my-models/Order.mdl

# 3. Validate the new file
modelable validate ./my-models/Order.mdl

# 4. Understand what it does
modelable describe ./my-models/Order.mdl

# 5. Inspect lineage
modelable lineage billing.BillingCustomer@1 --path ./my-models

# 6. Compare versions
modelable diff customer.Customer@1 customer.Customer@2 --path ./my-models

# 7. Compile to JSON Schema and TypeScript
modelable compile ./my-models --target json-schema --out ./dist/jsonschema
modelable compile ./my-models --target typescript --out ./dist/types

# 8. Generate documentation
modelable docs ./my-models --out ./dist/docs
```

## 8. Output and Exit Codes

- All human-readable output uses `rich` for colored, formatted terminal output.
- Exit code `0` indicates success.
- Exit code `1` indicates a validation error, resolution failure, or unrecoverable CLI error.
- Commands that produce no output (e.g., no matching models found) exit `0` with a warning message.

## 9. Open Design Decisions

- **Plugin architecture for compilers:** The compile targets are currently hard-coded. A plugin registry for third-party targets is deferred.
- **Authentication for registry commands:** Apicurio supports an explicit bearer
  token or `MODELABLE_APICURIO_TOKEN`. OAuth, mTLS, and OpenMetadata
  authentication mechanisms remain deferred.
- **Incremental compilation:** Whether `compile` should track which files changed and only recompile affected artifacts is deferred.
- **LSP parser mode:** The language server currently uses Lark Earley for correctness. Whether to migrate to LALR for lower-latency IDE responses is deferred.

**Resolved:**

- **Definition format:** Custom text IDL (`.mdl`), parsed with Lark (Earley). See [language-reference.md](language-reference.md).
- **AI model configuration:** LLM-backed commands use configurable model selection by flag, environment variable, workspace config, then CLI default. See section 12.

---

## 10. Additional Command Contracts

Sections 10.1 through 10.6 and 10.10 describe shipped local commands. Federated
registry management, dependent write-back queries, and signature verification
in sections 10.7 through 10.9 remain deferred.

The current `codegen` command reports all implemented formats in this repository,
including C#, Java, Python, Rust, Go, SQL DDL, dbt YAML, FHIR R4 profiles,
OpenMetadata JSON, and OpenLineage events. Additional future first-class
generated-language targets remain deferred until their dedicated emitters exist.

### 10.1 `inspect` — Inspect compiler-expanded definitions

```text
modelable inspect <Entity>@<version> --auto [--path PATH]
```

Displays the compiler-expanded auto projections (`db`, `request`, `reply`, `event`) for a given entity version. The output is a `.mdl`-like representation of the generated projection fields with full lineage annotations.

**Defined in:** [language-reference.md](language-reference.md) §3.7 and [architecture.md](architecture.md) §17.

### 10.2 `transform` — Emit and explain a target artifact

```text
modelable transform <Entity>@<version> --to <target> [--explain] [--path PATH]
```

Emits the target artifact (e.g., Avro schema, JSON Schema) for a single model version and optionally prints an explanation of mapping decisions.

When `--out` is supplied, the command writes the artifact to disk, writes a `.provenance.json` sidecar next to it, and prints the standard audit summary to stdout.

**Defined in:** [language-reference.md](language-reference.md) §5.1.

### 10.3 `suggest-projection` — AI-assisted projection proposal

```text
modelable suggest-projection --source <Domain.Model@version> --consumer <domain>
```

Proposes a projection definition with field derivations tailored to a consuming domain, using the AI integration described in §3.7.

The generated `.mdl` is validated before any file write.

When `--output` is supplied, the command writes the generated projection to disk, writes a `.provenance.json` sidecar next to it, and prints the standard audit summary to stdout.

**Defined in:** [language-reference.md](language-reference.md) §5.1.

### 10.4 `update` — Natural-language model or projection edit

```text
modelable update <Domain.Model@version> "<edit instruction>" --path PATH [--output FILE] [--preview] [--provider NAME] [--model MODEL] [--base-url URL]
```

Applies a natural-language change request to an existing model or projection version, rewrites the `.mdl` source, and validates the result before writing. By default it updates the source file for the referenced definition; `--output` can direct the result to an alternate path. `--preview` shows the rendered diff without writing changes.

When `MODELABLE_LLM_PROVIDER=ollama` or `MODELABLE_LLM_PROVIDER=anthropic`, or the matching `--provider` flag is set, and `--model <model>` is supplied, `update` asks the configured provider for a structured edit plan before applying the change. A configured provider is required; without one the command fails with a message explaining how to configure it.
When the command writes a file, it prints a concise audit summary including the provider, model, validation status, written path, source ref, and repair count, and it writes a `.provenance.json` sidecar next to the updated `.mdl`.

**Defined in:** section 12.

### 10.5 `chat` — Interactive model conversation

```text
modelable chat --path PATH [--ref <Domain.Model@version>] [--message TEXT]
               [--docs-index PATH] [--provider NAME] [--model MODEL] [--base-url URL]
```

Starts one persistent conversational session against the workspace. Without
`--message`, the command prompts for turns until `/exit`, `/quit`, or EOF.
`--message` sends one turn and exits, which is useful for read-only questions,
preview automation, and tests. `--ref` supplies the initial focused model or
projection.

Read-only questions execute immediately. Supported deterministic question
types cover:

- workspace, model, and projection summaries;
- ownership;
- projection lineage;
- downstream dependents and impact;
- declared indexes;
- compatibility between two versions; and
- workspace validation diagnostics.

`/context`, `/describe [ref]`, and `/ask <question>` provide explicit offline
forms. Documentation questionsGround high-confidence answers in retrieved
evidence from the Searchable documentation index and cite the matching sources.
Defaults to the bundled documentation index shipped with Modelable;
`--docs-index` provides an override. `/docs <question>` remains
the explicit force-retrieve form. Mutation, compile, apply/discard, and other
slash-command turns never automatically load documentation retrieval, and
automatic routing can be disabled by session-aware clients. Natural-language equivalents such as
`Who owns customer.Customer@1?` and
`What depends on customer.Customer@1?` work without a provider.

For example:

```text
modelable chat --path ./workspace
you> /docs How do I configure the registry?
```

Mutation requests require a configured provider because they require intent
synthesis. They may create a complete entity or projection, add or revise
fields and indexes, or update projection sources, mappings, joins, filters,
and grouping through a closed typed operation vocabulary. For example:

```text
add a customer entity with address
create a customer summary projection from customer.Customer@1
add an optional loyaltyTier field to customer.Customer@2
```

Changes to an existing published contract append the next version by default.
An in-place edit requires an explicit draft-edit request. Its preview warns
that Modelable cannot infer publication state from local source files.

Mutation turns never write immediately. The session stages a deterministic
change set and prints these sections in order:

1. Summary
2. Assumptions
3. Proposed definitions and operations
4. Changed definitions
5. Affected definitions
6. Compatibility and validation
7. Unified diff
8. Confirmation instructions and change-set ID

The affected-definition section explains downstream entity and projection
impact. Empty affected or compatibility sections are shown as `- none`; they
are not omitted. Unified diffs are grouped by source file and remain plain
text for terminals, logs, and future editor clients.

Only one proposal is pending. A new mutation request refines and replaces it
with an explicit replacement notice. Read-only questions leave it untouched.
Use natural-language `apply`, `apply it`, or `confirm`, or use `/apply`, to
apply the exact displayed change-set ID. Use `/discard` (or `discard`,
`discard it`, or `cancel`) to clear it without writing.

Before applying, Modelable verifies every source fingerprint and rebuilds the
staged workspace. If a source changed after preview, application is rejected
and the proposal remains pending for review or discard. Multi-file writes use
rollback protection and report success only after the workspace reloads.

The following condensed transcript abbreviates paths and diff context. The
`Proposed change set` label identifies the change-set ID returned with the
preview; the section names match the CLI output:

```text
you> add a customer entity with address
assistant> Proposed change set 4f83a912
Summary
Create customer.Customer@1

Assumptions
- Address is inline

Proposed definitions and operations
- create_model: customer.Customer@1

Changed definitions
- customer.Customer@1: created entity

Affected definitions
- none

Compatibility and validation
- none

Unified diff
--- customer.mdl
+++ customer.mdl (preview)
@@
+  entity Customer @ 1 (additive) {
+    @key customerId: uuid
+    address: object { street: string city: string postalCode: string country: string }
+  }

Apply change set 4f83a912 with /apply or refine it with another request.
Use /discard to cancel.

you> /apply
assistant> Applied change set 4f83a912.
Written paths
- customer.mdl
Changed definitions
- customer.Customer@1: created entity
Focused reference
customer.Customer@1
```

Without a provider, a mutation request explains that intent synthesis requires
provider configuration and leaves all files unchanged. Registry
synchronization, publishing, deployment, filesystem, shell, and other external
operational requests remain unsupported. They are roadmap follow-ups with
separate authorization, credential, preview, confirmation, and audit
requirements.

#### Local conversational compilation

Chat can stage a real local compilation either from a natural-language request
or from the deterministic command:

```text
/compile <target> [--domain <name> ...] [--out <relative-path>] [--descriptor-set]
```

For example, `compile this workspace to Rust`, `compile the customer domain to
JSON Schema`, and `/compile protobuf --domain customer --descriptor-set` all
produce the same closed `CompilePlan`. Natural-language compilation requires a
configured provider; `/compile` does not call one. Targets are the implemented
targets listed under `modelable compile` in section 5.6.
Repeat `--domain` to select multiple domains. Domain names must exist and the
selected scope must include its required dependencies. `--out` must be a
normalized, relative POSIX directory inside the workspace; it cannot overlap
source files, `.git`, `.modelable/audit`, or Modelable's staging and lock
locations. Omitting it uses the target's normal `dist/...` default.
`--descriptor-set` is accepted only for Protobuf and gRPC and requires local
`protoc`.

Preview runs the real compiler in a private temporary directory outside the
workspace. It does not create output directories or change source, generated,
registry, ledger, plan, descriptor, or audit bytes. The textual preview shows:

1. the normalized target, domains, output, and descriptor choice;
2. affected domains, entities, projections, semantic types, emitted-artifact
   references, cross-domain dependencies, and registry-ID additions;
3. every created, changed, and unchanged destination;
4. complete unified before/after diffs for UTF-8 text files; and
5. exact before/after byte sizes and SHA-256 hashes for binary files such as
   `registry.db` and descriptor sets, plus warnings.

Only the literal /apply command, entered exactly and case-sensitively, can
authorize a CLI compilation preview. The aliases `apply`, `apply it`, and
`confirm` continue to apply source-edit proposals but do not authorize
compilation. `/discard`, a replacement request, session expiry, `/quit`, or
`/reset` disposes the staged bytes. Preview text above 2 MiB is rejected before
it can become pending; use direct `modelable compile` for that output.

Apply rechecks all source, destination, registry-ledger, registry-database,
parent-path, symlink, manifest, and staged-file fingerprints. Any mismatch
makes the preview stale and requires a new preview; Modelable does not merge or
overwrite a concurrently changed generated file. Promotion copies the exact
staged bytes without recompiling. Existing destinations are backed up,
individual replacements are atomic, and any replacement, verification, or
audit failure rolls back changed files and removes files and empty directories
created by that failed apply. Files outside the manifest are never deleted.

Every successful conversational apply writes
`.modelable/audit/compilations/<action-id>.json`. The versioned record includes
the canonical plan, confirmation surface, provider/model identity when known,
affected references, destination paths/statuses/sizes/hashes, registry-ID
allocations, warnings, manifest fingerprint, and outcome. It excludes prompts,
responses, source and artifact contents, credentials, tokens, environment
variables, and unrelated paths. Direct `modelable compile` remains the trusted
non-conversational fallback and does not write this conversational audit.

The standalone `modelable update` command retains its existing behavior and
provenance sidecars; chat confirmation applies only to a pending conversational
change set.

#### VS Code `@modelable` companion

The VS Code extension exposes the same Python conversation and compilation
services through a native `@modelable` chat participant. For example:

```text
@modelable is the workspace valid?
@modelable add a customer entity with address
@modelable add a projection for active customers
@modelable compile this workspace to Rust
```

The active `.mdl` editor selects the workspace and focused definition. Without
an active model editor, exactly one open folder containing `workspace.mdl`
must be available. Save dirty model files before sending a turn. Mutation
replies retain the canonical textual preview and add server-supplied definition
anchors plus **View Diff**, which opens exact virtual before/after snapshots.
Compilation replies add affected-definition anchors, structured generated-file
evidence, **View generated diffs** for text outputs, binary hash/size summaries,
registry-ID additions, and an audit link after apply. Apply and Discard are
native follow-ups tied to the exact pending action ID. Applying a compilation
also refuses any dirty open generated destination; save or close it first.
`/reset` closes the session. Expired, restarted, stale, source-diverged, or
destination-diverged sessions require a fresh preview and write nothing.
Clients may also supply `documentationIndexUri` when creating a session to
enable automatic documentation routing against a workspace-local Searchable
index. `automaticDocumentation: false` opts that session out while preserving
`/docs` as a force-retrieve command. Automatic retrieval failures fall back to
ordinary chat; explicit `/docs` reports the retrieval error.

The static Playground uses the same contract with a bundled JSON Searchable
index under its same-origin assets. It keeps JSON document shards until the
Searchable structured-binary document-store follow-up is published.

Provider resolution is identical to `modelable chat`: workspace and environment
configuration remain Python-owned. The extension does not parse, validate, or
write `.mdl` files and does not apply a VS Code `WorkspaceEdit`.

The CLI, VS Code participant, and browser playground share this typed Python
planner and lifecycle engine. Their interfaces differ, but grounded queries,
clarification, preview, refinement, Apply, Discard, and reset use the same
closed plan vocabulary. Provider output contains typed operations rather than
raw Modelable source; Python renders and validates the canonical source.

**Defined in:** section 12.

### 10.6 `models` — List installed Ollama models

```text
modelable models [--base-url URL]
```

Lists the models installed on a local Ollama server, so a model name is
known before passing `--provider ollama --model <name>` to `chat`, `update`,
or `docs-ask`. `--base-url` resolves the same way as the other LLM commands:
flag, then `MODELABLE_LLM_BASE_URL`, then `OLLAMA_HOST`, then
`http://localhost:11434`.

If no models are installed, prints a hint to run `ollama pull <model>`. If
the Ollama server is unreachable, exits with an error describing the
connection failure.

### 10.7 `registry` — Local offline registry snapshots

The currently implemented registry lifecycle is an offline snapshot workflow.
An explicit `import domain ... from registry "..."` may resolve a local mirror
under `mirror/<registry>/`; remote registry adapters remain deferred. It does
not contact a source registry during ordinary compilation or analysis.
The public CLI retains `registry.db` as the stable filename for the rebuildable
derived index; durable dependency state is stored in `registry.lock` and its
content-addressed objects:

```text
modelable registry resolve SOURCE [--out DIR] [--artifact-manifest FILE]...
  [--package-manifest FILE]... [--lifecycle FILE]
modelable registry resolve-git REPOSITORY --ref REF [--out DIR] [--artifact-manifest FILE]...
modelable registry diff SOURCE [--out DIR] [--format text|json]
  [--artifact-manifest FILE]... [--package-manifest FILE]... [--lifecycle FILE]
  [--migration FILE]
modelable registry update SOURCE [--out DIR] [--format text|json] [--dry-run]
  [--artifact-manifest FILE]...
  [--package-manifest FILE]... [--lifecycle FILE] [--migration FILE]
modelable registry verify [--out DIR] [--format text|json]
modelable registry rebuild-index [--out DIR]
modelable registry status [--out DIR] [--format text|json]
modelable registry prune [--out DIR]
modelable registry usage SOURCE [--format text|json|manifest]
  [--usage-manifest FILE]... [--artifact-manifest FILE]...
modelable package validate MANIFEST
modelable package inspect MANIFEST [--format json]
modelable package pack MANIFEST [--snapshot DIR] --out FILE
modelable package verify ARTIFACT
modelable package unpack ARTIFACT --out DIR
modelable extension run MODULE --descriptor FILE --pin FILE --plan FILE [--configuration FILE] [--trust]
modelable query SOURCE --request FILE|-
  [--usage-manifest FILE]... [--lifecycle FILE] [--migration FILE]
```

Compilation can compose local source files with a validated offline snapshot
by passing `--snapshot DIR`; the snapshot is loaded before ordinary reference
validation and target generation.

- `registry resolve` writes `.modelable/registry.lock` and deterministic,
  content-addressed contract objects under `.modelable/registry/objects/`.
  New lock documents declare the `modelable.lock/v1` protocol; readers retain
  compatibility with the legacy `modelable.registry.lock.v1` identifier.
  The current `SOURCE` implementation is the explicit offline local source
  adapter. When a source declares an imported registry domain, the adapter
  loads only the matching local `mirror/<registry>/` tree and records the
  normalized import requirements in the lock. `registry resolve-git` is an
  explicit local-only adapter: it reads tracked `.mdl` files from `REPOSITORY`
  at `REF`, never fetches, and records Git URI provenance. Network-backed
  adapters remain disabled by this CLI.
  Extension pins created from descriptors persist the canonical descriptor and
  its SHA-256 descriptor hash in the lock. `registry verify` validates that
  embedded descriptor metadata still matches the pin; legacy pins without an
  embedded descriptor remain readable but cannot provide this additional check.
  The native `modelable.extension-host/v1` WASM boundary accepts only an
  explicitly trusted exact implementation pin and validated `modelable.plan/v1`
  input. It returns deterministic structured artifacts, diagnostics,
  compatibility findings, or failures; modules have no ambient filesystem or
  network imports.
  `--lifecycle FILE` supplies external `modelable.lifecycle/v1` metadata keyed
  by canonical declaration identity. The lock stores it deterministically and
  rejects identity removal or backward state transitions.
  Lifecycle entries are not part of declaration signatures and are absent unless
  `--lifecycle` is explicitly supplied.
- `registry diff` stages a candidate in a temporary directory and reports exact
  added, removed, and changed contract identities and usage surfaces without
  changing local state. Its JSON output also includes required consumer-update,
  event-replay, and storage-migration actions for changed application surfaces,
  target-specific compatibility consequences for changed generated registry
  manifests, and the validated consequence graph, plus
  consequence facts with causal paths from the contract reference to each
  affected surface. Newly added model and projection versions are checked
  against the latest prior locked version and add a direct `breaking` or
  `recompile` consequence when compatibility work is required. Changed locked
  model versions with index changes also add `storage_migration` consequences.
  Added model versions also expose per-change source-compatibility findings as
  target-neutral consequences. Event-surface operation changes add `event_replay`
  consequences with causal paths.
  Projection changes that require rebuilding materialized state add
  `projection_rebuild` consequences.
  Projection access and classification changes add `governance_review`
  consequences when human review is required, including through
  `modelable impact` for a direct projection version transition.
  Projection representation changes -- a `mapping`'s `as`/`using`/`type` for a
  target -- add target-neutral `breaking` or `recompile` consequences with
  causal paths.
  Additive enum-member growth that carries an exhaustive-consumer implication
  adds a `consumer_update` review consequence with a causal path.
  Newly added enum-projection versions are also classified as direct
  `breaking` or `recompile` consequences, with any enum-consumer implications
  retained as additional actions.
  Breaking model-version changes also propagate consequences to dependent
  projections with causal paths.
  Newly added required model fields with defaults add `data_backfill`
  consequences because existing records need a deterministic backfill.
  Changed locked contract identities also add required `recompile` consequences.
  Pass `--artifact-manifest FILE` to include
  compiler output evidence; changed generated artifacts add required
  `regenerate` consequences.
  Artifact manifests also preserve JSON and text artifact content in their
  entries, and registry usage evidence carries that content forward for
  offline target-compatibility evaluation. Binary artifacts remain hash-only.
  Changed `sql-postgres` and `sql-clickhouse` artifacts additionally produce
  target-specific storage-migration consequences when their definitions change.
  Changed `json-schema` artifacts additionally produce target-specific source-
  compatibility consequences when properties or requiredness change.
  Changed `avro` artifacts additionally produce target-specific compatibility
  consequences when schema fields or types change.
  Changed `openapi` artifacts additionally produce target-specific compatibility
  consequences when operations, bindings, or schemas change.
  Changed `fhir-profile` artifacts additionally produce target-specific
  compatibility consequences when profile elements or cardinalities change.
  Changed `odcs` artifacts additionally produce target-specific compatibility
  consequences when contract properties or requiredness change.
  Changed `protobuf` artifacts additionally produce target-specific wire
  compatibility consequences when schema fields or descriptors change.
  Changed `grpc` artifacts additionally produce target-specific compatibility
  consequences when service read indexes or descriptors change.
  Registry-diff JSON also includes a validated `usage.consequence_graph` using
  the `modelable.consequence/v0` node and edge contract; the flat consequence
  list remains available as a compatibility view.
- `registry update --dry-run` resolves, validates, and diffs the candidate while
  leaving the durable lock and objects unchanged. Without `--dry-run`, update
  validates that candidate and atomically replaces the lock;
  it never contacts a network source and retains reusable objects. It rejects a
  candidate that changes the canonical content of an existing logical identity;
  new versions remain valid candidates. JSON output also includes deterministic
  `dependencies` and `usage` sections, classifying exact requirement and usage
  evidence additions, removals, and changes. The `usage.consequences` entries
  use the same action, status, reason, and causal-path shape as `impact` output.
  The same `usage.consequence_graph` is included in dry-run and policy-error
  JSON responses.
  Custom registry policy evaluators may return structured `Consequence` values
  in `PolicyEvaluation.consequences`; these are included in
  `usage.consequences`, `usage.required_actions`, and the validated graph in
  successful and policy-blocked update output.
  The JSON payload includes a `policy` object with configured blocked actions,
  any violating action names, and structured `findings` containing each
  finding's action, status, reason, and causal path. Policy applies to every
  non-compatible consequence,
  including breaking, migration-required, and review-required findings. A
  blocked real update exits nonzero, retains its validated candidate under
  `registry/candidates/<lock-hash>/` for review, and includes that retained
  candidate path in JSON output. If an update is interrupted or
  lock replacement fails, newly copied objects and temporary lock files are
  removed.
- `registry verify` checks lock/object presence, hashes, signatures, and
  identities entirely offline, and reports source drift when a recorded local
  source is still available but no longer matches its provenance hash. It also
  rejects duplicate keys, non-finite JSON values, non-object payloads, and
  non-deterministic lock/object serialization.
- `registry rebuild-index` reconstructs the derived `registry.db` from the
  validated lock and objects, without loading or refreshing source files.
- `registry status` reports the local snapshot without refreshing it.
- `registry prune` removes object files that are not reachable from the current
  lock after validation succeeds.
- `registry usage` exports the normalized usage graph, or the compact manifest
  of exact model references, signatures, and application-facing API, event, and
  persistence surfaces with `--format manifest`. Both forms
  include a path-independent `application_id`, configured package IDs, and
  `package_id` on references assigned to a package; the existing `application`
  name remains for compatibility. Pass `--artifact-manifest FILE` to include
  generated artifact declarations; the graph adds `generated_artifact` nodes and
  `generated_from` edges, while the manifest carries their target, path, ref,
  and SHA-256 hash. The option is repeatable for multiple target outputs.
  Pass `--usage-manifest FILE` to add validated compiled-consumer evidence to
  the graph; repeat it to aggregate multiple applications or repositories.
  Matching requires the exact contract reference and signature, so stale or
  unrelated evidence is ignored. Aggregated output uses `--format json` or
  `--format text`; `--format manifest` remains the single application's
  compact manifest.

The lock and object files are the durable snapshot; `registry.db` remains a
rebuildable compiler index. Lock requirements retain the requested version
selector, exact resolved identity, source provenance, signature, and object
hash used offline, including direct and transitive dependencies. Verification
also checks that this list is complete and matches every dependency edge in the
locked objects.
Verification also rejects conflicting content hashes for one logical identity.
Semantic and enum-projection objects retain source paths and hashes when
resolved from a local file. Snapshot objects also retain the domain metadata
and declarations required to generate equivalent target artifacts offline.

Network-backed source adapters remain deferred; local mirrored sources resolve
and pin their transitive dependency closure. Cross-application usage
aggregation is available through repeatable `registry usage --usage-manifest`
inputs. Registry updates now apply configured action blocks and external PII
policy checks to known surface consequences. Additional organization-specific
policy rules can be added at this evaluator boundary without changing `.mdl`
grammar or semantic IR. The similarly named
federated `init`, `peer`, `graph`, and `sync` commands are not part of the
current CLI and must not be treated as available interfaces.

See [compiler-reference.md](compiler-reference.md) §14.

### 10.7.1 `package` — Validate and distribute semantic packages

Package manifests are external TOML files with immutable package identity,
explicit exports, and dependency constraints. Package operations are offline
and explicit. `registry resolve` or `registry update` must first create a
package-aware `modelable.lock/v1` snapshot using repeatable
`--package-manifest FILE` options.

```text
modelable package validate MANIFEST
modelable package inspect MANIFEST [--format json]
modelable package pack MANIFEST [--snapshot DIR] --out FILE
modelable package verify ARTIFACT
modelable package unpack ARTIFACT --out DIR
```

`package validate` checks manifest syntax, identity/version rules, export
selectors, and dependency constraints. `package inspect` prints the canonical
normalized manifest. `package pack` reads only a verified local snapshot and
writes a deterministic `modelable.package/v1` ZIP containing the normalized
manifest and canonical semantic objects. `package verify` checks archive paths,
canonical JSON, object hashes, exports, and package content digests without
contacting a service. `package unpack` verifies first, then writes the checked
manifest and objects to the requested directory; it refuses to overwrite
existing files.

OCI transport and network operations are intentionally separate follow-up
work; normal compilation and package verification remain offline.

### 10.7.2 `extension run` — Execute a trusted WASM extension

```text
modelable extension run MODULE --descriptor FILE --pin FILE --plan FILE
  [--configuration FILE] [--virtual-file PATH=FILE]... [--trust]
  [--fuel N] [--max-memory-pages N] [--max-output-bytes N]
```

`extension run` executes one external WASM module against a validated
`modelable.plan/v1` document. It refuses execution unless `--trust` explicitly
allows the exact pin supplied by `--pin`; the descriptor, implementation hash,
and accepted plan protocol are checked before execution. The native host admits
no module imports and applies deterministic fuel, memory, and output limits.
Configuration is a JSON object and all artifacts, diagnostics, compatibility
findings, and structured failures are returned as JSON. The command performs no
network access. Repeat `--virtual-file PATH=FILE` to provide declared UTF-8
inputs through the request; paths are relative POSIX paths and are not ambient
filesystem access.

### 10.7.3 `query` — Answer modelable.query/v1 requests

```text
modelable query SOURCE --request FILE|-
  [--usage-manifest FILE]...
```

`query` loads SOURCE locally and answers one read-only JSON request using the
`modelable.query/v1` envelope. Pass `--request -` to read the request from
stdin and write exactly one canonical JSON response to stdout; diagnostics go
to stderr. The service supports `declaration`, `referencesTo`, `lineage`,
`consumersOf`, `dependencies`, `dependents`, `changes`, `consequences`, and
`facets`. `facets` requires an `id` reference and returns the normalized,
deterministically ordered facets for that declaration or field reference.
When SOURCE is a directory (or an `.mdl` file with a sibling), an optional
local `modelable.facets.json` sidecar supplies the schemas and values; loading
it never changes `.mdl` syntax or performs network access.
`consumersOf` accepts exact compiled-consumer evidence through one or more
`--usage-manifest` files. Graph responses are deterministically ordered and
support `limit` plus opaque cursors; the limit counts edges and each page
contains the seed and endpoints for that page. The request is explicit and no
network or mutable state is accessed. The `lifecycle` query family requires
`--lifecycle FILE` and returns the canonical identity's external state and
replacement, without inventing a state when metadata is absent.
Pass `--migration FILE` to include explicit `modelable.migration/v1` lineage
edges in `lineage` results. Migration metadata is validated, canonicalized, and
never inferred from structural similarity.

Within query/v1, request envelopes remain strict so unsupported behavior cannot
be silently ignored. Response envelopes and node/edge objects may gain optional
members; existing members, meanings, ordering, and cursor selectors remain
stable. New query families are capability additions and older hosts may report
them as unsupported.

### 10.8 `dependents` — List downstream consumers

```text
modelable dependents <Domain.Model@version>
```

Lists all downstream projections and consumer entries that depend on the given model version. Reads the `consumers/` tree across the workspace and peer mirrors.

See [compiler-reference.md](compiler-reference.md) §14.

### 10.9 `lineage verify` — Verify content signatures

```text
modelable lineage verify <REF>
```

Verifies that the content signature (SHA-256) of the given model or projection matches the cached mirror. Reports mismatches that indicate upstream drift.

See [compiler-reference.md](compiler-reference.md) §14.

### 10.10 `attach` — Attach a model version to an external dbt, FHIR, or ODCS source

```text
modelable attach <Domain.Model@version> --source <path> --source-format <dbt|fhir|odcs> [--source-name NAME] --path PATH [--output FILE] [--preview]
```

Imports fields from an external dbt `schema.yml` model, FHIR R4
`StructureDefinition`, or ODCS YAML contract and compares them against the
referenced model version using the same field-by-field comparison as `diff`.
`--source-name` selects a specific dbt model or ODCS schema object when the
source file declares more than one; it is ignored for FHIR sources, which
describe a single resource.

- If the imported fields match the referenced version, no changes are made.
- Otherwise, a new model version is appended to the `.mdl` source with fields derived
  from the external source (existing field annotations such as `@key`, `@pii`, and
  `@classification` are preserved by field name) and a `change_kind` of `additive` or
  `breaking` computed from the same rules as `diff` (removed fields, type changes, enum
  changes, identity changes, and optional-to-required narrowing are breaking; everything
  else is additive).

By default the command writes the source file for the referenced definition; `--output`
directs the result to an alternate path. `--preview` shows the rendered diff without
writing changes.

When the command writes a file, it appends a record to a `.attachments.json` sidecar
next to the `.mdl` file describing the source format, matched source name, source
content hash, the version transition, the computed change kind, and the field-level
changes, and it prints the standard audit summary.

See [external integrations](integrations.md) for dbt, FHIR, and ODCS mappings.

## 11. Language Server

`modelable lsp` exposes the same parser, transformer, semantic validator, and
workspace index used by CLI validation. Supported editor behavior includes
diagnostics, semantic highlighting, definition lookup, hover information,
workspace-aware completion, references, rename, formatting, code actions, and
workspace commands. The LSP is an authoring aid, never a second source of
validation rules.

Workspace indexing includes local `.mdl` files and available local mirrors.
Network peer fetch and write-back are not editor responsibilities and remain
deferred. Protocol behavior is covered by `pytest-lsp` tests and the VS Code
extension smoke suite.

## 12. AI-Assisted Authoring

`update` and `chat` may call a configured provider. `generate`, `describe`,
`transform`, and `suggest-projection` retain deterministic local paths. Provider
output is treated as an edit proposal: it must parse, pass semantic validation,
and satisfy compatibility and governance checks before Modelable writes it.

Provider configuration is explicit through command flags, environment variables,
or workspace configuration. Prompts must redact sensitive binding values, and
written changes include an auditable summary and provenance sidecar where the
command contract requires one.

## 13. Development Toolchain

The CLI uses Python 3.14+, `uv`, Hatchling, Click, Lark, Pydantic, Ruff, mypy,
and pytest. The committed `cli/uv.lock` is the reproducible dependency graph.
Run development commands from `cli/`:

```bash
uv sync --extra dev
uv run ruff check .
uv run ruff format --check .
uv run pytest tests/ -v
```

The VS Code extension is built and tested from `vscode/` with `npm ci`,
`npm run build`, and `npm test`. See [maintainers](maintainers.md) for the full
repository gate and release policy.
