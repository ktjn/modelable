# Modelable Language Reference

> **Authority:** This document defines the current `.mdl` language. Governance
> annotations and CEL expression rules are included here so authors do not need
> to reconcile separate language specifications.

**Date:** 2026-05-14  
**Status:** Approved  
**Scope:** New `.mdl` IDL language — syntax, type system, projections, output targets, toolchain

---

## Context

Modelable needs a format for defining domain-owned canonical models, projections with explicit lineage, and output target declarations. Three options were evaluated:

- **Option A — Custom YAML DSL:** Full control, already partially specced, but verbose for complex projections and every emitter must be written from scratch.
- **Option B — Extend TypeSpec:** Gets OpenAPI/Protobuf emitters for free, but TypeSpec's API-centric model fights the projection/lineage/domain-ownership concepts that are Modelable's core.
- **Option C — Custom text IDL (chosen):** Purpose-built grammar for Modelable's concepts. More expressive than YAML for derivation logic, LLM-friendly due to explicit delimiters and consistent structure, enables a language server.

Primary authoring personas are application developers and data/platform engineers. The CLI (including LLM integration) is the primary interaction path — developers use `modelable generate` and `modelable transform` to create and evolve files, then review the output.

---

## 1. Syntax Style and File Structure

### 1.1 File extension

`.mdl`

### 1.2 Overall style

- Brace-delimited blocks — no significant whitespace, unambiguous for LLM generation
- `@decorator` annotations for governance metadata
- `@` to pin a version on a definition (`Customer @ 2`)
- `(additive)` / `(breaking)` inline after the version number
- `?` suffix for optional fields
- No trailing semicolons

```mdl
domain customer {
  owner: "customer-platform"
  description: "Customer identity and lifecycle data."

  entity Customer @ 2 (additive) {
    @key       customerId: uuid
               legalName:  string
    @pii       email?:     string
               status:     enum(active, blocked, deleted)
               createdAt:  timestamp
  }
}
```

### 1.3 File layout convention

One domain per file. The compiler merges across files within a workspace.

```
models/
  customer/
    Customer.mdl
    Address.mdl
  billing/
    Invoice.mdl
    projections/
      BillingCustomer.mdl
```

---

## 2. Fields and Type System

### 2.1 Built-in types

| Type | Notes |
|---|---|
| `string` | UTF-8 string |
| `int` | 64-bit integer |
| `u8`, `u16`, `u32`, `u64`, `u128` | Fixed-width unsigned integers |
| `i8`, `i16`, `i32`, `i64`, `i128` | Fixed-width signed integers |
| `float` | 64-bit float |
| `bool` | Boolean |
| `uuid` | UUID v4 |
| `uuid(7)` | UUIDv7 (timestamp-ordered); `uuid` with no argument is unchanged and still defaults to v4 |
| `timestamp` | UTC datetime with microsecond precision |
| `date` | Calendar date (no time) |
| `time` | Time of day (no date) |
| `duration` | ISO 8601 duration |
| `decimal(p,s)` | Arbitrary-precision decimal |
| `binary` | Raw bytes, variable length |
| `binary(N)` | Raw bytes, fixed length `N` (`1..=4096`) |
| `array<T>` | Ordered list |
| `map<K,V>` | Key-value map |
| `ref<Domain.Model>` | Cross-domain reference |
| `enum(a, b, c)` | Inline enumeration |
| `object { ... }` | Inline structured object; contains field declarations, exactly like a model body |
| `union<discriminator> { tag: T, ... }` | Discriminated union; each variant is selected by the discriminator property |

For example, a payment method can carry one of two object shapes while making
the selected shape explicit on `kind`:

```mdl
method: union<kind> {
  card: ref<payments.Card>,
  bank: ref<payments.Bank>
}
```

JSON Schema and OpenAPI emit this as `oneOf` branches with a discriminator
mapping. Variant branches are required to be object-shaped at the target
boundary so the discriminator property can be validated.

Union versions are compatibility-classified like any other field change:
changing a union's discriminator property (`union_discriminator_changed`),
adding a variant (`union_variant_added`), removing one
(`union_variant_removed`), or changing an existing variant's type
(`union_variant_changed`) each produce their own compatibility finding, so
version bumps can be validated against exactly which part of the union moved.
| `document` | Arbitrary JSON value, opaque to Modelable; maps to `serde_json::Value` (Rust), `unknown` (TypeScript), `{}` (JSON Schema) |
| ~~`json`~~ | The 2.x spelling of `document`, **removed in Modelable 3.0**. It still parses so a workspace that declares one is rejected with its source location; Modelable 3.1.x is the last release that could respell it with `modelable migrate --preview`/`--apply`, removed in 4.0 |

`document` and `json` declare the same value domain. Respelling one as the
other changes no generated artifact, canonical signature or compatibility
result, and `render_mdl` reproduces whichever keyword was written — which is
why `modelable migrate`, while it existed, could respell a workspace and
verify every target's bytes unchanged, with no tolerance of any kind.

An `object` type is an inline record of named fields:

```mdl
entity Invoice @ 1 (additive) {
  @key  invoiceId: uuid
        billingAddress: object {
          street:  string
          city:    string
          country: string
        }
}
```

