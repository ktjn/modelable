# Modelable 3.0 language audit

Revision `3.0-draft.2` against 2.2.0 (`c5839beb`). The [grammar](../../../cli/src/modelable/grammar/modelable.lark), [transformer](../../../cli/src/modelable/parser/transformer.py) and [parsed types](../../../cli/src/modelable/parser/ir.py) describe the source baseline. The [design](modelable-3.0-design.md) records agreed direction. Additional breaks need requester review.

**Keep** preserves a semantic or structural capability. **Extract** moves representation data to mappings. **Separate** assigns a concern to an independent declaration or configuration. **Simplify** consolidates syntax. **Remove** retires syntax after migration. D1–D9 record requester decisions. G0 approval of the [implementation baseline](../plans/modelable-3.0-roadmap.md) remains pending.

## Semantic declarations

| 2.2 rules | Disposition | Scope |
|---|---|---|
| `start`, `statement`, `domain_decl`, `domain_name`, `domain_item`, `desc_attr` | Keep | Named domains and descriptions. Resolve contributions across files without file ordering. |
| `model_decl`, `model_kind`, `model_header`, `model_change`, `change_kind`, `model_body_item` | Keep | Entity, aggregate, event and value. Preserve versions and additive or breaking change intent. Split nested concerns below. |
| `model_evolution_decl`, `evolution_item`, `add_operation`, `remove_operation`, `rename_operation`, `replace_operation` | Keep | Exact base and field deltas. Migrate effective inherited wire and access metadata. Protobuf reservations remain version-local. |
| `field_decl`, `field_ident`, `optional_marker`, `nullable_marker`, `field_default` | Keep | Keyword-like field names, presence, nullability and data defaults. Test each independently. |
| `constraint_clause`, `constraint_item`, `constraint_value` | Keep | String, numeric and Boolean constraints. A target type must not silently narrow valid data. Keep `string constraint { format: "email" }` in the model. It describes the value domain independently of wire encoding. |
| `type_expr`, `primitive_type`, `decimal_type`, `fixed_binary_type` | Keep | String, bool, int, float, signed and unsigned 8–128-bit integers, decimal precision and scale, date, time, timestamp, duration, UUID with optional parameter, binary and fixed binary. D3 replaces the `json` value type with `document` recursively. Retain JSON as a representation. |
| `enum_type`, `enum_member`, `enum_ref_type`, `enum_projection_decl`, `pick_or_omit_clause` | Keep | Inline enums including digit-leading members, versioned references and derived subsets. |
| `array_type`, `map_type`, `object_type`, `union_type`, `union_variant`, `ref_type`, `dotted_ref` | Keep | Collections, nested fields, tagged alternatives and named references. Audit annotations recursively during migration. |
| `semantic_decl`, `semantic_header`, `semantic_change` | Keep | Named semantic types and evolution. Extract target overrides once per type. |
| `semantic_body`, `semantic_item`, `bool_literal` | Separate | Move the semantic type's registry flag to registry configuration. Retain Boolean literals. |
| `version_selector`, `version_spec` | Keep | Exact, hash-pinned, bounded and minimum versions. Verify legacy pins against original records and link to migrated identities (D5). For independent declarations, support all versions by omission, exact and range selectors (D7). |

## Derivation and annotations

| 2.2 rules | Disposition | Scope |
|---|---|---|
| `projection_decl`, `projection_body_item`, `proj_field`, `qualified_field` | Keep | Domain projections, direct and computed fields, consumer views and projection chains. Top-level projections parse but [validation](../../../cli/src/modelable/validation/deferred_syntax.py) blocks them with `SEM` (F-013). Preserve rejection. |
| `source_clause`, `join_clause`, `join_prefix`, `join_modifier`, `join_option`, `cardinality_attr`, `where_clause`, `group_clause`, `group_item` | Keep | Versioned sources and aliases, joins including left joins, cardinality, filters, grouping and aggregation. |
| `projection_source_block` | Simplify | Approved for 3.0. Automatically migrate valid blocks to inline `from`. The 2.2 transformer keeps only the first source when both forms appear. Reject duplicates before transformation in migration and compilation. |
| `selection_clause`, `pick_clause`, `omit_clause`, `selector`, `auto_projection_exclusion` | Keep | Qualified, named and annotation selectors. Preserve selected fields when an annotation moves. |
| `annotation` | Keep | Identity `@key`, sensitivity `@pii` and `@classification`, evolution `@deprecated` with replacement, temporal rules `@pitCutoff`, `@latestBefore`, `@latestOnly`. Add semantic single-field `@unique` and composite uniqueness independently of indexes (D3). |
| `owner_attr`, `contact_attr`, `@owner` | Separate | Domain stewardship, contact and field overrides belong to governance. |
| `@server` | Simplify | Replace with `@generated`. Preserve request exclusions. Generation mechanisms remain external (D4). |
| `@custom` | Remove | Convert lossless cases to typed facets. Block unclassified payloads with source locations (D4). |
| `auto_projections_decl`, `auto_projection_item`, `auto_projection_kind`, `auto_projection_option`, `exclude_option`, `on_option` | Simplify | Use independent `projections for` presets for request, reply and event. Preserve exclusions, sensitivity and triggers. Move `db` to storage mappings. Block ambiguous projection references (D4). |

