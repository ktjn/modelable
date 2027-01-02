# Changelog

Notable user-facing changes are documented here. Modelable follows Semantic
Versioning. Historical 0.x releases used the usual pre-1.0 allowance that minor
releases could contain breaking changes when called out explicitly.

## [Unreleased]

### Added

### Changed

### Fixed

## [4.0.0] - 2027-01-02

### Added

### Changed

- **A representation resolves only through the mapping system.** Every emitter read of the retired inline `@wire` annotation is gone. Where the annotation reached something a mapping did not, the mapping resolution gained it rather than the behaviour being dropped: a projection of a projection now inherits its source's representation through the whole chain, where inheritance previously stopped one hop from the model.
- The overlay rejections told an upgrader to run `modelable migrate --preview`, a command this release no longer has. They now name **3.1.x as the last release that can convert an overlay**, as the other retired-form messages do.

### Removed

- **`modelable migrate` is removed**, with `--prepare`, `--compare`, `--preview` and `--apply`, together with every conversion behind it: inline `@wire` in both scopes, the `json` respelling, inline `generate {}`, TOML overlays, projection source blocks, `reserved protobuf {}`, and the migration manifest comparison. About 3,400 lines of conversion modules and 2,200 lines of their tests go with them. Both known consumers are on 3.1.0, so the tooling has no users; a 2.x workspace is still refused with its source location, and the message now names **3.1.x as the last release that can convert it** instead of pointing at a command that no longer exists.

### Fixed

## [3.1.0] - 2027-01-01

### Added

- A `workspace` block may declare a mapping, which is the broadest scope a `naming` convention can take: it applies to every domain, and a domain's own convention overrides it for that domain alone. D1 approved overriding conventions "at workspace and declaration level" and the resolver's docstring recorded the gap; semantic-type scope is now the only one of D1's scopes still unresolved. The `workspace { }` block already existed, so this adds a mapping to its item set rather than a new top-level construct. A workspace mapping carries conventions only — one with a `for` clause is rejected with `MAP-006`, since resolution reads only an unbound one — and its case value is checked against the same closed vocabulary a domain's is.

### Fixed

- Two files each declaring a `workspace` block are rejected with `WS-001` naming both, instead of the later one silently replacing the earlier. `load_workspace` merged the second by assignment, so which block applied depended on filename order — invisible while the block held only a name and packages, and load-bearing now that it can carry a naming convention, since every domain's generated property names would depend on a filename. An identical duplicate is accepted, per D1's rule for duplicates.

- A mapping's `naming <case>` value is checked against a closed vocabulary and rejected with `MAP-002` when it is not one. The grammar is `"naming" IDENT` with no vocabulary check and `apply_case_style` returns its input unchanged for anything unrecognised, so a typo — `snake-case` for `snake_case`, say — was accepted at domain scope and silently converted nothing, leaving the built-in camelCase names with no diagnostic. The message lists the accepted spellings, since a near miss is the likely case. `preserve` joins the vocabulary as a named member: it is what omitting `naming` already does, and naming it means asking for no conversion is expressible and a typo cannot be mistaken for it.

- The release-tag workflow no longer interpolates a pull request title into its shell script. `${{ github.event.pull_request.title }}` was substituted before bash parsed the script, so a title containing backticks or `$(...)` became command substitution: PR #1036, whose title carried `naming` in backticks, failed the step with `naming: command not found` and exit 127 instead of skipping as a non-release PR. A title is author-controlled, so this was a shell injection rather than only a quoting bug; the title now reaches the script through `env`. Verified against the title that broke it, a real `Release X.Y.Z` title, a release-prefixed title that must not match, and an injection attempt that now executes nothing.

- A `naming <case>` option on a declaration-scoped mapping is rejected with `MAP-006` instead of being silently ignored. `naming` resolves at domain scope only — the resolver builds that layer from mappings with no `for` clause — so `mapping OrderJson for Order @ 1 { json { naming snake_case } }` validated clean and changed no output at all. That is the construct-without-behaviour the truthful-capabilities gate forbids, and the same shape as the json-schema `fieldCase` gap a consumer wrote a workaround for. The message names both forms that do work: a mapping without a `for` clause, or one `as` per field. No workspace in the repository or either known consumer uses the rejected form.

## [3.0.0] - 2027-01-01

### Added

- `modelable migrate --preview`/`--apply` move an inline `reserved protobuf {}` block into the field-number ledger, writing the ledger before the sources so no state loses the evidence. The generated Protobuf and gRPC bytes must be identical across the move — the renderer merges inline and ledger evidence into the same `reserved` statements, so nothing else would be acceptable — and a name reserved this way still blocks reintroducing that field once the ledger is its only record. One shape is refused by name instead: inline evidence is version-scoped by where the block sits, while the ledger's is declaration-wide, so a block on `Order @ 2` reserving a name `Order @ 1` still declares cannot move without turning the earlier version's own field into a reintroduction. `reserved protobuf {}` therefore still warns rather than being rejected; rejecting it while that shape cannot convert would strand such a workspace.

- The Protobuf manifest reports the reservations a version effectively declares — an inline block's plus the ledger's unpaired evidence — so moving a block changes neither the manifest nor its `schema_fingerprint` while the `.proto` stays byte-identical. Only unpaired evidence is added; the paired allocator reservations are not, since that would change the fingerprint of every workspace with a retired field.

- The Protobuf field-number ledger records reserved numbers and reserved names independently of the paired `reservations` it already held. Standard Protobuf treats `reserved 7;` and `reserved "legacy";` as separate statements, and an inline `reserved protobuf {}` block gives the same unpaired evidence, which a paired schema cannot express. Both keys are omitted from the written file when empty, so every lockfile written before this round-trips byte for byte. The allocator and the Protobuf emitter treat ledger-sourced evidence exactly as an inline block's, including the per-version filter that keeps a field a version still declares from being reserved in that version's own message.

- `modelable migrate --preview`/`--apply` respell the retired `json` value type as `document`, every type position at once — including inside `array<...>` and `map<..., ...>`. A mapping's `json` target block is a different grammar rule and is untouched, because the conversion rewrites spans located from the parse tree rather than matching text. The two keywords declare one value domain, so the conversion is verified **byte-identical for every target with no tolerance of any kind** — stricter than a representation move, which has to tolerate the embedded legacy signature it necessarily changes.

- The language reference documents the `mapping` declaration: its syntax and scopes, which target blocks each emitter reads, the `naming`/`as`/`using`/`type` options with their closed vocabularies, selection through `[mappings]` in `modelable.toml`, scope resolution and inheritance, every `MAP-*` rejection, and how a representation change is reported for compatibility. It is the headline 3.0 language feature and the reference had no entry for it — §9's pointer to "a storage `mapping` (§4.1)" even led to the generation-targets section. Added as §4, with the sections after it renumbered.

- `modelable migrate --preview` now reports a conversion whose only remaining difference is an artifact's content as **needing review** rather than blocked, listing each differing artifact as `target:ref`, and `--apply` writes it only against an acceptance key that covers exactly that list. Some conversions are correct and still not byte-identical: a source field's `@wire(json: "string")` re-exported by a hand-written projection reached only `typescript` in 2.x, while the equivalent mapping reaches `csharp`, `go`, `json-schema` and `python` too, because a projection inherits its source's resolved representation. Such a workspace previously could not be migrated at all. Nothing is written on the strength of a difference nobody reviewed, a partial acceptance still refuses, and a structural break — a changed artifact set or a changed warning — stays a hard refusal no acceptance can authorise.

- `modelable migrate --preview`/`--apply` convert a `semantic` declaration's inline `@wire` options into an equivalent mapping: `rust.type` becomes a `rust` block's declaration-scope `type` and `json: "number"` a `json` block's `using number`. An unversioned declaration converts at version 0. The conversion is verified under the same gate as a field's hints — the declaration's semantic-only signature must be unchanged and every contract target's generated bytes identical apart from the embedded legacy signature — and both scopes convert in one all-or-nothing batch when they share a file. **Every inline `@wire` form the grammar accepts now has both a mapping destination and an automated conversion.**

- A `mapping` may carry a `semantic` declaration's native Rust type and JSON representation, on the target block itself rather than per field: `mapping Native for When @ 0 { rust { type "jiff::Timestamp" } }` and `json { using number }`. A semantic declaration has no fields of its own, so `rust` and `json` are the only target blocks accepted there and a `naming`, an `as` or a field entry on one is rejected rather than ignored. The declared Rust type is accepted only on an unsized int or temporal underlying type and passes the same safety check the annotation's does, now at workspace load; the JSON representation accepts only `number`. Generated output matches the equivalently annotated workspace's for every target, including the nineteen that read the representation from the field using the type rather than from the declaration. **This was the last `@wire` scope without a mapping destination.**

- A `mapping`'s representation change between two versions of one projection is now reported as a compatibility consequence, by `modelable impact`, `modelable diff` and the registry snapshot diff alike. A changed representation is breaking for that target; an added or removed one is not — the same classification an inline `@wire` hint's change has always had. Only targets a mapping in the domain declares are resolved, so a workspace without mappings reports nothing. A registry snapshot's objects now record their domain's mappings, so the workspace rebuilt from a snapshot resolves the same representation — written only when the domain declares one, since that metadata is part of every object's content hash. Without this the retirement of inline `@wire` would leave the dimension with no authoring route at all.

- A `modelable.plan/v1` document's `target_representations` entry now carries each target's resolved per-field representation, and plan building populates it. The entry previously held only a fingerprint, which cannot tell a consumer what a field's representation is. It stays additive under the same closed exact-key validation as every other plan field, a declaration with no mapping gets no entry, and the plan's own `fields` stay target-neutral — one document is read by every target, so a resolved name or encoding cannot live there.

- `using clickhouse_string` completes the clickhouse-rs codec vocabulary for a document-typed field, and `modelable migrate` now converts the `string` encoding: a `json` field's hint becomes both a `rust` codec entry and a `sql-clickhouse` column entry, while any other field type gets the column entry alone, because rust ignores the encoding there. **Every inline `@wire` hint the grammar accepts now has a complete mapping destination and an automated conversion.**

- A mapping's `rust` block may select the clickhouse-rs serde codec for a field: `tenantId using clickhouse_uuid`. This is the codec half of `@wire(clickhouse: ...)`; the column-type half is already expressible as a `sql-clickhouse` `type`. The value is accepted only in a `rust` block, since that is the only target it means anything to, and an unknown codec is rejected when the workspace loads. Generated output matches the annotation's apart from the embedded schema signature.

- A mapping's `rust` target block may declare a field's native Rust type with the same `type` clause: `observedNanos type "u64"`. It replaces the derived type and takes priority over a legacy `@wire(rust.type: ...)` on the same field. C09's losslessness rule applies unchanged — a narrowing or differently-signed type without a proving `constraint { min, max }` is rejected, now at workspace load rather than only at emission — so a mapping is not a way around that check. Generated output matches the legacy override's apart from the embedded schema signature, which counts wire annotations as identity by design.

- A storage `mapping` field entry may declare the target's own physical type: `periodLength type "INTERVAL"` inside a `sql-postgres` or `sql-clickhouse` target block. The declared type replaces the derived column type in generated DDL, while nullability stays the emitter's decision (`NOT NULL` for Postgres, `Nullable(...)` for ClickHouse), and it takes priority over the legacy `@wire` hint the emitter would otherwise read. The value is validated at workspace load against the same safety rule the legacy override uses, since it reaches generated DDL verbatim. This is the first of the destinations the `@wire` retirement needs; `rust.type` and ClickHouse's closed encoding vocabulary are separate mechanisms and remain.

- `[generate].targets` in `modelable.toml` declares which targets a bare `modelable compile` builds, and `--target` is now optional. Each target writes into its own subdirectory of `--out` (default `./dist`), because every target writes its own `modelable-artifact-manifest.json` and a flat layout would have them overwrite each other; an explicit `--target` builds only that target and keeps the existing flat layout. An unknown or duplicated target name, or a non-array value, is rejected when the configuration loads. A compile with neither an explicit target nor a configured one reports both options.

- `[generate.out]` in `modelable.toml` gives a target its own output directory, relative to the configuration file. It applies when `--out` is omitted, for both a bare `modelable compile` and an explicit `--target`; `--out` always wins and a target with no entry keeps its subdirectory of `--out`. An unknown target name or an absolute path is rejected when the configuration loads. This is the destination half of `[generate]`, which `targets` alone could not express.

- `modelable migrate --preview`/`--apply` convert an inline `generate {}` block into `[generate]` in `modelable.toml`, moving both the target selection and each target's output path. Every block in the workspace converts together, since `[generate]` is one workspace-level table; the conversion is verified to leave each selected target's generated artifacts byte-identical, and it needs no acceptance key for that reason. A block target with no implemented codegen equivalent (`asyncapi`, `sql(mysql)`, `sql(sqlite)`) is refused with that name rather than dropped, as are two blocks naming one target with different output paths and a `modelable.toml` that already configures `[generate]`. On any failure every original byte is restored and a configuration file the conversion created is removed.

- `modelable migrate --apply` writes every discovered conversion whose representation difference was accepted with `--accept`, as one all-or-nothing batch. `--preview` prints each ready entry's acceptance key and the exact `--accept` argument for it; a key is a digest over that entry's identity, its computed diff and the resulting signature pair, so any drift invalidates it rather than silently authorizing a changed conversion. Nothing is written unless every discovered entry is both ready and accepted — accepting one of two differences applies neither — and a blocked entry anywhere blocks the whole apply. On any mid-batch failure every written file is restored to its exact original bytes and every created file removed; a file the apply never touched is neither read nor written. A restore that itself fails raises rather than reporting success. There is deliberately no `--force`.

- `modelable migrate --compare` exposes the migration-manifest comparison on the CLI, reporting a clean result or each drifted field. It previously existed only as a Python call.

- `modelable migrate --preview` discovers inline `@wire(json: ...)` hints and previews converting each one into an equivalent `mapping` declaration. A workspace whose only 2.x representation syntax is the inline annotation form previously reported `0 ready, 0 blocked` and had no automated migration path at all. The conversion is verified semantically inert (the declaration's semantic-only signature is unchanged) with every verified target's generated representation preserved; the only byte difference permitted is an embedded legacy signature, reported per artifact. An option with no equivalent mapping form, a mixed-target annotation, or any wider output difference refuses the declaration and leaves the source file's exact original bytes. A declaration-level `@wire(json.fieldCase: ...)` is refused for now, naming the two target defects that block it.

- `rust` resolves a field's JSON representation through the `mapping` system, closing the gap T11 recorded. A mapping's per-field `using` now selects the wide-integer wire codec (`using: number` drops `#[serde(with = "modelable_json_str")]`) and a per-field `as` names the serialized field outright, winning over a declaration-level `@wire(json.fieldCase: ...)` convention -- the same precedence TypeScript, C#, Python and Go already applied. An explicit `@wire(rust.type: ...)` override still governs the native type. A workspace with no applicable mapping emits exactly as before.

- `document` is accepted as a value type, the Modelable 3.0 spelling of `json`. Both keywords declare the same JSON value domain, so every generated artifact, canonical signature and compatibility result is byte-identical across the two spellings — respelling a field is lexical, never a type change. `render_mdl` reproduces whichever keyword was written, in field, semantic-type, `array<>`, `map<>`, `object {}` and `union<>` positions, so existing 2.x source is never rewritten. A `json`-typed declaration now reports a located `MIGRATE` warning naming `document`; neither keyword reserves the identifier, so a field named `document` or `json` still parses.

### Changed

- **The `json` value type is removed.** A workspace that declares one is now rejected with its source location and a message naming `document` and the command that writes it; `document` and `json` always declared the same value domain, so respelling changes no generated artifact, signature or compatibility result. The form still parses, so `modelable migrate` reads and converts a workspace the compiler rejects — run it first, then upgrade. `reserved protobuf {}` is now the only retired form that still warns.

- **The inline `@wire(...)` annotation is removed.** A workspace that declares one is now rejected with the annotation's own source location and guidance naming the `mapping` declaration that replaces it, at every scope it attaches to: a field, a model or projection declaration, and a `semantic` declaration. The grammar still parses the form, so `modelable migrate --preview`/`--apply` read and convert a workspace the compiler rejects — run those first, then upgrade. `reserved protobuf {}` and the `json` value-type spelling still warn, each because its own conversion is incomplete.

- A mapping's `using` option now accepts a plain `int` field, matching the kinds `@wire(json: "string")` has always accepted. json-schema, typescript, csharp, python and go produce the same output from the mapping as from the annotation; `rust` honours neither form on a plain `int`, which is recorded rather than changed here. The vocabulary and the emitter paths widened in one change deliberately — accepting a representation no target honours would be silent loss.

- `modelable migrate` now converts clickhouse `@wire` hints, judging each encoding by what it actually affects: `uuid` becomes a `rust` block's clickhouse-rs codec selection (the ClickHouse column type for a uuid field is already `UUID`, so the codec is the hint's only real effect), and `u8` becomes a `sql-clickhouse` block's `UInt8` physical type (rust never reads it). `string` is still refused, now naming the missing `clickhouse_string` codec value. A conversion that moves a clickhouse hint also verifies `sql-clickhouse` output even when the caller's target set omits it, since that is the output such a hint can change.

- `modelable migrate --preview`/`--apply` now convert native-type `@wire` hints as well: `@wire(rust.type: "u64")` becomes a `rust { field type "u64" }` block and `@wire(postgres.type: ...)` a `sql-postgres` one, alongside any `json` options the same declaration carries. A `clickhouse` hint is still refused, with its reason named — one annotation feeds both the `sql-clickhouse` column type and rust's clickhouse-rs serde codec, and only the first has a destination. The conversion's equivalence gate now accounts for `json-schema` echoing a moved hint into `x-modelable-wire`: that difference is confined to exactly the hint targets a conversion moved and reported separately, with every other byte still required to match. Without it, a declaration mixing a native hint with any other hint was blocked outright.

- **Breaking (3.0, `next` only):** a `binding {}` property outside `adapter`, `model` and `table` is now rejected with a located error naming the binding and the property, instead of parsing into a single ignored-content warning. Deployment, broker and connection settings are outside the product boundary and were never read by the compiler, so the guidance is to remove the property and keep those settings in the deployment tooling that applies them; column naming belongs to a storage `mapping`. `modelable capabilities` reports `binding-opaque-content` as `removed` in a new `removed_features` group. Every sample binding is stripped to the honoured properties.

- **Breaking (3.0, `next` only):** no built-in target advertises overlay configuration any more. `CodegenTarget.overlay_schema` is gone, every target's extension descriptor reports a null `configuration_schema`, the `codegen` target listing drops its `overlay_schema` field, and the documented target capability matrix drops its Overlay column. Advertising configuration the compiler rejects is what the truthful-capabilities gate forbids. The overlay schema files remain and still validate a 2.x overlay read by `modelable migrate`.

- **Breaking (3.0, `next` only):** the compiler no longer accepts a TOML overlay. `[[target]].overlay` in `modelable.toml` is rejected at compilation with guidance naming the `mapping` replacement and the `modelable migrate` commands that convert it, `modelable compile --overlay` is removed, the conventional `modelable.extensions/<target>.toml` is no longer discovered, and the browser compiler rejects an overlay argument for every target. Representation rules belong to an MDL `mapping`, which `sql-postgres` and `sql-clickhouse` resolve natively. Reading an overlay survives for migration only: `refactor.convert_overlay` still converts one — verified to produce byte-identical DDL — and `modelable migrate --prepare --overlay` still fingerprints one as the evidence a conversion is compared against. `samples/scenarios/15-overlay-postgres-tuning` now carries the converted `mapping`.

- **Breaking (3.0, `next` only):** an inline `generate {}` block and a `@custom(...)` annotation are now rejected with a located diagnostic instead of a warning, each naming its replacement — `[generate]` in `modelable.toml` with the `modelable migrate` command that converts the block, and typed facets (`modelable.facets/v1`) for the annotation. Only the retired forms with a complete conversion are rejected: `@wire`, the `json` value-type spelling and `reserved protobuf {}` still warn, because an annotation carrying a non-`json` target, a `json`-to-`document` respelling and an inline reservation transfer each lack a converter, and rejecting them would leave a workspace nowhere to go. The grammar still accepts every retired form so `modelable migrate --preview` can read and convert a rejected workspace; every conversion gate admits a retired-form rejection and stops only for a genuine validation error. `samples/` is converted accordingly.

