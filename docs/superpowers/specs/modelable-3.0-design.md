# Modelable 3.0 design

**3.0-draft.3** against 2.2.0 (`c5839beb`). The requester agreed to the D1–D9 direction and approved the [G0 review resolutions](#g0-review-resolutions-approved-2026-12-22) on 2026-12-22. G0 itself remains open until these resolutions are bound to system-spec requirement IDs and contracts per the [roadmap's G0 section](../plans/modelable-3.0-roadmap.md#g0--specification-approval-pending). Examples describe proposed 3.0 behavior.

[Language audit](modelable-3.0-language-audit.md) · [Implementation plan](../plans/modelable-3.0-roadmap.md) · [Current architecture](../../architecture.md)

## Agreed boundaries

- Data declarations define domain types, entities, values, events as business facts, keys, relationships, cardinality, optionality, nullability, constraints, invariants, units and evolution.
- Projections define derived data, including consumer views, selection, renaming, computation, joins, filters, aggregation and temporal relationships. Preserve chaining, transitive lineage and impact analysis. Use inline `from` inside a domain. Reject cycles and duplicate sources.
- A projection selects data. A mapping represents it. Mappings reference semantic declarations in one direction. No mapping is required to analyze or generate a model.
- Domains may span workspace files. Independent declarations may share a file or split by concern or format without extra imports, registration, directory conventions or file-order dependencies.

## D1 — Mapping rules

- `as "name"` renames. `using representation` chooses an encoding or type. Combine them on a field. Semantic type mappings apply across uses, e.g. `mapping Money { json using string }`.
- Resolve each option from built-in → workspace → domain → semantic type → model or projection → field. Specify only overrides. Support multiple named representations of the same target and subject. Unnamed mappings provide defaults. See D5 and D7 for versions.
- Named mappings inherit unnamed defaults per property. At equal scope the selected named option wins. A rename preserves inherited encoding and type. Support dotted nested paths such as `address.postalCode as "zip"`.
- Merge independent options and accept identical duplicates. Reject conflicting equal-precedence values with both locations. Unknown fields, representations, mapping names and versions fail.
- Reject a representation that cannot carry the semantic value domain's full declared precision and range, including temporal fields. `timestamp` is microsecond precision; a representation coarser than microseconds fails unless the value domain is explicitly constrained to that coarser precision.
- Resolve each subject selector from most to least specific — exact version, narrower contained range, broader range, all versions. Reject conflicting options in overlapping ranges when neither contains the other. Report both declarations regardless of order.
- Apply target conventions automatically. Support `camelCase`, `PascalCase`, `snake_case`, `SCREAMING_SNAKE_CASE`, `kebab-case` and `preserve`. Override conventions at workspace and declaration level. Explicit names win over conventions. Normalize acronyms consistently (`customerID` → `customer_id`), escape reserved identifiers and reject collisions at compile time.

| Target | Type or table | Field |
|---|---|---|
| JSON | — | firstName |
| TypeScript, Java, Avro | CustomerAccount | firstName |
| C#, Go | CustomerAccount | FirstName |
| Rust, Python, Protobuf | CustomerAccount | first_name |
| PostgreSQL | customer_account | first_name |

Rust `first_name` serializes to JSON `firstName` by default. Language identifiers and serialization names resolve independently.

```mdl
mapping defaults {
  json {
    naming snake_case
  }
}
```

## Worked example

Two files or one combined domain block, using built-in defaults.

`customer.mdl`

```mdl
domain customer {
  entity Customer @ 1 {
    @key
    id: uuid
    @pii
    email?: string
    createdAt: timestamp
  }

  projection PublicCustomer @ 1 from Customer @ 1 as c {
    id <- c.id
    joined <- c.createdAt
  }

  projection DirectoryEntry @ 1 from PublicCustomer @ 1 as p {
    id <- p.id
  }
}
```

`customer-mappings.mdl`

```mdl
domain customer {
  mapping Legacy @ 3 for PublicCustomer @ 1 {
    json {
      id as "customer_id"
      joined as "joined_at" using epochMicros
    }
  }
}
```

Default JSON uses `id`. Legacy clients receive `customer_id`. Both omit `email`. The directory derives its identifier from `Customer.id` through `PublicCustomer.id`.

## D2 — Retire external overlays

Convert TOML representation overlays into MDL mappings. Preserve effective selector outcomes and report untranslatable options. Retire overlay configuration keys, loaders, schemas and superseded tests from normal compilation after migration coverage. Keep the 2.x reader isolated to migration. Retain general project configuration in `modelable.toml`. Update [architecture §14](../../architecture.md#14-target-specific-overlays) for 3.0 while preserving reproducibility, non-executable inputs and unknown-key diagnostics.

## D3 — Value domains

Replace `json` with `document` for structured data. Keep logical and fixed-width numeric types. Support `@unique` and composite semantic uniqueness independently of physical indexes. Keep string format constraints semantic. Fail compilation unless target representations preserve the declared value domain. Never infer constraints from a target. C09 implemented this: `modelable validate` now rejects a model field's `@wire(rust.type: ...)` override to an unsigned or narrower Rust integer type unless an explicit `constraint { min, max }` proves the field's declared domain fits inside the target type's range — evidence must be present, never inferred. The [customer sample](../../../samples/mvp/customer.mdl) used to map signed `loyaltyPoints` to Rust `u64` with no constraint, silently losing negative values; it no longer overrides the Rust type (kept at the default signed `i64`, matching its declared domain) rather than adding a constraint that a different target (markdown, which has no `constraints` capability) could not also honor.

## D4 — Projection presets and annotations

- Keep `@pii` and `@classification`. Preserve sensitivity propagation and exclusions through chained projections.
- Use independent `projections for Customer @ 1 { request reply event }` presets. Move `db` to storage mappings. Replace `@server` with `@generated` and preserve request exclusions. Define the generation mechanism separately.
- Replace unrestricted `@custom` with typed facets. Remove subscriptions, materialisation, consumers and deferred registry and peer syntax. Reject unsupported binding properties explicitly. Every accepted construct must have implemented behavior.

## D5 — Identity and compatibility

- Separate semantic identity, mapping identity and generated artifact identity. Mapping edits require no semantic version bump. Support optional independent mapping versions. Require explicit selection for versioned mappings.
- Preserve published 2.x identities permanently. Link migrated identities explicitly without rewriting history. Support verification of historical artifacts and pins.
- Allocate Protobuf field numbers automatically in a version-controlled lockfile. Support explicit assignments, preserve verified historical numbers across reorder and mapping removal, and reserve retired numbers. Keep message allocations distinct from enum numbers and registry IDs.
- Report semantic and individual representation compatibility independently. Let consumers enforce selected dimensions, including storage migration requirements.

## D6 — Migration

- Before upgrading, run `modelable migrate --prepare` with 2.3.0 in every existing workspace. Save a manifest under `.modelable/migration/` with compiler revision, source and configuration fingerprints, overlays, target selections, dependencies, locks, resolved semantics, representation names, artifact fingerprints, Protobuf assignments and registry identities.
- `modelable migrate` previews without writing. `--apply` writes verified changes. Place mappings immediately after associated declarations by default. `--split-mappings` requests separate files.
- Keep the 2.x parser only for conversion. Convert inline `@wire`, overlays, value types, annotations, ownership, access, storage and generation settings. Preserve old target names with explicit overrides when defaults differ. Recover historical allocations from verifiable evidence.
- Convert valid block sources to inline `from`. Reject duplicates before either source can be discarded in migration and compilation. Preserve comments and formatting where possible.
- Compare migrated semantics, names, generated artifacts, allocations and registry links against the independent 2.3.0 baseline. Missing, stale or incomplete evidence blocks application. Return preparation guidance. No fallback to a bundled compiler or reconstructed legacy output.
- Allow explicit acceptance of individual reviewed representation differences. Bind each decision to the exact difference and inputs. Changed or unreviewed differences block writes. No general force bypass. Acceptance cannot waive missing evidence, ambiguity or unsafe conversions.
- Report affected declarations and unresolved decisions. Abort the whole migration on unresolved conflicts or unsafe conversion. Restore originals on write failure. Require an empty second diff.

## D7 — Independent concerns

- `ownership Customer { owner: "customer-team" }` supports owner and contact. Inherit domain defaults with declaration overrides.
- `access Customer { reader [read] }` supports entity and field permissions. Preserve principal checks and effective grants.
- Storage mappings carry table and column names, physical types, indexes and database settings. APIs reference semantic models and projections, with optional named mapping selection.
- Move generation targets and paths entirely to `[generate]` in `modelable.toml`.
- Subject selectors apply across independent declarations. Omission covers all versions, `@ 1` selects one and `@ >=2 <5` selects 2 through 4. More specific declarations win. Equally specific conflicts fail.

## D8 — Hosts, plans and packages

- `modelable validate`, `compile`, `migrate` and `explain` default to the current workspace. Preserve explicit paths. Bare `modelable compile` builds all configured `[generate]` targets. An explicit `--target` restricts generation. If neither source of targets exists, explain how to supply one. Validation requires no configuration.
- Select mappings per target from CLI → project `[mappings]` → unnamed MDL mappings → built-in defaults. Project entries such as `json = "PublicApi@2"` select declarations only. Repeat `--mapping json=PublicApi@2 --mapping postgres=Production`. Accept `--mapping PublicApi` or `--mapping PublicApi@2` only when unambiguous. Invalid selections fail without fallback.
- `modelable explain Customer` shows semantics, effective per-field settings and origins across configured targets. `--target json` narrows inspection.
- Share the compiler between CLI and playground. Provide mapping and version selection, distinct semantic and representation views, navigation between declarations and previews of inherited options with origins.
- Supply resolved mappings through plans. Emitters do not parse MDL. Version breaking protocol changes and preserve required historical readers.
- Rebuild only affected outputs. JSON changes reach dependent serializers, Rust-only changes stay local, ownership affects governance and documentation, semantic type edits reach every dependent representation. Relocation refreshes source locations without changing generated bytes.
- Consumers can import semantic packages and supply local representations independently. Allow explicit reuse of versioned published mappings with reproducible dependency locks.

## D9 — Release transition

- Keep 2.2.x for maintenance. Ship located warnings and migration guidance for every retired or replaced construct in 2.3.0 without changing generated output. Freeze 2.x language features thereafter. Permit bug and compatibility fixes.
- Keep `main` stable. Target small 3.0 PRs at `next`. Test local builds against every known controlled consumer. Record each workspace's preparation, migration, reviewed differences, consumer verification and recovery evidence.
- The complete known controlled-consumer inventory is Scalable and Observable. Both are closed, operator-controlled integrations with direct maintainer access, not sampled or assumed exhaustive by proxy. Verified migration of both, plus every captured workspace, satisfies "all known controlled consumers" for this transition.
- Modelable remains an installable package with public protocols (grammar, CLI, plan schema, Protobuf wire output). Uncontrolled external consumers outside the known inventory are not verified by this transition. For them, 3.0 ships documented breaking changes, a migration guide, and retained 2.3.x artifacts and release line for as long as [D9 release policy](#d9--release-transition) keeps 2.x maintained. Equating controlled-consumer verification with universal compatibility verification is explicitly out of scope.
- Under [§14.5](../../architecture.md#145-wire-migration), verified migration of all known controlled consumers replaces the elapsed-cycle requirement for this transition. Block retirement and release on any missing or failed result among Scalable, Observable, or any captured workspace. Retire 2.x after verification. No permanent compatibility switches or parallel compiler architectures.
- Integrate through a reviewed release PR to `main` and publish 3.0.0 through the existing stable pipeline. Skip public prereleases, parallel playgrounds, new release infrastructure and extended 2.x maintenance.
- Release requires independently reviewed slices, every supported target validated, all repository samples migrated, zero unexplained artifact differences, successful conversion and recovery, CLI/browser/editor qualification and complete documentation including the migration guide.

## Proposed verification cases

| ID | Input and expected result |
|---|---|
| V1 · D1 | Combine, split and reverse the example. Compare equal semantic identities, resolved rules and generated bytes. Remove mappings and verify both lineage edges. Remove each of six nested overrides to reveal the next rule. Conflicting peers identify both locations in either order. |
| V1a · D1 | Rename a nested field in a named mapping. Retain the unnamed encoding. Merge identical duplicates. Override a broad range with a contained range and then an exact version. Reject conflicting `>=1 <5` and `>=3 <7` in both orders. Reject a millisecond timestamp representation for a microsecond value domain; accept `epochMicros`. |
| V2 · D1 D2 | Convert a wildcard overlay with an exact exception. Match historical output. Reject overlay keys in normal 3.0 configuration. Check all naming defaults, reserved words and acronym collisions. A Rust field rename leaves its JSON name unchanged. |
| V3 · D3 | Reject signed-to-unsigned narrowing. Accept a lossless constrained case. Round-trip a document. Changing only a physical index preserves semantic identity. Changing a composite uniqueness constraint changes it. |
| V4 · D4 | Convert a block source with joins, filtering and grouping feeding a second projection. Match inline lineage and output. Reject duplicate sources, cycles and unknown fields. Verify generated request exclusions, sensitive reply exclusions and blocking diagnostics for unsupported input. |
| V5 · D5 | Edit only the Legacy name. Change its mapping fingerprint and affected output while preserving semantic identity. Verify old pins offline. Reorder and retire fields, remove the mapping and regenerate. Preserve surviving numbers and reject retired number reuse. |
| V6 · D6 | Prepare in 2.3.0. Preview, apply, repeat and inject a failed second write on isolated copies. Verify preview leaves bytes intact, second conversion is empty and recovery restores originals. Change two representations. Accept one difference and verify the other still blocks writes. Missing or stale evidence and ambiguity always block writes. |
| V7 · D7 | Split ownership, grants, storage and API declarations. Override a range with an exact version. Verify effective permissions, API references, index order and configured generation paths. |
| V8 · D8 | Select default and Legacy@3 on both hosts. Compare output and provenance. Reject unknown versions. Edit a JSON rule and check only dependent serializers rebuild. Replay a locked package with local mappings offline. |
| V8a · D8 | Compile with no targets and verify guidance while validation succeeds. Configure two targets and verify both build. Restrict to one. Override one persistent mapping and preserve the other. Reject ambiguous shorthand. Compare explanation origins with selected settings. |
| V9 · D9 | Compare 2.2 and 2.3 output for each deprecated form. Capture warnings and stable release evidence. Withhold one consumer verification and confirm retirement and release stay blocked. Check all workspaces against the local 3.0 build. Verify 3.0 rejects retired forms with migration guidance. |

## G0 review resolutions (approved 2026-12-22)

Approved by the requester (ktjn) on 2026-12-22 against this revision. Every
item below is an accepted decision, binding for implementation.

### D1–D2 — target option vocabulary and diagnostics

- `as "name"` and `using representation` are the only mapping-option keywords.
  `using` values are closed per semantic type family, not freeform strings:
  - Wide integers (`int64`, `uint64`, `int128`, `uint128`, decimal): `string`, `number`.
  - `timestamp`/`duration`: `iso8601`, `epochMillis`, `epochMicros`, `epochSeconds`.
  - `enum`: `string`, `int`.
  - `uuid`: `string`, `binary`.
  - `binary`/`fixed_binary`: `base64`, `hex`.
  Unlisted families accept only the built-in default representation; requesting
  `using` on one fails with a named diagnostic rather than being silently ignored.
- Diagnostic codes (stable, documented in the migration guide):
  `MAP-001` unknown field/path, `MAP-002` unknown representation for the value
  family, `MAP-003` conflicting equal-precedence option (reports both locations),
  `MAP-004` representation cannot carry the value domain's declared precision or
  range (D1's microsecond-timestamp rule, D3's narrowing rule), `MAP-005` unknown
  mapping name or version, `MAP-006` reserved-identifier or post-conversion
  naming collision.
- D2 overlay conversion reuses the same `MAP-00x` codes for the translated
  equivalent; an untranslatable overlay key gets its own `MAP-010` with the
  original key and target file.

### D3–D7 — document bounds, uniqueness, facets, allocation, identity links, split files, recovery

- **`document` bounds** — reuse the JSON-value contract already implemented for
  facet values in [`facets.py`](../../../cli/src/modelable/facets.py)
  (`_copy_json`/`_is_json_number`): null, bool, finite number, string, array,
  object; reject non-finite numbers, non-string keys and cycles. No separate
  depth or size limit at the language level; emitters may reject a `document`
  value their target cannot represent losslessly (D3's lossless rule), but the
  value domain itself stays unbounded JSON.
- **Composite uniqueness** — `@unique(fields: [a, b])` at declaration level,
  independent of any physical index declared in a storage mapping. Single-field
  `@unique` on a field is sugar for a one-element composite. Compile-time
  rejection of a field name not present on the declaration.
- **Facet syntax (replaces `@custom`)** — no new grammar. Reuse the existing
  typed-facet contract in `facets.py` as-is: a sidecar `modelable.facets/v1`
  document binds `FacetIdentity` (`namespace/name@schema_version`) and a JSON
  Schema-subset `value_schema` to a `FacetSubject`. `@custom` payloads migrate
  to facet sidecar entries; a payload with no inferable schema blocks migration
  with source location rather than converting as `unknown` silently.
- **Allocation conflict diagnostics (Protobuf numbers, D5/C12)** — model the new
  `protobuf-numbers.lock` on the existing
  [`registry/ids.py`](../../../cli/src/modelable/registry/ids.py) pattern:
  atomic temp-file-then-rename writes, a cross-process `RegistryIdLock`-style
  lock file, and orphaned-entry handling (reserved, never reused, requires an
  explicit override flag to acknowledge). New codes: `PROTO-001` conflicting
  explicit pin, `PROTO-002` reuse of a retired/reserved number, `PROTO-003`
  ambiguous historical assignment (see D5 evidence rule below).
- **Identity link format** — one JSON record per migrated declaration in
  `.modelable/migration/identity-links.json`:
  `{"from": "<2.x declaration id>", "to": "<3.0 declaration id>@<version>", "revision": "<compiler revision>", "evidence": "<fingerprint or manifest path>"}`.
  Links are append-only; migrating the same declaration twice must produce an
  identical record or fail on divergence.
- **Split filenames** — `--split-mappings` writes `<domain>.mappings.mdl`
  beside `<domain>.mdl`. A pre-existing file with that name blocks the split
  with its path rather than overwriting; the no-split default keeps mappings
  inline immediately after the declaration they target (per D6).
- **Recovery reporting** — on a failed `--apply`, print one line per touched
  file: path, original hash, restored hash, and `restored`/`restore-failed`.
  Any `restore-failed` entry is a hard stop with the path to the preserved
  backup; migration never leaves a file in an unknown state silently.

### D5 — version-independent semantic comparison contract

Compare two fingerprints independently rather than one mixed value:

- **Semantic fingerprint** (existing `registry/signature.py` path, extended):
  value domain, constraints, presence/nullability, field selection, lineage
  edges, relationships and effective governance (ownership/access). Mapping
  options never feed this fingerprint.
- **Representation fingerprint** (new, per mapping × target): resolved names,
  encodings, representation types and allocation results (Protobuf numbers,
  registry IDs).
- `compat/diff.py` and `compat/targets.py` report both outcomes side by side.
  A mapping-only edit changes the representation fingerprint and leaves the
  semantic fingerprint untouched; a value-domain edit changes the semantic
  fingerprint regardless of mapping.

### D5 — required historical Protobuf evidence

Evidence hierarchy, strongest first; allocation for a disputed field number
requires at least one source beyond the plain C01a snapshot when that field
was reordered or deleted before 2.3.0:

1. C01a's 2.3.0 manifest snapshot (always required, proves current positions only).
2. Prior tagged release artifacts (generated `.proto` / registry records per release).
3. Captured consumer client fixtures (Scalable, Observable; actual compiled artifacts, not just manifests).

Absent (2) or (3) for a field proven to have moved before 2.3.0, fail with
`PROTO-003` naming the field and the missing evidence tier — never guess the
historical number.

### D6 — migration manifest schema and state machine

- **Manifest** — `modelable.migration-manifest/v1` JSON under
  `.modelable/migration/`: `compiler_revision`, `workspace_root`,
  `source_fingerprint`, `config_fingerprint`, `overlay_fingerprint`,
  `target_selections`, `dependency_locks`, `resolved_semantics` (per-declaration
  digest), `representation_names`, `artifact_fingerprints`,
  `protobuf_assignments`, `registry_identities`, `created_at`, `receipt_id`.
- **State machine**: `prepared → previewed → reviewed → applied → verified`,
  plus `stale` reachable from any state when current source/config fingerprints
  no longer match the manifest. A receipt (`receipt_id`, bound to the exact
  original and migrated fingerprints) makes a repeated `--apply` on an
  `applied` workspace with matching fingerprints a verified no-op; any
  fingerprint mismatch forces `stale` and a fresh `--prepare`.
- **Reviewed-difference log** — `.modelable/migration/reviewed-differences.json`
  keyed by `(declaration, target, diff-hash)` → `{reviewer, decision, timestamp}`.
  Any diff-hash not present, or present with a stale hash, blocks the write.
- **Interrupted recovery / concurrency** — `--apply` writes go through the
  existing transactional writer (`operations/file_transaction.py`,
  `FileTransactionError`/`LockContentionError`, already used by `compile.py`);
  interruption rolls back through that same mechanism. Before writing,
  `--apply` recomputes the workspace's current source fingerprint and compares
  it to the manifest's; a mismatch (another process changed the workspace since
  `--prepare`) forces `stale` instead of writing.

### D8 — protocol revisions, target aliases, multi-subject mapping selection

- **Protocol revisions** — keep `modelable.plan/v1` for additive changes; bump
  to `v2` only for breaking shape changes, per the roadmap's existing "version
  only breaking protocols" rule. `--target` names stay exactly the registry in
  [`targets.py`](../../../cli/src/modelable/emitters/targets.py)
  (`list_implemented_codegen_targets()`); 3.0 adds no new target aliases.
- **`--mapping` flag grammar** — repeatable `--mapping TARGET=NAME[@VERSION]`,
  validated against implemented targets; `--mapping PublicApi` or
  `--mapping PublicApi@2` accepted only when the name is unambiguous across
  targets for that subject.
- **Multi-subject selection / profiles** — add `[mappings.profiles.<name>]` in
  `modelable.toml` mapping `<declaration-id> = "<target>=<Name>[@version]"`
  entries. `--mapping-profile <name>` selects a profile; explicit CLI
  `--mapping` entries override the profile per target. A referenced subject
  with no CLI, profile, `[mappings]` or unnamed-default resolution fails
  compilation naming the unresolved subject — no silent fallback to a
  different mapping.

### D9 — strict-mode warning behavior

Default `validate`/`compile` emit located, non-blocking warnings for every
retired or replaced 2.x construct (per C01). Add `--strict` to both commands
that promotes exactly those migration warnings (not ordinary diagnostics) to
errors, so a consumer can gate CI on zero deprecated usage ahead of the 3.0
cutover. The consumer and workspace inventory is confirmed: Scalable,
Observable, and every workspace captured under C01a.

Bind component contracts, cases and acceptance evidence to the reviewed revision under the [feature workflow](../../../tools/system-spec/FEATURE.md). Review additional breaking changes with the requester.