## Representation, policy and workspace

| 2.2 rules | Disposition | Scope |
|---|---|---|
| `wire_option`, `wire_key`, `wire_value`, `wire_map`, `wire_map_item` | Extract | Preserve dotted keys, strings and maps from models, deltas, fields, projections and semantic types. Check [wire parsing](../../../cli/src/modelable/parser/wire.py) before translating each target. |
| `wire_annotation` | Remove | Retire inline `@wire` after migration. Diagnose unsupported placements or ambiguous conversions with source locations. |
| `reservation_block`, `reservation_item`, `reserved_numbers`, `reserved_names` | Extract | Move model, delta and projection Protobuf reservations to version-specific mappings. Check deleted names and number reuse. |
| `index_decl`, `index_item`, `primary_index`, `secondary_index`, `secondary_index_item`, `key_item`, `sort_item`, `sort_field`, `sort_dir`, `unique_item` | Extract | Physical key order, secondary indexes, sorting and storage uniqueness move to storage mappings. Never infer semantic uniqueness from an index (D3, D7). |
| `api_decl`, `api_operation`, `api_operation_item`, `method_clause`, `http_method`, `path_clause`, `request_clause`, `responses_block`, `response_decl` | Separate | Versioned HTTP contracts, operation names, GET/POST/PUT/PATCH/DELETE, paths, request references and status-specific responses. Permit named mapping selection (D7). |
| `access_block`, `access_item`, `entity_grant`, `property_grant`, `principal`, `permission_list`, `permission` | Separate | Entity and property grants to named or wildcard principals. Preserve read, project, subscribe, write, transfer, manage_access, derive and redact. |
| `generate_block`, `generate_target`, `target_name`, `db_dialect` | Separate | Convert target selection and paths to `[generate]` in `modelable.toml` (D7). The 2.x grammar lists OpenAPI, TypeScript, Avro, Protobuf, JSON Schema, AsyncAPI, docs and SQL for Postgres, MySQL, ClickHouse and SQLite. Diagnose unsupported targets and scope loss. |
| `binding_decl`, `binding_item`, `binding_adapter_attr`, `binding_model_attr`, `binding_table_attr` | Separate | Preserve the supported compile-time adapter, model version and table binding. |
| `workspace_decl`, `workspace_label`, `workspace_item`, `workspace_name_attr`, `workspace_description_attr` | Separate | Workspace label, name, description and configuration. |
| `package_block`, `package_item`, `package_include_attr`, `package_description_attr` | Separate | Package names, include lists and descriptions. Test selection after splitting files. |
| `import_domain_stmt`, `import_source`, `pinned_import` | Separate | Preserve external domain dependencies, registry origin and pins. Local file splits require no new imports. |

### Deferred syntax