### Fixed

- `rust` now honours an explicit `string` JSON representation on a plain `int` field, from a mapping's `using` and from `@wire(json: "string")` alike. C22 recorded rust as honouring neither while json-schema, typescript, csharp, python and go honoured both: `int` maps to the Rust type `i64`, but the serde gate tested the MDL kind, where `int` was absent from `{i64, u64, i128, u128}`. A field declared to serialize as a JSON string was silently serialized as a number against five other targets emitting a string from the same declaration. The unannotated default is unchanged — `string` is the default only for the wide kinds, which exceed JavaScript's safe-integer range — and a test pins that. `samples/mvp` is the only workspace in the repository whose output changes; neither known consumer declares a `string` representation anywhere.

- The playground no longer claims to be synchronizing language services after it has finished. The status effect also depends on the persistence phase, so a save landing after the language service caught up re-ran it and reset the status for a revision the controller had already accepted — which means it does no further work and never reports again, leaving "Synchronizing language services…" on screen indefinitely. The status is now only reset for a revision that is not synchronized yet.

- `modelable migrate` no longer drops the clickhouse-rs codec when converting `@wire(clickhouse: "string")` on a field typed `map<string, json>`. The Rust emitter renders such a field as `String` with a `serde_json::to_string` conversion, exactly as it does a `json` field, but the mapping resolver's value family recognised only the latter — so the conversion emitted the `sql-clickhouse` column entry alone and silently changed a struct bound to a ClickHouse `String` column into a `HashMap<String, serde_json::Value>`. A mapping may now select `using clickhouse_string` for a map of JSON values; a map of anything else still rejects it, because rust renders those as a HashMap whatever the encoding says.

- `modelable migrate` now discovers an inline `@wire` annotation on a declaration written without a version header (`value Foo { ... }`, which is version 0), and converts an annotation whose every option already matches the 3.0 default by removing it without writing a mapping. Both were silently left in place before — the first never reported, the second refused with "nothing to convert" — leaving a workspace carrying an annotation the tool declined to remove. A deletion is verified by the same gate as any other conversion.

- CLI output no longer aborts when the stream cannot encode a character the workspace's own text contains. A conversion diff is printed verbatim, and on Windows a redirected stream defaults to cp1252, so a single `→` in a comment raised `UnicodeEncodeError` part-way through `modelable migrate --preview > preview.txt`. Such characters are escaped rather than fatal, and escaped rather than dropped, since a missing character would misrepresent the source the diff claims to show.

- A projection's `rust` and `typescript` artifacts now honour a mapping's explicit per-field `as`, which only the model path did. Both honoured the equivalent declaration-level `@wire(json.fieldCase: ...)` annotation, so a projection carrying one could not be converted at all — `modelable migrate` refused it, naming both targets. EMIT007, which warns that a storage-bound Rust projection's wire names default to their declared casing, now treats a mapped name as an override too.

- A `semantic` declaration's representation-free signature no longer changes when its representation merely moves into an equivalent mapping. `compute_semantic_only_signature` stripped wire annotations for a model or projection but not for a semantic declaration, whose canonical rendering includes them, so a semantically inert move looked like a semantic change. The published 2.x signature function is unchanged.

- `openapi` and `event-sink` documents now honour a mapping's resolved representation. `openapi_plan` shares `json_schema_plan`'s field renderer but never passed it the resolved options, and `event_sink` reuses that same renderer for its payloads, so both rendered a mapped field in its default form.

- `modelable migrate` no longer blocks a conversion on differences that are not content differences. Each artifact embeds *its own* declaration's legacy signature, so a projection inheriting a moved hint had its own signature change reported as a difference; and the echoed-metadata normaliser walked structured content only, missing artifacts whose content is serialized JSON. With both corrected, `samples/mvp`'s single annotation converts — inherited by four auto-projections across nine targets.

- `csharp`, `python`, `go`, `json-schema` and `rust` projections now follow the mapping their source declaration states, completing what C23 started for TypeScript. Those emitters read wire annotations straight out of plan facts and consulted no mapping, so a model and its projection disagreed about the same field's representation. One shared reader now resolves the plan's per-target sidecar for all of them. `rust` needed a second fix: its own projection path resolved only the `rust` target block, while the `json` block was wired into the model path alone.

- `modelable migrate` no longer refuses a conversion because of the metadata echo of the hint it just moved. The equivalence gate tolerated an echoed `x-modelable-wire` entry only for non-`json` hints, so moving a `json` hint left `json-schema`'s echo of it — on the declaration and every projection — reported as a content difference. Every other byte is still required to match.

- A TypeScript projection now follows the mapping its source declaration states. The plan-based projection emitters consulted no mapping at all, so a mapping on a model reached the model's own artifacts and none of its projections' — the model and its projection disagreed about the same field. The remaining plan emitters (`csharp`, `python`, `go`, `json-schema`, `rust`) still need the same wiring.

- A `mapping` declared for a model now reaches the projections that map its fields, matching how a `@wire` hint already propagates. Resolution asked only the projection's own mapping, so every derived projection fell back to its default representation — converting an annotation on a model field would have silently dropped the representation for each projection of it. An explicit entry on the projection still overrides what it inherits, option by option; its built-in default does not.

- A mapping's clickhouse codec now reaches the generated `From` impl. One consumer read the legacy hint outside the shared resolution point, so a converted mapping produced `.into()` where the annotation produced a `serde_json::to_string` conversion — found by the conversion's own equivalence gate rather than in review.

- `modelable migrate` now sees `@wire` annotations on projection fields. The converter walked model field declarations only, so a projection field's annotation was invisible to it and no amount of previewing would convert one.

- A storage `mapping`'s `type` declared for a projection now reaches that projection's columns. The lookup consulted only the source model's identity for a direct-mapped field, so a type declared against the projection itself was ignored; the source-model lookup remains as the fallback that lets one entity-level mapping cover generated `db` projections.

- A mapping's `using` option now works on a projection field. The field's value family was read from its own declared type, which a projection field does not have — it resolves through its source — so *every* `using` on a projection field was rejected as an unsupported representation, whatever the value. It now resolves through the same source walk the compatibility and emitter paths already use.

- A mapping's `type` now reaches a projection field. The resolution was wired into the model emission path only, so a storage or native type declared for a projection was silently ignored.

- A conversion no longer loses the workspace's own configuration when checking its candidate. `refactor.convert_generate` and `refactor.convert_wire` loaded the candidate workspace without `modelable.toml`, so a `[defaults] auto_projections` setting vanished and the candidate reported unresolved references for projections the conversion never touched — a workspace configured that way could not be converted at all. Found converting this repository's own `samples/scenarios/09-auto-projections`.

- A direct-mapped projection field now inherits its source field's `@wire` hints in TypeScript. The same value emitted as `number` from its entity and `string` from a projection of it, silently, until the hint was repeated on every projection field — reported by a consumer (#981). `emitters/rust.py` already resolved this through a private chain walk, so the two targets disagreed about one value; that walk is now the shared `compat.projection_fields.resolve_projection_field_wire`, used by both, and the private duplicate is gone. A projection field's own hint still overrides its source's, and inheritance reaches through a chained projection.

