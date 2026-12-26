# Modelable Compiler and Artifact Reference

> **Status:** Current implementation reference. Target and integration support
> is compiler-owned; catalog/runtime boundaries and deferred work are called
> out below and in [the roadmap](https://github.com/ktjn/modelable/blob/main/ROADMAP.md).
>
> **Scope:** Output target generation from the normalized Modelable model graph.

## 1. Purpose

Emitters transform validated Modelable definitions into external artifacts. They do not define contract semantics. The normalized model graph remains the source for lineage, compatibility, governance, and generated output.

Emitters must be deterministic: the same normalized graph and emitter options produce byte-for-byte equivalent artifacts, apart from documented formatting differences.

**Model version deltas are resolved before the normalized graph exists.** A
version authored via `evolves` (see [Language Reference
§2.7](language-reference.md#27-model-version-evolution-evolves)) is a
source-only construct: the workspace loader expands it into a complete
`ModelVersion` — deep-copying the base version's fields and applying the
declared operations in order — before any validation, compatibility check,
signature computation, or emitter ever runs. No emitter, and nothing past
the workspace-loading boundary generally, contains `evolves`-specific
handling; an evolved version and an equivalent hand-written full-form
version are byte-for-byte identical at every downstream boundary, including
every implemented codegen target's output (verified directly across all of
them by `cli/tests/test_q1_convergence.py`).

## 2. Target Status

| Target | Status |
|---|---|
| JSON Schema 2020-12 | Implemented local artifact |
| TypeScript | Implemented local artifact with native emitter |
| Markdown documentation | Implemented local artifact |
| C#, Java, Python, Rust, and Go | Implemented local artifacts |
| SQL DDL | Implemented local artifact |
| dbt `schema.yml` | Implemented local artifact |
| FHIR R4 profile | Implemented local artifact for Patient, Observation, and Encounter profile bases |
| Apicurio Registry | Implemented JSON Schema artifact publish/pull |
| OpenMetadata export | Implemented local artifact; live catalog sync deferred |
| OpenLineage sync | Implemented for Marquez-compatible `/api/v1/lineage` endpoints |
| OpenLineage export | Implemented local artifact; runtime collection deferred |
| ODCS export | Implemented local artifact |
| Protobuf | Implemented local artifact with opt-in descriptor artifacts, native maps, reservations, and manifest compatibility validation |
| Scalable gRPC profile | Implemented local artifact with opt-in service descriptors, read-index metadata, and manifest compatibility validation |
| Avro | Implemented local artifact for model and event records |
| OpenAPI | Implemented local artifact with schemas, paths, and projection-backed operations |
| Event sink | Implemented local contract artifact; broker/materialization runtime outside core |
| Registry manifest | Implemented local contract inventory with model identity metadata |
| AsyncAPI | Deferred |

Artifact generation must not require runtime adapters.

## 3. Emitter Interface

Each emitter receives:

- Normalized model graph.
- Selected model/projection references, or all definitions.
- Output directory.
- Emitter options.
- Registry metadata needed for lineage and governance annotations.

Conceptual interface:

```text
emit(graph, selection, options) -> emitted_artifacts
```

Each emitted artifact records:

- Target format.
- Logical reference (`domain.Name@version`).
- Artifact ID (`domain.Name.v<version>`).
- Relative output path.
- Content hash.
- Warnings.

## 4. Artifact Identity

Artifact IDs use:

```text
<domain>.<name>.v<version>
```

Examples:

```text
customer.Customer.v2
billing.BillingCustomer.v1
commerce.OrderPlaced.v3
```

Model references in CLI arguments remain `domain.Name@version`; artifact IDs and filenames use `.v<version>`.

## 5. Required Metadata

Every generated artifact must carry:

- Domain.
- Name.
- Kind.
- Version.
- Change kind.
- Source `.mdl` reference when available.
- Field-level classifications.
- Field-level lineage for projections.
- POR reference metadata when available.

For formats that do not support vendor extensions, emitters must generate a companion metadata document or document the loss explicitly.

## 6. JSON Schema Emitter

JSON Schema is the first canonical output format.

Requirements:

- Emit draft 2020-12 schemas.
- Use `type: object` for models and projections.
- Map required fields from non-optional `.mdl` fields.
- Preserve nullable fields according to JSON Schema 2020-12 conventions.
- Emit `x-modelable`, `x-modelable-field`, `x-modelable-classification`, `x-modelable-lineage`, `x-modelable-ref`, and `x-modelable-por` where applicable.
- Use `$defs` for local value objects when needed.
- Validate every generated schema with `jsonschema`.

Type mapping:

| Modelable | JSON Schema |
|---|---|
| `string` | `{ "type": "string" }` |
| `bool` | `{ "type": "boolean" }` |
| `int` | `{ "type": "integer", "format": "int64" }` |
| `u8`..`u128`, `i8`..`i128` | `{ "type": "integer", "minimum": ..., "maximum": ... }` bounds per width |
| `float` | `{ "type": "number" }` |
| `decimal(p,s)` | `{ "type": "string", "pattern": "^-?\\d+(\\.\\d+)?$" }` |
| `uuid` | `{ "type": "string", "format": "uuid" }` |
| `uuid(7)` | `{ "type": "string", "format": "uuid", "x-modelable-uuid-version": 7 }` |
| `timestamp` | `{ "type": "string", "format": "date-time" }` |
| `date` | `{ "type": "string", "format": "date" }` |
| `time` | `{ "type": "string", "format": "time" }` |
| `duration` | `{ "type": "string", "format": "duration" }` |
| `binary` | `{ "type": "string", "contentEncoding": "base64" }` |
| `binary(N)` | `{ "type": "string", "contentEncoding": "base64", "x-modelable-fixed-length": N }` |
| `enum(a,b)` | `{ "type": "string", "enum": ["a", "b"] }` |
| `array<T>` | `{ "type": "array", "items": <T schema> }` |
| `map<K,V>` | `{ "type": "object", "additionalProperties": <V schema> }` |
| Named value object | `$ref` into `$defs` |
| `ref<Domain.Model>` | String or object reference plus `x-modelable-ref` |

## 7. TypeScript Emitter

The TypeScript emitter is native and maps the normalized Modelable graph directly.

Requirements:

- Generate one `.ts` file per selected contract artifact.
- Preserve semantic identity and target-relevant metadata without routing semantics through JSON Schema.
- Use stable interface/type names derived from canonical declaration identity.
- Reject or explicitly diagnose Modelable constructs the target cannot represent.

## 8. Markdown Documentation Emitter

Markdown docs are for human review in source control.

Each document should include:

- Domain, owner, model/projection name, version, kind, and change kind.
- Field table with type, optionality, annotations, classification, and owner.
- Projection source table.
- Lineage table for projected fields.
- Compatibility notes when generated from a diff.
- Generated artifact references.

Markdown must avoid embedding secrets from bindings.

## 9. Apicurio Registry Publishing

`modelable publish apicurio` publishes generated JSON Schema 2020-12 artifacts
to Apicurio Registry 3.x Core Registry API v3. Artifact IDs are deterministic:
`domain.Name.vVersion`. Apicurio is derived artifact storage and versioning; it
does not replace `.mdl` source files, the local normalized graph, registry.db,
lineage, compatibility, or governance validation.

`modelable pull apicurio` retrieves a JSON Schema artifact by Modelable
reference (`domain.Name@version`) from the Apicurio version content endpoint
and writes it under the requested output directory as
`domain/Name.vVersion.json`.

## 10. Target Notes and Deferred Boundaries

Deferred and integration emitters must preserve Modelable semantics when
implemented:

- Avro: preserve logical types and field defaults; avoid incompatible schema evolution.
- Scalable gRPC profile: `compile --target grpc` emits the Protobuf payload
  schemas, generic Scalable command/read service definitions, schema manifests,
  and service manifests for models and projections. The target exposes
  `CommandService`, `EntityReadService`, envelope contracts, schema identity,
  and `read_indexes` from declared primary/secondary indexes, with an inferred
  primary fallback from existing `@key` fields when no index declaration
  exists. When `--descriptor-set` is used, each service emits a compiled
  `<Name>.v<version>.grpc.descriptor.pb` descriptor artifact and records it in
  `service-manifest.json`. Manifest-based compatibility validation compares
  generated service metadata and reports read-index changes as
  `requires_read_rebuild`. Changed compiled-descriptor hashes are reported as
  `review_required`; descriptor-binary semantic diffing, explicit
  rebuild/migration declarations, and a runtime Scalable registry fixture remain
  follow-up work before gRPC is considered stable for long-lived external
  transport contracts. The Modelable-side registration fixture validates the
  generated descriptor, schema identity, service, and index bundle.
- Protobuf: `compile --target protobuf` emits deterministic `.proto` files and
  schema manifests for models and projections. Supported `map<K,V>` fields
  render as native Protobuf maps, unsupported map shapes fail clearly, and
  model schema manifests include declared primary/secondary `indexes`
  metadata. Field manifest entries for maps record `map.key_type`,
  `map.value_type`, and optional `map.value_fixed_length` or
  `map.value_semantic_type`. When `--descriptor-set` is used, each schema emits
  a compiled `<Name>.v<version>.descriptor.pb` descriptor artifact and records
  it in `schema-manifest.json`. `reserved protobuf` declarations render
  deleted-field reservations and manifest-based compatibility validation
  guards field-number reuse, deleted-field reservations, target type changes,
  requiredness changes, and inline enum value reuse. Descriptor-binary diffing,
  field-number pinning, and enum reservations remain follow-up work before
  protobuf is considered stable for long-lived external wire contracts.
- SQL DDL: treat SQL as a binding/materialization artifact, not canonical
  model truth. `index` declarations (see [Language Reference
  §3.9](language-reference.md#39-index-declarations)) generate
  `CREATE INDEX IF NOT EXISTS`/`CREATE UNIQUE INDEX IF NOT EXISTS`
  statements after the table's `CREATE TABLE`, Postgres only — the
  `secondary` block's `key` fields form the leading index columns, its
  `sort` fields are appended with `DESC` where declared (`asc` needs no
  suffix). Every field name is resolved from the indexed *model* through
  to the emitting projection's own column name via its `DirectMapping`s;
  a referenced field the projection doesn't include is skipped (with a
  `type_loss` warning) rather than emitted as a broken column reference.
  ClickHouse index DDL is implemented as an inline data-skipping index on the
  generated `MergeTree` table. A declared `unique: true` index is emitted with
  a warning because ClickHouse cannot enforce uniqueness.
- dbt YAML: describe schemas and model/source metadata without making dbt the source of truth.
- FHIR R4 profiles: emit R4 `StructureDefinition` constraint profiles for
  projection artifacts. The current hardening boundary supports projections
  whose source model name is `Patient`, `Observation`, or `Encounter`; other
  source models fall back to the R4 `Basic` resource with an emitter warning.
  Profile output includes root and field `ElementDefinition` entries, direct
  Modelable lineage mappings, required/optional and repeating cardinality,
  primitive type mappings, enum bindings to deterministic Modelable ValueSet
  URLs, FHIR `Reference` target profiles, and Modelable classification/PII
  extensions. The FHIR export gate includes an opt-in smoke against the
  HL7-maintained Java FHIR Validator (`validator_cli.jar`) for representative
  R4 profiles. Fields that are not legal base-resource children are mapped to
  FHIR extension slices on the resource's `extension` element, paired with
  companion `Extension`-type StructureDefinitions that fix the extension URL
  and value type. Unsupported nested/complex FHIR representation remains a
  warning/follow-up boundary rather than a silent lossy mapping.
- OpenAPI: generate schemas from projections, not necessarily canonical entities.
- Event sink: generate a deterministic event envelope, event payload schemas,
  operation coverage, and transactional outbox contract from event projections;
  broker delivery and live materialization remain outside the local emitter
  boundary.
- Registry manifest: enumerate every model and projection with its version and
  canonical signature, plus the allocated registry-backed key identity for
  models that use one.
- AsyncAPI: generate event channels from event projections and change event envelopes.
- ODCS: export data contracts while keeping `.mdl` as source of truth.
- OpenMetadata: export ownership, lineage, and classification metadata. Live
  catalog publishing remains outside the local emitter boundary.
- OpenLineage: emit design-time run events with schema and column-lineage
  facets from the local graph. Runtime event collection remains outside the
  local emitter boundary.
- Generated-language targets beyond TypeScript: C#, Java, Python, Rust, and Go. These targets are implemented in the local codegen boundary; additional future targets stay deferred.
- Semantic types (`semantic Name: Underlying`, see [Language Reference §3.8](language-reference.md#38-semantic-types)): the Rust emitter generates a `#[serde(transparent)]` tuple-struct newtype per declaration (`pub struct Name(pub Underlying);`) with `From`/`From`(reverse) conversions and `Deref` to the underlying type. Derives (`Debug`, `Clone`, plus `Copy`/`Eq`/`Hash` where the underlying Rust type supports them) are chosen per underlying kind — e.g. integers and `uuid::Uuid` derive `Copy + Eq + Hash`, `String` and `f64`-backed types omit `Copy`, and `f64` additionally omits `Eq`/`Hash`. Fields that reference a semantic type use the newtype directly, with a `use` import generated the same way cross-domain model references are resolved. When a declaration is `registry: true` and has an entry in `registry-ids.lock`, the generated struct retains its `/// registry id: N` doc comment and exposes the allocation as an associated `u32` constant such as `RuntimeKernelConfigSchemaId::REGISTRY_ID`. A direct emitter call without supplied allocations omits the constant.

  The Protobuf and gRPC targets preserve semantic types nominally as shared
  declaring-domain wrapper messages in `<domain>/semantic-types.proto`.
  Chained aliases flatten to their terminal scalar inside each wrapper.
  Consuming schema manifests record `semantic_type`, optional allocated
  `registry_id`, and the canonical `modelable_signature` separately from
  `schema_fingerprint`. Other non-Rust targets continue to resolve semantic
  references structurally.
- Enum projections (`enum projection Name @ v from Source @ v pick(...)|omit(...)`,
  see [Language Reference §3.8.1](language-reference.md#381-enum-projections)):
  the Rust emitter generates `impl From<Projection> for Source` (always
  total — a projection's members are always a subset of the source's) and
  either `impl TryFrom<Source> for Projection` (a partial subset) or `impl
  From<Source> for Projection` (the projection covers every source member,
  so it's total too). No other implemented target emits a dedicated
  artifact for an enum projection declaration today — this is a genuine
  structural-loss boundary rather than a deferred gap, since most target
  ecosystems (JSON Schema, TypeScript, SQL, Protobuf, Avro, and so on) have
  no native representation for "a checked subset of another enum." The
  registry snapshot, compatibility reports, and canonical signature still
  track the projection's normalized member set and source reference fully,
  independent of target support.

Every generated Rust model and projection exposes its declared version as an
associated `u32` constant such as
`RuntimeKernelConfigV1::SCHEMA_VERSION`. It also exposes the canonical
Modelable signature as
`RuntimeKernelConfigV1::SCHEMA_CONTENT_SIGNATURE`, a dependency-free
`[u8; 32]` produced from `compute_version_signature()`. This canonical
contract identity is distinct from the generated Rust artifact's text hash
and from target-specific wire fingerprints such as Protobuf
`schema_fingerprint`.

## 11. Diagnostics

Emitter diagnostics are warnings unless the artifact cannot be generated correctly.

| Code | Meaning |
|---|---|
| `EMIT001` | Unsupported target |
| `EMIT002` | Type cannot be represented without loss |
| `EMIT003` | Missing metadata required by target |
| `EMIT004` | Generated artifact failed validation |
| `EMIT005` | Deferred or unavailable target requested |
| `EMIT006` | Rust enum member collision: distinct canonical members generate the same identifier |
| `EMIT007` | Storage-bound Rust projection has no explicit `@wire(json.fieldCase: ...)` override, so the wire name may not match the physical column casing |
| `EMIT008` | Target does not represent value constraints: the declaration compiles but its `constraint { ... }` metadata is dropped from this target's output |

## 12. Open Decisions

- Which additional targets warrant first-party maintenance versus a native WASM extension.
- Whether large domains require streaming artifact generation APIs.

## 13. Acceptance Criteria

- Baseline JSON Schema, TypeScript, and Markdown emitters remain deterministic for models and projections.
- Implemented local emitters are deterministic and appear in `modelable codegen formats`.
- JSON Schema output validates against draft 2020-12.
- Generated artifacts include version metadata and `x-modelable-*` extensions where supported.
- Projection artifacts include field-level lineage.
- Deferred targets fail with clear diagnostics rather than partial output.

## 14. Dependencies

- [Language reference](language-reference.md) for the type system, governance
  annotations, and target declarations.
- [Tooling reference](cli-reference.md) for `compile`, `docs`, `codegen`, and
  graph-export commands.
- [Architecture](architecture.md) for adapter boundaries and product semantics.

## 15. Registry and Distributed Lineage

`.mdl` files are the source of truth. `registry.db`, plan documents, generated
artifacts, mirrors, and exported graphs are reproducible derived state.

The local compiler records model and projection identities, compatibility
reports, ownership, classifications, content signatures, and property-level
lineage. Distributed workspaces may declare git-backed peers. Foreign source is
resolved from local mirrors, while downstream consumer registrations are stored
as explicit source-controlled records. Rebuilding the registry from source must
produce the same graph.

Cross-registry references include logical identity, concrete version, source
registry, and content signature. A signature mismatch is an integrity error,
not a warning. Fetch and write-back failures must be explicit and must not leave
partially updated registry state.

The `graph export` command emits deterministic canonical JSON suitable for
catalogs and lineage tools. External systems may visualize or enrich that graph, but they do
not replace Modelable's source definitions or compiler validation.

## Target capability matrix

| Target | Kind | Capabilities | validate-compat | Overlay |
|---|---|---|---|---|
| `json-schema` | `artifact` | `composite-keys`, `constraints`, `enum-projections`, `enums`, `maps`, `records`, `semantic-types`, `unions` | yes | no |
| `markdown` | `artifact` | `composite-keys`, `enums`, `maps`, `records`, `semantic-types` | no | no |
| `typescript` | `language` | `enum-projections`, `enums`, `maps`, `records`, `semantic-types` | no | no |
| `csharp` | `language` | `enum-projections`, `enums`, `maps`, `records`, `semantic-types` | no | no |
| `java` | `language` | `enum-projections`, `enums`, `maps`, `records`, `semantic-types` | no | no |
| `python` | `language` | `enum-projections`, `enums`, `maps`, `records`, `semantic-types` | no | no |
| `rust` | `language` | `enum-projections`, `enums`, `maps`, `records`, `semantic-types`, `unions` | no | no |
| `go` | `language` | `enum-projections`, `enums`, `maps`, `records`, `semantic-types` | no | no |
| `sql-postgres` | `artifact` | `composite-keys`, `enums`, `maps`, `records`, `semantic-types` | yes | yes |
| `sql-clickhouse` | `artifact` | `composite-keys`, `enums`, `maps`, `records`, `semantic-types` | yes | yes |
| `dbt-yaml` | `artifact` | `enums`, `maps`, `records`, `semantic-types` | no | no |
| `openmetadata` | `artifact` | `composite-keys`, `enums`, `maps`, `records`, `semantic-types` | no | no |
| `openlineage` | `artifact` | `enums`, `maps`, `records`, `semantic-types` | no | no |
| `odcs` | `artifact` | `composite-keys`, `enums`, `maps`, `records`, `semantic-types` | yes | no |
| `protobuf` | `artifact` | `composite-keys`, `enums`, `maps`, `records`, `semantic-types` | yes | no |
| `grpc` | `artifact` | `composite-keys`, `enums`, `maps`, `records`, `semantic-types` | yes | no |
| `openapi` | `artifact` | `composite-keys`, `constraints`, `enum-projections`, `enums`, `maps`, `records`, `semantic-types`, `unions` | yes | no |
| `avro` | `artifact` | `enums`, `maps`, `records`, `semantic-types` | yes | no |
| `registry` | `artifact` | `enums`, `maps`, `records`, `semantic-types` | no | no |
| `event-sink` | `artifact` | `enums`, `maps`, `records`, `semantic-types` | no | no |

- `constraints` are enforced only on schema targets (`json-schema`, `openapi`). Other targets drop them and report `EMIT008` per declaration; admission is not refused, because a dropped constraint leaves the emitted declaration correct, unlike a missing structural capability. `ADVISORY_CAPABILITIES` in `extensions.py` is the authoritative list.
- Capability requirements are attributed per declaration, not per workspace: admission names the model, projection, or semantic type that requires a capability the target lacks, and a requirement carried by one declaration does not gate a target for the rest of the workspace.
- ClickHouse `MergeTree()` DDL defaults to `ORDER BY tuple();` unless customized via overlay or migration.
