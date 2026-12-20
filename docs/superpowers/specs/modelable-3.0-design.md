# Modelable 3.0 design

**3.0-draft.2** against 2.2.0 (`c5839beb`). The requester agreed to the D1–D9 direction. G0 approval of the complete requirements, contracts and verification baseline remains pending. Examples describe proposed 3.0 behavior.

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

Replace `json` with `document` for structured data. Keep logical and fixed-width numeric types. Support `@unique` and composite semantic uniqueness independently of physical indexes. Keep string format constraints semantic. Fail compilation unless target representations preserve the declared value domain. Never infer constraints from a target. The [customer sample](../../../samples/mvp/customer.mdl) maps signed `loyaltyPoints` to Rust `u64`, losing negative values.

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

## Details for G0 review

- D1–D2 — specify exact target option vocabularies and conversion diagnostics.
- D3–D7 — finalize document value bounds, composite uniqueness and facet syntax, allocation conflict diagnostics, identity link format, split filenames and recovery reporting.
- D5 — define the version-independent semantic comparison contract: compare value domains, constraints, presence/nullability, field selection, lineage, relationships and effective governance separately from representation fingerprints, since 3.0 separates semantics from representation while 2.x fingerprints mix them.
- D5 — define the required historical Protobuf descriptor/assignment evidence per independently evolving wire contract. C01a's 2.3.0 snapshot captures current output, not necessarily every previously published assignment if a field was already reordered or deleted before 2.3.0. Define allocation scope per contract and the failure behavior when prior history is unavailable; test actual previously generated clients against migrated contracts, not only the C01a snapshot.
- D6 — define manifest schema and how individual difference approvals are recorded and revalidated. Define the migration state machine and a receipt binding original and migrated source/configuration/lock fingerprints, so a repeated `migrate --apply` on an already-migrated workspace is a no-op while stale or superseded preparation still fails. Cover interrupted recovery and concurrent workspace changes.
- D8 — define protocol revisions and target aliases for the [current compile interface](../../../cli/src/modelable/commands/compile.py). Define how a multi-subject artifact (e.g. one OpenAPI document) selects different named/versioned mappings per semantic subject — explicit per-declaration selection, optionally grouped into reusable profiles — with deterministic failure on missing or ambiguous selection.
- D9 — decide strict-mode warning behavior. The consumer and workspace inventory is confirmed: Scalable, Observable, and every workspace captured under C01a.

Bind component contracts, cases and acceptance evidence to the reviewed revision under the [feature workflow](../../../tools/system-spec/FEATURE.md). Review additional breaking changes with the requester.