- The Rust integer-narrowing diagnostic now offers declaring the sized type directly as its first remedy. For a field whose real domain *is* the unsigned type — a `u64` nanosecond timestamp — neither "add a constraint" nor "choose a differently-signed `rust.type`" described the right fix, which cost a consumer two rounds of migration work (#981).

- `json-schema` now honours a declaration-level `@wire(json.fieldCase: ...)`. It ignored the hint entirely, emitting a field's source name where TypeScript, C# and rust all emit the cased one, so one field's serialized name disagreed across targets for the same declaration.

- `typescript` and `csharp` now resolve a property name through a mapping's explicit per-field `as`. They consumed a mapping's `using` but not its `as`, so an explicit rename was silently ignored on those targets while `json-schema`, `sql` and `rust` honoured it. All three targets now resolve one order: explicit `as`, then the declaration convention, then the source name.

  Together these unblock converting a declaration-level `@wire(json.fieldCase: ...)` into a mapping: `modelable migrate --preview` now reports it ready instead of refusing it.

- `registry.signature.compute_semantic_only_signature` is now independent of a field's `@wire` annotation. `Workspace.semantic_mdl` protects a field's resolved *type* from 2.x `@wire(json: "number")` lowering, but the annotation itself was still carried and rendered into the signature, so a declaration's "semantic-only" identity changed when a representation option merely moved from an inline annotation into an equivalent `mapping` — a semantically inert edit. The legacy `compute_version_signature` is deliberately unchanged, since its outputs are already published and pinned.

- `json-schema` resolves a field's string-vs-number representation through the `mapping` system. T06 made the emitted property *name* mapping-aware but left the type choice reading only the legacy `@wire(json: ...)` hint, so a mapping's `using` silently reverted the target to its default representation. The resolved `using` is now folded into the same hint view, so the declared type and the emitted `x-modelable-wire` metadata follow from one source.

## [2.3.2] - 2026-12-26

### Added

### Changed

- A target that does not support `constraints` no longer refuses the model at admission. `extensions.ADVISORY_CAPABILITIES` marks `constraints` as the one capability whose absence leaves the emitted declaration correct — only the annotation is dropped — and every other capability still blocks, since a missing structural shape would corrupt the output. The drop is reported per declaration as a new `EMIT008` warning naming the target, the declaration and the constraint-carrying fields, so the loss stays visible rather than silent, which is what the admission gate was protecting against.

  This closes a deadlock reported by a consumer in 2.3.0: C09 rejects an `int` field's `@wire(rust.type: "u64")` override unless an explicit `constraint { min, max }` proves losslessness, but adding that constraint then made the declaration unemittable to `rust` and `typescript`, so the rule's own prescribed remedy could not be applied to the target it was protecting. A field declared `int constraint { min: 0 }` with `@wire(rust.type: "u64")` now compiles to every target: Rust emits `u64`, JSON Schema emits `"minimum": 0`, TypeScript compiles with `EMIT008`. The C09 diagnostic is unchanged because its suggested remedy now works.

### Fixed

## [2.3.1] - 2026-12-25

### Added

### Changed

- Target capability requirements are now attributed per declaration instead of per workspace. `required_capabilities_by_declaration` returns the capabilities each model, projection, or semantic type requires on its own, and `required_capabilities` is its union, so the existing function and the `capabilities` command are unchanged. Admission now names the offending declaration — `target 'modelable.target.typescript' does not support required capability 'constraints', required by logs.LogRecord@1` — and a requirement carried by one declaration no longer gates a target for the rest of the workspace. Reported by a consumer workspace in which a single `constraint { min: 0 }` added on one model (the remedy C09's own diagnostic prescribes) blocked every language target for four unrelated domains. Admission remains fail-closed: the compile still fails rather than silently omitting the declaration from generated output, so C09's suggested remedy is still unusable for a field emitted to a target without the `constraints` capability — narrowing the blast radius and naming the declaration is the whole of this change.
- A diagnostic message repeated at many locations now prints its text once, followed by the remaining locations and their count (`(+35 more at: ...)`), instead of once per occurrence. A workspace with 36 inline `@wire(...)` annotations reported the identical non-blocking `MIGRATE` notice 36 times, burying every other diagnostic. No location is dropped. Applies to warnings from any command that loads a workspace, not just `validate`; errors are unaffected.

### Fixed

- Fixed `modelable validate` aborting with `UnicodeEncodeError` on a Windows cp1252 console when a diagnostic's line number reads as a Rich emoji shortcode: `workspace.mdl:100:3` contains `:100:`, which Rich substitutes with `💯`. M12's `rich.markup.escape` neutralizes `[...]` markup but not emoji codes, so the location was corrupted on every platform and fatal on a non-UTF-8 console. Diagnostic output now disables emoji substitution at all five print sites (`commands/common.py`, `commands/impact.py`, `commands/compile.py`). Only reproducible with a relative path — an absolute Windows path's `C:` drive-letter colon pairs with the following colon and shields the line number from Rich's pattern, which is why it surfaced from `modelable validate models/` and not from any absolute-path test. Also added the `escape` call M12 missed at `commands/compile.py`'s `CompilationDiagnosticsError` handler; unlike the other four sites this one is consistency hardening, as no shipped diagnostic reaching it was confirmed to contain markup Rich would consume.
- A field-level `@wire(json: ...)` hint silently dropped its declaration's `@wire(json.fieldCase: ...)` in the Rust emitter. The declaration and field wire maps were merged per target rather than per attribute, so any field carrying its own `json` hint replaced the declaration's whole `json` hint, lost `field_case`, and emitted a camelCase `#[serde(rename = "startTimeUnixNano")]` against a declaration that had asked for `snake_case` — producing a wire format the declaration never described, with no in-language workaround, since `json.fieldCase` is valid only on a model or projection declaration. New `_merge_declaration_wire` merges per attribute; present in both the model and the projection emit path. The `EMIT007` storage-bound-casing warning keys off the same dropped value and was therefore also reporting those fields as having no explicit `fieldCase` override; it no longer does.

## [2.3.0] - 2026-12-25

### Added

- `modelable validate`/`compile` now warn (`MIGRATE`, non-blocking) with a source location on inline `@wire(...)`, `@custom(...)`, an inline `generate {}` block, or a `reserved protobuf {}` block — each is removed in Modelable 3.0 (see [the 3.0 design](docs/superpowers/specs/modelable-3.0-design.md)). Ordinary models with none of these constructs get no new warning, and generated output and 2.x identities are unchanged.
- `modelable migrate --prepare --target <target>...` captures a `modelable.migration-manifest/v1` document under `.modelable/migration/manifest.json` ahead of a 3.0 upgrade: compiler revision, source/config/overlay fingerprints, target selections, dependency lock hashes, resolved semantic signatures, representation names, artifact fingerprints, Protobuf assignments and registry identities. Read-only: it previews each target (no destination or registry writes) and writes the manifest atomically. `--preview`/`--apply` are not implemented yet.
- New (parse-only) `mapping` declaration inside `domain {}`: a named, optionally versioned mapping bound to a target declaration (`mapping Legacy @ 3 for customer.Customer @ 1 { json { id as "customer_id" } }`), or an unnamed default (`mapping defaults { json { naming snake_case } }`). Supports `naming`, `as` (rename) and `using` (representation) per field, including combined overrides. Round-trips through `render_mdl`.
- A `mapping`'s `for` target now resolves against the workspace: unqualified (`for Customer @ 1`) and cross-domain qualified (`for customer.Customer @ 1`) references both work regardless of which file declares the mapping or the target; an unknown target declaration, an unmatched version selector, or an unknown field path is a located `MAP-00x` error. Two mappings targeting the same declaration with overlapping, non-containing version ranges (e.g. `>=1<5` and `>=3<7`) are rejected rather than silently picking one. Resolution still doesn't apply a mapping's options anywhere (no emitter consumption yet).
- `Workspace` carries a new `semantic_mdl` attribute: the merged, model-evolution-expanded workspace captured before the 2.x `@wire(json: "number")` lowering mutates fields. Semantic identity (constraints, nested object shape, projection lineage, selections) is now provably unaffected by the presence of a `mapping`, and library/LSP/browser consumers that need a representation-independent view no longer have to re-derive one.
- A mapping's effective per-field `name`/`using` now resolves through an actual scope chain: a declaration-scoped (`for ...`) mapping's explicit `as`/`using` wins over a domain-level unnamed mapping's `naming` convention, which wins over the field's own source name. Two domain-level mappings disagreeing on the same target's `naming` convention are rejected (`MAP-002`) naming both mappings, in either declaration order; identical duplicates are accepted. `using` is validated against a closed, per-value-family vocabulary (wide integers: `string`/`number`; timestamps/durations: `iso8601`/`epochMillis`/`epochMicros`/`epochSeconds`; enums: `string`/`int`; UUIDs: `string`/`binary`; binary: `base64`/`hex`) — an unsupported combination is a located `MAP-002` error. `apply_case_style` (shared with enum wire-case rendering) gained `kebab-case` support to cover all six documented naming conventions.
- When multiple named mappings target the same declaration and target (e.g. a default plus `Legacy`, or two versions of the same mapping name), selecting one is now explicit: `CompilationRequest.mapping_selection` carries a `Name` or `Name@version` selector. An unknown name or version, or an ambiguous bare name when more than one version shares it, fails without silently substituting a different mapping. `registry.mapping_resolver.explain_target_mapping` returns every top-level field's effective name/using/origin for one target and selection — the query `modelable explain` and the browser will eventually expose; no CLI flag yet, since nothing consumes the selection during emission.
- A mapping's target block can now rename the whole declaration (`as "name"`), not just individual fields — e.g. a SQL table name, distinct from a per-field column rename.
- New `modelable.overlay_conversion` module converts a 2.x TOML target overlay into an equivalent 3.0 `mapping`, per concrete declared version: `table`/`column` (the only overlay keys any shipped emitter reads) convert to declaration-level/field-level `as`. Any other overlay key is reported as untranslated rather than silently dropped or misapplied, and equal-specificity overlay conflicts still raise rather than resolving to one value silently. Not wired into any CLI command yet; overlays remain fully functional for normal 2.x compilation (`config.py`/`operations/compilation.py` are unchanged).
- New `registry.signature.compute_semantic_only_signature`: a model, projection, semantic type or enum projection's canonical signature computed from the representation-free `Workspace.semantic_mdl` view (see `semantic_mdl` above), so it is provably unaffected by the 2.x `@wire(json: "number")` lowering or by a mapping's presence, while still changing when a value constraint changes. The existing 2.x signature functions are unchanged and continue to resolve previously captured/pinned signatures exactly as before.
- New `registry.identity_links` module: an explicit, append-only `.modelable/migration/identity-links.json` record of which retired 2.x declaration identity now resolves to which migrated 3.0 identity. `registry.resolver.resolve_declaration_with_migration_links` resolves a reference directly first, then falls back through recorded links — never substituting a different declaration for an unlinked, unknown reference. Migrating the same declaration twice with a different record is rejected rather than silently overwriting the earlier link.
- New `registry.protobuf_numbers` module: deterministic, persisted Protobuf field-number allocation for model and projection declarations, mirroring the existing `registry.enum_numbers` allocator. A field's number is fixed the first time it is ever seen walking a declaration's version history; reordering, additive append, and version bumps never change an existing field's number. A `rename` evolution operation carries the renamed field's number forward instead of allocating a fresh one. A field removed from every currently-declared version becomes a permanent reservation; reintroducing a removed or explicitly-reserved name is rejected (`ProtobufFieldNumberConflictError`) rather than silently reusing or colliding with its old number. When no allocation has ever been persisted for a declaration and a field disappears between two versions with no `reserved protobuf {}` block recorded as evidence, allocation fails (`MissingFieldNumberEvidenceError`) instead of silently risking a number collision with a removal that predates any ledger. Not yet wired into `emitters/protobuf.py`'s positional field numbering, `CompilationRequest`, or the CLI — that lands with the targets-track slice responsible for consuming it (T21); this slice provides the allocator and lockfile format only.
- New `compat.mapping_diff` module: compares a resolved `mapping` target's effective per-field name/encoding between two workspace revisions (or two mapping selections), and fingerprints one as a representation-only artifact identity. Renaming a field through a mapping's `as` changes the fingerprint and is reported as a `name_changed`/`using_changed` representation change, while `registry.signature.compute_semantic_only_signature` for the same declaration/version stays provably unchanged — a representation rename never looks like a semantic break. The existing semantic diffing (`compat.diff.compare_model_versions`/`is_field_change_breaking`) is untouched and still flags a removed required field as breaking. Covers both models and projections. Not yet wired into `compat/targets.py`'s `TargetCompatibilityReport`/`compat/policy.py`'s per-target thresholds or the CLI — this slice provides the comparison and fingerprint only.
- Plan v1 documents gained an optional `target_representations` entry: one `{target, mapping_selection, fingerprint}` record per configured target, built by new `planner.plans.build_target_representation`/`attach_target_representations` from C13's mapping-representation fingerprint. The closed plan v1 schema (`planner/protocol.py`'s exact-key validation and the checked-in `schemas/plan-v1.schema.json`) now accepts it additively, exactly like the existing per-field `facets` extension: present entries round-trip through `validate_plan`/`serialize_plan` without being dropped, a malformed or duplicate-target entry is rejected, and every existing v1 fixture without the field keeps validating unchanged — no new schema version. Not yet called by `build_plan`/`build_plan_documents` for every workspace target; that wiring (plus C09's validated options and C12's Protobuf allocations) is deferred to the targets-track consumer.
- New (parse-only) `projections for Model @ N { request reply event }` declaration (C03a, D4): the independent request/reply/event presets replacing `auto projections`, with the retired `db` preset (moved to storage mappings, not yet implemented) rejected as a parse error rather than merely unsupported. Reuses the existing `auto_projections`/`AutoProjectionTarget` expansion, OpenAPI kind-lookup, and render machinery (duck-typed alongside `auto_projections_decl`, since both produce the same generated-projection shape) — zero behavioral duplication. Round-trips through `render_mdl`. Deliberately a narrow first cut of C03a: `ownership`/`access` as independent declaration-scoped blocks, storage mappings with indexes/db settings, `@generated` replacing `@server`, typed facets replacing `@custom`, and explicit rejection of subscriptions/materialisation/consumers/registry/peers/unsupported binding properties are all still deferred — those remain parsed-and-ignored or inline-only exactly as before.
- New `@unique`/`@unique(fields: [a, b])` business uniqueness (T04, D3): a field-level `@unique` annotation is sugar for a one-element composite; a declaration-level `@unique(fields: [a, b])` clause (inside a model's body, alongside `access`/`reserved protobuf`) declares composite business uniqueness independent of any physical index in a storage mapping — a model can have both a `secondary` index's own `unique: true/false` flag and an unrelated `@unique` business constraint, and neither affects the other. New `ModelVersion.effective_unique_constraints()` merges both forms. Referencing a field name not present on the declaration is a located `SEM` error (`validation.semantic._validate_unique_constraints`), including for an `evolves`-declared version once its full field list is known. `unique_constraints` follows the same inherit-when-omitted, replace-when-present rule as `annotations`/`access` on an evolves form. Round-trips through `render_mdl`. This closes a gap deferred repeatedly since C03/C05/C09 ("document value type and single/composite `@unique`... not yet needed", "real emitter blast radius").
- `emitters.sql`'s table/column/foreign-key naming now resolves a storage `mapping`'s declaration-level `as` (table rename) and field-level `as` (column rename) for `sql-postgres`/`sql-clickhouse`, taking priority over the legacy overlay's `table`/`column` keys over a matching binding's default (T13, D7). New `registry.mapping_resolver.resolve_target_declaration_name` resolves the declaration-level rename, reusing the same `select_named_mapping` scope rules as field-level resolution. A renamed column now stays consistent everywhere it's referenced: the base `CREATE TABLE` columns (`_resolve_column_name`), secondary index/key columns on both dialects and foreign-key columns (`_resolve_projection_column`, now dialect-aware), and a foreign key's *target* table/column (`_resolve_ref_target`) all resolve through the same mapping-first priority. An ambiguous mapping selection (two named mappings claiming the same declaration/target with no explicit selection) fails with `MappingSelectionError` rather than silently picking one, matching the existing per-field selection guarantee (C07).
- `emitters.go`'s direct model-emission path now resolves a wide integer field's `` `json:"name,string"` `` struct-tag choice through the mapping system's `using` option (target `json`) (T12, D1), taking priority over the legacy `@wire(json: ...)` encoding hint. `using: number` applies to only the field it names, omitting the `,string` tag suffix for that field; a sibling wide-integer field without an override keeps the default `,string` tag. Field optionality (`omitempty`) and enum value emission are unmodified by this slice.
- `emitters.python`'s direct model-emission path now resolves a wide integer field's wire codec through the mapping system's `using` option (target `json`) (T10, D1), taking priority over the legacy `@wire(json: ...)` encoding hint. `using: number` routes the field through plain `int` (de)serialization instead of the default `string_int` codec (`str(...)`/`int(...)` round-trip), scoped to only the field it names; a sibling field without an override keeps the `string_int` codec. An optional wide-integer field continues to distinguish "missing from the payload" (`data.get(...)` returns `None`, defaulted) from an explicit `null` through the existing `None`-check codepath, unaffected by the `using` override. Same `decimal`-vocabulary and plan-based-projection-path gaps as T06–T08.
- Confirmed, rather than reimplemented, that `emitters.java`'s `_enum_member_name` Java-identifier normalization never changes the preserved wire value: an enum member whose source text starts with a digit after stripping a leading underscore (e.g. `_3xl`) gets a safe Java constant identifier (`_3XL`) while `toWireValue()`/the constructor argument still carry the original source text verbatim (T09). No code changed; `IDENT`'s grammar already allows a leading underscore, so this case is reachable from real MDL source.
- `emitters.csharp`'s direct model-emission path now resolves a wide integer field's `[JsonNumberHandling(...)]` attribute through the mapping system's `using` option (target `json`) (T08, D1), taking priority over the legacy `@wire(json: ...)` encoding hint. `using: number` suppresses the attribute for only the field it names (native `ulong`/`long`/etc. serialize as a JSON number); a sibling field without an override keeps its existing attribute, applied exactly once — including for a nullable wide-integer field. The C# property's own emitted type (`ulong`, `long`, `UInt128`, ...) is unaffected; only the JSON serialization attribute changes. Same `decimal`-vocabulary and plan-based-projection-path gaps as T07.
- `emitters.typescript`'s direct model-emission path now resolves a wide integer (`u64`/`u128`/`i64`/`i128`) or `decimal`-adjacent field's `string`-vs-`number` choice through the mapping system's `using` option (target `json`) (T07, D1). A mapping's `using` takes priority over both the legacy `@wire(json: ...)` encoding hint and the global `typescript_legacy_numbers` flag, and applies to only the field it names — a sibling field without an override is unaffected by it. The `decimal` value family has no registered `using` vocabulary in `registry.mapping_resolver` yet, so this applies to wide integers only for now; `DecimalType`'s string-vs-number choice is still controlled solely by the existing wire hint/legacy flag. **Not implemented**: removing the legacy `use_legacy_numeric_json`/`typescript_legacy_numbers` switch itself — that is explicitly a later step, once mapping coverage across every numeric-choice call site is complete, not this slice. The plan-based projection path is unaffected, for the same reason as T06's json-schema gap.
- `emitters.json_schema`'s direct model-emission path (`_emit_model_version`) now resolves each field's effective property name through the mapping system (`registry.mapping_resolver.explain_target_mapping`, target `json`) instead of always using the field's own source name (T06, D1/D7). A field renamed via a `mapping`'s `as` emits under its mapping name, and the `required` set agrees with it — never a mismatch between a renamed property and an unrenamed `required` entry. A workspace with no applicable mapping is unaffected (built-in default resolves to the field's own name, exactly as before). **Honest, unresolved gap, not implemented**: the plan-based projection path (`json_schema_plan.py`, consumed from a plan document's generic `fields[].name`) is unaffected — baking a mapping-resolved name into a plan's shared `name` field would corrupt it for every other target consuming the same plan; that needs C14's `target_representations` sidecar actually wired in and read per-target, not a mutation of the plan's own field.
- An API operation can now select a named mapping for its representation: `operation "..." { ... mapping: "PublicApi@2" ... }` (T05, D7). Validated against the fully merged workspace (not per-source, since the referenced `mapping` may live in a different file) by new `validation.semantic.validate_api_mapping_selections`, reusing T01's `registry.mapping_resolver.validate_mapping_selection`. An unknown name/version produces a located `SEM` diagnostic naming the operation. Round-trips through `render_mdl`.
- New `[mappings]` table in `modelable.toml` (T05, D8): selects a named mapping per target by name/version string (e.g. `json = "PublicApi@2"`), exposed via `ModelableConfig.mapping_selection_for(target)`. A nested table value (representation rules — naming/as/using) is rejected with a located error directing them to an MDL `mapping` declaration instead, since `[mappings]` selects a declaration only. Not yet connected to `operations/compilation.py`'s `CompilationRequest.mapping_selection` or the CLI.
- Confirmed, rather than reimplemented, that the existing deferred-syntax warnings for `subscription`/`materialisation` (non-blocking, "parsed but no runtime effect") are unaffected by this slice's changes — full suite unchanged.
- New (parse-only) `ownership Model [@ N] { owner: "..." contact: "..." }` independent declaration (T03, D7): overrides the domain's default `owner`/`contact` for one model or projection, inheriting the domain default when omitted. Omitting `@ N` applies to every version; an exact version wins over an unconditional declaration, which wins over the domain default. Two declarations of equal specificity for the same target raise `OwnershipConflictError` rather than silently picking one. New `governance.checker.resolve_effective_ownership` performs this resolution; `build_projection_governance_findings` (and therefore `browser/governance.py`, which has no logic of its own) now reports a `missing_ownership`/`conflicting_ownership` finding when a projection's effective ownership doesn't resolve. Round-trips through `render_mdl`. A narrow first cut: only an exact version or no version is a valid selector (range/min selectors aren't in the grammar yet), and the equivalent `access X { }` independent-declaration form (today still inline-only) is not implemented.
- New `registry.mapping_resolver.validate_mapping_selection` (T01, D8): an unknown `CompilationRequest.mapping_selection` (a mapping name/version that matches no `mapping` declared anywhere in the workspace, or an ambiguous bare name matching more than one version) now fails compilation with a located `CompilationError` before any registry lock, plan, or artifact is written — previously `mapping_selection` was carried on the request but never read anywhere. `select_named_mapping`'s existing per-declaration/per-target selection (C07) is unaffected and unchanged; this is a coarser, workspace-wide existence check run first. Deliberately not yet implemented: threading the *selected* mapping into `targets.py`/`planner/plans.py` so a renderer actually reads it, since a mapping's own `target` block name (e.g. `json`) and a codegen target's name (e.g. `json-schema`) are not the same vocabulary and no canonical correspondence between them exists yet — resolving that is its own design decision, not assumed here.
- A regression test confirms `governance.checker._check_join_and_group_sensitivity` already flags joining on a sensitive (`@pii`) field without a documented redaction grant (T03, D4) — a pre-existing guarantee, confirmed rather than reimplemented.
- Two regression tests confirm existing, pre-3.0 guarantees hold under 3.0 constructs rather than reimplementing them: editing a `mapping` block between `preview()` and `apply()` is caught by the existing source-content staleness check (`StaleCompilationError`, destination/locks left untouched), and a projection's resolved field type/optionality/mapping-representation fingerprint are identical whether its source model is declared in the same domain or a separately qualified domain. No production code changed for either. A real, reported (not implemented) gap: `compiler/workspace.py` only collects `MdlFile.imports`, it never resolves one against an installed/unpacked package into the live merged workspace, and packed package artifacts carry registry objects only — never plan or mapping data — so "import semantics without publisher defaults" and "compare a packaged artifact's representation against the local C14 contract" cannot yet be verified.
- Confirmed, rather than reimplemented, that `emitters.sql`'s ClickHouse dialect dispatch (target `sql-clickhouse`) already satisfies T14's naming/uniqueness guarantees (T14, D7): T13's dialect-parameterized table/column resolution keeps a mapping-renamed column consistent across `CREATE TABLE`, the `ORDER BY` key clause and a secondary index's data-skipping-index clause; a mapping's `sql-postgres` target block never applies when emitting `sql-clickhouse` for the same declaration; and a `unique: true` secondary index on ClickHouse already reports the existing explicit "cannot enforce uniqueness" warning regardless of mapping-driven renames. No production code changed. Same plan-based-projection-path gap as T06–T08/T10/T12/T13.
- `emitters.dbt_yaml`'s model/projection meta now resolves effective owner/contact through `governance.checker.resolve_effective_ownership` (T15, T03) instead of always the domain default — an `ownership` declaration override is now reflected in generated dbt schema.yml meta. A model's business-uniqueness constraints (`ModelVersion.effective_unique_constraints()`, T04) now emit a dbt column-level `unique` constraint for a one-element constraint and a model-level `unique` constraint naming all columns for a composite one, independent of any physical secondary index. `emitters.dbt_plan`'s `_column` no longer drops a computed projection field's resolved type to a blanket `"text"` fallback, and now emits a `not_null` constraint for a required field — closing a silent type/requiredness-loss gap the plan-based projection path had but the direct model-emission path never did. Regenerated the checked-in golden dbt-yaml artifacts. **Honest, unresolved gap, not implemented**: `sql.py`'s storage-mapping-aware naming (T13/T14) is not threaded into dbt-yaml's column names, same target-vocabulary correspondence gap T01/T06 already flagged.
- `emitters.markdown`/`emitters.markdown_plan`'s model/projection owner/contact now resolve through `governance.checker.resolve_effective_ownership` (T16, T03), mirroring T15's dbt fix. New `markdown_plan._type_to_markdown` closes a real gap where a projection's field table had no Type column at all — a projection field's qualified enum identity (`name@version`) and semantic type were entirely absent from projection markdown even though the model path already rendered them correctly. Regenerated the checked-in golden markdown artifacts.
- `emitters.openmetadata`'s model asset and `emitters.openmetadata_plan`'s projection asset now each carry their own effective owner, resolved through `governance.checker.resolve_effective_ownership` (T17, T03), mirroring T15/T16 — previously only the domain-level default and each field's own `@owner` annotation existed, so an `ownership` declaration override on one specific model/projection never reached that asset's own representation. `emit_openmetadata_projection_plan` gained an `owner` keyword parameter (defaulting to `None`, omitted from the asset when absent). Regenerated the checked-in golden openmetadata artifacts. **Honest, unresolved gap, not implemented**: a projection asset's fields carry no resolved `type` at all (unlike the model path), out of this row's explicit scope.
- Fixed `emitters.openlineage_plan`'s column-lineage resolution silently producing an empty `inputFields` list for any field sourced through a chained projection (T18, D4): the plan's `lineage` list already carries T02's transitively-resolved ultimate source path, but that upstream declaration was never one of the plan's own direct `source`/`joins` relations, so the existence check against the locally-built `datasets_by_ref` always failed. `_lineage_input` now derives the OpenLineage reference directly from the canonical semantic path via `identity.parse_declaration_id`, independent of whether that dataset is also a direct input of this job. A single-hop projection's lineage is unaffected.
- `emitters.odcs`'s model contract and `emitters.odcs_plan`'s projection contract now each resolve owner/contact through `governance.checker.resolve_effective_ownership` (T19, T03) instead of always the domain default, mirroring T15-T17 — an `ownership` declaration override now reaches ODCS `customProperties` (`modelableOwner`/`modelableContact`). The declaration's semantic signature is unaffected by an ownership edit.
- Fixed `planner.plans._resolved_declaration_block` silently dropping a direct-mapped projection field's inherited default the moment it passed through one projection hop (T20, D1/D3): the projection-kind branch never included a "default" key at all, unlike the model-kind branch. New `_resolve_projection_field_default`/`_resolve_field_default` mirror the existing `_resolve_projection_field_nullable`/`_resolve_field_nullable` recursive alias-chain walk. This broke `emitters.avro`'s nullable-enum union ordering and default-symbol fidelity through a chained (projection-sourced-from-projection) Event projection. No plan-v1 schema change needed (the "default" property already existed, optional). Single-hop projections and computed fields are unaffected.
- Closed the targets track (T01-T27): confirmed, across the full built-in target inventory, that output confinement, output-location-invariant content hashing, and the existing `FileTransaction` no-partial-output-on-failure guarantee already hold (T27, D8). Found and closed one real gap: `test_compile_writes_deterministic_artifact_manifest` only asserted a manifest-claimed `sha256` was present, never that it matched the actual bytes written to disk — the write path and the hash-computation path are independently-duplicated formulas that happened to already agree, but nothing verified it; the test now re-reads every emitted artifact and compares. **Honest, explicit non-gap, recorded rather than built**: this codebase has no incremental/dependency-graph rebuild cache — every compile is a full rebuild of the requested target scope; building one would be a substantial, net-new architectural feature out of scope for a correctness-fix slice.
- Fixed `emitters.targets.emit_plan_target` passing a caller-supplied plan document straight through to a registered (third-party) custom plan-target emitter with zero validation (T26, D8): unlike every built-in plan emitter (which validates its own input first) and `extension_host.py`'s `WasmExtensionHost.execute` (which already validates before any WASM module runs), a malformed or schema-incompatible document could reach arbitrary extension code unvalidated. Now validated via `planner.protocol.validate_plan` before dispatch, raising a located error naming the target before the extension's own callable ever runs. Built-in targets are unaffected; legacy `modelable.plan/v0` fixtures continue to dispatch unchanged.
- Confirmed, rather than reimplemented, that `emitters.event_sink`'s event payload schemas already reuse T23's per-projection component-namespace fix (T25, D4): two different Event projections' same-named, differently-shaped nested object payload fields never collide in the shared `components.schemas` dict, and a payload field rename (or a rename of the event projection itself) never changes the event's channel or operation set. No production code changed.
- Fixed `emitters.registry_manifest.emit_registry_manifest` publishing its "signature" field via the legacy, representation-sensitive `compute_version_signature` (T24, D5): it changed when a referenced semantic type's 2.x `@wire(json: "number")` lowering hint changed, even though a declaration's true semantic identity hadn't. Switched to C10's `compute_semantic_only_signature`, resolved against `Workspace.semantic_mdl`; a storage `mapping`'s presence was already (and remains) unaffected. New `_signature` helper falls back to the legacy function when `semantic_mdl` has no matching domain/declaration, since `registry.snapshot.load_snapshot_workspace` never populates it (a snapshot's stored contract is already a final, already-representation-expanded published shape). Confirmed, not integrated: C11's migration-links system, since this emitter never resolves a reference against a retired identity.
- Fixed `emitters.openapi_plan.emit_openapi_projection_plan` silently colliding two different projections' same-named anonymous inline `object` fields in the shared, document-wide `components.schemas` dict (T23, D1/D7): the later-processed projection's shape clobbered the earlier one's, corrupting the earlier projection's rendered payload (a field it should expose could disappear entirely). Each anonymous inline-object component is now namespaced with its owning projection's own qualified name (domain/projection/version) before registration. Named/enum_ref type sharing (intentional — they represent the same semantic type everywhere) is unmodified. Confirmed, not reimplemented, that two status codes on one API operation already resolve to their own distinct response components correctly. Regenerated the checked-in golden openapi/event-sink artifacts.
- Confirmed, rather than reimplemented, that `emitters.grpc`'s retargeted payload artifacts and schema manifest already reuse T21's durable, allocation-resolved protobuf field numbers end to end (T22, D5): `grpc.py` passes its `protobuf_numbers` parameter straight through to `emit_protobuf` and never re-derives numbering itself; its generic envelope services (`CommandService`/`EntityReadService`) reference a model's payload only via an opaque `bytes` field plus a schema/codec identifier, so there's no additional field-level binding surface this row needed to cover. No production code changed.
- `emitters.protobuf`/`protobuf_plan`/`grpc` now resolve each field's Protobuf number from the persisted `registry.protobuf_numbers` allocation ledger (T21, D5) instead of positional declaration order, replacing the C12 allocator's previously-unwired state — mirroring `registry/enum_numbers.py`'s existing wiring through `operations/compilation.py`'s staging/locking, the CLI (new `--protobuf-numbers` flag), and `migration_manifest.py`. A field's number is now durable across reordering; a retired field's name/number stay reserved; a renamed field keeps its number under whatever name applies to each specific historical version still emitted — resolved per rendered version, not per declaration, via new `ProtobufFieldAllocation.by_version`/`numbers_for_version` and `_version_reservations`, after an independent review caught the latest-version-only approach producing invalid `.proto` output for older, still-emitted versions. Reintroducing a removed field name, or an unevidenced historical removal, is rejected before any lock-file write. Deliberately scoped allocation/write to the `protobuf`/`grpc` targets only (unlike `enum_numbers`'s unconditional behavior), after discovering the unconditional approach broke an unrelated `json-schema`-target test whose fixture's field history predates protobuf's stricter reuse-rejection rules. Also fixed a pre-existing conflation in `migration_manifest.py` (`protobuf_assignments` previously read from the enum-number ledger, now reads from the dedicated protobuf ledger) and added `registry/protobuf_numbers.py` to the browser wheel's curated include allowlist (missing; would have silently broken browser protobuf support). **Honest, unresolved gap, not implemented**: the `.proto` schema manifest reflects only an author's explicit `reserved protobuf {}` block, not the allocator's own computed reservations.
- New `refactor.convert_projection_source` module opens the migration track (M01, D1/D6): converts a projection's legacy `{ from ... }` block source form into Modelable 3.0's inline `from ...` form. A pure syntactic rewrite — the grammar already parses both forms to the same `source_clause` IR node, so the new `refactor/_projection_source_block.py` finder locates the `projection_source_block` span directly from the raw parse tree's `meta` and strips only the wrapping braces; every other line, including comments, is untouched. Verified, mirroring A2's `expand_version`/`compact_version` equivalence gate: resolved lineage and every implemented codegen target's output are byte-identical before and after, and a downstream projection chained off the converted one is unaffected. Defers to C02's existing "two sources" rejection for a projection combining both source forms. `apply_convert_projection_source` restores original bytes on a failed post-write reload. Not yet wired into any CLI command — that lands with M06 (`modelable migrate --apply`), the first consumer of this and the other M-track converters.
- New `refactor.convert_overlay` module (M02, D1/D2, narrowed scope): converts a configured `[[target]].overlay` SQL TOML overlay into an equivalent `mapping` declaration written into the workspace, then removes the now-redundant `overlay` key from `modelable.toml` — the apply step C08's `overlay_conversion.convert_overlay_to_mapping` deliberately left undone. Refuses to convert an overlay with any untranslatable option rather than partially converting. Verified SQL output is byte-identical before and after (confirmed to actually catch a regression by deliberately injecting a wrong rename in a throwaway check). **Honest, unresolved gap, not implemented**: the row's other half — converting a field's `@wire(json: ...)` hints to a mapping's `as`/`using` and spelling its type `document` instead of `json` — depends on the `document` primitive-type keyword, which C03/C05/C09 each already deferred; adding a new value type across the grammar, IR and every emitter is a substantial, net-new language feature, out of scope for this migration-conversion slice.
- New `refactor.seed_number_ledgers` module (M04, D3/D5/D7, narrowed scope): `seed_protobuf_numbers`/`seed_enum_numbers` bootstrap the Protobuf field-number and enum-number lock files from each declaration's current positional fallback numbering. Closes a real, confirmed gap: `emitters/protobuf.py` falls back to plain declaration-order numbering whenever no lock file exists, but the first real allocation against an empty lock file assigns fresh SHA256-hash-derived numbers unrelated to those positions — a wire-breaking change for a workspace that already shipped artifacts under the positional fallback, with no compiler-level warning, before ever adopting `--protobuf-numbers`/`--enum-numbers`. Verified byte-identical output before/after seeding, and that a seeded entry survives a real allocation unchanged. **Honest, unresolved gap, not implemented**: transferring inline `reserved protobuf {}` evidence into the lock file's `reservations` is blocked by a schema mismatch (unpaired name/number evidence vs. the lock file's paired `(name, number)` requirement).
- New `refactor.compare_migration_manifest` module (M05, D5/D6): `compare_against_manifest` rebuilds a workspace's migration manifest fresh, under the exact target selections and dependency-lock paths its captured C01a manifest recorded, and compares resolved semantics, artifact fingerprints, registry identities and Protobuf assignments against what was recorded — not only checking that two current code paths agree with each other, so a bug affecting every current path identically is still caught. Rejects a missing, incomplete, or stale manifest before any comparison. Confirmed via a deliberately reordered-fields candidate that the comparison correctly distinguishes real byte drift (JSON Schema's serialized property order, caught under `artifact_fingerprints`) from unrelated fields that correctly stay reported as unchanged (`resolved_semantics`, `registry_identities`).
- `modelable migrate` gained `--preview` (M06, D6/D8, narrowed scope): discovers every projection with a legacy block source and every configured overlay across the whole workspace, and previews each one's conversion via M01's/M02's converters, writing nothing. Each entry reports ready (with its diff) or blocked (with the exact reason). Does not require `--target`, unlike `--prepare`. **Honest, unresolved gap, not implemented**: `--apply`, `--split-mappings`, and the per-difference review/acceptance protocol bound to exact comparison inputs and invalidated on drift — M01/M02's converters are zero-tolerance for drift by construction, so no real "intentional representation difference" scenario exists yet to validate an acceptance mechanism against; an atomic rollback across every written file in one batch is materially larger and higher-risk than M01/M02's own single-declaration rollback and needs its own reviewed slice.
- `modelable compile` and `modelable migrate`'s `SOURCE` argument now defaults to the current directory when omitted (M08, D1/D7/D8, narrowed scope), matching `modelable validate`'s existing default; an explicit path is unaffected. **Honest, unresolved gap, not implemented**: `[generate]` multi-target compilation (no TOML table exists yet) and `--mapping` CLI selection (no emitter consumes `CompilationRequest.mapping_selection` for actual output yet) are both blocked on prerequisites C07/T01/T05 each already deferred; defaulting `modelable explain` is out of scope since that command does not exist yet (M08a).
- New top-level `modelable explain domain.Name@version [--target TARGET]` command (M08a, D1/D5/D8): reports a declaration's representation-independent semantic signature (C10) and, for the named target or every target with an explicit `mapping` configured when `--target` is omitted, each field's effective name/using and origin, reusing C07's `explain_target_mapping` (built for this purpose but never exposed). A representation-only rename changes the reported representation but leaves the semantic signature unchanged; the `Semantic`/`Representation` sections stay structurally distinct. `modelable config explain` (build settings) is unrelated and untouched. **Honest, unresolved gap, not implemented**: no `--compare`/`compat/policy.py` dimension-enforcement integration — this explains current resolution only, not a compatibility check against a prior revision.
- New browser dispatch method `workspace.explain` (M09, D6/D8, narrowed scope): wraps M08a's `explain_declaration`, rejecting a stale `workspace_revision` the same way every other browser query method already does. Found and fixed a real gap: the browser wheel's curated include allowlist was missing the entire `refactor/` subpackage, which would have silently broken the browser wheel the moment `browser/explain.py` imported from it — caught by the existing packaging audit test, not a speculative fix. **Honest, unresolved gap, not implemented**: new React semantic/representation views, model-to-mapping navigation, and effective-settings UI in `web/src/App.tsx`/`web/src/client.ts`/`web/src/compiler.worker.ts` — frontend UI/UX design work, not undertaken here.
- Fixed `language.completion`'s annotation suggestion list still offering `@wire` or `@server` (M10, D1/D8, narrowed scope): both are retired in Modelable 3.0 per C01's own `MIGRATE` diagnostics. Confirmed, not reimplemented: rename edits already carry `expected_version`/`expected_hash` rejected on a stale document; definition resolution on a versioned reference already jumps to that exact version. **Honest, unresolved gap, not implemented**: renaming a model field does not propagate into any `mapping` declaration's `field_path`/`as` reference to that field's old name — `language/rename.py` has no mapping awareness at all.
- Fixed `language.completion`'s keyword list never suggesting `mapping` at all (M11, D1/D8): the VS Code TextMate grammar and Monaco provider keyword lists already recognized it for syntax highlighting, and `lsp/formatting.py`'s construct-agnostic brace-depth formatter already formats a `mapping` declaration correctly and idempotently (verified directly with a dedicated test) — completion was the one surface where it was genuinely missing.
- Fixed `commands.common.load_workspace_or_exit`'s console output silently erasing diagnostic text containing literal `[...]` (M12, D6/D8/D9): found while exercising "verify every supported example compiles" — C01's `generate_block` MIGRATE message's `[generate]` vanished because Rich's markup parser consumed it unescaped, printing "...move entirely to  in `modelable.toml`." (reproduced directly with a minimal Rich repro before fixing). Escaped diagnostic text with `rich.markup.escape` before interpolation in both affected call sites (`commands/common.py`, `commands/impact.py`). Also reconciled stale `docs/maintainers.md` documentation for the F-023-removed conversation/chat feature — an entire paragraph, a dedicated subsection, and one test-gate table row described files and modules confirmed gone from the repository; removed. **This closes the migration/authoring track (M01-M12, with M07 held for consumer verification).**
- Injected an interrupted multi-file conversion and a repeated-conversion rehearsal against M01's `apply_convert_projection_source` and M02's `apply_convert_overlay` (Q01, D6/D8, first qualification-track slice): found, not fixed — every required recovery and idempotency guarantee already holds, confirmed with six new regression tests rather than reimplemented. A forced mid-write OS error or a forced reload failure restores every file the converter touched to its exact original bytes, leaves an unrelated workspace file untouched, and the recovered workspace reopens cleanly under its original 2.x source; re-running either converter against its own already-converted output rejects cleanly without writing a second time. **Honest, unresolved gap, not implemented**: no actual "stale source" scenario exists to inject, since neither converter's apply step takes a previously-computed preview result across a convert/apply boundary — that window only opens once M06 gains a real `--apply` accepting an externally-held preview result, which M06 already deferred.
- Exercised an unrelated mapping edit, a breaking target edit and a semantic change against one shared workspace, comparing native and browser compatibility/explain results (Q02, D5/D6/D8, second qualification-track slice): found, not fixed — every comparison already holds, confirmed with three new regression tests rather than reimplemented. A mapping-only edit leaves compat status and the semantic signature unchanged on both hosts, with the browser's resolved field name matching the native explanation's; a removed required field is reported "breaking" by both hosts; a loosened numeric constraint is reported "compatible" by both hosts while still changing the semantic signature on both — proving "wire-compatible" and "semantically different" are distinct axes.

### Changed

### Fixed

- Fixed `release.build_release_manifest` discovering a wheel/sdist/vsix by file extension alone, never checking the discovered artifact's own filename-embedded version against `package_version`/`extension_version` (Q03, D6/D9, third qualification-track slice): a stale artifact left behind from a prior build (cleanup skipped or raced, or `modelable.release`'s CLI entry invoked directly against a non-freshly-prepared `dist/`) would have been silently recorded into a manifest declaring a different, inconsistent package version — `prepare_dist_directory`'s unconditional wipe before every build was the only defense, not defense in depth. `build_release_manifest` now parses each artifact's own filename-embedded version and rejects a mismatch before writing any manifest or checksum file. Verified end to end: `run_release_preflight.py` still passes cleanly against this repository's real 2.2.0 build. **Honest, unresolved gap, not implemented**: the row's post-M07 consumer-check repetition and full release-acceptance gate are blocked on M07 (held for consumer verification) and not executed in isolation here.
- Fixed the same `except X, Y:` (Python-2-style, never catches `Y`) bug found in T11's rust.py in all five occurrences inside `emitters/sql.py` (T13) — `except (LookupError, ValueError):` now correctly catches both. Also fixed the remaining project-wide instances of the identical pattern (flagged as deferred in T11/T13): one each in `extensions.py`, `compat/checker.py`, `emitters/_schema_mapping.py`, `emitters/avro.py`, `registry/snapshot.py`, `validation/semantic.py`; two in `emitters/typescript.py`; three in `emitters/named_types.py`; four in `emitters/rust.py`; and one three-exception-type instance (`except OSError, ValueError, IndexError:`) in `registry/ids.py`. Verified via project-wide grep that no genuine occurrence remains. **Caution for future contributors**: `ruff format` 0.15.18 has a formatter bug that silently rewrites a parenthesized multi-exception tuple with no `as` clause back into this exact broken unparenthesized form (confirmed via `ruff format --diff` on a minimal repro); `ruff check` (lint only) does not exhibit this. The repo's pre-push gate runs `ruff format --check .` repo-wide, so every one of these 21 lines now carries a trailing `# fmt: skip` to pin the correct, parenthesized form against the formatter bug — removing it will silently reintroduce the original bug the next time `ruff format` runs.
- `emitters.rust`'s private `_resolve_projection_field_shape`/`_resolve_merged_projection_wire` had the same `isinstance(src_field, FieldDef)`-narrowing bug flagged (but out of scope) in T02: a direct-mapped field sourced from a join alias or a chained projection silently lost its resolved shape/wire hints. Fixed the same way as T02's `emitters.projection_shapes` fix — delegating to `compat.projection_fields.resolve_projection_field_type_and_optionality` and recursing through `dependency_graph.resolve_projection_aliases` for nullable/wire-hint resolution (T11, D1). Also fixed a real, separate bug found along the way: `_resolve_merged_projection_wire`'s `except ValueError, LookupError:` is valid but misleading Python — the unparenthesized comma rebinds the name `LookupError` to the caught `ValueError` instance rather than also catching `LookupError`, so a genuine `LookupError` from `resolve_model_ref` propagated uncaught. The rewritten function resolves through `resolve_projection_aliases` instead (which never raises either exception), making the broken except clause unnecessary entirely. **Honest, unresolved gap, not implemented**: unlike T06–T10, `emitters.rust`'s serde/type resolution (`_serde_attrs_for_field`, `_field_specs_from_model_fields`) is not yet mapping-`using`-aware — that helper receives only a bare field list, not `mdl`/`domain`/`version`, so threading a resolved `using` option through would require widening its signature and every caller, layered on top of rust's already-intricate `rust.type` override/temporal-backend/canonical-wire/ClickHouse precedence; a surgical fix risked that precedence more than this slice's budget allowed. C09's signed-to-unsigned rejection and the existing temporal/non-JSON wire fixture suites were confirmed unaffected, not reimplemented.
- `emitters.projection_shapes.projection_field_shape` (used by `csharp.py`/`go.py`/`java.py`/`python.py`) only resolved a direct-mapped projection field's type/optional/nullable shape when its immediate source was a model *and* the projection's primary (unaliased) source. A field mapped from a join alias, or from another projection (a projection sourced from a projection), silently degraded to the target's `any` type with a type-loss warning even though its shape is resolvable. Now delegates to `compat.projection_fields.resolve_projection_field_type_and_optionality` (already correct, already used by `planner/plans.py`'s plan-building path) for type/optionality, and resolves nullable the same recursive way. A field whose intermediate source projection chose not to expose it (an omission) still correctly fails to resolve — the fix never reaches back to the underlying model's full field set, only the intermediate projection's own exposed fields (T02, D3/D4). Found the same `isinstance(src_field, FieldDef)`-narrowing bug duplicated independently in `rust.py`'s own private helper and in `_schema_mapping.py`'s (currently dead/unused) `_resolve_projection_source_field`; both are out of T02's listed change surface and are reported here as a related, deferred finding rather than fixed silently.
- A field's `@wire(rust.type: ...)` override to an unsigned or narrower Rust integer type (e.g. `int` → `u64`) is now rejected unless an explicit `constraint { min, max }` proves the field's declared domain actually fits inside the target type's range; evidence is required, never inferred from the target. Previously a signed field could be silently mapped to an unsigned Rust type, losing negative values at the Rust boundary with no diagnostic. The `samples/mvp/customer.mdl` `loyaltyPoints` field, which exhibited exactly this mismatch, no longer overrides the Rust type.