Nested fields of an `object` are addressable from projections through CEL field selection (see [section 3](#3-projections-lineage-and-derivation)).

The type system is platform-neutral. Target emitters map each type to the closest equivalent in the output format (e.g., `uuid` → `string` format `uuid` in JSON Schema, `UUID` in Avro, `uuid` in Postgres DDL).

#### 2.1.1 `ref<>` version constraints

`ref<Domain.Model>` accepts the same `@ version_spec` forms as a projection `from`/`join` clause:

| Form | Example | Meaning |
|---|---|---|
| Exact | `ref<Domain.Model @ 2>` | Resolves to that published version only |
| Range | `ref<Domain.Model @ >=2 <3>` | Resolved to the highest published version satisfying the constraint; the range has no extra closing bracket |
| Min | `ref<Domain.Model @ >=2>` | Resolved to the highest published version at or above the floor |
| Pinned | `ref<Domain.Model @ 2#hash>` | Exact version, rejected unless it also matches the declared content hash; `hash` is a hexadecimal signature and may begin with a digit |

`ref<Domain.Model>` with no `@ version_spec` still parses. It resolves to the latest matching version, but produces a non-blocking `REF`-coded diagnostic recommending a version constraint be added. A `ref<>` whose target or version cannot be resolved at all is a `SEM` validation error.

A `ref<>`'s version constraint is independent of its target for compatibility purposes: changing the target model is a breaking change, but tightening, loosening, or removing the version constraint alone is not.

### 2.2 Field declaration syntax

```mdl
@annotation  fieldName:  Type
@annotation  optional?:  Type
@annotation  fieldName:  Type = default-expression
```

Fields may declare value constraints after their type:

```mdl
age: int constraint { min: 0, max: 150 }
code: string constraint { min_length: 2, pattern: "^[A-Z]+$" }
tags: array<string> constraint { min_items: 1, unique_items: true }
```

Supported constraints are `min`, `max`, `min_length`, `max_length`, `pattern`,
`format`, `min_items`, `max_items`, and `unique_items`. Constraints are part of
the canonical field shape and are emitted as JSON Schema keywords where the
target supports them. A target that does not support them still compiles the
declaration, reporting `EMIT008` for the dropped constraint rather than
refusing the model. Direct projections inherit constraints from their source
field; generated auto-projections preserve the same constraint metadata.

A field may carry a default value, written as `= EXPRESSION`. The expression
uses the same CEL subset as computed projection fields (see
[section 9](#9-cel-expression-rules)); it is validated when the model is
compiled.

### 2.3 Available annotations

| Annotation | Meaning |
|---|---|
| `@key` | Identity field (required for `entity` and `aggregate`) |
| `@pii` | Contains personally identifiable information |
| `@classification("level")` | Governance classification (open, internal, confidential, restricted, secret) |
| `@deprecated(replacedBy: "field")` | Field is deprecated |
| `@owner("team")` | Field-level ownership override |
| `@server` | Field is assigned by the server at write time (e.g. auto-generated IDs, timestamps). Excluded from `request` auto projections by default. |
| ~~`@wire(key: value, ...)`~~ | **Removed in Modelable 3.0.** Representation options move to an independent `mapping` declaration (`as`/`using`/`type`). The form still parses so a workspace that declares one is rejected with its source location; Modelable 3.1.x is the last release that could convert it with `modelable migrate --preview`/`--apply`, removed in 4.0. |
| `@pitCutoff(EXPRESSION)` | Point-in-time cutoff bound for the field, used by event-sourcing / time-travel resolution |
| `@latestBefore(EXPRESSION)` | Resolve the latest value at or before the given point in time |
| `@latestOnly` | Keep only the latest value; older values are not retained |

`@pitCutoff`, `@latestBefore`, and `@latestOnly` control how history is
resolved for mutable fields. A field's target-specific representation is
declared by a `mapping`, not by an annotation: `modelable migrate`, while it
existed, converted each retired `@wire` hint into the equivalent mapping
option, verified to leave every target's generated bytes unchanged.

### 2.3.1 Typed semantic facets are sidecar data

Arbitrary enterprise or governance facts are not `.mdl` annotations and do not
extend the grammar. Define them in an optional local `modelable.facets.json`
sidecar using a versioned namespaced identity, a finite local value schema, an
allowed semantic subject kind, and an explicit propagation mode. The sidecar
may target declarations, fields, projections, and projection fields; known
facets can flow through semantic lineage, while unavailable schemas preserve
their raw values without being interpreted. Target-specific representation
metadata belongs in a `mapping` declaration rather than in facets.

### 2.4 Model kinds

| Keyword | Rules |
|---|---|
| `entity` | Requires `@key`; has independent lifecycle |
| `aggregate` | Requires `@key`; owns a consistency boundary |
| `event` | No `@key` required; immutable fact |
| `value` | No `@key`; embedded in other models |

### 2.5 Versioning

Each version is a full independent declaration. The compiler diffs consecutive versions and enforces `changeKind`.

```mdl
entity Customer @ 1 (additive) {
  @key  customerId: uuid
        legalName:  string
        createdAt:  timestamp
}

entity Customer @ 2 (additive) {
  @key  customerId: uuid
        legalName:  string
  @pii  email?:     string
        status:     enum(active, blocked, deleted)
        createdAt:  timestamp
}
```

`(additive)` — only backward-compatible changes (new optional fields, deprecation marks, documentation). Existing projections remain valid.

`(breaking)` — at least one incompatible change (field removed, renamed, type changed, required field added). All projections referencing this model must be re-validated.

### 2.6 Protobuf reservations

Model and projection versions may reserve deleted Protobuf field numbers and
field names:

```mdl
reserved protobuf {
  numbers: [3, 7]
  names: ["legacy_status"]
}
```

Reservations are version-local. A field in the same version may not reuse a
reserved number, source field name, or generated Protobuf field name. The
Protobuf and gRPC targets use these reservations to render `reserved`
declarations and to validate target compatibility.

**This form is retired in 3.0 and warns**, the only retired form that still
does. Reservations belong in the Protobuf field-number ledger, where the same
evidence renders the same `reserved` statements and still blocks reintroducing a
reserved name. Modelable 3.1.x is the last release that could move a block
there with `modelable migrate --preview`/`--apply`, removed in 4.0, which
required the generated Protobuf and gRPC bytes to be identical across the move.

It warns rather than being rejected because one shape cannot move. Inline
evidence is version-scoped by where the block sits, while the ledger's is
declaration-wide, so a block on `Order @ 2` reserving a name that `Order @ 1`
still declares cannot be transferred without turning the earlier version's own
field into a reintroduction. The conversion refuses such a block by name and
leaves it in place; expressing it needs per-version unpaired evidence in the
ledger.

### 2.7 Model version evolution (`evolves`)

A new model version can be authored as a delta against an exact prior
version instead of a complete field list:

```mdl
entity Order @ 1 (additive) {
  @key orderId: uuid
  total: decimal(10, 2)
  legacyNote: string
}

entity Order @ 2 (breaking) evolves @ 1 {
  add note?: string
  remove legacyNote
  rename total -> amount
  replace amount: decimal(12, 2)
}
```

The compiler resolves `evolves @ N` against the model's existing version
history and expands it into a complete `ModelVersion` — a deep copy of
version `N`'s fields with the operations applied in order — before any
validation, compatibility check, or codegen ever runs. An add-only or mixed
delta form is indistinguishable from an equivalent hand-written complete
form at every one of those boundaries: identical normalized fields,
identical signatures, identical generated output.

**Base resolution.** `N` must be the *highest existing version of the same
model and model kind strictly below* the new version. Numeric gaps between
versions are fine — `@ 5 evolves @ 1` is valid as long as `1` is still the
highest version below `5` — but evolving from a version that has since been
superseded by a later one ("branching"), from a version of a different
model kind, or from a version that doesn't exist, is rejected with a
diagnostic naming the actual required base.

**Operations** apply sequentially against the current intermediate state,
not just the base, so a `rename` followed later by a `replace` of the same
field (as in the example above) works correctly within one block:

- `add field: type` — appends a new field. Rejects a name already present.
- `remove name` — deletes the complete field. Rejects an unknown name (this
  also covers removing the same field twice — the second `remove` sees no
  matching field).
- `rename old -> new` — keeps the field's position; only its name changes.
  Rejects an unknown source name or a target name already held by another
  field. Renaming a field to its own current name is a harmless no-op.
- `replace field: type` — keeps the field's position; the target is
  identified by the field name in the declaration itself, and its complete
  definition (type, constraints, defaults, annotations) is replaced.
  Rejects a name that matches no existing field.

**Provenance.** The expander records, for every field in an evolved version,
which operation last determined its identity — inherited unchanged from the
base, or last touched by `add`/`rename`/`replace` (with the prior name for a
rename). This is diagnostic/tooling metadata only and is not part of the
canonical signature.

**Model-level metadata** — the `access { ... }` block, and the retired
`@wire(...)` annotations before the model keyword, still parsed only so a
workspace that declares one is rejected with its source location — follow
the same rule as field operations: present on the `evolves` declaration, they completely replace
what the base had; omitted, they are inherited from the base unchanged.
Protobuf reservations are the one exception: they are version-local exactly
like a full-form declaration (§2.6) and are **never** inherited — an
`evolves` declaration that needs to reserve a removed field's number must
say so explicitly, the same as a full-form declaration would.

`index` declarations are not part of `evolves` and are always declared
independently at the domain level.

**Compatibility note:** compatibility classification (`(additive)` /
`(breaking)`) is derived from the *expanded* field list by comparing it
against the base, the same way it compares any two full-form versions.
A `rename` still requires `(breaking)` — the old field name genuinely stops
existing, which is source-breaking regardless of intent — but the
provenance recorded above lets the comparison identify *which* removed name
and added name are actually the same field renamed, rather than treating
them as two unrelated changes. This matters when a `rename` shares an
`evolves` block with an unrelated `remove`/`add`: without provenance, all
four field-name changes would be indistinguishable; with it, the rename is
reported as one `renamed_field` fact instead of contributing to a pile of
unrelated `removed_field`/`added_field` facts, and diagnostics name the
responsible operation (e.g. "`renamed_field total (declared via evolves
rename)`") rather than leaving the reader to guess.

**Adopting or reverting delta authoring on an existing history** (evolution
plan A2) is never required — a full-form and an `evolves`-form declaration
of the same version are indistinguishable at every downstream boundary (see
§3.10's "Normalized version" row), so switching between them is purely an
authoring-ergonomics choice. `modelable compact-version domain.Model@version`
(see [CLI Reference §5.26](cli-reference.md#526-compact-version-compact-a-version-into-an-evolves-delta))
proposes an `evolves` delta against the version's base for review, and
`modelable expand-version domain.Model@version` (see [CLI Reference
§5.27](cli-reference.md#527-expand-version-expand-an-evolves-declared-version-to-full-form))
renders an `evolves`-form version back out as a complete declaration.
Both verify every implemented codegen target's output is byte-identical
before writing anything, and both refuse to touch a version whose field
block contains any comment, rather than risk discarding it silently.
`compact-version` only ever proposes a rename when the removed field
carries `@deprecated(replacedBy: "...")` naming the added field — the same
evidence the compatibility comparison above already recognizes — and
refuses to compact a version whose fields were reordered relative to its
base, since `add` can only ever append (never insert), so reproducing a
reordered field list would mean silently changing generated field/column
order in every codegen target.

---

## 3. Projections, Lineage, and Derivation

### 3.1 Lineage operators

| Syntax | Meaning |
|---|---|
| `target <- source.field` | Direct mapping — lineage is unambiguous |
| `target = expression` | Computed field — compiler extracts referenced source fields from the CEL expression |

Every field in a projection carries an explicit back-reference to its origin. No field can exist in a projection without a `<-` or `=`.

### 3.2 Simple projection (subset)

```mdl
domain billing {

  projection BillingCustomer @ 1
    from customer.Customer @ 2 as c
  {
    billingCustomerId <- c.customerId
    name             <- c.legalName
    @pii invoiceEmail <- c.email
    isBillable        = c.status == "active"
  }
}
```

### 3.3 Multi-source join

```mdl
projection OrderWithCustomer @ 1
  from orders.Order @ 3 as o
  join customer.Customer @ 2 as c on o.customerId == c.customerId
{
  orderId      <- o.orderId
  customerName <- c.legalName
  @pii email   <- c.email
  total        <- o.totalAmount
  isHighValue   = o.totalAmount > 1000.00
}
```

A join is written `join <Model> @ <version> as <alias> on <CEL predicate>`. The
predicate must be a boolean CEL expression (see [section 9](#9-cel-expression-rules)).

Optional join options:

- `left` — `left join` keeps all rows from the primary source even when there is
  no matching join row. Join fields from a `left` source become optional.
- `cardinality: one | many` — declares whether the join is guaranteed to produce
  at most one match (`one`) or may produce many (`many`). The declared value is
  used for target type-shaping and validation.
- annotations — any field annotation may be attached to a join prefix to mark
  the join itself (for example `@pii` on a join that introduces sensitive data).

```mdl
projection OrderWithOptionalCustomer @ 1
  from orders.Order @ 3 as o
  left join customer.Customer @ 2 as c on o.customerId == c.customerId
{
  orderId      <- o.orderId
  customerName <- c.legalName
}
```

A `where` clause filters the primary source before grouping and projection:

```mdl
projection ActiveOrders @ 1
  from orders.Order @ 3 as o
  where o.status == "open"
{
  orderId <- o.orderId
}
```

The `where` predicate is a CEL expression over the primary source alias only.

### 3.4 Aggregation

```mdl
projection CustomerOrderStats @ 1
  from orders.Order @ 3 as o
  group by o.customerId
{
  customerId  <- o.customerId
  orderCount   = count(o.orderId)
  totalSpent   = sum(o.totalAmount)
  lastOrderAt  = max(o.createdAt)
}
```

Aggregation functions (`count`, `sum`, `min`, `max`, `avg`) are a closed set — not arbitrary expressions — so lineage remains fully traceable.

### 3.5 Version ranges

```mdl
projection BillingCustomer @ 1
  from customer.Customer @ >=2 <3 as c
{
  customerId <- c.customerId
}
```

Resolved to the highest published version satisfying the constraint at compile time. If that version carries `changeKind: breaking`, the compiler raises an error until the projection is updated.

### 3.5.1 Field selection: `pick` and `omit`

Instead of listing every field in the projection body, a projection may select
its field set with a `pick(...)` or `omit(...)` clause written after the
`from`/`join` source block:

- `pick(alias.field, ...)` — the projection body then only contains the listed
  source fields, mapped under their own names (a `pick` requires no body).
- `omit(alias.field, ...)` — the projection body contains every source field
  except the ones listed.

```mdl
projection BillingContact @ 1
  from customer.Customer @ 2 as c
  pick(c.customerId, c.legalName, c.email)
{
}
```

```mdl
projection CustomerWithoutSecrets @ 1
  from customer.Customer @ 2 as c
  omit(c.password, c.apiKey)
{
  displayName = c.legalName
}
```

A `pick`/`omit` clause may reference model fields (`alias.field`) or annotation
filters (`@pii`, `@classification("level")`). A selection clause may also be
combined with a projection body that declares additional fields — either
computed (`name = expr`) or explicit direct mappings (`name <- alias.field`) —
as long as a body field does not reuse an output name generated by the
selection clause. Redeclaring a name that `pick`/`omit` already produces is a
compile error. `pick` and `omit` remain mutually exclusive, and `pick()` is
invalid. The clauses are also available inside
[`auto projections`](#37-auto-projections) via `exclude [...]`.

### 3.6 Lineage record (compiler output per field)

| Field | Kind | Source fields |
|---|---|---|
| `billingCustomerId` | direct | `customer.Customer@2.customerId` |
| `invoiceEmail` | direct | `customer.Customer@2.email` |
| `isBillable` | computed | `customer.Customer@2.status` |
| `totalSpent` | aggregation | `orders.Order@3.totalAmount` |

---

### 3.7 Auto Projections

Auto projections generate four standard derived models from a single `entity` or `aggregate` definition. They eliminate the need to hand-author repetitive projection boilerplate for the most common use cases: a persistence contract, an API write model, an API read model, and a change event.

#### Kinds

| Kind | Generated name | Purpose | Excludes by default |
|---|---|---|---|
| `db` | `{Entity}Db` | Persistence contract; used for SQL DDL generation | Nothing |
| `request` | `{Entity}Request` | Write model for API create/update | Fields annotated `@server` |
| `reply` | `{Entity}Reply` | Read model for API responses | Nothing |
| `event` | `{Entity}Event` | Change event emitted on entity state transitions | Nothing |

#### Syntax

```mdl
domain customer {
  entity Customer @ 1 (additive) {
    @key       customerId:   uuid
               legalName:    string
    @pii       email:        string
               phoneNumber?: string
               status:       enum(active, suspended, deleted)
    @server    createdAt:    timestamp
    @server    updatedAt?:   timestamp
  }

  auto projections Customer @ 1 {
    db
    request
    reply
    event
  }
}
```

The compiler expands this into four fully explicit projections, each carrying complete field-level lineage. The expansion is included in the plan document and is inspectable with `modelable inspect Customer@1 --auto`.

#### Compiler expansion

The example above expands to the following four projections:

```mdl
// CustomerDb — full entity, for persistence layer
projection CustomerDb @ 1
  from customer.Customer @ 1 as c
{
  customerId   <- c.customerId
  legalName    <- c.legalName
  email        <- c.email
  phoneNumber  <- c.phoneNumber
  status       <- c.status
  createdAt    <- c.createdAt
  updatedAt    <- c.updatedAt
}

// CustomerRequest — write model, @server fields excluded
projection CustomerRequest @ 1
  from customer.Customer @ 1 as c
{
  legalName    <- c.legalName
  email        <- c.email
  phoneNumber  <- c.phoneNumber
  status       <- c.status
}

// CustomerReply — read model, all fields
projection CustomerReply @ 1
  from customer.Customer @ 1 as c
{
  customerId   <- c.customerId
  legalName    <- c.legalName
  email        <- c.email
  phoneNumber  <- c.phoneNumber
  status       <- c.status
  createdAt    <- c.createdAt
  updatedAt    <- c.updatedAt
}

// CustomerEvent — change-event projection, all fields
projection CustomerEvent @ 1
  from customer.Customer @ 1 as c
{
  customerId   <- c.customerId
  legalName    <- c.legalName
  email        <- c.email
  phoneNumber  <- c.phoneNumber
  status       <- c.status
  createdAt    <- c.createdAt
  updatedAt    <- c.updatedAt
}
```

The event projection maps to the standard change event envelope defined in the system spec (section 6.1). The `on` list is an option of the `auto projections` declaration, not of the expanded projection: it controls which operations emit events. When omitted, all operations (`created`, `updated`, `deleted`) are included.

#### Customisation

Individual kinds can be customised with inline options. Unspecified kinds use their defaults.

```mdl
auto projections Customer @ 1 {
  db

  // Exclude a specific field from the write model
  request exclude [status]

  // Exclude all PII from API responses
  reply   exclude [@pii]

  // Emit events only on creation and deletion
  event   on [created, deleted]
}
```

**`exclude` accepts:**
- A list of field names: `exclude [fieldName, ...]`
- An annotation filter: `exclude [@pii]`, `exclude [@classification("secret")]`
- A combination: `exclude [internalScore, @pii]`

**`on` accepts:** any subset of `[created, updated, deleted]`.

#### Versioning

Each `auto projections` block is bound to one entity version. When the entity is updated to a new version, add a new `auto projections` block for that version.

```mdl
entity Customer @ 2 (additive) {
  @key       customerId:   uuid
             legalName:    string
  @pii       email:        string
             tier:         enum(standard, premium)   // new field
  @server    createdAt:    timestamp
}

auto projections Customer @ 2 {
  db
  request
  reply
  event
}
```

The compiler generates `CustomerDb @ 2`, `CustomerRequest @ 2`, `CustomerReply @ 2`, and `CustomerEvent @ 2` — each a distinct immutable projection version, separately tracked in lineage records.

#### Auto-projection constraints

- `auto projections` may only target `entity` or `aggregate` models.
- The generated names (`CustomerDb`, `CustomerRequest`, `CustomerReply`, `CustomerEvent`) are reserved for the entity in that domain. Defining an explicit projection with one of those names for the same entity version is a compile error.
- All auto-generated projections follow the same immutability rules as hand-authored projections.
- Auto projections do not support joins, aggregations, or computed fields. Use explicit projections for those cases.

---

### 3.8 Semantic Types

A `semantic` declaration gives a domain-meaningful name to a primitive, `decimal(p,s)`, `binary(N)`, enum, or another semantic type. It does not introduce a new representation — the underlying type is unchanged for parsing, validation, and (where an emitter doesn't yet support semantic types) serialization. Its purpose is to let field declarations reference `ModuleId` instead of `string`, everywhere the same domain concept is used. Enum declarations may be versioned with the same `@ version (additive|breaking)` header used by models.

#### Semantic-type syntax

```mdl
domain catalog {
  semantic ModuleId: string
  semantic ProductStatus: enum(active, blocked)
  semantic ProductStatus @ 2 (additive): enum(active, blocked, archived)

  semantic ProductSku: string {
    registry: true
  }
}
```

`registry: true` marks the type for deterministic registry ID allocation.
`modelable compile` allocates a small, monotonically increasing integer id for
every `registry: true` declaration and persists it in a git-tracked
`registry-ids.lock` ledger at the workspace root — ids are never reassigned or
reused, even if a declaration is later removed. See the
[CLI Reference](cli-reference.md) `compile` section for the allocation
mechanics and flags. Rust exposes the allocated ID in generated doc comments
and `REGISTRY_ID`; Protobuf and gRPC expose it in schema-manifest
`semantic_types` entries.

#### Referencing a semantic type

Semantic types are referenced by name. A bare name resolves against the current domain's own declarations first; if the current domain has no matching declaration, resolution falls back to a workspace-wide search, but only succeeds if exactly one domain declares that name. If more than one domain declares a semantic type with the same name, a bare reference is ambiguous and is a compile error. Use a domain-qualified reference (`orders.Id`) — the same dotted syntax `ref<Domain.Model>` already uses — to name a specific domain's declaration explicitly. When a domain contains multiple versions of a semantic type, references and generated targets use the highest version.

```mdl
domain catalog {
  semantic ModuleId: string

  entity Module @ 1 {
    @key   moduleId: ModuleId
           name:     string
  }
}
```

#### Chaining

A semantic type's underlying type may itself be another semantic type, forming a chain:

```mdl
semantic RawSku:     string
semantic ProductSku: RawSku
```

Chains must be acyclic and are limited to 32 levels. Referencing an undeclared semantic type, or a self-referential/mutually-referential chain, is a compile error.

#### Semantic-type constraints

- The underlying type must be a primitive, `decimal(p,s)`, `binary(N)`, enum, or another semantic type — not an `array`, `map`, `object`, or model reference.
- Versioned semantic declarations for one name must have strictly increasing versions. An additive enum version may add values but may not remove one; removing a value requires `(breaking)`. Additive versions may not change a non-enum underlying type.
- A semantic type's name must not collide with a model name in its domain.
- A semantic type over `int` or a temporal primitive (`timestamp`, `date`, `time`, `duration`) may be given a native Rust type for the generated newtype, so every field that uses the semantic type picks it up once. A semantic type over `int`, `i64`, `u64`, `i128` or `u128` may likewise be given the `number` JSON representation, which every target honours through the field that uses the type. In Modelable 3.0 both are declared by an independent `mapping`, on the target block itself — a `semantic` declaration has no fields of its own:

  ```mdl
  semantic When: timestamp

  mapping Native for When @ 0 {
    rust {
      type "jiff::Timestamp"
    }
  }
  ```

  An unversioned `semantic` declaration is version `0`, which is what the mapping's `for ... @ N` names. `rust` and `json` are the only target blocks a semantic declaration's mapping may carry, and only the declaration-scope `type` (rust) and `using` (json) options mean anything there. A mapped Rust type is accepted only on an unsized int or temporal underlying type and must pass the same safety check the field-level override does.

  The 2.x spelling of both options was an annotation before the `semantic` keyword, which is removed in 3.0. It still parses so a workspace that declares one is rejected with its source location; Modelable 3.1.x is the last release that could read and convert it with `modelable migrate`, removed in 4.0:

  ```
  @wire(rust.type: "jiff::Timestamp") semantic When: timestamp
  @wire(json: "number")               semantic Big: int
  ```

  To switch every temporal primitive to another Rust crate, set `temporal` on the `rust` target in `modelable.toml` instead (see the [wire-format contract](wire-format-contract.md#choosing-the-rust-temporal-crate)).

#### Semantic-type emitter support (this slice)

The Rust emitter generates a newtype wrapper for each `semantic` declaration,
while the Protobuf and gRPC targets generate nominal declaring-domain wrapper
messages (see the [Compiler Reference](compiler-reference.md)). Other targets
(TypeScript, SQL, JSON Schema, Avro, FHIR, GraphQL, dbt, OpenLineage,
OpenMetadata, ODCS, markdown, Go, Java, C#, Python) continue to resolve a
semantic type reference structurally. Extending nominal semantic-type support
to those targets is deferred to follow-up slices.

### 3.8.1 Enum projections

An `enum projection` declares a nominal, versioned, exact subset of an
enum-backed `semantic` declaration's members — the enum equivalent of a
record `projection`'s `pick`/`omit` field selection (§3.5.1), but deriving
from a semantic enum's *members* rather than a model's *fields*:

```mdl
semantic OrderStatus @ 1 (additive): enum(draft, submitted, approved, rejected, cancelled, deleted)

enum projection PublicOrderStatus @ 1 (additive)
  from OrderStatus @ 1
  pick(submitted, approved, rejected, cancelled)

enum projection HiddenDrafts @ 1 (additive)
  from OrderStatus @ 1
  omit(draft, deleted)
```

- **`pick(...)`** — the projection's member set is exactly the listed
  members, normalized to the source's exact member identities.
- **`omit(...)`** — the projection's member set is the source's complement:
  every source member *not* listed.
- The source is resolved against an **exact** version (`from OrderStatus @
  1`, never a range); the projection's member set is fixed at that source
  version and does not grow if a later source version adds members —
  re-basing onto a newer source version requires a new projection version
  that names it explicitly.
- Listing an unknown member, listing the same member more than once, or an
  `omit` that would leave zero members, are all compile errors.
- An enum projection's name shares the same nominal namespace as models,
  record projections, and semantic types within its domain — declaring one
  with a name already used by any of those is a compile error.

**Nominal identity.** An enum projection is a distinct contract entity from
its source, and from any other enum projection, even when their exact member
sets coincide — two projections that both happen to select `{submitted,
approved}` from the same source are still two separate declarations with
independent compatibility history, exactly as two equal-shaped `semantic`
enums are never treated as the same type (see §3.10).

**Conversion direction.** A projection's members are always a subset of its
source's, so converting a projection value *to* its source is always total
(cannot fail). Converting a source value *to* the projection is a checked,
possibly-failing conversion — unless the projection happens to cover every
source member, in which case it is total too. The Rust emitter reflects this
exactly: `impl From<Projection> for Source` always, and either `impl
TryFrom<Source> for Projection` (partial) or `impl From<Source> for
Projection` (total, full coverage) depending on which case applies.

**Compatibility.** Enum projection changes are visible in compatibility
reports as their own finding kinds — `enum_projection_source_changed`
(pointing at a different source declaration or version),
`enum_projection_member_added`/`enum_projection_member_removed` (a
`pick`/`omit` clause edit), and `enum_projection_implicit_member_added` (an
`omit` projection picking up a member the source gained since the
projection's last version, without the projection's own clause changing) —
distinct from the source semantic enum's own
`enum_member_added`/`enum_member_removed` findings.

#### Enum-projection emitter support (this slice)

The Rust emitter generates the `From`/`TryFrom` conversions described above.
No other target currently emits a dedicated artifact for an enum projection
declaration — this is a genuine, currently-permanent structural loss for
those targets, not a deferred gap pending more emitter work, since most
target ecosystems (JSON Schema, TypeScript, SQL, Protobuf, Avro, and so on)
have no native concept of "a checked subset of another enum" to encode into.
The projection's normalized member set, source reference, and compatibility
history remain fully tracked in the registry snapshot and compatibility
reports regardless of target support.

---

### 3.9 Index Declarations

An `index` declaration is bound to one model version, parallel in shape to `auto projections`. It declares the model's primary key column order and any secondary indexes.

```mdl
entity Order @ 3 (additive) {
  @key       orderId:    uuid
             customerId: uuid
             status:     enum(pending, shipped, delivered)
             createdAt:  timestamp
}

index Order @ 3 {
  primary orderId

  secondary byCustomer {
    key:    [customerId]
    sort:   [createdAt desc]
    unique: false
  }

  secondary byStatus {
    key: [status, createdAt]
  }
}
```

#### `primary`

`primary` must name exactly the model version's ordered `@key` fields — no more, no fewer, and in the same order. The declaration is still required explicitly, rather than inferred from `@key`, so that storage column order remains visible and validated.

#### `secondary`

Each `secondary` block names a lookup index:

- **`key`** — required. The equality-lookup column(s), in order.
- **`sort`** — optional, defaults to none. Additional column(s) appended after `key`, with an optional `asc`/`desc` direction (`asc` is the default and rarely written explicitly).
- **`unique`** — optional, defaults to `false`.

`key` and `sort` field names reference fields on the indexed *model* — not a projection. Both `primary` and every `secondary`'s `key`/`sort` list are validated against the model version's own fields at compile time.

#### Index constraints

- `index` may only target `entity` or `aggregate` models (the only kinds that carry `@key`).
- One `index` declaration per model version — declaring it twice for the same `(model, version)` is a compile error.
- Secondary index names must be unique within one `index` block.

#### Compatibility visibility

Changing an `index` declaration between two published model versions (adding, removing, or altering `primary` or a `secondary` block) is surfaced as an `index_changed` entry in that model's compatibility report (`registry.db`'s `compatibility_reports` table) — visible, but not yet classified as breaking or additive; no compiler guard prevents publishing an index change today.

#### Emitter support

The Postgres SQL emitter consumes `index` declarations, generating `CREATE INDEX`/`CREATE UNIQUE INDEX` statements for each `secondary` block (see [Compiler Reference](compiler-reference.md)). The ClickHouse SQL emitter renders each `secondary` block as an inline `INDEX ... TYPE bloom_filter GRANULARITY 1` data-skipping index on the generated `MergeTree` table; a `unique: true` block still emits the index but adds a diagnostic warning, since ClickHouse cannot enforce uniqueness. The Protobuf target records declared indexes in schema manifests, and the gRPC target records `read_indexes` in service manifests. `modelable validate-compat --target grpc` reports read-index changes as `requires_read_rebuild`.

---

### 3.10 Terminology: enum, model version, and projection variants

Several similarly-named constructs exist for related but distinct purposes.
None of the pairs below are interchangeable, and shape equality never
implies identity between them:

| Term | Declared as | Identity |
|---|---|---|
| **Anonymous enum** | `enum(a, b, c)` written inline as a field's type (§2.1) | No name of its own. Two fields independently declared `enum(active, blocked)` are unrelated — there is nothing to compare for "sameness" beyond the field's own type-compatibility rules. |
| **Semantic enum** | `semantic Name @ v (kind): enum(...)` (§3.8) | Named and versioned. Two semantic enums with identical member sets (e.g. `Grade` and `Rank`, both `enum(gold, silver, bronze)`) are still two distinct types — shape alone never implies identity. |
| **Enum projection** | `enum projection Name @ v from Source @ v pick(...)\|omit(...)` (§3.8.1) | Named, versioned, and derived from an exact semantic-enum version. A projection covering every source member is still a distinct contract entity from its source, not an alias for it. |
| **Non-enum semantic type** | `semantic Name @ v (kind): <primitive\|decimal\|binary\|semantic type>` (§3.8) | Same nominal-naming mechanism as a semantic enum, but wraps a non-enum underlying type. No `pick`/`omit`/projection concept applies — there is nothing to select a member subset *of*. |
| **Value model** | `value Name @ v { field: type, ... }` (§2.4) | A model kind with no `@key`, used for embedded/reusable multi-field groups. Distinct from a semantic type: a semantic type names *one* wrapped type, a value model is a *record shape* with its own fields. |
| **Full declaration** | `entity Name @ v (kind) { field: type, ... }` — the complete field list written out | The ordinary authoring form for any model version: every field the version has, stated directly. |
| **Evolved declaration** | `entity Name @ v (kind) evolves @ base { add/remove/rename/replace ... }` (§2.7) | A version authored as a delta against an exact prior version instead of a complete list. Purely an authoring-time choice — never required, and switchable per version (one version can be full-form while its neighbors are evolved-form). |
| **Normalized version** | Neither — the expanded `ModelVersion` object that exists once workspace loading completes | What both a full declaration and an evolved declaration become before validation, compatibility, signatures, or codegen ever run. A full-form and an evolved-form authoring of the *same* version are indistinguishable once normalized: identical fields, identical signature, identical generated output at every target (verified directly by the Q1 convergence suite, `cli/tests/test_q1_convergence.py`). |
| **Record projection** | `projection Name @ v from Source @ v as alias ... { field <- alias.field, ... }` (§3) | A derived model-shaped *view* — its own fields, built from one or more source models'/projections' fields via joins, filters, and computed expressions. Not to be confused with an enum projection, which derives a member *subset*, not a field list, and has no join/filter/computation concept. |

**Discovering repeated anonymous enum shapes.** Since an anonymous enum has
no name, nothing prevents the same member set from being independently
hand-typed at more than one field. The compiler surfaces this as a
non-blocking `ENUMSHAPE` warning: when two or more field types resolve to
the exact same member set (order-independent; array/map/object-nested enum
fields are included), every occurrence is listed by its
`domain.Model@version.field` location. This is **discovery, not a
correctness rule** — it makes no claim the fields represent the same
concept, imposes no requirement to act on it, and a `semantic` enum
reference is never flagged (it already has a name and its own version
history). Whether to extract a shared `semantic` enum declaration for a
reported group remains an explicit human decision — `modelable
extract-enum` (see [CLI Reference
§5.25](cli-reference.md#525-extract-enum-extract-a-shared-semantic-enum))
performs that extraction once the human has made it, taking the exact
`domain.Model@version.field` locations this warning lists.

---

## 4. Mappings

A `mapping` declares how a model, projection or semantic type is *represented*
for one target, separately from what it means. It is an independent
declaration: adding, changing or removing one never changes the declaration it
applies to, its canonical semantic signature, or any compatibility result that
is not about representation.

This replaces the 2.x `@wire(...)` annotation, which is removed (§2.3).

```mdl
domain customer {
  owner: "customer-team"

  entity Customer @ 2 (additive) {
    @key
    customerId: uuid
    loyaltyPoints?: int
  }

  mapping CustomerJson for Customer @ 2 {
    json {
      loyaltyPoints using string
    }
  }
}
```

### 4.1 Declaration syntax

```mdl
mapping Name [@ version] [for Declaration @ version_spec] {
  <target> {
    naming <case>                  // every field's name, domain scope only
    as "name"                      // the declaration's own name for this target
    using <representation>         // the declaration's own representation
    type "physical type"           // the declaration's own physical type
    <field> [as "name"] [using <representation>] [type "physical type"]
  }
}
```

- **`for Declaration @ version_spec`** binds the mapping to one declaration and
  version. Omitting it makes the mapping unnamed in scope: it carries
  domain-wide defaults rather than applying to one declaration.
- **`@ version`** gives the mapping its own version. A declaration targeted by
  two versions of one mapping name requires an explicit selection (§4.4).
- A declaration written without a version header is version `0`, which is what
  `for Name @ 0` names — including every `semantic` declaration written without
  one.
- `naming`, `as`, `using` and `type` at the top of a target block apply to the
  declaration itself; the same options after a field path apply to that field.
  A field entry's own clauses bind tighter, so `amount type "u64"` is always
  that field's physical type, never a declaration-scope one.

### 4.2 Target blocks

A target block's name selects which emitters read it:

| Block | Read by | Carries |
|---|---|---|
| `json` | every JSON-shaped target — JSON Schema, OpenAPI, TypeScript, C#, Python, Go, Rust serde, event-sink | property names and JSON representations |
| `rust` | the Rust emitter | the native Rust type and the clickhouse-rs codec |
| `sql-postgres`, `sql-clickhouse` | the matching SQL dialect | the table name and column physical types |

A block naming anything else parses and is read by no emitter, so declare only
blocks a target reads. A `semantic` declaration accepts `rust` and `json` only;
any other block on one is rejected (§4.5).

### 4.3 Options

**`as "name"`** renames a field for that target, or — at the top of a target
block — renames the declaration itself. A storage mapping's declaration-level
`as` is the SQL table name:

```mdl
domain customer {
  owner: "customer-team"

  entity Customer @ 2 (additive) {
    @key
    customerId: uuid
    loyaltyPoints?: int
  }

  mapping CustomerStorage for Customer @ 2 {
    sql-postgres {
      as "customer_records"
      loyaltyPoints as "loyalty_points"
    }
  }
}
```

**`naming <case>`** applies a case convention to every field's name for that
target. It resolves at **workspace and domain scope**, so it belongs on a mapping
with no `for` clause; a declaration-scoped mapping that needs a convention spells
out one `as` per field instead. Accepted: `snake_case`, `camelCase`, `PascalCase`,
`SCREAMING_SNAKE_CASE`, `kebab-case`, `preserve`.

`preserve` keeps each field's declared name, which is also what omitting
`naming` does. It exists so that asking for no conversion is expressible, and so
that a value outside the vocabulary can be **rejected** (`MAP-002`) rather than
behaving as `preserve` by accident — a typo such as `snake-case` used to be
accepted and convert nothing.

A `workspace` block may declare a mapping too, which is the broadest scope a
convention can take:

```mdl
workspace {
  mapping WorkspaceDefaults {
    json {
      naming snake_case
    }
  }
}
```

It applies to every domain, and a domain's own convention overrides it for that
domain alone. A workspace mapping carries conventions only: one with a `for`
clause is **rejected** (`MAP-006`), because the declaration it names belongs in
its own domain where every narrower scope can reach it. A workspace has exactly
one `workspace` block — two files declaring identical ones load, and two
declaring different ones are **rejected** (`WS-001`) naming both files, rather
than the later silently replacing the earlier.

`naming` on a mapping that *does* carry a `for` clause is **rejected**
(`MAP-006`), naming both forms that work. It was previously accepted and
silently changed nothing, which is the construct-without-behaviour the
truthful-capabilities gate forbids.

**`using <representation>`** selects from a closed vocabulary, decided by the
field's value family:

| Value family | Accepted `using` |
|---|---|
| `int`, `i64`, `u64`, `i128`, `u128` | `string`, `number` |
| `timestamp`, `duration` | `iso8601`, `epochMillis`, `epochMicros`, `epochSeconds` |
| enum | `string`, `int` |
| `uuid` | `string`, `binary`; also `clickhouse_uuid` in a `rust` block |
| `binary`, `binary(N)` | `base64`, `hex` |
| `document`/`json`, and `map<K, json>` | `clickhouse_string` in a `rust` block |

A value outside its family's vocabulary is rejected when the workspace loads,
rather than accepted and then ignored by every target.

**`type "physical type"`** declares the target's own type verbatim — a SQL
column type in a `sql-*` block, a native Rust type in a `rust` block. Unlike
`using` it is an open string, so it is validated before it reaches generated
output: a SQL type is checked against the dialect's safety rule, and a Rust type
must be safe *and* able to hold the field's declared value domain. Narrowing
`int` to `u64` requires a `constraint { min, max }` proving it lossless — a
mapping is not a way around that check.

### 4.4 Selecting among several mappings

Several named mappings may target the same declaration and target block — a
default plus an alternative, or two versions of one name. Compilation then
requires an explicit selection, made per target in `modelable.toml`:

```toml
[mappings]
json = "PublicApi"
rust = "Native@2"
```

A `[mappings]` entry selects a declaration by name, or `Name@version` when two
versions of that name apply. It never carries representation rules: `naming`,
`as`, `using` and `type` belong in the MDL `mapping` declaration, and a
`[mappings]` value that is not a plain selector is rejected when the
configuration loads.

An unknown name, an unknown version, or an ambiguous bare name fails before any
output is written; it never falls back to a different mapping. Switching the
selection and switching back reproduces the original output exactly.

### 4.5 Resolution and conflicts

Options resolve from the narrowest scope outwards: an explicit per-field
option, then the selected declaration-scoped mapping, then a domain-level
unnamed mapping's convention, then the built-in default. Removing a winning
override falls back to the next scope for *that option alone* — the others are
unaffected.

A projection inherits its source declaration's resolved representation for a
directly mapped field, so a mapping on a model reaches that model's projections
without being restated. An explicit option on the projection wins.

Rejected when the workspace loads, each with its own diagnostic code:

| Code | Condition |
|---|---|
| `MAP-001` | the mapping targets a declaration or field that does not exist |
| `MAP-002` | a `using` value unsupported for the field's value family, a `naming` value outside the case vocabulary, or two domain-level naming conventions disagreeing for one target |
| `MAP-003` | two mappings target one declaration and target with overlapping version ranges and neither is more specific |
| `MAP-005` | no declared version matches the `for ... @ version_spec` |
| `MAP-006` | a block or option that means nothing for the declaration it is on, such as a field entry on a `semantic` declaration, or `naming` on a declaration-scoped mapping |

### 4.6 Compatibility

A representation change is reported in the `wire` dimension by `modelable diff`,
`modelable impact` and the registry snapshot diff: a changed representation is
breaking for that target, an added or removed one is not. The declaration's
semantic signature does not move, so a representation change never reads as a
semantic break.

## 5. Output Targets

> **The `generate { }` block is removed in Modelable 3.0.** It still parses
> so a workspace that declares one is rejected with its source location;
> Modelable 3.1.x is the last release that could read and convert it with
> `modelable migrate`, removed in 4.0. Target selection and output paths live
> in `[generate]` in `modelable.toml` — see §5.1.

### 5.1 Declaring generation targets

```toml
[generate]
targets = ["openapi", "typescript", "avro", "sql-postgres", "json-schema", "markdown"]

[generate.out]
openapi = "./generated/api/"
typescript = "./generated/types/"
markdown = "./generated/docs/"
```

A bare `modelable compile` builds every listed target; `--target` restricts it
to one. A `[generate.out]` entry sets that target's output directory, relative
to the configuration file, and applies when `--out` is omitted. Target names are
the compiler's own: run `modelable capabilities` for the authoritative list.

### 5.2 Converting a 2.x generate block

Modelable 3.1.x is the last release that could convert a 2.x `generate { }`
block, with `modelable migrate --preview` to show the exact conversion and
`modelable migrate --apply` to remove the blocks and write `[generate]`.
Removed in 4.0 along with the rest of the migration path.

The conversion translated each block target name to its implemented codegen
target (`jsonschema` to `json-schema`, `docs` to `markdown`,
`sql(postgres)` to `sql-postgres`) and preserved each declared output path. A
name with no implemented emitter behind it — `asyncapi`, and the `mysql` and
`sqlite` SQL dialects — was refused by name rather than dropped, since no
`[generate]` entry would preserve what it claimed to generate.

### 5.3 Retired block vocabulary

The grammar still accepts the 2.x vocabulary so a retired block is rejected
with its source location rather than a parse error:
`openapi`, `typescript`, `avro`, `protobuf`,
`sql(postgres | mysql | clickhouse | sqlite)`, `jsonschema`, `asyncapi`,
`docs`. Use `modelable capabilities` for the compiler-owned support inventory
and [Compiler Reference](compiler-reference.md) for current target behavior.
Historical capability-slice vocabulary is retained only in the
[archived roadmap](roadmap-archive-2026-08.md).

`modelable compile --target <name>` is the actual code-generation path, and
its target names and descriptions are compiler-owned data, not this table —
run `modelable compile --help` for the current `--target` choices, or
`modelable capabilities` / `modelable capabilities --format json` for the
full list with status and description:

```bash
modelable capabilities
```

### 5.4 Adapter bindings

Bindings wire a model to a specific runtime instance. They are separate from output targets.

```mdl
binding customer-postgres {
  model: customer.Customer @ 2
  adapter: postgres
  table: "customers"
}
```

A binding honours exactly those three properties. **Any other property is
rejected in Modelable 3.0** with its own source location (M07): deployment,
broker and connection settings are outside the product boundary and were never
read by the compiler, so keep them in the deployment tooling that applies them.
Column naming belongs to a storage `mapping` (§4), not to a binding's
`fields`.

The `postcard` adapter marks a model (and projections sourced from it) as
encoded with a non-self-describing binary format. Generated Rust for such
models keeps `#[serde(default)]` but omits `#[serde(skip_serializing_if =
"Option::is_none")]`: omittability has no encoding in a positional format, and
skipping `None` fields silently corrupts the stream. JSON output for unbound
models is unchanged.

A binding's `@ version` selects which version's field shape is used to
resolve `fields:` mappings, but the `postcard` suppression itself applies to
**every version of the bound model**, not just the version named. A workspace
that encodes all versions of a model with postcard only needs one binding
for it.

Because the suppression is opt-in per model, a domain where every durable
model is postcard-encoded needs a binding on each one; an optional field on
a model with no binding keeps the JSON-shaped `skip_serializing_if`, which
postcard cannot decode once presence changes across a write and a read. To
catch the most common way this goes wrong — a new model added next to
already-bound ones, without a binding of its own — the compiler emits a
`POSTCARD` warning for any model with optional fields that has no postcard
binding, in a domain where at least one other model is bound to postcard.
There is no diagnostic for a domain with no postcard bindings at all: the
warning only fires once a domain has established that it treats postcard
encoding as the norm.

---

## 6. Toolchain

### 6.1 Parser

**Library:** Lark (Python EBNF parser)

The grammar lives in `modelable.lark` alongside the CLI source. This file is the canonical language definition and is versioned with the CLI. The published form of the grammar — generated from that file — is [grammar.md](grammar.md); the generated page is kept in sync by a CI test.

```
.mdl file
  → Lark parser (EBNF grammar)
  → parse tree
  → Pydantic model graph
  → semantic validation
  → normalized IR
  → target emitters
```

Lark was chosen over ANTLR (no code generation step, native Python, good error messages) and pyparsing (cleaner grammar notation for a non-trivial language).

### 6.2 Language Server (LSP)

A `modelable-lsp` server (same repo, separate package) provides IDE support via the Language Server Protocol:

- Autocomplete for keywords, type names, domain references
- Inline diagnostics (type mismatches, broken `ref<>` links, version conflicts, missing `@key`)
- Go-to-definition for `ref<customer.Customer>` → opens `Customer.mdl`
- Hover showing lineage for a projected field

**Implementation:** pygls (Python LSP framework). VS Code extension ships a thin wrapper that starts the server. JetBrains and Neovim via standard LSP protocol.

### 6.3 LLM integration

LLM commands operate on `.mdl` text output — reviewable, diffable, committable. All LLM output is validated through the normal Lark parser pipeline before files are written.

| Command | Behaviour |
|---|---|
| `modelable describe Customer@2` | Plain-English explanation of the model and its lineage |
| `modelable generate --from "<description or source artifact>"` | Produces a `.mdl` file from freeform input or supported schema/contract files |
| `modelable transform Customer@2 --to avro --explain` | Emits the target artifact and explains mapping decisions |
| `modelable suggest-projection --source Customer@2 --consumer billing` | Proposes a projection with field derivations |

---

## 7. Registry Federation and Imports

See [compiler-reference.md](compiler-reference.md) for registry and distributed-lineage behavior. This section covers only the IDL syntax.

### 7.1 `registry` Block in `workspace.mdl`

A `registry` block turns the workspace into a named node in the federation graph. Peers are other git repositories that own domains this workspace depends on.

```mdl
workspace "analytics-platform" {
  description: "Analytics registry — projects across customer and orders."

  registry {
    id:   "analytics-registry"
    owns: ["analytics"]
  }

  peers: [
    {
      id:        "customer-platform-registry"
      git:       "git@github.com:acme/customer-models.git"
      branch:    "main"
      sync:      eager
      writeback: pr
    },
    {
      id:        "orders-registry"
      git:       "git@github.com:acme/orders-models.git"
      branch:    "main"
      sync:      eager
      writeback: commit
    }
  ]

}
```

> Generation targets for this workspace live in `[generate]` in
> `modelable.toml` (§5.1); an inline `generate {}` block is rejected in 3.0.

**`registry` block fields:**

| Field | Required | Description |
|---|---|---|
| `id` | Yes | Stable unique name for this node. Used as `registryId` in lineage events and as the directory name written into peer `consumers/` trees. |
| `owns` | Yes | Domains this node is authoritative for. |

**`peers` entry fields:**

| Field | Required | Description |
|---|---|---|
| `id` | Yes | Peer registry identifier. Must match the peer's own `registry.id`. Used in `import … from registry "…"`. |
| `git` | Yes | Git remote URL. The CLI runs `git fetch` against this remote to sync the mirror. Authentication uses the host machine's git credential configuration. |
| `branch` | No | Branch to track. Default: `main`. |
| `sync` | No | `eager` — sync on every `compile`; `lazy` — sync on first reference (default); `pinned` — never sync, always use local mirror. |
| `writeback` | No | How consumer entries are pushed back to the peer: `commit` — push directly; `pr` — open a pull request via the git hosting API; `none` — skip. Default: `commit`. |

A workspace without a `registry` block operates in **local mode** — no sync, no write-back, no lineage log. This is the default for single-team workspaces and requires no migration.

### 7.2 `import domain` Declaration

Placed at the top of any `.mdl` file that references a foreign domain, before any `domain`, `projection`, or `binding` block.

```mdl
import domain customer from registry "customer-platform-registry"
import domain orders   from registry "orders-registry"
```

A pinned import locks to a specific model version and content signature:

```mdl
import domain customer from registry "customer-platform-registry"
  at customer.Customer@3#a3f8b2c1d4e5f6a7
```

The compiler rejects the import if the fetched model does not hash to the declared value.

### 7.3 Content Signature Suffix in References

Any `from … @` version reference may append `#<hash>` to pin to a specific content:

```mdl
projection BillingCustomer @ 1
  from customer.Customer @ 2#a3f8b2c1d4e5f6a7 as c
{
  billingCustomerId  <- c.customerId
  invoiceEmail       <- c.email
}
```

The `#` suffix is optional in hand-authored files. The compiler always writes it into plan documents and lineage records.

### 7.4 Consumer Entry (Written by the CLI)

The compiler writes a small MDL file back to each upstream peer's `consumers/` directory during the write-back phase. This file is never authored by hand.

```mdl
// consumers/analytics-registry/CustomerOrderSummary@1.mdl
consumer {
  registry:   "analytics-registry"
  projection: "analytics.CustomerOrderSummary@1"
  uses: [
    "customer.Customer@3#a3f8b2c1d4e5f6a7"
  ]
  registeredAt: "2026-05-14T09:05:00Z"
}
```

### 7.5 LSP Changes for Federation

- Resolve `import domain … from registry "…"` against the local `mirror/` directory.
- Autocomplete foreign model names, field names, and version numbers from the mirror.
- Warn when an import references a peer not declared in `workspace.mdl`.
- Error when a `#`-pinned reference does not match the mirrored model.

---

## 8. Implementation Map

| File | Purpose |
|---|---|
| `language-reference.md` | Full IDL language reference (grammar, all constructs, type system) — this document |
| `grammar.md` | Published grammar, generated from `modelable.lark` |
| `cli/src/modelable/grammar/modelable.lark` | Lark EBNF grammar (canonical source) |
| `cli/src/modelable/parser/` | Parse tree to Pydantic IR |
| `cli/src/modelable/emitters/` | Generated artifact backends |
| `cli/src/modelable/lsp/` | pygls language server |
| `vscode/` | VS Code extension |
| `cli/src/modelable/registry/` | Local registry graph and lineage index |

---

## 9. Deferred and External Scope

- Subscription runtime execution
- Hosted registry HTTP service (not planned unless a concrete consumer requires it)
- Live catalog / governance synchronization beyond explicitly implemented integrations
- GraphQL target (candidate, not committed)
- Non-Python parser implementations

---

## 10. CEL Expression Rules

CEL is the expression language for computed projection fields, join predicates,
filters, aggregation guards, field defaults, and future runtime parameter
expressions. The compiler parses and type-checks CEL and extracts field-level
lineage before an expression can reach a runtime adapter.

### 10.1 Grammar

The compiler implements a deterministic subset of CEL. Its grammar, in EBNF:

```text
expression    := ternary
ternary       := or ("?" expression ":" expression)?
or            := and (("||") and)*
and           := not (("&&") not)*
not           := "!" not | comparison
comparison    := additive (("==" | "!=" | "<" | "<=" | ">" | ">=") additive)*
additive      := multiplicative (("+" | "-") multiplicative)*
multiplicative:= unary (("*" | "/" | "%") unary)*
unary         := "-" unary | primary
primary       := literal | list | object | function | "(" expression ")"
literal       := STRING | FLOAT | INT | "true" | "false"
list          := "[" expression ("," expression)* "]"
object        := "{" IDENT ":" expression ("," IDENT ":" expression)* "}"
function      := IDENT "(" arg ("," arg)* ")" postfix*
arg           := expression | IDENT ":" expression
postfix       := "." IDENT | "[" expression "]"
```

Precedence, from loosest to tightest:

1. conditional `?:`
2. logical `||`, then `&&`, then unary `!`
3. comparison `== != < <= > >=`
4. additive `+ -`
5. multiplicative `* / %`
6. unary `-`
7. primary (parentheses, literals, calls, field access)

Field references are written `alias.field`; a bare identifier is rejected by
the validator. `alias.*` matches every field of an alias. Runtime namespaces
(`request`, `auth`, `params`) are reserved identifiers.

### 10.2 Token set

| Token | Form |
|---|---|
| `STRING` | `"..."` or `'...'`, with backslash escapes |
| `FLOAT` | `\d+\.\d+` |
| `INT` | `\d+` |
| operators | `&& \|\| ! == != <= >= < > + - * / % ? : .` |
| punctuation | `( ) { } [ ] ,` |
| `IDENT` | `[A-Za-z_][A-Za-z0-9_]*` |

### 10.3 Functions

The scalar function vocabulary is a closed set (deterministic helpers):

`lower`, `upper`, `trim`, `contains`, `startsWith`, `endsWith`, `slice`,
`date`, `daysBetween`, `date_diff`, `truncate`, `coalesce`, `toString`,
`toDecimal`, `hashHmacSha256`, `hmac_sha256`, `now`, `today`, `decimal`,
`round`, `collect`

Aggregate functions, valid only in projections with a `group by` clause:

`count`, `sum`, `min`, `max`, `avg`, `countif`, `count_distinct`, `mode`

`min`/`max` with two or more arguments act as scalar `greatest`/`least`,
not row aggregates. Functions not in these sets are validation errors. The
following are recognized but rejected as non-deterministic: `random`, `uuid`,
`currentUser`.

### 10.4 Validation

Expression types must be assignable to the declared destination field. Unknown
aliases, unknown fields, unsafe functions, and type mismatches are validation
errors. Runtime namespaces such as `request`, `auth`, and `params` are reserved
for deferred runtime contexts. Their presence in the grammar does not imply
that a runtime feature is currently available.

A field whose type is an inline `enum(...)` or an exact-versioned reference
to an enum-backed `semantic` declaration (`Name @ version`) may be compared
to a string literal with `==`/`!=` either way — `c.status == "active"` is
valid for both. A bare, unversioned semantic-type reference is not widened
this way, since it may resolve to a non-enum underlying type.

## 11. Ownership, Classification, and Access

Ownership and governance metadata are definition-time contract metadata:

- Every model belongs to one domain and has an explicit owner.
- Published versions are immutable, including their governance metadata.
- `@pii` identifies personally identifiable information.
- `@classification` uses the ordered levels `open`, `internal`, `confidential`,
  `restricted`, and `secret`.
- Projection fields inherit source restrictions through lineage. A projection
  may narrow access but must not silently broaden it or lower classification.
- Access declarations document `read`, `project`, and related grants. The local
  compiler reports deterministic governance findings; it does not claim to be
  an organizational authorization service.

### 11.1 Access blocks

Models and projections may carry an `access { }` block declaring explicit
grants. A grant names a principal (a literal `*` for everyone, or a
principal string) and a comma-separated permission list:

```mdl
domain customer {
  entity Customer @ 1 (additive) {
    @key customerId: uuid
            ssn:     string

    access {
      entity * [read]
      property ssn * [read, redact]
    }
  }
}
```

The `access` block may appear in a model body and in a projection body. Two
grant forms are available:

- `entity <principal> [<permission>, ...]` — applies to the whole model.
- `property <fieldName> <principal> [<permission>, ...]` — scopes a grant to
  one field.

The permission vocabulary is: `read`, `project`, `subscribe`, `write`,
`transfer`, `manage_access`, `derive`, `redact`. Projection fields inherit
source restrictions through lineage; a projection may narrow access but must
not silently broaden it or lower classification.

Generated artifacts must preserve ownership, classification, lineage, and
point-of-record metadata where the target supports extensions. Otherwise the
compiler must emit companion metadata or an explicit loss diagnostic.

## 12. Language Authority

This file is the detailed syntax and language-semantics reference. The
[architecture](architecture.md) remains authoritative for product concepts and
published-contract guarantees. The authoritative grammar is
[`modelable.lark`](grammar.md) — published in generated form in
[grammar.md](grammar.md). If an example in this file conflicts with the
grammar or validator, the implementation and its tests identify a
documentation defect; they do not silently redefine the product model. Every
`mdl` example in this file is parsed by a CI test (docs-as-tests), so drift
between prose and grammar is caught automatically.
