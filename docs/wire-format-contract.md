# Wire-Format Contract: Rust and Protobuf Emitters

> **Authority:** This document pins the byte-level encoding guarantees the
> Rust (`emitters/rust.py`) and Protobuf (`emitters/protobuf.py`) emitters
> actually provide today, verified directly against their source. It does
> not describe aspirational behavior — every rule below is enforced by the
> golden-fixture regression suite at
> [`cli/tests/fixtures/wire_golden/`](https://github.com/ktjn/modelable/tree/main/cli/tests/fixtures/wire_golden)
> (test file: `cli/tests/test_wire_golden.py`).

## 1. Status and Scope

**What this document guarantees:** compiling the same `.mdl` source with
the same compiler version produces byte-identical Rust and Protobuf
output, every time. That determinism is not new — the emitters were
already pure functions of the parsed IR — but it wasn't previously pinned
by a regression test. This document and the accompanying golden fixture
close that gap.

This extends to a model version's *authoring form*: a version written as a
complete field list and the same version authored as an `evolves` delta
(see [Language Reference
§2.7](language-reference.md#27-model-version-evolution-evolves)) produce
byte-identical Rust and Protobuf output, since `evolves` is fully resolved
into a complete version before either emitter runs. Neither emitter has, or
needs, any `evolves`-specific code path.

**What this document does not guarantee:**

- **Descriptor-binary semantic diffing.** `modelable validate-compat
  --target protobuf|grpc` guards field-number reuse, deleted-field
  reservations, target type changes, requiredness changes, inline enum value
  reuse, and gRPC read-index changes. It now flags changed compiled-descriptor
  hashes for review; semantic descriptor diffing remains follow-up work.
- **Explicit field-number pinning or enum reservations.** The source language
  supports deleted-field Protobuf reservations today, but explicit per-field
  numbers and reserved enum ordinals/names remain follow-up work. A
  Modelable-side Scalable registration fixture now validates generated
  descriptors, schema identity, services, and index metadata; a runtime
  Scalable registry fixture remains follow-up work.
- **Value-level canonicalization.** Decimal literals and timestamp
  strings pass through the compiler unmodified — there is no numeric
  reformatting or truncation applied to field *values* (as opposed to
  field *types*, which this document does cover).
- **Enum projection wire encoding.** An `enum projection` (see [Language
  Reference §3.8.1](language-reference.md#381-enum-projections)) gets Rust
  `From`/`TryFrom` conversions against its source enum's *existing* Rust
  representation — it does not introduce a new wire type, and there is no
  Protobuf representation for an enum projection at all today. Do not
  assume an enum projection has independent wire identity.

## 2. Field Ordering And Numbering

Both emitters iterate `ModelVersion.fields` (or `ProjectionVersion.fields`)
in **declaration order** — the order fields appear in the `.mdl` source.
Neither emitter sorts, groups, or otherwise reorders fields.

- **Protobuf:** field numbers are assigned `1..N` by declaration order
  (`enumerate(version.fields, start=1)`). There is no support for
  explicit field-number pinning yet, but deleted fields can reserve their
  former numbers and generated names with `reserved protobuf` blocks. Moving a
  field's declaration position changes its wire number and is reported by
  `modelable validate-compat --target protobuf`.
- **Rust:** struct fields are emitted in declaration order too, but this
  has no wire-format consequence by itself: generated structs derive
  `serde::Serialize`/`Deserialize` for JSON, which is field-name-keyed,
  not positional. Declaration order only affects the generated *source
  text* (relevant to the golden-fixture byte comparison), not the runtime
  wire encoding.

## 3. Per-Type Encoding

| `.mdl` type | Rust | Protobuf | JSON wire (default) |
|---|---|---|---|
| `string` | `String` | `string` | string |
| `int` | `i64` | `int64` | JSON integer (`integer`/`int64`; use `i64`/`u64` or `@wire(json: "string")` for string encoding) |
| `float` | `f64` | `double` | JSON number |
| `bool` | `bool` | `bool` | JSON boolean |
| `uuid`, `uuid(7)` | `uuid::Uuid` (identical for both versions) | `string` (identical for both versions) | string |
| `timestamp` | `chrono::DateTime<chrono::Utc>` (RFC 3339) | `google.protobuf.Timestamp` (nanosecond precision, no truncation) | RFC 3339 string |
| `date` | `chrono::NaiveDate` (ISO 8601) | `string` | ISO 8601 string |
| `time` | `chrono::NaiveTime` (`HH:MM:SS[.fraction]`) | `string` | ISO 8601 string |
| `duration` | `chrono::Duration` serialized as ISO 8601 (`P...`) | `string` | ISO 8601 string |
| `binary` | `Vec<u8>` | `bytes` | base64 string |
| `binary(N)` | `[u8; N]` | `bytes` (fixed length `N` recorded only in the companion `schema-manifest.json`, not in the `.proto` type itself) | base64 string |
| `decimal(p,s)` | `String` (canonical decimal text) | `string` (the value's precision/scale are not encoded in the wire type; both emitters treat it as an opaque decimal-shaped string) | canonical decimal string bounded to `(p - s, s)` |
| `json` | `serde_json::Value` | `string` (protobuf has no dynamic-JSON well-known type in scope here) | dynamic JSON value |
| `u8`, `u16`, `u32` | `u8`, `u16`, `u32` | `uint32` (all three widths widen to the same wire type — `u8`/`u16` are not distinguished on the wire) | JSON integer |
| `u64` | `u64` (JSON via `modelable_json_str`) | `uint64` | decimal integer string |
| `u128` | `u128` (native; JSON via `modelable_json_str`) | `bytes`, fixed length 16 (no native 128-bit protobuf type) | decimal integer string |
| `i8`, `i16`, `i32` | `i8`, `i16`, `i32` | `int32` (same widening as the unsigned case) | JSON integer |
| `i64` | `i64` (JSON via `modelable_json_str`) | `int64` | decimal integer string |
| `i128` | `i128` (native; JSON via `modelable_json_str`) | `bytes`, fixed length 16 | decimal integer string |
| `enum(...)` | `pub enum` with `#[serde(rename = "...")]` per variant | a sibling `enum` message with a synthetic `_UNSPECIFIED = 0` plus declaration-order sequential values (see section 4) |
| `array<T>` | `Vec<T>` | `repeated <T>` |
| `map<K,V>` | `HashMap<K,V>` | native `map<K,V>` for supported Protobuf key/value shapes. Supported keys are string, bool, and integer primitives. Supported values include primitive scalars, timestamps, fixed bytes, inline enums, and semantic wrapper messages. Unsupported map shapes fail emission clearly instead of degrading to opaque `bytes`. |
| Semantic type reference (`semantic Name: Underlying`) | the generated newtype (see the [compiler reference](compiler-reference.md)) | a fully qualified declaring-domain wrapper message with one `value = 1` field mapped from the terminal scalar; alias chains flatten rather than nest. The schema manifest records the qualified semantic ref and optional registry allocation, including when the semantic type is used as a supported map value. |

Adopting a generated Protobuf semantic wrapper is an intentional wire change
from the previous opaque `bytes` fallback. Existing consumers must regenerate
their schemas and bindings together when moving to this compiler behavior.

Temporal defaults are intentionally canonical across JSON/Rust boundaries:
timestamps use RFC 3339, dates and times use ISO 8601 text, and durations use
ISO 8601 duration text. Rust fields may opt into a target-specific type with
`@wire(rust.type: "...")`; PostgreSQL duration storage may opt into native
interval arithmetic with `@wire(postgres.type: "INTERVAL")`, otherwise the
duration remains `TEXT` so its wire value round-trips byte-for-byte.

### Choosing the Rust temporal crate

`chrono` is the default but is flagged unmaintained
([RUSTSEC-2026-0543](https://rustsec.org/advisories/RUSTSEC-2026-0543)). A
workspace selects the crate for every temporal primitive once, in
`modelable.toml`, instead of annotating each field:

```toml
[[target]]
name = "rust"
temporal = "jiff"   # "chrono" (default) | "jiff" | "time"
```

| `.mdl` type | `chrono` (default) | `jiff` | `time` |
|---|---|---|---|
| `timestamp` | `chrono::DateTime<chrono::Utc>` | `jiff::Timestamp` | `time::OffsetDateTime` |
| `date` | `chrono::NaiveDate` | `jiff::civil::Date` | `time::Date` |
| `time` | `chrono::NaiveTime` | `jiff::civil::Time` | `time::Time` |
| `duration` | `chrono::Duration` | `jiff::SignedDuration` | `time::Duration` |

By default (`temporal_wire = "crate"`) the instant is the same for all three
crates and every crate reads the others' text, but the **text written is the
crate's own serde form**, so it is not byte-identical: for `500 ms` chrono
writes `…20.500Z` and jiff writes `…20.5Z`, and the same applies to `time`
values (`12:30:00.250` versus `12:30:00.25`). Durations go through the
generated `modelable_duration` ISO 8601 adapter. With `time`, timestamps use
`time::serde::rfc3339` and `time` values accept `HH:MM:SS[.fraction]` (written
with a fraction, e.g. `12:30:00.0`). The generated `Cargo.toml` (package
layouts) and each file's `// requires:` header name the selected crate, and no
`chrono` dependency is emitted.

#### Fixing the temporal wire form: `temporal_wire = "canonical"`

Anything that hashes or compares encoded bytes (a state digest, a content hash,
a signature over a postcard or JSON payload) must not depend on which crate or
crate version produced them. Set `temporal_wire` to make the generated serde
helpers write one fixed form whatever `temporal` is:

```toml
[[target]]
name = "rust"
temporal = "jiff"
temporal_wire = "canonical"   # "crate" (default) | "canonical"
```

| `.mdl` type | Written form (`canonical`) |
|---|---|
| `timestamp` | RFC 3339 in UTC with exactly nine fractional digits: `2023-11-14T22:13:20.500000000Z` |
| `date` | `YYYY-MM-DD` |
| `time` | `HH:MM:SS.nnnnnnnnn` (nine fractional digits) |
| `duration` | ISO 8601 with trailing fractional zeros trimmed (`PT1.5S`, `-PT0.25S`), for every crate |

Reading accepts any RFC 3339 / ISO 8601 spelling (other offsets are converted
to UTC; short or missing fractions are fine), so data written by `crate` mode
or by other languages still decodes. The helpers are plain serde modules
(`modelable_wire_timestamp`, `modelable_wire_date`, `modelable_wire_time`,
plus the shared `modelable_duration`), so the same text is written to every
serde format, JSON and `postcard` alike; optional fields keep the serde option
tag so non-self-describing formats round-trip.

Notes:

- **Opt-in.** The default stays `crate` because switching changes the bytes of
  existing data. Moving a deployed system to `canonical` is a wire change:
  readers accept both forms, but anything comparing bytes sees new bytes.
- **Recorded in the output, not the signature.** Like the crate selection,
  `temporal_wire` is build configuration and does **not** change
  `SCHEMA_CONTENT_SIGNATURE`. In `canonical` mode each generated type carries
  `pub const TEMPORAL_WIRE: &str = "rfc3339-ns-v1";` so a consumer can assert
  the profile it was built with. The identifier changes if the fixed form ever
  does.
- `canonical` fails emission for `timestamp`/`date`/`time`/`duration` values
  inside `array`/`map` fields, since the field-level helpers cannot wrap
  collections; use `crate` mode or `@wire(rust.type: "...")` for those fields.
- A per-field `@wire(rust.type: "...")` still wins over `temporal_wire`.
- The fixed form is verified by compiling the generated code with `chrono`,
  `jiff` and `time` and comparing the JSON and `postcard` bytes
  (`MODELABLE_RUST_COMPILE_TESTS=1 pytest tests/test_rust_temporal_wire_compile.py`;
  needs `cargo` and network access).

Notes:

- `time` cannot give `timestamp`/`time` values inside `array`/`map` fields the
  ISO form, so emission fails with a clear error for those shapes; use `jiff` or
  annotate the field with `@wire(rust.type: "...")`.
- A per-field `@wire(rust.type: "...")` still wins over the crate selection.
- **Schema identity:** the crate selection is build configuration, not part of
  the model, so it does **not** change `SCHEMA_CONTENT_SIGNATURE`. A per-field
  `@wire(rust.type: "...")` is part of the model and **does** change it, even
  when the override names the default type. The signature identifies the schema
  across every language, so a Rust-only binding choice made with `@wire`
  changes the schema's identity everywhere; prefer the `temporal` setting for a
  crate migration.
- `@wire(rust.type: ...)` may also sit on a `semantic` declaration over `int` or a
  temporal primitive (`@wire(rust.type: "jiff::Timestamp") semantic When: timestamp`).
  It sets the newtype's inner Rust type, so every field using the semantic type
  picks it up. It is part of the declaration's schema signature; declarations
  without a hint keep their existing signature. It wins over the crate selection.

## 4. Enum Discriminant Stability

Protobuf enums get a synthetic zero value (protobuf3 requires every enum
to have a `0` member) named `<PREFIX>_UNSPECIFIED`, where `<PREFIX>` is
the enum's generated name upper-snake-cased. Every declared value then
gets a sequential number starting at `1`, in declaration order:

```proto
enum WidgetStatus {
  WIDGET_STATUS_UNSPECIFIED = 0;
  WIDGET_STATUS_ACTIVE = 1;
  WIDGET_STATUS_INACTIVE = 2;
  WIDGET_STATUS_DISCONTINUED = 3;
}
```

Reordering or removing an `enum(...)` value in `.mdl` changes which
number an existing value maps to, with no compiler guard today — the
same caveat as field numbering in section 2. Rust enums have no numeric
discriminant exposed to serde (variants serialize by their `#[serde(rename)]`
string), so this specific hazard is Protobuf-only.

## 5. Package And Message Naming

Protobuf packages are `modelable.<domain>.v<version>` (domain name
lowercased, non-alphanumeric characters collapsed to `_`). Message names
are the bare model/projection name, unchanged. Rust field identifiers are
snake-cased from their `.mdl` camelCase source, while serde renames preserve
the canonical JSON wire names (`widgetId` remains `"widgetId"`). A
model/projection-level `@wire(json.fieldCase: ...)` override changes that JSON
name deliberately; Protobuf field names remain snake_case.

**Storage-bound projections:** this default (preserve the declared IDL
casing on the wire) is a compile-time, no-error, no-diagnostic decision —
it is not itself a bug, but it silently mismatches a differently-cased
physical schema. A projection whose source model is reachable from a
`binding` targeting `postgres` or `clickhouse` (directly, or indirectly via
a connector binding) gets `sqlx::FromRow`/`clickhouse::Row` derives; if such
a projection has no explicit `@wire(json.fieldCase: ...)` override, the
Rust emitter reports an `EMIT007` warning per field whose wire name would
diverge from the Rust identifier, since that mismatch (e.g. `spanId` on the
wire vs. a `span_id` physical column) fails only at runtime, not at compile
time. Add `@wire(json.fieldCase: "snake_case")` to the projection (or its
source model) when the physical schema uses snake_case columns.

## 6. How This Is Enforced

[`cli/tests/fixtures/wire_golden/wire_golden.mdl`](https://github.com/ktjn/modelable/blob/main/cli/tests/fixtures/wire_golden/wire_golden.mdl)
is a single representative entity covering every row in section 3's table
except semantic-type references (out of scope for a primitive-focused
fixture; see the table above).
[`cli/tests/test_wire_golden.py`](https://github.com/ktjn/modelable/blob/main/cli/tests/test_wire_golden.py)
compiles it fresh on every test run and asserts the Rust struct file and
the Protobuf `.proto` file match the committed golden files in
`cli/tests/fixtures/wire_golden/golden/` **byte-for-byte**.

**If this test fails after an intentional emitter change:** regenerate
the golden files from the new emitter output, read the diff carefully
(confirm it matches what you intended to change and nothing else), update
this document if the change affects any rule above, and commit the
updated golden files alongside the emitter change in the same PR — never
as an unreviewed follow-up.

**If this test fails and you didn't intend to change emitter output:**
that's exactly what this suite exists to catch. Do not regenerate the
golden files to make it pass; find and fix the unintended drift instead.

When `--descriptor-set` is used, Modelable also emits compiled descriptor
artifacts. These descriptors are the compiled target-specific contract surface
that later compatibility validation will compare.

## 7. JSON Wire Encoding (Modelable 2.0.0)

Starting in Modelable **2.0.0**, sized 64-bit and 128-bit integers (`i64`,
`u64`, `i128`, `u128`) and `decimal(p, s)` default to **precision-safe decimal
strings** on JSON wire boundaries to avoid IEEE-754 53-bit significand rounding
or precision loss in JavaScript/TypeScript and JSON parsers (`int` keeps JSON
integer/number representation unless annotated with `@wire(json: "string")`):

- **JSON Schema / OpenAPI:** Emits `"type": "string"` with integer/decimal regex
  patterns bounded to `(p - s, s)` on decimals and `x-modelable-integer` format
  annotations for 64/128-bit integer widths (`int` emits `"type": "integer",
  "format": "int64"`).
- **TypeScript:** Emits `string` for `i64`/`u64`/`i128`/`u128`/`decimal` (`number`
  for `int`).
- **C#:** Emits `[JsonNumberHandling(JsonNumberHandling.WriteAsString |
  JsonNumberHandling.AllowReadingFromString)]` and `ModelableDecimalJsonConverter`.
- **Go:** Emits `json:"<name>,string"` on 64-bit unsigned/signed `u64`/`i64`
  fields (`omitempty` only when optional).
- **Python:** Serializes and parses string-encoded `i64`/`u64`/`i128`/`u128`
  and `decimal` values via generated `to_json_dict` / `from_json_dict` methods.
- **Rust:** Uses the generated `modelable_json_str` serde helper on native
  integer fields (`i64`, `u64`, `i128`, `u128`) and `String` for `decimal`.
  The helper is a serde attribute, so it applies to every serde format, not
  only JSON. Annotate the field with `@wire(json: "number")` to keep the native
  integer (for example for a binary serde format such as `postcard`); the
  field then also reads and writes a JSON number.
- **Java:** Emits zero-dependency Java `record` types (`long`/`BigDecimal`;
  does not emit Jackson JSON annotations).

### Per-field JSON encoding: `@wire(json: "number" | "string")`

`@wire(json: "number")` and `@wire(json: "string")` are valid on `int`, `i64`,
`u64`, `i128`, `u128`, and `decimal` fields, and are honored by the JSON Schema,
OpenAPI, TypeScript, C#, Go, Python, and Rust targets. `"number"` opts a single
field out of the precision-safe default; `"string"` states the default
explicitly (and makes an `int` field string-encoded). Smaller integers
(`u8`..`u32`, `i8`..`i32`) are always JSON numbers and reject the hint.

A `semantic` type over `int`, `i64`, `u64`, `i128`, or `u128` takes the same hint on
its declaration, `@wire(json: "number") semantic Count : u64`, and every field whose
type is that semantic type (including an alias of it) then follows it: a JSON number
in all targets, and a native integer rather than a string in non-JSON serde formats
such as postcard in Rust. The hint on the *field* (`@wire(json: "number") c: Count`)
is rejected for a semantic-typed field, and a hinted semantic type may not appear
inside an `array`, `map`, `object`, or `union`, because the per-field hint has no
element-level form. Without the hint, a semantic type over a 64-bit integer keeps
the decimal-string default.

`@wire(rust.type: ...)` only applies to unsized `int` and temporal fields (and
semantic types over them); it does not apply to sized integers such as `u64`,
which already map to one fixed Rust type.

### Opt-in legacy TypeScript numeric mode

For TypeScript consumers migrating from 1.x that explicitly require JSON
`number` on `i64`/`u64`/`i128`/`u128`/`decimal`, opt-in legacy mode is available
at three levels:

1. **Per-field annotation:** `@wire(json: "number")` on the `.mdl` field.
2. **Workspace config (`modelable.toml`):** `[targets.typescript]` with
   `legacy_numbers = true`.
3. **Compiler / CLI flag:** `emit_typescript(..., legacy_numeric_json=True)` or
   `modelable compile --legacy-ts-numbers`.

### Nullable vs. optional JSON presence semantics

Modelable preserves a strict three-way distinction between **present value**,
**explicit `null` (`T?`)**, and **omitted optional key (`field?: T`)**:

- **TypeScript:** Optional fields emit `field?: T`; nullable fields emit `| null`
  (`field: T | null` or `field?: T | null`).
- **C#:** Emits `[JsonPropertyName]` and
  `[JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]` so non-nullable
  optionals are omitted when unset while required nullable properties retain
  explicit `null`.
- **Go:** Non-optional nullable fields omit `,omitempty` so explicit `null` is
  serialized on the wire, whereas optional fields preserve `,omitempty`.
- **Python / Rust / JSON Schema / Avro:** Respect the same optionality vs.
  nullability matrix across serializers and schema validators.