- A projection combining the legacy block source form (`{ from ... }`) with a second inline `from ...` silently kept only the first source and discarded the second. Both now fail to parse with a located `SEM` error naming the conflict, instead of compiling with a silently wrong source (#C02).
- `CompilationService.preview()` rejected the default `.modelable/enum-numbers.lock` destination as "must not use internal .modelable paths", even though the equivalent `registry-ids.lock` default was explicitly allowed; the two are now treated symmetrically.

## [2.2.0] - 2026-12-16

### Added

- `@wire(json: "number")` is now valid on a `semantic` declaration over `int`, `i64`, `u64`, `i128`, or `u128` (#950). Every field using the semantic type, including through an alias, is then a JSON number in all targets, and in Rust the generated newtype is a native integer in non-JSON serde formats such as postcard (no per-field string encode/decode). The hint on a semantic-typed *field* is still rejected, with an error that points at the declaration; a hinted semantic type inside an `array`/`map`/`object`/`union` is rejected rather than emitted differently per target.

### Changed

### Fixed

## [2.1.0] - 2026-12-16

### Added

- Rust target: `temporal_wire = "canonical"` (`[[target]] name = "rust"` in `modelable.toml`) makes `timestamp`, `date`, `time` and `duration` serialize to one fixed text form whichever `temporal` crate is selected: RFC 3339 UTC with nine fractional digits for timestamps, `YYYY-MM-DD`, `HH:MM:SS.nnnnnnnnn`, and trimmed ISO 8601 durations. Swapping `chrono`, `jiff` or `time` no longer changes the encoded JSON or `postcard` bytes, which matters for digests and hashes over encoded values. Reading accepts any RFC 3339 / ISO 8601 spelling. The default stays `crate` (each crate's own text). Canonical output carries `TEMPORAL_WIRE = "rfc3339-ns-v1"`; like the crate selection it is not part of `SCHEMA_CONTENT_SIGNATURE` (#924).

### Fixed

- VS Code extension: the packaged `.vsix` excluded `node_modules`, so an installed extension failed to activate with `Cannot find module 'vscode-languageclient/node'` (it only worked from a source checkout). The VSIX now ships its runtime dependencies (about 850 KB, no dev tooling), and the release preflight fails if a declared runtime dependency is missing from it.
- A field named `reserved` or `access` parses again (a 2.0.0 regression from the LALR(1) grammar switch); the `reserved protobuf { ... }` and `access { ... }` blocks are unchanged (#942).
- `@wire(json: "number")` and `@wire(json: "string")` now pass validation on `i64`/`u64`/`i128`/`u128` fields, as documented for 2.0.0; previously `modelable compile` rejected them. In Rust, `@wire(json: "number")` keeps the native integer instead of the `modelable_json_str` string helper, which is the way to store 64-bit integers with a non-JSON serde format. The `rust.type` diagnostics now say the hint applies to unsized `int` and temporal fields (#943).
- Rust: optional `i64`/`u64`/`i128`/`u128` fields serialized with `modelable_json_str::option` omitted the option tag for `Some`, so non-self-describing serde formats such as `postcard` could not read them back. `Some` now goes through `serialize_some`; JSON output is unchanged.
- `docs/wire-format-contract.md` no longer claims the three temporal crates write identical text in the default `crate` mode: chrono writes `…20.500Z` and jiff `…20.5Z`.

## [2.0.0] - 2026-12-13

### Added

- `json-schema` and `openapi` targets now support `enum-projections` fields and reuse `$ref` definitions for enum projections.
- `odcs`, `openmetadata`, and `markdown` targets now declare `composite-keys` support, with ordered `primaryKeyPosition` emitted in ODCS for composite keys.
- Unified CLI and browser codegen target registry supporting custom target registration (`F-022`).
- Registered `modelable attach` (`dbt` / `odcs` spec attachment) independently under `modelable spec` without AI/LLM coupling.

### Changed

- **2.0.0 domain-boundary enforcement (`F-021`):** Cross-domain `ref<>` references must now target a published `projection` rather than another domain's internal canonical `entity` or `model`; cross-domain `ModelVersion` `ref<>` targets now fail semantic validation with a `SEM` diagnostic, and key-type resolution across SQL, Avro, plans, JSON Schema, and OpenAPI supports `ProjectionVersion` `ref<>` targets.
- **2.0.0 precision-safe JSON wire defaults & polyglot serialization (`F-006`, `F-024`):**
  - Default `i64`, `u64`, `i128`, `u128`, and `decimal` JSON wire encoding to precision-safe `string` across JSON Schema (`x-modelable-integer`, regex integer patterns), OpenAPI, TypeScript, C# (`[JsonNumberHandling]` + `ModelableDecimalJsonConverter`), Go (`json:"...,string"`), Python (`to_json_dict`/`from_json_dict`), and Rust (`modelable_json_str`).
  - Added opt-in TypeScript legacy numeric mode via field-level `@wire(json: "number")`, `[targets.typescript] legacy_numbers = true` in `modelable.toml`, `emit_typescript(..., legacy_numeric_json=True)`, and `modelable compile --legacy-ts-numbers`.
  - Emitted C# `[JsonPropertyName]` and `[JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]` (omitting non-nullable optionals while preserving explicit `null` for nullable fields), fixed Go `,omitempty` omission on non-optional nullable fields, and emitted `| null` in TypeScript.
- **2.0.0 fail-closed governance defaults (`F-005`):** `auto projections` `reply` and `event` targets now exclude `@pii` and `@classification("confidential"|"restricted"|"secret")` fields by default; workspace validation now blocks on `missing_pii_metadata`, `missing_classification_metadata`, `lowered_classification`, `sensitive_where_filter`, and explicit `access` grant principal mismatches (`GOV` errors); `x-modelable-por` and `PortableOwnershipRecord` now include `"verified": false` on unsigned records and provide `sign_por_record` / `verify_por_record` HMAC-SHA256 helpers; `_has_entity_permission` now verifies matching grant `principal`; and `_projection_governance_facts` propagates transitive multi-hop sensitivity into plans.
- **2.0.0 decentralized registry & enum wire allocation (`F-016`):** Replaced workspace-wide sequential integers in `allocate_registry_ids` and `allocate_enum_numbers` with deterministic domain-scoped SHA-256 hash IDs/numbers (skipping Protobuf reserved `19000..19999`), defaulted derived `registry-ids.lock` and `enum-numbers.lock` files inside `.modelable/` unless legacy root lockfiles already exist, and ensured `.modelable/.gitignore` ignores derived cache files.
- Switched the Modelable grammar and parser to LALR(1) with `lru_cache` parse caching, O(1) domain-indexed symbol resolution, and incremental `LanguageWorkspace` source reuse (`F-020`).
- ClickHouse SQL DDL now orders `MergeTree` projections by projected `@key` columns (`ORDER BY (<keys>)`), falling back to `ORDER BY tuple();` when no key columns exist, without an inline `-- TODO:` comment (`F-009`).
- Default `modelable compile --registry` to `<source-root>/.modelable/registry.db` when omitted and derive `--cache-dir` inside `<source-root>/.modelable/`, writing `.modelable/.gitignore` only for `.modelable` cache directories rather than caller working directories (`F-016`).
- Escalated top-level `projection` declarations outside `domain {}` from a non-blocking `DEFERRED` warning to a blocking `SEM` error (`F-013`).

### Removed

- Removed embedded AI/LLM/RAG runtime features from core CLI, LSP conversation service, `workspace { ai {} }` grammar block, `modelable {chat, ask, docs-ask, docs-eval, docs-index}`, VS Code `@modelable` chat participant, Playground WebLLM/AI assistant panel, and associated `searchable`, `selectolax`, `@mlc-ai/web-llm`, and `hatch_build.py` docs-index build dependencies (`F-023`).
- Removed incomplete/experimental `fhir-profile` target and FHIR importer, `mcp`, `oci://` registry stub, and undocumented `modelable runtime bootstrap` / `PostgresAdapter` runtime dependencies (`F-004`, `F-023`).

### Fixed

- Standardized `ParseError` `Expected one of:` token lists to sorted, deterministic order with formatted source context (`F-020`).
- Fixed `TypeShape.from_field_type` and projection shape resolution dropping `field.nullable` across Go, C#, Python, Java, and Rust emitters (`F-024`).
- Populated `$defs` targets for `ref<>` fields in JSON Schema 2020-12 output (with recursion guards) and bounded decimal regex patterns to exact `(precision - scale, scale)` limits; fixed duplicate fixed-type definitions (`ModelableDuration`, `ModelableI128`, `ModelableU128`) and Avro union default ordering (`[T, "null"]` when non-null defaulted) (`F-007`).
- Fixed TypeScript `ref<>` import paths for multi-word snake_case domains, escaped language keywords safely across Python, Java, and Rust (`r#...`), and generated recursive `From` implementations for nested object fields in Rust projections instead of emitting failing `Default::default()` stubs (`F-008`).
- Resolved Postgres and ClickHouse foreign-key `ref<>` column types to the target entity `@key` column type instead of `TEXT`/`String` (`F-009`).
- Confined `FileTransaction._recover_interrupted_promotion()` journal entries and created-directory paths strictly inside the workspace root and `.modelable/plans` (`F-002`).
- Guarded `LocalSourceAdapter` registry imports (`mirror/` containment), domain identifiers, SQL `binding` table names, Rust `@wire(rust.type: ...)` type expressions, and `.pkg.zip` package archive entry counts/uncompressed size ratios against path traversal, code/SQL injection, and zip-bomb expansion (`F-001`, `F-003`, `F-004`).
- Preserved explicit `@ N` version headers omitting `(additive)`/`(breaking)`, stopped field name `nullable` from implying `nullable = True`, and included `binary(N)` byte lengths in canonical SHA-256 signatures (`F-013`).
- Updated CEL tokenization so `//` comments ignore string literals such as `"https://..."`, allowed hyphenated segments in canonical semantic paths, and converted `FacetError` exceptions into workspace diagnostics (`F-014`).
- Indexed workspace facets once per `build_plan_documents` run (`index_workspace_facets`) instead of re-normalizing the whole workspace per plan subject (`F-019`).
- `modelable compile --target rust` and Rust projection plan rendering now admit and emit `union<discriminator>` fields instead of rejecting them at target capability admission.
- `LocalRegistry.push`/`pull` and `build_registry` now write via sibling temp files + `os.replace`, and `RegistryIdLock` verifies ownership tokens before reclaiming stale lock files.
- Playground workspace persistence now flushes pending debounced edits on unmount, and Vite PWA updates use `registerType: 'prompt'` so updates never reload over unsaved edits.
- Guarded the Python 3.14 `pygls` `asyncio.iscoroutinefunction` compatibility shim in `modelable.lsp.server` so the CLI and LSP import cleanly under `pygls 3.0+` as well as `pygls 2.x`.
- Fixed package SemVer 2.0.0 range resolution (`^0.y.z` minor pinning, prerelease precedence, comma whitespace) and added single-version backtracking diamond solving (`F-017`).
- Clamped open `@>=N` model/ref range resolution cleanly before `@breaking` versions instead of erroring unrelated consumers, added cycle guards in `_resolve_field_type_from_version`, and added `_validate_projection_cycles` `SEM` diagnostics (`F-018`).
- Fixed compatibility analysis false negatives and false positives (`F-010`, `F-011`, `F-012`): classified tightened constraints, default changes, implicit field reordering, projection `source_remapped`/`expression_changed`/`mapping_kind_changed`, API added required request fields, and breaking `ref<>` target version bumps as breaking while allowing lossless integer/decimal/fixed-binary widenings, optional/defaulted additions, and PII/classification loosening; added native `forward` and `full` direction analysis in `validate-compat` and `compat/targets.py`; and enabled transitive BFS dependency and impact propagation in `find_dependents` and `analyze_impact`.
- Hardened workspace discovery, `LocalSourceAdapter` registry imports (`"."`), plan directory targets, emitter artifact output confinement, and `FileTransaction` recovery journals/backups against symlink escapes and path traversal; added comment sanitization in TypeScript JSDoc emitters, recursive-descent Rust `@wire(rust.type)` validation, and Postgres/ClickHouse `@wire(postgres.type)` + `column_names` SQL identifier checks (`F-001`–`F-004`).
- Extended recursive PII/classification propagation across `object`, `array`, `map`, and `union` nested types in both `governance/checker.py` and `auto projections` exclusions, fixed `where` redaction checks against target entity access grants, blocked unredacted sensitive `join on` (non-surrogate-key) and `group by` references (`GOV` errors), propagated plan `pii`/`classification` fields into `json-schema` and `openapi`, and wired optional `MODELABLE_POR_SIGNING_KEY` signing into `build_por_reference` (`F-004`–`F-005`).
- Fixed `json-schema` optional projection field omission from `"required"` and populated `$defs` for `ref<>` targets pointing to `ProjectionVersion` contracts; fixed `sql` nullable/optional projection columns; unwrapped semantic `NamedType` wrappers around `i64`/`u64`/`i128`/`u128`/`decimal` in Go, Rust, C#, and TypeScript plan emitters (including `using System.Text.Json;` in C# plan outputs); and aligned `docs/wire-format-contract.md` (`F-007`–`F-009`, `F-024`).
- Fixed compatibility analysis for `positional_index_shifted` warnings on middle field insertions, projection source model swaps and inherited constraint changes, forward-compatibility of widened types/loosened constraints and enum references, recursive `ref<>` and cross-file validation, asymmetric-diamond `"broken"` impact preservation, and cyclic projection recursion guards (`F-010`–`F-012`, `F-018`).
- Fixed SemVer 2.0.0 prerelease/build-metadata handling and backtracking across missing dependency edges in `package_manifest.py`, rejected explicit `@ 0` on non-`value` declarations and hyphenated model/projection names as `SEM` errors, rejected unexpected characters in CEL tokenization, fixed brace depth in `language/definition.py` `_find_field_location`, indexed browser graph facets once per graph, cached unchanged valid files across parse failures, and batched/debounced LSP indexing (`F-013`–`F-014`, `F-017`, `F-019`–`F-020`).

## [1.16.0] - 2026-11-17

### Added

- Select the Rust crate for temporal primitives once per workspace with `temporal = "chrono" | "jiff" | "time"` on the `rust` entry in `modelable.toml` (`[[target]]`), so a workspace can generate Rust with no `chrono` dependency (RUSTSEC-2026-0543) without annotating every field. `chrono` stays the default. The setting does not change `SCHEMA_CONTENT_SIGNATURE`; see the wire-format contract.
- Allow `@wire(rust.type: "...")` on a `semantic` declaration over `int` or a temporal primitive, so one shared alias such as `semantic When: timestamp` carries the Rust type for every field that uses it. It becomes part of that declaration's schema signature; existing declarations keep theirs.
- Keep multiple playground tabs on the same workspace in sync: a tab without unsaved edits adopts a newer revision saved by another tab, and a tab with unsaved edits is marked memory-only instead of silently losing the race.

### Changed

- Raise the VS Code extension's `engines.vscode` to `^1.146.0` so the published package matches the `@types/vscode` API surface it is compiled against.

### Fixed

- `modelable codegen types --format rust` now reports the types the emitter produces (`uuid::Uuid` and the `chrono` temporal types) instead of the stale `String` mapping.
- Recover from a compilation that was killed mid-promotion: the next compilation rolls the workspace back to its pre-promotion files using a journal kept under `.modelable/locks`. An unreadable journal blocks compilation instead of being ignored.

- Show the playground as memory-only instead of saved when a workspace save is rejected because a newer revision is already stored (for example from another tab).

- Keep conversation compilation previews recoverable after lock-contention and filesystem errors, returning an error reply and preserving pending actions instead of failing the turn.

- Preserve affected artifact references such as `go.mod` in conversation previews without treating them as source-model locations.

- Advertise conversation protocol support in the actual LSP initialize response so native editor chat can pass capability negotiation.

- Keep conversation compilation previews recoverable after malformed-ledger JSON or SQLite operational failures, preserving pending actions and editor session metadata.

- Render malformed registry-ledger JSON and SQLite operational failures as clear CLI errors, preserving nonzero status and input files.

- Preserve committed compilation outcomes and written paths when final staging cleanup fails, including conversational apply.

- Render known compilation transaction, lock and filesystem failures as CLI
  errors, including written paths and cleanup details after a committed promotion.

- Keep playground graph navigation controls above the canvas so dense Entity
  and Projection layouts cannot cover the zoom and fit buttons.

## [1.15.2] - 2026-10-31

### Added

### Changed

- The local validation gate now packages and verifies release artifacts — wheel,
  sdist, VSIX, `SHA256SUMS`, and `release-manifest.json` — using the same
  `.github/scripts/run_release_preflight.py` that release CI runs, so packaging
  breakage surfaces before a release instead of during one.
- Raise the VS Code extension's `engines.vscode` to `^1.140.0` so the published
  package matches the `@types/vscode` API surface it is compiled against.
- Correct `modelable capabilities` to report composite-key language semantics as
  implemented; generation targets that do not support composite keys continue
  to reject them explicitly through target capability negotiation.
- Update `searchable` to 2.1.1 and `selectolax` to 1.0.x (lexbor backend), and
  `vscode-languageclient` to 11.0.0 in the VS Code extension.
- Update `certifi` and `urllib3` to releases that fix known vulnerabilities.

### Fixed

- Pin the Selectolax compatibility range used by the documentation index
  builder so fresh Python 3.14 builds do not import its removed parser backend.

## [1.15.1] - 2026-09-08

### Added

### Changed

### Fixed

- Suppress a `clippy::enum_variant_names` false positive on the private
  `__Field` helper enum generated for wire-stable Rust enum
  Serialize/Deserialize (introduced in 1.15.0): every-variant-shares-a-prefix
  declarations (e.g. `payment_authorize`/`payment_capture`/...) failed a
  `-D warnings` clippy gate in consuming crates.

## [1.15.0] - 2026-09-07

### Added

- Add Rust codegen for `union<discriminator> { tag: T, ... }`, rendering each
  union field as an internally tagged `enum` (`#[serde(tag = "...")]`)
  matching the JSON Schema/OpenAPI `oneOf`/`discriminator` mapping already
  emitted for this construct.

### Changed

### Fixed

- Give the Rust target the same enum-numbers.lock wire stability the
  Protobuf target already has: enum-backed semantic declarations and enum
  projections now get a hand-written `Serialize`/`Deserialize` impl that
  tags each variant with its locked number, so non-self-describing
  encodings (`postcard`, `bincode`) no longer silently change on a pure
  member reorder. JSON and other self-describing formats are unaffected.

## [1.14.0] - 2026-09-06

### Added

- Add executable typed-facet examples for retention class, jurisdiction, data
  subject, and confidentiality, including browser query conformance coverage.

- Expose normalized typed facets in `modelable.plan/v1` declaration, relation,
  and field blocks, and allow external compatibility policies to require known
  typed facet values without treating unknown schemas as matches.

- Load typed semantic facets from an optional local `modelable.facets.json` sidecar without changing Modelable syntax.

- Accept ordered multiple `@key` fields on entities and aggregates, with
  explicit primary-index order validation; target-specific composite-key
  conformance remains in progress.

- Add offline `modelable package validate` and `modelable package inspect`
  commands for strict external semantic package manifests.

- Add deterministic local `modelable.package/v1` pack, verify, and unpack
  commands for explicitly locked semantic packages.

- Add the read-only `modelable.query/v1` envelope, in-process query service,
  browser adapter, deterministic graph pagination, usage-backed `consumersOf`,
  lifecycle lookup, and offline CLI JSON/stdin adapter.

- Add external `modelable.lifecycle/v1` metadata with canonical identities,
  monotonic state transitions, deterministic registry-lock snapshots, and
  `registry resolve/diff/update --lifecycle` support.
- Add lifecycle reference policy findings, deprecation/retirement consumer
  consequences, and configurable `registry.policy.lifecycle_references`
  warning/error severity.

- Add external `modelable.migration/v1` metadata with strict lineage validation,
  cycle/ambiguity checks, deterministic `migration validate`/`inspect` commands,
  explicit migration edges in query lineage results, and registry snapshot
  dangling-reference checks.

- Add named compatibility profiles with backward, forward, and full-direction
  evaluation through `validate-compat --profile`, including semantic-change
  findings and usage-manifest consumer consequences for blocked profile
  findings.

- Add the pinned, least-capability native WASM extension host for validated
  `modelable.plan/v1` inputs and structured `modelable.extension-host/v1`
  results.

- Add `modelable extension run` for explicit, offline execution of trusted
  pinned WASM extensions with configurable resource limits and declared virtual
  UTF-8 input files.

- Emit an `EMIT007` diagnostic when compiling a Rust projection that is bound
  to a storage adapter (`postgres`, `clickhouse`, directly or via an
  indirect connector binding) but has no explicit
  `@wire(json.fieldCase: ...)` override: the generated struct's serde wire
  name silently keeps the projection's declared IDL casing, which usually
  does not match a snake_case physical column and previously failed only at
  runtime (#779).

- OpenLineage sync and Apicurio publication now apply the compiler-owned
  extension execution, plan-protocol, and capability admission checks before
  emitting artifacts.

- Markdown documentation generation now applies the compiler-owned extension
  capability checks before emission.

### Changed

- Clarify the current documentation surface, typed-facet onboarding, command
  reference structure, and archived implementation-plan status.

- Formalize the one-way `modelable.plan/v0` to `modelable.plan/v1` migration
  boundary, including compatibility for already-canonical lineage references.

- Route emitter and registry declaration selection through the shared resolver
  candidate boundary for consistent latest semantic-type and enum-projection
  resolution.

- Route resolver declaration-family lookup through one private candidate boundary while preserving legacy result wrapper compatibility.
- Normalize auto-generated and explicit projection versions into ascending
  order at workspace expansion, keeping downstream projection consumers deterministic.
- Consolidate semantic-type and enum-projection version selection behind the
  shared declaration resolution path without changing namespace precedence or
  diagnostics.
- Expose a shared resolver declaration view across model versions, projections,
  semantic types, and enum projections while preserving legacy result properties.
- Route Apicurio publication, lineage/catalog sync, compatibility validation,
  and conversational target transforms through the stable `modelable.plan/v1`
  admission boundary.
- Make generated plans and the remaining compile admission path default to
  `modelable.plan/v1`, while retaining explicit v0 migration support.
- Publish the checked-in `modelable.plan/v1` JSON Schema for non-Python plan
  consumers.

### Fixed

- Resolve field lineage through projection-of-projection chains to the ultimate
  canonical model semantic path instead of stopping at the immediate projection.

- Restore the browser E2E release gate after fixing nested flex-panel sizing so
  the source editor and graph viewport retain usable dimensions at desktop
  sizes.

## [1.13.2] - 2026-09-02

### Fixed

- Correct stale plan-protocol and enum-projection references in developer
  documentation and test descriptions.
- Preserve declaring-domain imports for bare cross-domain semantic enum references.
- Generate projection plans in canonical domain, projection, and version order.
- Emit and validate v1 plan lineage using canonical `#` semantic paths; migrate
  legacy dotted v0 lineage during v0-to-v1 conversion.
- Store canonical semantic paths for both endpoints of registry lineage edges.
- Reuse canonical declaration and semantic-path validation across usage manifests
  and registry lock verification.
- Bind registry lock object metadata to its content-addressed object payload.
- Reject registry ID allocations that do not bind to a locked registry semantic type.
- Reject Protobuf enum allocations that do not bind to a locked enum semantic type.
- Expose validated consequence graphs in registry diff and update JSON output.
- Propagate compiled-consumer update and regeneration actions into registry diffs.
- Allow registry policy evaluators to contribute structured consequences to diff graphs.
- Persist canonical extension descriptors with provenance pins and verify descriptor drift offline.
- Preserve JSON and text generated-artifact content in artifact and usage manifests for offline compatibility analysis.
- Include SQL target-compatibility consequences for changed generated artifacts in registry diffs.
- Include JSON Schema target-compatibility consequences for changed generated artifacts in registry diffs.
- Include Avro target-compatibility consequences for changed generated artifacts in registry diffs.
- Include OpenAPI target-compatibility consequences for changed generated artifacts in registry diffs.
- Include FHIR target-compatibility consequences for changed generated artifacts in registry diffs.
- Include ODCS target-compatibility consequences for changed generated artifacts in registry diffs.
- Include Protobuf target-compatibility consequences for changed generated artifacts in registry diffs.
- Include gRPC target-compatibility consequences for changed generated artifacts in registry diffs.
- Include event-sink target-compatibility consequences for changed generated artifacts in registry diffs.
- Include registry target-compatibility consequences for changed generated artifacts in registry diffs.

## [1.13.1] - 2026-09-01

### Added

### Changed

### Fixed

- Fixed cross-domain and versioned named-model references in compiler validation,
  graph export, plan facts, and generated C#, Go, Java, Python, and TypeScript
  targets, including value objects published at version 0.
- Fixed PostgreSQL plan generation preserving value-object fields as `JSONB`.
- Reject `ref<>` fields that target models without an identity key.

## [1.13.0] - 2026-09-01

### Changed

- Playground graph visualization now handles fields backed by same-domain value
  models without failing browser graph requests.

- Browser/playground plan responses now use the stable `modelable.plan/v1`
  protocol, including browser target admission and TypeScript validation.

- Registry updates can apply an externally configured PII-change policy with
  warning or error severity, emitting structured governance findings and
  retaining blocked candidates.

- `registry update --format json` now includes structured policy findings with
  status, reason, and causal path alongside violating action names.

- The capability manifest now reports the policy-evaluator boundary as implemented,
  including structured findings and host-specific update blocking.

- Registry policy evaluators can now return structured findings with causal
  paths alongside blocking actions.

- Registry snapshot updates now expose a policy-evaluator boundary over staged
  semantic, usage, and consequence facts while preserving blocked-action
  configuration behavior.

- Capability reporting now recognizes direct and transitive dependency closure
  from local mirrored registry sources.

- Capability reporting now recognizes cross-application consequence analysis
  from repeatable compiled usage manifests.

- Registry snapshots now declare the formal `modelable.lock/v1` protocol while
  retaining `.modelable/registry.lock` as the on-disk path.

- Markdown projection emission now consumes validated `modelable.plan/v1` documents.

- ODCS projection emission now consumes validated `modelable.plan/v1` documents.

- OpenLineage projection emission now consumes validated `modelable.plan/v1` documents.

- OpenMetadata projection emission now consumes validated `modelable.plan/v1` documents.

- OpenAPI projection emission now consumes validated `modelable.plan/v1` documents.

- SQL projection emission now consumes validated `modelable.plan/v1` documents.

- `registry usage` can aggregate validated compiled-consumer manifests across applications.

- Migrate JSON Schema projection emission to the stable `modelable.plan/v1` contract.

- Migrate FHIR profile projection emission to the stable `modelable.plan/v1` contract.

- Migrate event-sink projection emission to the stable `modelable.plan/v1` contract.

- Migrate dbt YAML projection emission to the stable `modelable.plan/v1` contract.

- The Avro emitter now consumes normalized `modelable.plan/v1` documents through
  its parser-free projection renderer.

- The Protobuf emitter now consumes normalized `modelable.plan/v1` documents
  through its parser-free projection renderer.

- The Rust emitter now consumes normalized `modelable.plan/v1` documents through
  its parser-free projection renderer.

- The C# emitter now consumes normalized `modelable.plan/v1` documents through
  its parser-free projection renderer.

- The Java emitter now consumes normalized `modelable.plan/v1` documents through
  its parser-free projection renderer.

- The Go emitter now consumes normalized `modelable.plan/v1` documents through
  its parser-free projection renderer.

- The TypeScript emitter now consumes normalized `modelable.plan/v1` documents
  through its parser-free projection renderer.

### Fixed

- Browser compilation now applies the same compiler-owned extension capability
  admission as native target compilation.

- Compatibility validation now uses the compiler-owned extension admission gate
  to reject targets that do not advertise compatibility support.

### Added

- Plan documents now have a version-aware protocol boundary with deterministic
  migration from `modelable.plan/v0` to the compatible `modelable.plan/v1`
  envelope, including migration provenance.

- `modelable plan migrate` now exposes deterministic v0-to-v1 migration without
  requiring callers to import compiler internals.

- Built-in target descriptors now advertise support for both plan/v0 and the
  compatible plan/v1 protocol.

- Native compilation now writes versioned plan/v1 documents and admits targets
  against the same protocol boundary.

- The Python emitter now consumes normalized plan/v1 documents through its
  parser-free projection renderer.

- Conversational target transforms now apply extension capability admission
  before emitting transformed artifacts.

- Target compatibility validation now applies extension capability admission
  before generating comparison artifacts.


- `modelable impact --snapshot` now includes the compiled usage evidence stored
  in the snapshot when reporting affected consumers.

- Offline SQLite registry-index rebuilds now restore compatibility-critical
  registry-ID allocations from the verified snapshot lock.

- Registry locks now retain deterministic fingerprints for supplied generated
  artifact manifests, making generation evidence reproducible offline.

- Registry snapshot resolution can persist a validated compiled usage manifest with `modelable registry resolve --usage-manifest`.

- Compile can now write a deterministic `modelable-usage-manifest.json` with exact contract and generated-artifact usage evidence using `--usage-manifest`.

- Registry dependency ranges now reject automatic resolution across a breaking
  model version while preserving explicit exact-version selections.
- Generated artifact hashes now match the exact UTF-8 bytes written on disk,
  including on Windows.
- Registry diffs now propagate breaking model-version consequences to dependent
  projections with causal paths.
- Registry diffs now report direct compatibility consequences for newly added
  enum-projection versions, including their enum-consumer implications.
- Additive enum-member growth now reports exhaustive-consumer review
  consequences in registry diffs and `modelable impact` output.
- Projection `@wire` hint changes now appear as structured `breaking` or
  `recompile` consequences in registry diffs and `modelable impact` output.
- `modelable impact` now reports projection governance-review consequences
  for access and classification changes.
- Modelable now retains `import domain` requirements, resolves explicitly
  imported local registry mirrors, and rejects mismatched pinned signatures.
- `modelable impact` now reports per-change source-compatibility consequences
  for model version transitions.
- `modelable impact` now reports deterministic `data_backfill` consequences
  for newly added required model fields with declared defaults.
- Registry lock requirements now preserve the selected object's source
  provenance and verify it alongside the resolved signature and content hash.
- Registry diffs now report deterministic `data_backfill` consequences for
  newly added required model fields with declared defaults.
- Registry diffs now report changed event surfaces as deterministic `event_replay`
  consequences with causal paths.
- Registry diffs now expose per-change source-compatibility consequences for
  newly added model versions, preserving deterministic causal paths for
  individual semantic changes.
- Registry update policies now apply configured blocked actions to all
  non-compatible consequence statuses, including breaking, migration-required,
  and review-required findings.
- Registry diffs now report governance changes on newly added projection
  versions as deterministic `governance_review` consequences with causal paths.
- Registry diffs now report projection changes on newly added projection
  versions that require a materialized-state rebuild as `projection_rebuild`
  consequences with deterministic causal paths.
- Registry diffs now report existing model index changes on newly added model
  versions as deterministic `storage_migration` consequences with causal paths.
- Registry diffs now classify newly added projection versions with the existing
  projection compatibility checker and report deterministic `breaking` or
  `recompile` consequences with old-to-new causal paths.
- Registry diffs now classify newly added model versions with the existing
  compatibility checker and report deterministic `breaking` or `recompile`
  consequences with old-to-new causal paths.
- Registry diffs now report required `recompile` consequences with causal paths
  when a locked contract identity changes; configured `recompile` policy is
  evaluated alongside surface and generated-artifact actions.
- Registry snapshot resolve, diff, and update commands can now include compiler
  artifact manifests; changed generated artifacts produce required `regenerate`
  consequences and can be blocked by registry policy.
- Registry updates can now block configured consequence actions via
  `[registry] blocked_actions` and retain validated blocked candidates for review.
- Registry diffs now include consequence facts with causal paths for changed
  API, event, and persistence usage surfaces.
- Registry diffs now include deterministic required actions for changed API,
  event, and persistence usage surfaces.
- `modelable registry diff` and `registry update --dry-run` now report added,
  removed, and changed API, event, and persistence usage surfaces.
- `modelable registry usage --format manifest` now includes deterministic,
  protocol-validated API-operation, event, and persistence surface declarations.
- `modelable impact` can now compose a validated local registry snapshot with
  candidate source for offline dependent-impact analysis.
- `modelable impact` can now include validated usage manifests to report known
  compiled consumers that require an update.
- `modelable impact` now reports regeneration consequences for generated
  artifacts declared by those usage manifests.
- `modelable registry update --dry-run` now resolves and validates a candidate
  snapshot without replacing the durable lock or objects.
- Failed registry updates now roll back newly copied objects and temporary lock
  files, leaving the prior durable snapshot intact.
- `modelable registry update --dry-run --format json` now reports exact
  dependency-resolution and usage-evidence additions, removals, and changes.
- Usage evidence now attributes packaged contract references and emits
  package-level consumption edges alongside application-level edges.
- Usage graphs and manifests now expose stable application and package identities
  derived from workspace and package names.
- `modelable registry usage` can now include generated-artifact declarations from
  one or more compiler manifests, linking each artifact to its contract reference.
- Added `modelable registry resolve-git` for resolving tracked `.mdl` files from
  an explicit local Git repository ref without fetching or contacting a network.
- `validate-compat` can emit target compatibility findings as a validated `modelable.consequence/v0` graph with `--format json`.
- Avro is now available as a target-specific compatibility evaluator through `validate-compat`.
- JSON Schema is now available as a target-specific compatibility evaluator through `validate-compat`.
- SQL Postgres and ClickHouse are now available as storage-migration compatibility evaluators through `validate-compat`.
- FHIR profiles are now available as target-specific compatibility evaluators through `validate-compat`.
- ODCS contracts are now available as target-specific compatibility evaluators through `validate-compat`.
- Registry snapshot verification now rejects malformed or non-deterministically serialized lock and object JSON.
- The capability manifest now reports deterministic consequence-graph analysis as implemented while keeping cross-application aggregation deferred.
- Added `modelable consequence validate` for standalone
  `modelable.consequence/v0` graph validation and canonical JSON output.
- Added `modelable plan validate` for standalone `modelable.plan/v0`
  validation and deterministic JSON serialization.
- Compilation now verifies that selected targets accept the emitted plan protocol before writing state.
- Added a deny-by-default extension trust policy contract for explicit subprocess and WASM authorization.
- Added deterministic extension provenance pins for exact implementation hashes and accepted protocol versions.
- Artifact manifests now carry validated extension provenance pins from registry snapshots.
- Artifact manifests now record the exact built-in extension descriptor used for generation.
- Built-in code-generation targets now advertise standard semantic capabilities, and compilation rejects unsupported model constructs before writing state.
- Code generation target inventories now expose validated `modelable.extension/v1` descriptors.
- SQL target descriptors now expose versioned local overlay schemas.
- Added `modelable compile --overlay` support for applying validated SQL target overlays.
- `modelable.toml` can now select a target overlay when `--overlay` is omitted.
- Enum projections can now be resolved as field-type references in the
  compiler core; unsupported code-generation targets report a specific
  diagnostic before writing artifacts or registry state.
- Rust code generation now emits nominal enum projection field types.
- TypeScript code generation now emits and reuses nominal enum projection field types.
- Python code generation now emits and reuses versioned nominal enum projection field types.
- Java code generation now emits and reuses nominal enum projection field types.
- C# code generation now emits and reuses nominal enum projection field types.
- Go code generation now emits and reuses nominal enum projection field types.

### Changed

- The CLI documentation now identifies `registry.db` as the stable rebuildable
  derived index name; durable dependency state remains in the registry lock and
  content-addressed objects.
- Impact now evaluates projection changes and surfaces projection-rebuild
  consequences in the validated graph.
- Impact consequence graphs now include target-evaluator storage migration
  actions for index changes.
- Compatibility reports now expose separate semantic and storage change sets
  for target-specific evaluators.
- Browser compatibility results now expose the validated consequence graph and
  include projections compiled against the changed model version.
- Impact consequence graphs now declare and validate the
  `modelable.consequence/v0` protocol.
- Impact graphs now expose the semantic changes that cause downstream
  consequences.
- Impact JSON now includes a deterministic consequence graph of causal
  references and required actions.
- Registry snapshots now persist and verify registry-ID allocations needed for
  reproducible semantic identity.
- Registry snapshots now persist and verify Protobuf enum-number allocations
  needed for reproducible wire compatibility.
- Registry snapshots now persist and verify deterministic compiled usage evidence
  alongside their locked contract objects.
- Usage graphs and manifests now include versioned enum projection contracts
  and their semantic source lineage.
- Usage graphs now include semantic-type declaration nodes and resolver-backed
  `references` edges from named fields and semantic-type aliases.
- Usage graphs now expose `field_depends_on` edges for computed, join, filter,
  and group projection dependencies.
- Usage graphs now include `emits` edges from model versions to generated event
  projections when event operations are configured.
- Usage graphs now include deterministic `references` edges from model fields
  to the resolved model versions named by `ref<>` types.
- Added standalone validation, loading, and deterministic serialization for `modelable.usage/v0` manifests.
- Usage manifests now include sorted canonical field and path references for each consumed model or projection version.
- Usage graphs now connect the workspace application node to each compiled model and projection version.
- Usage manifests now identify their `modelable.usage/v0` schema and include signatures for model and projection versions.
- Artifact manifests now record deterministic overlay path and content provenance when target overlays are used.
- Scalar FHIR projection profiles now consume validated `modelable.plan/v0`.
- Scalar Protobuf projection schemas now consume validated `modelable.plan/v0`.
- OpenAPI projection component schemas now consume validated `modelable.plan/v0`
- Avro event projection schemas now consume validated `modelable.plan/v0`
  documents while preserving existing schema output.
- SQL projection columns now consume validated `modelable.plan/v0` documents
  while preserving existing DDL output.
- TypeScript projection fields now consume validated `modelable.plan/v0`
  documents while preserving existing generated interfaces.
- Python projection fields now consume validated `modelable.plan/v0` documents
  while preserving existing generated dataclasses.
- Go projection fields now consume validated `modelable.plan/v0` documents
  while preserving existing generated structs.
- Java projection fields now consume validated `modelable.plan/v0` documents
  while preserving existing generated records.
- C# projection fields now consume validated `modelable.plan/v0` documents
- Plain Rust projection fields now consume validated `modelable.plan/v0` documents
  while preserving existing generated records.
- JSON Schema projection artifacts now consume validated `modelable.plan/v0`
  documents while preserving existing output.
- Markdown projection documentation now consumes validated `modelable.plan/v0`
  documents while preserving existing output and annotation rendering.
- dbt YAML projection fragments now consume validated `modelable.plan/v0`
  documents while preserving existing model emission.
- ODCS projection assets now consume validated `modelable.plan/v0`
  documents while preserving existing model and domain metadata emission.
- OpenMetadata projection assets now consume validated `modelable.plan/v0`
  documents while preserving existing model and domain metadata emission.
- `modelable.plan/v0` remains unstable: consumers validate each document and
  may reject older revisions when required neutral facts change.
- Added a validated TOML overlay boundary with canonical declaration/path
  selectors, deterministic inheritance, and equal-specificity conflict errors.
- Exposed deterministic `modelable.plan/v0` documents through the browser
  compiler protocol, with native/browser plan equivalence coverage.
- Added a parser-free OpenLineage plan consumer for validated
  `modelable.plan/v0` documents.
- Emitted `modelable.plan/v0` source and join relations now carry resolved
  declaration identity, kind, version, and field facts when resolution succeeds.
- Emitted `modelable.plan/v0` projection fields now include target-neutral
  resolved type and optionality facts where available.
- `modelable.plan/v0` plans now have a standalone loader, structural
  validator, and deterministic canonical JSON serialization boundary.
- Emitted projection plans are now explicitly tagged as the unstable
  `modelable.plan/v0` protocol.
- Graph export now uses the canonical declaration identity and semantic-path
  grammar for version and field references.
- `compile` can now consume a validated local registry snapshot with
  `--snapshot` for offline external-contract references.
- Compiler integrations can compose local source documents with a validated
  registry snapshot for offline external-contract resolution.

### Fixed

- Registry snapshot updates now reject a changed canonical contract for an
  existing logical identity instead of silently replacing its pinned content.

## [1.12.1] - 2026-08-26

### Added

### Changed

- OpenMetadata generation now uses deterministic domain, asset, and version
  ordering for equivalent source and offline snapshot workspaces.
- Offline snapshot objects now retain the domain metadata and declarations
  required for lossless target generation.

- Registry locks now record deterministic requested-to-resolved dependency
  requirements with exact signatures and content-addressed object hashes, and
  verification rejects incomplete or non-deterministic requirement graphs and
  conflicting content for one logical identity. Enum snapshot objects now
  retain the same source provenance as model and projection objects.

- `registry resolve` now goes through an explicit local source-adapter
  boundary; external or network-backed adapters remain opt-in and unavailable
  to ordinary compiler operations.

- `registry rebuild-index` can reconstruct the derived SQLite index from a
  valid durable snapshot without loading or refreshing source files.

- Local registry snapshot provenance now includes a source content hash, and
  `registry verify` reports drift when an available source changes.

- Capability and CLI documentation now distinguish implemented local registry
  snapshots from deferred external dependency resolution and federation.

### Fixed

- `registry status --format json` now exits nonzero when the local snapshot is
  invalid, matching its human-readable output.

- `vscode/package.json`'s `engines.vscode` was left at `^1.125.0` after a
  dependency-bot PR raised `@types/vscode` to `^1.134.0`, so `vsce package`
  rejected the mismatch and the 1.12.0 release build failed before
  publishing anything (no GitHub release or PyPI package went out for
  1.12.0). `engines.vscode` now matches `@types/vscode` at `^1.134.0`.

## [1.12.0] - 2026-08-26

### Added

- Model version evolution: a new version can be authored as a delta against
  an exact prior version (`entity Name @ N evolves @ base { add/remove/
  rename/replace ... }`) instead of a complete field list, for every model
  kind. A delta-authored version is expanded into a complete version before
  validation, compatibility, signatures, or codegen ever run, so it is
  indistinguishable from an equivalent hand-written full declaration at
  every downstream boundary — identical fields, identical signature,
  identical generated output at every implemented target (#468-#474,
  #481).
  - Renames declared via `evolves` are tracked with provenance, so
    compatibility diagnostics correctly report a single `renamed_field`
    fact instead of an unrelated `removed_field`/`added_field` pair, even
    when the rename shares a block with other operations (#469, #471).
  - Model-level `@wire` annotations and `access` blocks follow
    inherit-when-omitted, replace-when-present; Protobuf reservations
    remain version-local and are never inherited (#470).
- The canonical formatter (`modelable format`, and the browser
  playground's format-on-save) now round-trips `evolves` declarations
  correctly; previously it silently dropped them (#477).
- Editor language services (completion, go-to-definition, hover,
  find-all-references, and rename) now understand `evolves` blocks: syntax
  highlighting for `add`/`remove`/`rename`/`replace`/`evolves`, hover and
  go-to-definition on a base-version reference, completion inside
  `remove`/`rename`/`replace` that reflects the field set at that exact
  point in the operation sequence, and find-references/rename for field
  names referenced by those operations (#477-#480).
- A new non-blocking `ENUMSHAPE` diagnostic surfaces when two or more
  inline `enum(...)` field types share an identical member set anywhere in
  the workspace, listing every occurrence — discovery only, with no claim
  the fields represent the same concept (#484).
- `modelable extract-enum` converts a set of hand-selected, identically-shaped
  `enum(...)` field occurrences into references to a new shared `semantic`
  enum declaration, via comment-preserving surgical text edits and with
  every implemented codegen target validated before anything is written
  (#485).
- `modelable compact-version` and `modelable expand-version` convert a
  model version between full-form and `evolves`-delta authoring. Renames
  are only proposed when backed by an existing `@deprecated(replacedBy:
  ...)` annotation; a version whose field order can't be reproduced
  without reordering (and thereby changing generated field/column order)
  is rejected outright. Every implemented codegen target's output is
  required to be byte-identical between the original and the converted
  form before anything is written (#486).
- E11 enum-projection tooling completed: editor completion support,
  `pick`/`omit` member validation, a namespace-collision fix, VS Code/Monaco
  grammar parity, and cross-surface conformance coverage (#463-#467).
- CI now retries E2E (Playwright) tests up to twice and reports any test
  that needed a retry as a warning annotation, instead of either failing
  the build on a one-off flake or silently absorbing it (#482).

### Changed

### Fixed

- A field referencing a named `semantic` enum by exact version (`Name @
  version`) can now be compared to a string literal (`==`/`!=`) in a CEL
  expression, matching the behavior an inline `enum(...)` field already
  had (#490).

## [1.11.0] - 2026-08-23

### Added

- Go-to-definition, find-all-references, and rename now work for enum-backed
  `semantic` declarations and `enum projection` declarations, matching the
  support already in place for models and projections (#458, #459, #460).
- The compiler now warns (`POSTCARD` diagnostic) when a domain binds some of
  its models to the `postcard` adapter but leaves a sibling model with
  optional fields unbound, since that model silently keeps the JSON-shaped
  `skip_serializing_if` behavior that postcard cannot decode across
  presence/absence (#439).

### Changed

### Fixed

- Documented that a `postcard` adapter binding's `@ version` only selects
  which field shape resolves `fields:` mappings; the serialization
  suppression itself applies to every version of the bound model, and this
  behavior is now pinned by a regression test (#440).

## [1.10.1] - 2026-08-23

### Added

### Changed

### Fixed

- Rust package manifests no longer enable UUID v4 generation when emitted
  contracts only store and serialize UUID values, allowing generated packages
  to compile for `wasm32-unknown-unknown` without a browser randomness feature.

## [1.10.0] - 2026-08-22

### Added

- Enum contracts are now first-class registry citizens: semantic types and
  enum projections are written as immutable, content-addressed snapshot
  objects with their own canonical signatures; changing an enum's canonical
  content under the same logical version is reported as a changed diff entry,
  and exact enum references (including from semantic declarations) are recorded
  as dependency edges.
- Enum evolution is classified through the owning declaration: `modelable
  diff` reports an enum version bump as `enum_version_changed` with
  member-level detail from the referenced declaration — additions are
  compatible with an exhaustive-consumer note, removals break with the
  removed member named. Switching a field to a different nominal enum is
  `enum_reference_changed` and breaking even when member sets match.
  Anonymous `enum(...)` changes keep their conservative `enum_changed`
  classification. Declaration-level helpers also distinguish explicit pick
  growth from implicit omit growth on enum projections.
- Enum projections: derive a nominal subset from an enum-backed semantic
  declaration at an exact version via `enum projection Name @ 1 (additive)
  from Source @ 1 pick(a, b)` or `omit(...)`. Both forms normalize into the
  exact resulting member identities of the referenced source version; missing
  members, repeated selections, empty results, non-enum sources, unknown
  sources, and name collisions in the shared nominal enum namespace are
  rejected. Projections pinned to an older source version never grow when the
  source gains members.
- Exact versioned semantic-enum references: a field can reference an
  enum-backed `semantic` declaration at an exact version with same-domain
  (`status: OrderStatus @ 1`) or qualified (`status: orders.OrderStatus @ 1`)
  syntax. References validate against the resolved declaration — unknown,
  ambiguous, wrong-version, and non-enum targets are rejected with `ENUMREF`
  diagnostics; enum-backed semantic declarations reject duplicate and empty
  member sets. Anonymous `enum(...)` and unversioned semantic types remain
  source-compatible.
- Exact versioned semantic-enum references resolve exactly: a later declared
  version never re-resolves an earlier published consumer, and requesting a
  missing version is rejected with the known versions listed. Bare semantic
  enum references remain valid authoring syntax but now produce a
  non-blocking `ENUMREF` warning naming the resolved version.
- `modelable diff` documentation now lists the discriminated-union change
  kinds (`union_discriminator_changed`, `union_variant_added`,
  `union_variant_removed`, `union_variant_changed`), and the language
  reference documents how union versions are compatibility-classified.

### Changed

- The normalization boundary is now explicit: `parser.parse_text_to_ir` /
  `parse_file_to_ir` and `compiler.compile_text` / `compile_file` are
  documented as parsing-level APIs returning unresolved per-source
  declarations; canonical normalized contracts come only from
  `compiler.workspace.load_workspace_from_sources`. `modelable attach`
  now reads referenced model versions from the normalized workspace instead of
  re-parsing a single file.
- README's capabilities and playground sections reflect the currently shipped
  artifact targets (OpenAPI, Avro, event-sink) and playground features.
- The release process now reminds maintainers to update ROADMAP.md's "latest
  published release" baseline line, which the automated release flow does not
  touch.

### Fixed

- Generated Rust for a model bound with `adapter: postcard` (and projections
  sourced from it) no longer emits `#[serde(skip_serializing_if =
  "Option::is_none")]` on optional fields. Omittability has no encoding in
  non-self-describing binary formats, so skipping `None` fields silently
  corrupted the stream exactly when an option was absent; `#[serde(default)]`
  is retained and JSON output for unbound models is unchanged.
- Anonymous enum members that collapse to one generated identifier or wire
  value are now caught before emission: Rust and Avro report an `EMIT006`
  diagnostic naming the target, owner, and colliding canonical members;
  Protobuf rejects the collision with a precise error. `@wire(json.case /
  json.overrides)` mappings that map two members onto the same wire value are
  rejected by semantic validation.
- Anonymous `enum(...)` members are now validated centrally before any
  emitter runs: duplicate canonical members are rejected with a diagnostic
  naming the owning field and the conflicting member, recursively through
  arrays, maps, inline objects, and union variants. Empty member sets remain
  a parse error and are now also rejected at the IR level.
- `compile --target rust` no longer generates implicit `From` conversions
  between unrelated enums that merely share the same member set. Enum
  conversions are now generated only from explicit projection lineage (a
  direct mapping from a source model's field), so equal-shaped domain concepts
  can no longer be converted interchangeably. Cross-domain flat-mode lineage
  conversions also now emit valid `super::{domain}::` import paths.
- `compile --target avro` now resolves multi-field named-type references
  (value or entity, same-domain or cross-domain) to their own Avro record
  instead of degrading to a lossy `string`; unresolvable names keep their
  explicit `EMIT002` loss warning.
- `compile --target fhir-profile` now constrains composite direct fields onto
  supported base resources with their real base FHIR type from a per-resource
  element table (for example `Observation.code` → `CodeableConcept`,
  `Patient.address` → `Address`, `Encounter.reasonCode` → `CodeableConcept`)
  instead of the generic `BackboneElement` fallback, so such profiles pass the
  official HL7 FHIR validator. Elements whose real base type genuinely is
  `BackboneElement` are unchanged.
- ROADMAP.md no longer claims 1.9.4 is the latest published release (1.9.5
  shipped on 2026-08-19), and Slice D4 no longer lists union compatibility
  classification as pending work — it shipped in PR #386.

## [1.9.5] - 2026-08-19

### Added

- OpenAPI compilation now validates the complete generated document, including
  paths and operations, against the OpenAPI 3.1 specification.

- `modelable validate-compat --target openapi` now reports breaking changes to
  emitted API schemas, operations, path parameters, request bindings, and
  responses.

- Added deterministic Avro record export with logical types, optional unions,
  arrays, maps, enums, model identity metadata, and explicit loss warnings for
  unsupported shapes.

### Changed

- Reconciled compiler, architecture, and integration documentation with the
  authoritative capability manifest, including model lifecycle status,
  ClickHouse indexes, and Protobuf/gRPC descriptor and compatibility support.

### Fixed

- FHIR Extension StructureDefinitions now declare `Extension.url` as a `uri`,
  including nested object-extension URLs, and resolve named value types to
  valid `value[x]` datatypes so generated snapshots pass the HL7 validator.

- FHIR profile generation now emits extension-slicing elements before
  resource-specific fields (matching every base resource's own structural
  element order), assigns a real `type`/`base`/`definition` to every
  snapshot element (the base `Extension`/`Extension.value[x]` elements
  included), and no longer lets a repeating field's cardinality leak into
  its own `Extension.value[x]` (which is always 0..1 in base FHIR - the
  repetition belongs to the slice that references it). Previously,
  profiles with a composite direct field (e.g. `Patient.contact`) failed
  official HL7 validation with `BackboneElement`-narrowing, missing-type,
  missing-cardinality, and differential/snapshot ordering-mismatch errors.

- Python output now imports referenced value types from sibling modules,
  including same-domain model modules, so resolved annotations are usable.

- ClickHouse secondary indexes containing `DateTime64` columns now use
  `minmax` indexes, avoiding insert-time bloom filter failures.

- `@custom(...)` annotations now parse and round-trip through the canonical
  Modelable renderer.

- FHIR output now emits valid constrained Extension StructureDefinitions,
  including shared `pii` and `classification` extension artifacts.

- Avro defaults for decimal and other structured logical schemas no longer
  fail with an unhashable-schema error.

- OpenAPI imports now emit deterministic, location-specific loss warnings for
  dropped path, operation, root, and reusable component metadata.

- Concurrent compilations now serialize registry ID allocation and atomically
  replace the registry ID ledger, preventing lost allocations and partial lock
  files.

## [1.9.4] - 2026-08-18

### Added

- ClickHouse SQL generation now emits declared secondary indexes as inline
  `bloom_filter` data-skipping indexes on the generated `MergeTree` table,
  matching PostgreSQL's existing secondary-index support. A `unique: true`
  secondary index still emits the index but adds a diagnostic warning since
  ClickHouse `MergeTree` tables cannot enforce uniqueness.

### Changed

- Documented `modelable compile --target openapi` and `--target event-sink`
  in `docs/cli-reference.md` — both were shipped, `implemented` codegen
  targets missing from the CLI reference's `--target` option list, default
  output directory table, and (for `openapi`) any dedicated command section.

### Fixed

- Fixed generated OpenAPI references for `ref<>` fields, aligned Rust JSON
  field names with the canonical source spelling, preserved optional fields in
  TypeScript projections, and made PostgreSQL foreign keys honor bound table
  names.
- Fixed browser and Playground wheel builds failing after the Hatchling
  dependency update due to mismatched build constraints.
- Fixed the browser/Playground compiler silently dropping every emitter's
  generation warnings (type-loss, missing-metadata, and similar) — the
  `compile` request now carries each generated artifact's warnings through to
  the client instead of discarding `EmittedArtifact.warnings`, matching what
  the CLI already prints.
- Compatibility validation now flags changed compiled Protobuf and gRPC
  descriptor hashes for review instead of silently ignoring descriptor drift.

## [1.9.3] - 2026-08-17

### Added

### Changed

### Fixed

- The Go, Java, Python, and C# emitters no longer blanket-import every other
  domain's types into every generated file; cross-domain imports are now
  reference-scoped to only the domains a file actually references, so a pure
  value type compiles standalone.
- Cross-domain semantic-type references (e.g. `patient.PatientId`) are now
  emitted inline as their underlying primitive (UUID/string/Guid/etc.) instead
  of a bogus pascalized type name that never exists, across all four emitters.
- The Go emitter now emits a `go.mod` (module derived from the workspace name,
  e.g. `modelable/modelable_clinic`) so cross-domain imports resolve, and the
  shared `named_types` dict is no longer mutated in place across artifacts
  (which previously produced double-qualified names like
  `scheduling.scheduling.SchedulingTimeRangeV0`).

## [1.9.2] - 2026-08-16

### Added

### Changed

### Fixed

- Fixed cross-domain status-enum `From` impls in package-mode Rust emission
  importing via `super::{domain}::` (invalid for sibling top-level modules in
  the same crate) instead of `crate::{domain}::`.

## [1.9.1] - 2026-08-16

### Added

- Added discriminated-union compatibility findings for discriminator, variant,
  and variant-shape changes.

### Changed

### Fixed

- Fixed duplicate `#[serde(default)]` attributes in generated Rust value types.

## [1.9.0] - 2026-08-16

### Added

- Added discriminated union field types with JSON Schema and OpenAPI `oneOf`/`discriminator` output.

- Added first-class field value constraints for numeric bounds, string lengths,
  patterns, formats, array item counts, and uniqueness, with JSON Schema output.

- Added explicit offline registry snapshots with deterministic content-addressed
  objects and `modelable registry resolve`, `verify`, `status`, and `prune`.
- Added `modelable registry usage` for application-facing usage graphs and compact exact
  contract manifests.
- Added offline `modelable registry diff` and staged `registry update` commands
  with candidate validation and atomic lock replacement.
- Added `modelable impact` consequence reports with machine-readable actions
  and causal paths for model changes.
- Added `modelable config explain` and opt-in `modelable.toml` defaults for
  inherited auto-projections with provenance reporting.
- Added target-neutral `conversions` proof reports and non-executable
  `migration plan` facts for model evolution.
- Added offline `modelable doctor` diagnostics for workspace, configuration,
  snapshot, and capability integrity.
- Added a deterministic machine-readable artifact manifest to every compilation
  output, including input, snapshot, target, artifact, and loss metadata.

### Changed

- Propagated field constraints through generated and direct projection views so
  JSON Schema output preserves source validation semantics.
- Added reusable semantic enum types that resolve to enum-valued JSON Schema
  properties while retaining their domain-qualified identity in the IR.
- Added versioned semantic declarations with additive enum evolution checks and
  latest-version resolution for generated targets.

- Extended `modelable doctor` to verify the derived registry index and detect
  stale or tampered generated artifacts from their manifests.

### Fixed

- Fixed cross-domain generated-language imports, Rust projection enum
  conversions, Rust optional-field deserialization defaults, and JSON Schema /
  ODCS round-trip handling for referenced declarations.

## [1.8.0] - 2026-08-16

### Added

- The registry manifest now enumerates each model with its schema version,
  canonical content signature, and registry-backed key identity when one is
  allocated, so health and drift contracts can consume one generated artifact.
- `modelable compile --target event-sink` now emits a deterministic,
  adapter-neutral change-event envelope, payload schemas, operation coverage,
  and transactional outbox contract for event projections.
- Model fields now distinguish legacy presence (`field?`) from explicit
  nullability (`field: type?` and `field?: type?`), and JSON Schema/OpenAPI
  artifacts preserve both dimensions.
- OpenAPI imports now accept JSON and YAML documents, traverse all component
  schemas deterministically, preserve `x-modelable` metadata, and resolve
  versioned component references. Multi-schema imports require an explicit
  schema selection instead of silently importing the first entry.
- OpenAPI imports now report explicit warnings when unsupported unions,
  composition, nullability, or value constraints are dropped during import.
- OpenAPI imports now also report dropped operation, request/response, and
  security metadata instead of silently discarding API-level contract details.
- `modelable compile --target openapi` emits a deterministic OpenAPI 3.1
  document with `components.schemas` and explicit `paths`/operations
  from `request`/`reply`/`event` auto-projections and hand-authored
  projections. API declarations support versioned operations, key-based path
  parameters, JSON request bodies, and projection-backed responses.
- OpenAPI export now orders schemas and operations by stable contract identity,
  so equivalent workspaces produce reproducible artifact ordering.

### Changed

- OpenAPI API-version compatibility now reports operation additions/removals,
  renames, method/path and path-key changes, request-contract changes, and
  response status/projection changes from normalized Modelable IR.

### Fixed

- Fixed validation and compilation gaps across parser diagnostics, semantic-type
  resolution, CEL operand checks, versioned auto-projections, governance diffs,
  protobuf reservations, and TypeScript imports for semantic and projection
  fields.
- Fixed Rust compilation output for optional arrays whose elements are named
  types, preserving the generated type name and import.
- Generated PostgreSQL DDL now includes model keys, value-object `JSONB`
  columns, and foreign-key constraints for resolvable `ref<>` fields.
- Rust option fields now use symmetric serde defaults, and registry-id ledgers
  default beside the source workspace when invoked through the CLI.
- Added the `registry` target for a deterministic contract inventory containing
  schema versions, signatures, and allocated semantic registry IDs.
- Added canonical temporal defaults: Rust emits chrono-backed date/time types,
  PostgreSQL preserves ISO-8601 durations as text, and `rust.type`/
  `postgres.type` wire hints provide explicit overrides.
- Fixed C#, Java, Python, and Go emitters so named model references resolve to
  emitted versioned names and semantic-typed fields never reference undefined
  generated types.
- Fixed gRPC service package collisions, PostgreSQL secondary-index name
  collisions, and invalid nullable ClickHouse arrays.

## [1.7.0] - 2026-08-14

### Added

- Added a host-registered Playground plugin contract for deterministic custom
  artifact viewers, with API-version, identity, and file-extension validation.

### Changed

- Upgraded the documentation index and retrieval integration to Searchable
  2.0.1, the consolidated lexical-only Python package. The browser runtime now
  ships one `searchable` wheel instead of the retired split packages.

### Fixed

## [1.6.0] - 2026-08-10

### Added

### Changed

### Fixed

- Fixed `modelable compile` emitting Rust semantic types with `uuid(N)` or
  `json` underlying types without the required `// requires:` comment, so the
  multi-package code generator now includes the `uuid`/`serde_json`
  dependencies in the generated package's `Cargo.toml`.

## [1.5.1] - 2026-08-10

### Added

### Changed

### Fixed

- Fixed the one-click release workflow (added in 1.5.0) failing to complete
  a release end-to-end: `prepare_release.py` now also bumps
  `cli/browser/pyproject.toml` in lockstep with `cli/pyproject.toml` (the
  browser wheel build previously refused to proceed on a mismatch), the
  tag-release job configures a git identity before creating the annotated
  tag, and the tag push now authenticates with a dedicated `RELEASE_TAG_TOKEN`
  so `release.yml`'s publish trigger actually fires instead of silently
  never running under the default `GITHUB_TOKEN` (GitHub does not let
  workflow runs cascade from events triggered by that token).

## [1.5.0] - 2026-08-10

### Added

- Added multi-package code generation for the Rust emitter: a `package {}`
  block inside `workspace {}` maps domains to named output packages, and the
  Rust emitter auto-switches to a multi-crate layout
  (`out/{pkg}/src/{domain}/`, generated `Cargo.toml`, `lib.rs`, per-domain
  `mod.rs`) with correct cross-package import paths and cycle detection on
  inter-package dependencies. `modelable compile --package NAME` scopes
  generation to a single package. Single-crate output is unchanged when no
  packages are defined.
- Added a one-click manual release workflow (`Prepare release` GitHub Actions
  dispatch) that bumps the CLI/extension versions, moves the `Unreleased`
  changelog entries into a dated section, regenerates the CLI lockfile, and
  opens a `Release <version>` PR; a companion workflow tags the release once
  that PR merges, so the normal publish pipeline runs without hand-editing
  version files or the changelog.

### Changed

- Bumped the pinned `searchable-*` dependencies to their current releases:
  `searchable-analysis` to `0.2.3`, `searchable-binary` to `0.1.1` (new),
  `searchable-client` to `0.4.2`, and `searchable-indexer` to `0.2.3`. The
  CLI/LSP (`cli/uv.lock`) and the Playground browser wheel
  (`cli/browser/browser-lock.json`) were both updated, keeping the two
  lockfiles in sync.
- The language reference now documents that a projection `pick(...)`/`omit(...)`
  clause may be combined with additional body fields, and its `omit(...)`
  example no longer redeclares retained source fields.

### Fixed

- `@classification("level")` annotation selectors (in `pick(...)`, `omit(...)`,
  and `auto projections ... exclude [...]`) now match only fields carrying the
  exact requested classification level instead of any classification annotation,
  so e.g. `omit(@classification("secret"))` no longer drops fields classified
  `internal`/`confidential`/`restricted`/`open`.

## [1.4.0] - 2026-08-08

### Added

- Added `modelable.llm.provider`, `modelable.llm.model`, and
  `modelable.llm.baseUrl` settings to the VS Code extension so the `@modelable`
  chat participant's LLM can be picked from the extension Settings UI (provider
  and common model drop-downs) instead of environment variables only. Non-empty
  values are forwarded to the language server as
  `MODELABLE_LLM_PROVIDER`/`MODELABLE_LLM_MODEL`/`MODELABLE_LLM_BASE_URL`.
- Added `modelable models` to list models installed on a local Ollama server,
  resolving the base URL from `--base-url`, `MODELABLE_LLM_BASE_URL`, or
  `OLLAMA_HOST` the same way other provider-backed commands do.
- Added an Ollama provider option to the Playground assistant, alongside
  WebLLM, for users running a local Ollama server.
- Added a "Reload demo data" button to the Playground toolbar. Previously the
  built-in example workspace could only be restored by way of the recovery
  screen shown for corrupted local storage; the new button discards local
  changes and reloads it on demand, behind the same confirmation prompt used
  for other destructive workspace actions.

### Fixed

- Fixed automatic documentation routing failing to ground natural-language
  questions like "what does additive mean" in chat, causing the assistant to
  answer from the ordinary conversational path instead of the documentation
  index (the explicit `/docs` command already worked correctly). The
  deterministic intent classifier's automatic-routing signals now recognize
  definitional phrasing ("what is X", "what does X mean", "define X"), and
  "make" was added to the mutation-verb list so workspace-editing requests
  like "how do I make email optional" still route to the update planner
  instead of documentation retrieval. Also bumped `searchable-client` to
  `0.4.0` and `searchable-indexer` to `0.2.1`, which pull in a
  `searchable-analysis` fix for English stopword filtering — the underlying
  cause of the routed query still returning no relevant results.
- Fixed the VS Code extension and web Playground syntax highlighting dropping
  the `pick`/`omit` projection keywords (added with the Slice H1 feature) and
  the `replacedBy` keyword used inside `@deprecated`. The TextMate and Monarch
  keyword lists are now generated from the canonical `modelable.lark` grammar
  (`cli/scripts/render_editor_grammars.py`) so editor highlighting can no
  longer drift from the parser, and a drift test enforces that in CI.

## [1.3.0] - 2026-08-02

### Added

- Bundled a documentation search index directly into the CLI and LSP. Users no longer
  need to provide an explicit index path for documentation questions in `chat`
  or IDE contexts; the bundled index is used by default.
- Enabled automated service worker updates for the browser Playground. The
  application now detects and applies new versions in the background, ensuring
  users always run the latest release without manual refresh prompts.
- Added multi-language support to the browser Playground, enabling generation of
  TypeScript, SQL (Postgres/ClickHouse), Protobuf, Rust, Java, Go, C#, Markdown,
  and Python artifacts directly in the browser.
- Updated the default Playground example to a more complex three-file workspace
  (`customer.mdl`, `sales.mdl`, `billing.mdl`) demonstrating cross-file
  references and multi-domain organization.
- Added syntax highlighting for the `modelable` language in both the web Playground
  and the VS Code extension. The Monarch tokenizer (web) and TextMate grammar (vscode)
  now support all keywords, types, operators, and comments from the core grammar,
  enabling rich code display in the editor and AI previews.
- Added local conversational compilation to `modelable chat` and the native
  VS Code `@modelable` participant. Deterministic `/compile` and typed
  natural-language plans now stage the real compiler output without workspace
  writes, explain affected definitions and exact text/binary file evidence,
  require literal or native Apply authorization, reject stale or dirty
  destinations, promote the captured bytes with rollback, and write
  privacy-preserving compilation audit records. Direct `modelable compile`
  remains available for previews above the 2 MiB conversation limit.
- Added a static browser compiler proof at `/modelable/playground/`. The
  same-origin Pyodide worker uses the existing Modelable compiler to validate
  and format in-memory sources and generate JSON Schema through protocol v1,
  with native/browser conformance, performance, and asset-size budgets enforced
  by the browser validation gate.
- Added a durable multi-file workspace to the browser Playground. Users can
  create, import, rename, delete, select, and edit `.mdl` files; validate and
  generate JSON Schema from the complete workspace; restore the workspace
  automatically from IndexedDB; continue in memory when storage is
  unavailable; and explicitly export or reset invalid stored state. Source
  remains local, while compiler output is not persisted.
- Added visualization MVP to the browser Playground. The compiler exposes
  `workspace.graph` through the browser protocol with domain and entity
  visualization modes. ELK.js lays out the semantic graph in a dedicated web
  worker. React Flow renders positioned nodes with custom components carrying
  non-color-only kind indicators (D/E/V/F/P badges). The graph panel supports
  desktop collapse/expand with CSS resize, mobile tabbed Source/Graph
  switching, keyboard navigation, screen-reader labels, and
  `prefers-reduced-motion` support. Performance budgets enforce ≤ 200 ms
  median graph operations.
- Completed browser-native language services in the Playground.
  Protocol v2 synchronizes the complete workspace after a 300 ms edit debounce,
  publishes exact-revision live diagnostics without requiring Validate, and
  provides Monaco completion, hover, go-to-definition, find-all-references,
  and rename using current text plus the last parseable semantic snapshot.
  Stale provider results are discarded, hover Markdown is rendered as untrusted
  non-HTML content, rename validates identifiers and carries optimistic
  concurrency metadata, and all derived language results remain memory-only.
- Added safe conversational workspace management to `modelable chat`:
  grounded ownership, lineage, dependency, index, compatibility, and
  validation questions; complete entity and projection proposals through
  closed typed plans; compatibility-aware textual diffs with affected
  definitions; refinement and discard; and explicit fingerprint-protected
  application with rollback and workspace reload. Deterministic questions
  remain available offline, while mutation synthesis requires a configured
  provider.
- Added the native VS Code `@modelable` chat participant for grounded
  workspace questions and safe entity, projection, and contract management
  through the Python language-server service. It includes active-editor focus,
  saved-source enforcement, affected-definition anchors, exact virtual
  before/after diffs, apply/discard follow-ups, reset, bounded session cleanup,
  restart recovery, and privacy-safe lifecycle logging.
- Added source-level Protobuf field reservations and
  `validate-compat --target protobuf|grpc` compatibility validation.
- Added opt-in Protobuf and gRPC descriptor artifact generation via
  `compile --target protobuf|grpc --descriptor-set`.
- Protobuf and gRPC generation now preserve semantic types as stable
  declaring-domain wrapper messages and expose semantic refs, registry IDs,
  canonical Modelable signatures, and target-specific wire fingerprints in
  schema manifests.
- Added native Protobuf map emission for supported `map<K,V>` fields and
  clear failures for unsupported map shapes.
- Added declared primary/secondary index metadata to Protobuf schema manifests
  and gRPC service manifests.
- Generated Rust registry-backed semantic newtypes now expose their allocated
  ID as `REGISTRY_ID`. Generated Rust models and projections expose
  `SCHEMA_VERSION` and the canonical Modelable signature as a dependency-free
  `[u8; 32]` `SCHEMA_CONTENT_SIGNATURE`.

### Fixed

- Playground graph panel: the graph now renders. Layout ran ELK from inside a
  dedicated web worker, where `elk.bundled.js` cannot construct its in-thread
  worker, so the worker crashed on load and every mode sat on
  "Laying out graph…" forever. ELK is now driven from the panel and runs the
  layout in its own worker.
- Playground graph panel: the graph follows the source. It was fetched once
  after startup and never again, so it kept showing the model as it was when
  the page loaded. It is now refetched whenever the compiler finishes
  synchronizing a new workspace revision.
- Playground graph panel: the view now zooms to fit each new layout instead of
  fitting an empty canvas before the nodes arrive, and node handles sit on the
  sides the layout flows between rather than always top/bottom.
- Playground graph panel: failed graph requests and failed layouts now report
  the failure in the panel instead of leaving a silently blank canvas.
- Playground graph panel: graph nodes no longer claim `role="treeitem"`
  outside any tree, and edge labels no longer sit on a bare SVG path where
  they are not exposed. Node and edge names now go on the wrappers React Flow
  renders, which carry a valid role.
- Playground chat: a change request that the AI model gets wrong (e.g.
  referencing a model/version that doesn't exist) now gets two automatic
  corrective retries instead of one, and if it still fails, the chat shows
  a clear explanation instead of the raw internal error text.

## [1.2.1] - 2026-07-12

### Fixed

- Rust emitter: projection fields referencing a named, value, or semantic
  type now compile with the correct generated type name and a matching
  `use` import. Previously such fields kept the raw `.mdl` type name and no
  import was ever emitted, so any projection with a field of this shape
  failed to compile.
- Rust emitter: generated `use` statement order for named-type imports is
  now deterministic across processes. It previously depended on Python
  `set` iteration order (hash-randomization-dependent), so two clean builds
  of the same model could produce byte-different output.
- Rust emitter: `std::collections::HashMap` is only imported in generated
  files that actually use it, instead of unconditionally in every file,
  avoiding an `unused_imports` warning under `-D warnings`.
- Rust emitter: generated projection `From` impls now silence
  `clippy::useless_conversion` on their direct-mapped fields, which always
  call `.into()` even when the source and target field share a type.

## [1.2.0] - 2026-07-11

### Added

- `compile --domain <name>` (repeatable), a filter that scopes emitter
  output to the requested domain(s) instead of always emitting the whole
  workspace. Any in-scope model, projection, or field that references a
  dependency outside the requested domain set now fails compilation with
  a clear error naming the dangling reference, rather than silently
  degrading to a lossy fallback type (e.g. `uuid` -> `String`) with only
  an `EMIT002` warning.

### Fixed

- Rust emitter: all-caps enum values (e.g. `USD`) are now pascalized
  (`Usd`) instead of being left as `SCREAMING_CASE`, matching Rust enum
  naming conventions.
- C# emitter: all-caps tokens are now pascalized instead of being left
  as `SCREAMING_CASE`, matching C# naming conventions.

## [1.1.0] - 2026-07-10

### Added

- `index <Model> @ <version> { primary ...; secondary ... }`, a
  domain-level declaration parallel in shape to `auto projections`:
  `primary` must exactly match the model version's `@key` field(s), and
  each `secondary` block declares a `key` (required), `sort` (optional,
  with `asc`/`desc` direction), and `unique` (optional, default `false`).
  Validated at compile time (model/version existence, entity/aggregate-only,
  primary-matches-@key, secondary field references, duplicate names).
  Index changes between two published model versions are surfaced as an
  `index_changed` entry in that model's compatibility report — visible,
  not yet classified as breaking or additive. The Postgres SQL emitter
  generates `CREATE INDEX`/`CREATE UNIQUE INDEX` statements from
  `secondary` blocks. This is Scalable's feature-gaps request gap #7, the
  last of the seven concretely-scheduled gaps; see
  `docs/superpowers/specs/2026-07-07-modelable-feature-gaps-response-design.md`.
  ClickHouse index DDL and the protobuf/gRPC read-replica index model
  consuming this declaration directly are deferred.
- `docs/wire-format-contract.md`, pinning the Rust and Protobuf emitters'
  field-ordering, per-type encoding, and enum-discriminant rules, plus a
  golden-fixture regression suite (`cli/tests/fixtures/wire_golden/`,
  `cli/tests/test_wire_golden.py`) that fails CI on any byte-level drift
  in generated output. No emitter behavior changes — this is
  documentation and regression-test infrastructure only. Documents two
  previously-undocumented gaps found while writing it: `map<K,V>` has no
  Protobuf mapping (falls through to an opaque `bytes`), and Protobuf has
  no semantic-type reference resolution at all. This is Scalable's
  feature-gaps request gap #5, landing independently of the other five
  shipped gaps; see
  `docs/superpowers/specs/2026-07-07-modelable-feature-gaps-response-design.md`.
- `uuid(7)`, a UUIDv7 (timestamp-ordered) variant of the existing `uuid`
  primitive — `uuid` with no argument is unchanged and still defaults to
  v4. The transformer rejects any version argument other than `4`/`7` as
  a parse-time error. No emitter's underlying type mapping changes (every
  target still emits its existing `uuid` representation for both
  versions); JSON Schema gains an `x-modelable-uuid-version: 7` extension
  key and Markdown renders `uuid(7)` explicitly. This is Scalable's
  feature-gaps request gap #2, landing independently of the other four
  shipped gaps; see
  `docs/superpowers/specs/2026-07-07-modelable-feature-gaps-response-design.md`.
  SQL Postgres `DEFAULT uuidv7()` generation and prose-style
  descriptions in Markdown/LSP hover are deferred — neither has an
  existing mechanism to extend.
- `registry-ids.lock`, a git-tracked JSON ledger at the workspace root that
  `modelable compile` reads and updates: every `semantic ...
  { registry: true }` declaration gets a small, monotonically-increasing
  integer id, allocated in deterministic (domain, then declaration name)
  order and never reassigned or reused, even after the declaration is
  removed. Removing a declaration leaves an "orphaned" ledger entry that
  `compile` errors on by default; pass `--allow-orphaned-registry-ids` to
  keep it reserved instead. `registry.db` gained a `registry_ids` table,
  populated as a read-through cache of the lock file for ad hoc SQL
  queries — the lock file remains the source of truth. The Rust emitter
  surfaces the allocated id as a `/// registry id: N` doc comment on the
  generated newtype struct. This is the first slice of Modelable 1.4, part
  of Modelable's response to Scalable's feature-gaps request; see
  `docs/superpowers/specs/2026-07-07-modelable-feature-gaps-response-design.md`.
  Exposing the id in the protobuf schema manifest (blocked on protobuf
  gaining semantic-type support at all) and a `modelable inspect`
  id-lookup surface are deferred follow-ups.
- `semantic Name: Underlying`, a domain-level type-alias declaration whose
  underlying type is a primitive, `decimal(p,s)`, `binary(N)`, or another
  semantic type (chains are validated for cycles and dangling references, up
  to 32 levels deep). An optional `registry: true` marker is parsed and
  validated but not yet consumed by any emitter — it is a forward-compatible
  hook for Modelable 1.4's deterministic registry id allocation. Field
  declarations reference a semantic type by its bare name, resolved
  workspace-wide the same way model references already are. The Rust
  emitter generates a `#[serde(transparent)]` newtype struct with
  `From`/`Deref` impls for each declaration; all other emitters resolve a
  semantic type reference to its underlying type unchanged (extending
  semantic-type support to those targets is deferred follow-up work). This
  is the first slice of Modelable 1.3, part of Modelable's response to
  Scalable's feature-gaps request; see
  `docs/superpowers/specs/2026-07-07-modelable-feature-gaps-response-design.md`.
- `binary(N)`, a fixed-length variant of the existing variable-length
  `binary` primitive, bounded to `1..=4096` bytes, with a defined mapping
  in every currently implemented emitter (Rust and Go map to native
  fixed-size arrays; Java and C# map to `byte[]` with a warning noting the
  length isn't enforced by the type system; Python maps to bare `bytes`;
  TypeScript, SQL Postgres/ClickHouse, JSON Schema, and Protobuf all gained
  a mapping too). `binary` is unchanged. This is the second slice of
  Modelable's response to Scalable's feature-gaps request; see
  `docs/superpowers/specs/2026-07-07-modelable-feature-gaps-response-design.md`.
- Ten fixed-width integer primitives — `u8, u16, u32, u64, u128, i8, i16,
  i32, i64, i128` — as siblings to the existing `int`, with default-value
  range validation and a defined mapping in every currently implemented
  emitter (Rust, Go, Java, C#, Python, TypeScript, SQL Postgres/ClickHouse,
  JSON Schema, Protobuf, FHIR profile). `int` is unchanged. This is the
  first slice of Modelable's response to Scalable's feature-gaps request;
  see `docs/superpowers/specs/2026-07-07-modelable-feature-gaps-response-design.md`.
- Hosted documentation is published with MkDocs on GitHub Pages and linked from
  package metadata and GitHub releases (#108).
- `modelable sync --lineage marquez` posts generated OpenLineage events to a
  Marquez-compatible `/api/v1/lineage` endpoint, with `--dry-run` support for
  reviewing events before publishing (#105).
- Validate CI now has a path-gated OpenLineage live-smoke job that posts
  generated events to a Marquez Testcontainers stack (#105).

## [1.0.2] - 2026-06-28

### Fixed

- Rust emitter now emits enum-typed fields in `#[derive(clickhouse::Row)]`
  projection structs as `String`, and generates explicit `match` arms in the
  corresponding `From` impl converting each variant to its raw wire string.
  Fixes a clickhouse-rs 0.15 panic on `serialize_unit_variant` for String
  columns (#119).
- Rust emitter no longer emits `EMIT003` for `NamedType` fields whose types
  exist in the same workspace; it resolves them to `use super::...` imports
  and stable Rust type names instead. `EMIT003` still fires for genuinely
  unresolvable types (#120).
- TypeScript emitter now places auto-generated `import type` statements after
  the `@modelable` JSDoc meta block instead of before it (#123).
- Rust emitter now omits `#[serde(skip_serializing_if = "Option::is_none")]`
  from `#[derive(clickhouse::Row)]` projection structs; ClickHouse expects all
  columns present so nullable fields must serialize as NULL, not be absent
  (#124).
- Rust emitter now places bidirectional enum `From` impls only in projection
  (Row) files, not in domain model files, eliminating domain→storage coupling
  (#125).

## [1.0.1] - 2026-06-28

### Fixed

- Rust emitter now emits `#[serde(skip_serializing_if = "Option::is_none")]` on
  omittable (`?`) fields and bare `Option<T>` on nullable fields, correctly
  distinguishing the two semantics (#91).
- Grammar now accepts numeric-prefixed enum member names such as `3gpp`; the
  Rust emitter sanitises them to `_3gpp` with a `#[serde(rename)]` attribute
  (#95).
- TypeScript emitter now generates `import type` statements for `NamedType`
  field references that resolve within the same workspace (#118).
- Rust emitter now generates `impl From<A> for B` between enum types with
  identical variant sets across records in the same domain (#119).
- Rust emitter now emits an `EMIT003` warning when a field references a
  `NamedType` that cannot be resolved, matching TypeScript emitter behaviour
  (#120).

## [1.0.0] - 2026-06-28

### Added

- Rust emitter generates `pub enum` types with serde derives for enum fields
  instead of falling back to `String`. Each enum field produces a named nested
  type (e.g. `CatalogProductV1Status`) with `#[serde(rename)]` applied when
  the Rust member name differs from the wire value.
- TypeScript emitter resolves `ref<X>` to the stable interface name
  (e.g. `AddressAddressV1`) when the referenced model is in the same workspace,
  and emits a corresponding `import type` statement. Unresolvable cross-domain
  references fall back to `string`.
- TypeScript emitter wraps `array<enum(...)>` union types in parentheses:
  `('A' | 'B' | 'C')[]` instead of the previously invalid `'A' | 'B' | 'C'[]`.
- Rust emitter: optional `array<T>` fields now emit `pub field: Vec<T>` with
  `#[serde(default)]` instead of `Option<Vec<T>>`, matching standard Rust
  collection idioms.
- Rust emitter: `@wire(rust.type: "u64")` on an array field now applies to the
  element type inside `Vec<>`.
- Workspace loader deduplicates identical connector binding declarations across
  `.mdl` files. Conflicting definitions (same binding name, different adapter)
  produce a `SEM` diagnostic instead of silently dropping one definition.
- Docker-dependent tests gated behind `MODELABLE_DOCKER_TESTS=1` env var.
- 1.0 stable-surface definition added to `README.md` and `ROADMAP.md`.

### Changed

- `README.md` install instructions updated to the published PyPI package.
- Dropped public-alpha qualifier from repository documentation and policies.

### Stability

- Modelable 1.0 defines a stable surface. See [README § 1.0 stable
  surface](README.md#10-stable-surface) for what is supported and what is
  deferred.
- The `.mdl` language, CLI, and listed artifact formats are stable from 1.0.
  Breaking changes will be documented here and require a major version bump.

## [0.5.0] - 2026-06-14

### Added

- Apache-2.0 licensing and public contribution, conduct, and security policies.
- Public PyPI packaging metadata and trusted-publishing release automation.
- Verified GitHub release assets for the CLI and VS Code extension.
- A public-alpha quick start, roadmap, and maintainer release checklist.
- `modelable --version`.

### Changed

- Reworked documentation around user workflows and current capabilities.
- Removed completed internal implementation plans from the public release tree.

### Stability

- Modelable remains a public alpha. The `.mdl` language, CLI, and generated
  output may change before 1.0; breaking changes will be documented here.

[Unreleased]: https://github.com/ktjn/modelable/compare/v1.0.2...HEAD
[1.0.2]: https://github.com/ktjn/modelable/compare/v1.0.1...v1.0.2
[1.0.1]: https://github.com/ktjn/modelable/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/ktjn/modelable/compare/v0.5.0...v1.0.0
[0.5.0]: https://github.com/ktjn/modelable/compare/v0.4.0...v0.5.0
