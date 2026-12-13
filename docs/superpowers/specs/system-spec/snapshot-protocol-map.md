# Registry snapshot protocol map (bounded)

- Source: read from [snapshot.py](../../../../cli/src/modelable/registry/snapshot.py). Observed behavior only; covers local snapshot locking, content-addressed objects, verification, staging, and policy-gated updates.
- Authority: existing source, schemas, and native CLI tests. Extends whole-product discovery under `MOD-ADOPT-04`.
- **Not mapped:** external Git/OCI/Apicurio/OpenLineage source protocols and package attestation publishing remain open under `MOD-ADOPT-04`.

## Formats and storage layout (`SnapshotPaths`)

| Path / Constant | Value / Role |
|---|---|
| `LOCK_FORMAT` / `LEGACY_LOCK_FORMAT` | `"modelable.lock/v1"` and `"modelable.registry.lock.v1"` (`SUPPORTED_LOCK_FORMATS`) |
| `OBJECT_FORMAT` | `"modelable.registry.object.v1"` |
| `SnapshotPaths.lock` | `<output_dir>/registry.lock` (deterministic sorted JSON with trailing newline) |
| `SnapshotPaths.objects` | `<output_dir>/registry/objects/<content_hash>.json` (content-addressed JSON payloads) |
| Retained blocked candidates | `<output_dir>/registry/candidates/<sha256_of_lock>/` via `_retain_candidate` when `RegistryPolicyError` blocks an update |

## Operations and state transitions

| Operation | Observed behavior |
|---|---|
| `resolve_workspace_snapshot` | Rejects workspaces with validation errors; writes content-addressed `model`, `projection`, `semantic`, and `enum_projection` objects; checks `_reject_mutable_identity_replacements` unless overridden; serializes extension pins, usage manifest (`compiled` or `derived`), generation fingerprints, ID/enum allocations, optional lifecycle metadata, and resolved package manifests; writes `registry.lock` atomically via `_atomic_write_json` (`.registry.lock.tmp-<pid>` + `os.replace`). |
| `verify_snapshot` | Validates `registry.lock` deterministic formatting, `SUPPORTED_LOCK_FORMATS`, lifecycle metadata, `usage_source`, extension pins, object file presence/signatures/content hashes, allocations, imports, and package entries. |
| `load_snapshot_workspace` / `load_workspace_with_snapshot` | Calls `verify_snapshot` first; reconstructs `Workspace` offline from verified object payloads (and optionally composes local documents via `render_mdl`). |
| `load_snapshot_usage_manifest` | Calls `verify_snapshot`; returns validated `usage` manifest only when `usage_source == "compiled"`, else `None`. |
| `diff_workspace_snapshot` | Builds temporary candidate (`allow_mutable_identity_replacements=True`) and compares via `diff_snapshot_paths` without mutating `<output_dir>`. |
| `preview_workspace_snapshot` | Stages and verifies a temporary candidate, enforces `_reject_mutable_identity_replacements`, and returns `(SnapshotDiff, object_count)` without mutating `<output_dir>`. |
| `update_workspace_snapshot` | Stages in a temporary directory, runs `verify_snapshot` and `_reject_mutable_identity_replacements`, computes `diff_snapshot_paths`, evaluates `RegistryPolicyEvaluator` (`BlockedActionPolicy` / `ConfiguredRegistryPolicy`). If blocked, retains candidate directory and raises `RegistryPolicyError`. Otherwise copies missing objects into `registry/objects` and atomically replaces `registry.lock` via `.registry.lock.tmp-<pid>` + `os.replace`; unlinks newly copied objects on exception. |
| `prune_snapshot` / `snapshot_status` | `prune_snapshot` verifies the lock first and deletes unreferenced `registry/objects/*.json` files; `snapshot_status` returns lock path, object count, validity boolean, and verification errors. |

## Validation and error invariants

- Strict JSON decoding uses `_load_json_document` with `_reject_duplicate_keys` and `_reject_non_finite`, rejecting duplicate object keys and `NaN`/`Infinity`.
- Existing locks with `packages` or `lifecycle` metadata require explicit `--package-manifest` or `--lifecycle` arguments on update/preview/diff.
- Once an identity exists in `registry.lock`, `_reject_mutable_identity_replacements` forbids replacing its `signature` / `content_hash`.