The [2.x deferred forms](../../../ROADMAP.md#parsed-but-deferred-syntax) have no 3.0 runtime commitment. D4 requires conversion to flag any retired content without a safe translation and stop before writing.

| 2.2 rules | Disposition | Scope |
|---|---|---|
| `subscription_decl`, `subscription_decl_item`, `subscription_block`, `subscription_item`, `materialisation_block`, `materialisation_item` | Remove | Retire top-level and projection subscriptions, projection materialisation and associated expressions. |
| `registry_block`, `peers_block`, `consumer_decl`, `ignored_block_item` | Remove | Retire deferred registry and peers, consumer declarations and nested opaque blocks. Preserve supported external imports. |
| `binding_opaque_item`, `binding_opaque_value` | Remove | Reject unsupported adapter expressions and blocks explicitly. Preserve supported binding fields. |

### Lexical compatibility

Keep `IDENT`, `NUMERIC_IDENT`, `INT`, `ESCAPED_STRING`, `HASH`, `PRINCIPAL`, `CONSTRAINT_NUMBER`, `COMMENT` and `WS` behavior. Test `EXPRESSION`, `FIELD_EXPRESSION` and `ANNOTATION_EXPR` boundaries against new keywords and multiline input. Preserve `PEERS_CONTENT` for migration intake only. Check callers before cleaning up `VERSION_RANGE`, declared without a production reference in this grammar.

## Downstream impact

Paths below are relative to [the Python package](../../../cli/src/modelable/) unless marked otherwise. [Existing tests](../../../cli/tests/) are starting points for 3.0 verification.

| Surface | 2.2 dependency | Required regression checks |
|---|---|---|
| Workspace and projections | [Workspace normalization](../../../cli/src/modelable/compiler/workspace.py) lowers semantic JSON overrides via `_apply_semantic_json_wire`. Aliases and derived fields can carry target decisions. | Extend `test_semantic_json_wire.py`, `test_auto_projection.py` and `test_projection_fields.py` with collocated, split and reordered inputs. Compare effective overrides through chained projections, renamed fields and deltas. |
| Value constraints | [Semantic validation](../../../cli/src/modelable/validation/semantic.py#L749-L772) requires a string argument for `format`. [Schema generation](../../../cli/src/modelable/emitters/_schema_mapping.py#L192) copies this constraint separately from JSON wire hints. | Migrate a field carrying both a format constraint and a wire override. Verify that changing only the mapping preserves the model constraint, emitted schema format and semantic identity. Changing the constraint itself must affect semantic identity. |
| Registry identity | [Rendering](../../../cli/src/modelable/compiler/render.py) includes semantic and field annotations in signature inputs but omits model header annotations. Trace `registry/signature.py` through `registry/resolver.py`. | Compare 2.2 identities and pins before migration. In 3.0, editing only a mapping must preserve semantic identity at every declaration level. Check a real constraint change still registers. |
| Compatibility | `compat/diff.py` and `compat/targets.py` cover different change surfaces. | Extend `test_projection_compatibility.py`. Compare semantic and target reports independently for renamed wire fields, numeric encoding changes, reservations and logical removals. |
| Rendering and allocation | `emitters/_schema_mapping.py`, shapes, TypeScript, C#, Rust, Go, Python, SQL and dbt YAML consume `wire_targets`. Protobuf output also depends on `emitters/protobuf.py` and `registry/enum_numbers.py`. | Compare `test_golden_artifacts.py`, `test_wire_golden.py`, `test_registry_enum_numbers.py` and `test_emit_protobuf_enum_numbers.py` against migrated fixtures. Preserve assigned numbers and review any output drift. |
| Compilation and packaging | `overlays.py`, `operations/compilation.py`, `browser/api.py` and `artifact_manifest.py` span input assembly and output tracking. | Extend `test_artifact_manifest.py` and `test_package_manifest.py`. Compare native and browser results. Mapping edits must invalidate affected outputs. Moving a declaration may alter source provenance while leaving generated content identical. |
| Authoring | `lsp/completion.py`, [VS Code syntax](../../../vscode/syntaxes/modelable.tmLanguage.json), [Monaco](../../../web/src/language/monaco-providers.ts) and [browser workspaces](../../../web/src/workspace.ts) must agree on valid placements. | Extend `test_lsp_completion.py` and `test_lsp_completion_mirrors.py`. Check multi-file editing, saving, reopening, stale previews and generated edits. Embedded chat was removed in [2.0.0, F-023](../../../CHANGELOG.md). |

## Cross-cutting migration checks

- D1 — `as` assigns names and `using` selects representations. Apply target naming conventions independently of serialized names. Pin old names with explicit overrides where output would change. Detect collisions after acronym conversion and keyword escaping.
- D2 — translate TOML overlays to MDL mappings. Retire overlay keys, schemas and loaders outside migration. Preserve project configuration.
- D5 — both `emitters/protobuf.py` and `emitters/protobuf_plan.py` assign message numbers by position. Seed persistent assignments from verified history separately from enum allocations. Preserve retired numbers.
- D6 and D8 — verify combined and split migrations through [conversion and authoring checks](../plans/modelable-3.0-migration.md), including package locks and default naming provenance.
- D9 — document a located warning and a migration case for every retired or replaced construct in 2.3.0. Require `modelable migrate --prepare` for every existing workspace. Verify each known controlled consumer against local 3.0 builds before retirement and stable release.
