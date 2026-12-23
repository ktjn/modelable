# Modelable 3.0 delivery roadmap

Revision `3.0-draft.2` against 2.2.0 (`c5839beb`). The requester agreed to
D1–D9. G0 approval of the complete implementation baseline remains pending.
Keep 2.x releasable with its existing syntax, defaults and fixtures.
Preserve [product priorities and engineering gates](../../../ROADMAP.md).

## 1. Audit the language

- Map every grammar construct to its current behavior, affected consumers and proposed disposition in the [language audit](../specs/modelable-3.0-language-audit.md).
- Trace deferred syntax, external overlays, identity inputs and generated artifacts. Record uncertainties and migration risks.
- **Exit** — Check coverage against the grammar. Obtain requester decisions for each additional breaking change. Keep unresolved items visible.

## 2. Specify the language

- Extend the [design](../specs/modelable-3.0-design.md) with grammar, name resolution, precedence, failure diagnostics and migration rules for every affected construct.
- Walk through a minimal model, chained projections, multiple representations, file splits and a conflicting declaration. Compare boilerplate and behavior with 2.x.
- **Exit** — Requester reviews the language specification. Every audited construct has a destination or explicit rejection and migration guidance.

## 3. Specify compiler contracts and verification

- Follow [onboarding](../specs/system-spec/README.md) and the [feature workflow](../../../tools/system-spec/FEATURE.md). Allocate requirements to components, identify affected logical domains and follow [domain coordination](../../../tools/system-spec/DOMAIN-AGENTS.md) for multi-domain scope.
- Define semantic and mapping resolution, independent fingerprints, compatibility, persisted registry state, package and plan contracts. Specify version transitions for affected public protocols.
- Trace each requirement to positive, negative, boundary and integration cases with inputs, expected outcomes and verification methods. Review gaps, especially silent loss, conflicting rules, stale state and failed migration.
- **Exit** — Record requester approval of the complete versioned baseline, including architecture, requirements, verification cases, assumptions and scope. Resolve blockers before implementation. Reopen approval for material changes.

### G0 — Specification approval pending

- [x] Resolved the [open review items](../specs/modelable-3.0-design.md#g0-review-resolutions-approved-2026-12-22) (D1–D2 option vocabulary and diagnostics, D3–D7 document bounds/uniqueness/facets/allocation/identity-links/split-files/recovery, D5 semantic-vs-representation fingerprint split and Protobuf evidence hierarchy, D6 manifest schema and state machine, D8 protocol/target-alias/profile rules, D9 strict-mode warnings). Approved by requester ktjn, 2026-12-22, against revision `3.0-draft.3`.
- [x] Bound and implemented the first slice — [`modelable-3.0-c01.yaml`](../specs/system-spec/modelable-3.0-c01.yaml) (requirements `MOD-30-C01-*`, `MOD-30-C01A-*` against capabilities `migration-diagnostics` and `migration-prepare`) — C01 migration diagnostics (`MIGRATE` warnings for retired `@wire`/`@custom`/`generate {}`/`reserved protobuf {}`) and C01a `modelable migrate --prepare` manifest capture. Validated at `inventory`, `architecture` and `verification` stages with `system-spec-ref==0.17.5`; `cli/` suite green (2701 passed), ruff/mypy clean.
- [x] Bound and implemented the second slice — [`modelable-3.0-c02.yaml`](../specs/system-spec/modelable-3.0-c02.yaml) (requirements `MOD-30-C02-*` against capability `single-projection-source`) — a projection combining a legacy block source with an inline `from` now fails to parse instead of silently dropping the second source. Validated the same way.
- [x] Specified and implemented the C01a manifest contract for `modelable migrate --prepare` in 2.3.0: binds compiler revision, source/config/overlay fingerprints, target selections, dependency locks, resolved semantics, representation names, artifact fingerprints, Protobuf assignments and registry identities, per the approved D6 schema. Representation names/artifact fingerprints are file-path granularity today, not yet per-field — a known gap for a later slice.
- [x] Bound and implemented a narrow first cut of the third slice — [`modelable-3.0-c03.yaml`](../specs/system-spec/modelable-3.0-c03.yaml) (requirements `MOD-30-C03-*` against capability `mapping-declaration-parsing`) — the `mapping` declaration (named/versioned/unnamed, `for`, `naming`/`as`/`using`, parse-render-parse round-trip) now parses inside `domain {}`. Deliberately deferred from C03's full scope: the `document` value type and single/composite `@unique` (independent grammar additions with real emitter blast radius, not yet needed to prove the round-trip); resolving `for_declaration` against workspace declarations (C04's job); conflict checking (C06); emitter consumption (T01+).
- [x] Bound and implemented the fourth slice — [`modelable-3.0-c04.yaml`](../specs/system-spec/modelable-3.0-c04.yaml) (requirements `MOD-30-C04-*` against capability `mapping-target-resolution`) — a mapping's `for` target now resolves against the merged workspace (unqualified/qualified, any file order, cache-safe), with located `MAP-00x` errors for unknown declarations/versions/fields and for overlapping non-containing version-range conflicts between mappings. Deliberately deferred: applying a resolved mapping's options to any declaration's effective representation (C06) and emitter consumption (T01+); conflict diagnostics name mapping identities rather than source line/column since `MappingDecl` carries no position yet.
- [x] Bound and implemented the fifth slice — [`modelable-3.0-c05.yaml`](../specs/system-spec/modelable-3.0-c05.yaml) (requirements `MOD-30-C05-*` against capability `semantic-view-isolation`) — `Workspace.semantic_mdl` captures the merged, model-evolution-expanded workspace before the 2.x `@wire(json: "number")` lowering mutates fields, proving constraints/nested-object shape/lineage/selections are unaffected by an unrelated mapping's presence. A cheap upstream check skips the protective clone entirely when no semantic type could trigger the lowering, after an initial full-deep-copy approach regressed a 10k-declaration incremental-sync performance budget (1.5s vs 0.5s); the cheaper check brought the *added* cost to roughly zero, though that specific budget test is independently flaky on the current machine under load — reproduced identically against the pre-change commit, so not attributable to this slice. Deliberately still deferred: `document` value type and single/composite `@unique` (real emitter blast radius, needs its own slice with T02); auto-projection/enum-projection/selection expansion is not yet mirrored into `semantic_mdl`.
- [x] Bound and implemented the sixth slice — [`modelable-3.0-c06.yaml`](../specs/system-spec/modelable-3.0-c06.yaml) (requirements `MOD-30-C06-*` against capability `mapping-option-scope-resolution`) — a mapping's effective per-field name/using resolves through field/declaration → domain → built-in, with explicit `as` always winning over a computed naming convention; equal-scope conflicts reject naming both mappings; `using` is validated against a closed per-value-family vocabulary. Extracted `overlays.py`'s specificity/merge algorithm into a reusable `merge_scope_layers` function ahead of D2's overlay retirement, rather than duplicating it. Deliberately deferred: semantic-type scope and workspace scope have no grammar yet (no `for <semantic type>` target, no top-level non-domain mapping), so only the scopes that exist today are resolved.
- [x] Bound and implemented the seventh slice — [`modelable-3.0-c07.yaml`](../specs/system-spec/modelable-3.0-c07.yaml) (requirements `MOD-30-C07-*` against capability `mapping-selection`) — when several named mappings target the same declaration/target (a default plus a named alternative, or two versions sharing a name), one is now explicitly selected via `CompilationRequest.mapping_selection` (`Name`/`Name@version`); switching and switching back reproduces the original result; an unknown name/version or an ambiguous bare name fails without substituting a different mapping. `registry.mapping_resolver.explain_target_mapping` is the reusable query for a future `modelable explain`/browser surface. Deliberately deferred: no CLI `--mapping` flag and no `modelable explain` command, since nothing consumes a selection during emission yet (T01+) — a no-op flag would violate "no construct without implemented behavior."
- [x] Bound and implemented the eighth slice — [`modelable-3.0-c08.yaml`](../specs/system-spec/modelable-3.0-c08.yaml) (requirements `MOD-30-C08-*` against capability `overlay-to-mapping-conversion`) — `overlay_conversion.convert_overlay_to_mapping` converts a 2.x TOML overlay into one `mapping` per concrete declared version, matching `resolve_overlay`'s own outcome exactly for wildcard/range/exact selectors including overlapping ranges; `table`/`column` (the only overlay keys any shipped emitter reads) convert to a new declaration-level `as` (added to the grammar — C03 only had field-level `as`) and field-level `as`; every other key is reported untranslated, never dropped; equal-specificity conflicts still raise. Deliberately not wired to any CLI command; `overlays.py`/`config.py`/`operations/compilation.py`'s live overlay loading is untouched, gated on every caller migrating first (M07).
- [x] Bound and implemented the ninth slice — [`modelable-3.0-c09.yaml`](../specs/system-spec/modelable-3.0-c09.yaml) (requirements `MOD-30-C09-*` against capability `rust-integer-representation-losslessness`) — fixes a pre-existing, continuous-gate bug (not 3.0-gated): an unsized `int` field's `@wire(rust.type: ...)` override to an unsigned or narrower Rust type is now rejected unless an explicit `constraint { min, max }` proves losslessness; `samples/mvp/customer.mdl`'s documented `loyaltyPoints`/`u64` mismatch no longer exists (the override was removed rather than adding a constraint, since that would have broken the markdown target's missing `constraints` capability — found and fixed three other pre-existing test fixtures with the same unconstrained pattern along the way). Deliberately deferred: semantic-type-declaration-level `rust.type` (no constraint storage exists there) and a projection's direct-mapped field (no constraint inheritance from the source model exists yet).
- [x] Bound and implemented the tenth slice — [`modelable-3.0-c10.yaml`](../specs/system-spec/modelable-3.0-c10.yaml) (requirements `MOD-30-C10-*` against capability `semantic-only-signature`) — `registry.signature.compute_semantic_only_signature` computes a model/projection/semantic-type/enum-projection's canonical signature from C05's `semantic_mdl` view, delegating to the unchanged 2.x rendering functions; provably unaffected by `@wire(json: "number")` lowering or a mapping's presence, while still changing on a real constraint edit. Existing 2.x signature functions are untouched, so previously captured/pinned signatures resolve exactly as before. Deliberately deferred: wiring this into registry/snapshot pinning or compatibility checking, and deciding when it becomes authoritative, is separately scoped work.
- [x] Bound and implemented the eleventh slice — [`modelable-3.0-c11.yaml`](../specs/system-spec/modelable-3.0-c11.yaml) (requirements `MOD-30-C11-*` against capability `migration-identity-links`) — new `registry/identity_links.py` records the G0-approved append-only `.modelable/migration/identity-links.json` format; `registry.resolver.resolve_declaration_with_migration_links` resolves a retired 2.x identity through a recorded link, never substituting a declaration for an unlinked unknown reference. Most of "cannot reassign registry IDs or silently rewrite history" turned out to already be enforced by existing, pre-3.0 code (`registry/ids.py` orphan preservation, `registry/snapshot.py`'s `_reject_mutable_identity_replacements`) — added regression tests confirming both under the migration scenario rather than reimplementing them. Deliberately deferred: only exact/pinned version references redirect through a link (not ranges); nothing yet writes `identity-links.json` automatically — that's the future `modelable migrate --apply` (M01–M06).
- [x] Bound and implemented the twelfth slice — [`modelable-3.0-c12.yaml`](../specs/system-spec/modelable-3.0-c12.yaml) (requirements `MOD-30-C12-*` against capability `protobuf-field-number-allocation`) — new `registry/protobuf_numbers.py` allocates deterministic, persisted Protobuf field numbers for model and projection declarations, mirroring `registry/enum_numbers.py`'s pattern exactly: first-seen-in-version-history ordering, `rename` operations carry a field's number forward, removed fields become permanent reservations, and reintroducing a removed or explicitly `reserved protobuf {}`-reserved name is rejected (`ProtobufFieldNumberConflictError`). Added `MissingFieldNumberEvidenceError` for the D5 evidence-hierarchy case: a field disappearing between versions with no persisted ledger and no `reserved protobuf {}` block recorded as evidence fails allocation rather than silently risking a collision with a number retired before any lock file existed. Reuses `RegistryIdLock`'s existing generic locking (no new locking code); `registry/enum_numbers.py` and the semantic-type registry-ID ledger remain untouched and fully independent. Deliberately deferred to T21 (per the roadmap's own dependency table): wiring this allocator into `emitters/protobuf.py`'s/`emitters/protobuf_plan.py`'s positional field numbering, `CompilationRequest`, and the CLI — this slice provides the allocator and lockfile format only.
- [x] Bound and implemented the thirteenth slice — [`modelable-3.0-c13.yaml`](../specs/system-spec/modelable-3.0-c13.yaml) (requirements `MOD-30-C13-*` against capability `mapping-representation-diff`) — new `compat/mapping_diff.py` compares a resolved `mapping` target's effective per-field name/encoding across two workspace revisions or mapping selections, reporting `name_changed`/`using_changed` and fingerprinting the resolved representation; the same declaration/version's `compute_semantic_only_signature` (C10) is provably unchanged by a representation-only rename, while the existing, untouched `compat.diff.compare_model_versions`/`is_field_change_breaking` still flags a removed required field as breaking. Covers both models and a derived projection. Deliberately deferred: wiring this comparison into `compat/targets.py`'s `TargetCompatibilityReport`, `compat/policy.py`'s per-target thresholds, or any CLI/`modelable explain` output — this slice provides the comparison and fingerprint only.
- C03a still needs its own requirement IDs and contracts bound before implementation starts — it was skipped in slice order (D4/D7 ownership/access/storage/APIs work with real emitter blast radius) and will be picked up after C15.
- Remaining PRs (C14–C15, T01–T27, M01–M12) still need their own requirement IDs and contracts bound the same way before their implementation starts; this is not yet a complete versioned baseline.
- Record requester, revision, approved scope, cases and outstanding assumptions. No implementation until approval of the complete applicable baseline. A separately scoped change such as C01 needs its own complete approval to proceed early. Agreement on projection syntax alone does not clear G0.
- Assign an accountable agent per affected logical domain for multi-domain work. Record shared contract ownership, provider and consumer revisions, allowed paths, integration checks and unmet obligations. Accept the provider return before dependent changes. Reopen affected approvals if requirements or contracts change.

### Decision and verification index

Use the [design cases](../specs/modelable-3.0-design.md#proposed-verification-cases) for cross-track checks. Row-specific regressions extend these cases.

| Decision | Provider and consumer slices | Evidence required |
|---|---|---|
| D1 · MDL mappings, `as` names, `using` representations, idiomatic defaults | C03–C07, T01–T02, T06–T25, M02 | V1–V2 · file independence, precedence, naming, conflicts |
| D2 · Convert and remove TOML overlays | C08, T04, T13–T14, M02, M07 | V2 · equivalent representation and legacy input rejection |
| D3 · `document`, semantic uniqueness, lossless conversions | C03, C05, C09, T02, T04, M02, M04 | V3 · boundary failures and semantic identity |
| D4 · Inline projection sources, presets, `@generated`, typed facets, retired forms | C02, C03a, C05, T03–T05, M01, M03, M07 | V4 · lineage, exclusions and no silent loss |
| D5 · Separate identities and compatibility dimensions, historical links, durable field numbers | C10–C15, T21–T24, M04, Q02 | V5 · offline history, allocation and independent break reports |
| D6 · Prepare, preview, review differences, apply, optional split and recovery | C01a, C02, C09, M01–M07, Q01 | V6 · independent per-workspace evidence and rollback |
| D7 · Ownership, access, storage, APIs and TOML generation | C03a, C04, T03–T05, T23, M03–M04 | V7 · versioned policies, physical indexes, delivery and build settings |
| D8 · Selection, inspection, plans, incremental builds and package reuse | C07, C14–C15, T01, T26–T27, M08–M11 including M08a and M08b, Q02 | V8 · host parity, provenance, invalidation and locked replay |
| D9 · Warnings, freeze, transition and release | C01, C01a, M07, M12, Q01–Q03 | V9 · verified migration of every known consumer and stable release qualification |

Use [inventory](../specs/system-spec/inventory.yaml) component IDs. `semantic-toolchain` owns C, T and conversion logic. `native-cli` and `browser-facade` consume the shared contracts for selection, inspection and host diagnostics. `desktop-language-server` owns language services. `browser-playground` and `vscode-extension` consume the respective host services. Recheck these draft allocations against changed paths at G0. Q01–Q03 integrate the returns across components.

## 4. Deliver in dependency order

Before the full horizontal rollout below, land one vertical slice end to end — a chained projection through a named JSON mapping, JSON Schema and Rust emitters, independent semantic and representation fingerprints, and a 2.3→3.0 migration of that one case — to validate the cross-component contract (C03–C07, one target pair from T01–T27, M01–M02, M05–M06) before extending to every target.

| Track | Entry and handoff |
|---|---|
| [Compiler C01–C15, including C01a and C03a](modelable-3.0-compiler.md) | After G0, stage 2.3.0 diagnostics and baseline preparation. Pass the approved 3.0 resolved contract, allocation fixtures and compatibility cases to T01. |
| [Targets T01–T27](modelable-3.0-targets.md) | Follow row dependencies. T27 consolidates direct and plan output comparisons, policy checks and unsupported cases for M01. |
| [Migration and authoring M01–M12, including M08a and M08b](modelable-3.0-migration.md) | Run M01–M06 then M08–M12. Align CLI, browser, LSP and VS Code. Hand off original and migrated fixtures, commands and host evidence to Q01. Hold M07 for consumer verification. |
| Qualification Q01–Q03 | Run Q01 and Q02 against all consumers. After their verified return, complete M07, then Q03 with final regression checks. |

For every PR use [onboarding](../specs/system-spec/README.md) context, impact, plan, scope and return checks with applicable shared-path allowances. Confirm the expected test failure first, implement and rerun. Record the revision, commands, results, skips and remaining obligations against requirements. Obtain independent review and recheck fixes. Update `CHANGELOG.md` under Unreleased for user-facing changes.

### Release sequence

| Milestone | Required evidence |
|---|---|
| 2.2.x | Maintenance on protected `main`. Capture representative inputs, names, generated bytes, registry records and allocation evidence. |
| 2.3.0 | Ship C01 and C01a through reviewed PRs to `main`. Record warning coverage and unchanged 2.2 outputs. Freeze new 2.x language features. Run `modelable migrate --prepare` for every existing workspace before upgrading. |
| Local 3.0 builds | Small reviewed PRs target `next`. Migrate all controlled consumers using pinned builds. Complete the [consumer checks](#consumer-checks) before M07 under [architecture §14.5](../../architecture.md#145-wire-migration). No public prereleases, parallel playground or legacy compiler fallback. |
| 3.0.0 | Verify Q03 and requester acceptance. Merge `next` through a reviewed release PR to protected `main` after local and required Build checks. Recheck release artifacts and use the existing stable pipeline. Retire 2.x after verified migration without an extended support period. |

### Consumer checks

1. The known-consumer inventory is Scalable and Observable. Record each workspace revision, 2.3.0 manifest in `.modelable/migration/`, local candidate revision and verification commands for both plus every captured workspace. Results are pending.
2. Preview against the matching manifest. Missing, stale or incomplete evidence requires fresh preparation on 2.3.0. Record each intentional difference, reviewer and decision against the exact comparison. No blanket bypass. Block writes on unresolved differences or failed checks.
3. Apply the migration, run the consumer's build and tests, and record Q01 recovery and Q02 compatibility results. Require a verified result for every entry before M07. Reopen affected entries on input or candidate changes.

On failed qualification stop promotion, preserve the failed revision and evidence, and keep the last stable artifacts available. Rehearse restoring isolated 2.x source, configuration and lock copies without rewriting published registry history. Return failures to the owning slice and reopen G0 for changed contracts.

## 5. Qualify and accept

| PR | Failing case and focused command from `cli/` | Work and exit |
|---|---|---|
| Q01 · Migration rehearsal | Inject an interrupted multi-file conversion and a stale source. `uv run pytest --tb=short tests/test_extract_enum.py tests/test_compilation_cleanup_outcome.py tests/test_compilation_service.py` | Extend M06 coverage using isolated source, overlay and lock copies. Verify original bytes and unrelated edits survive recovery, or surface explicit recovery failure. Reopen the preserved workspace under 2.x. Repeat a successful migration twice with no second diff. |
| Q02 · Cross-host contracts | Exercise an unrelated mapping edit, a breaking target edit and a semantic change. `uv run pytest --tb=short tests/test_browser_conformance.py tests/test_golden_artifacts.py tests/test_wire_golden.py tests/test_target_compatibility.py` | Compare native and browser results on shared cases with fixed allocations and offline inputs. Require equivalent split and combined outputs, distinct compatibility outcomes, no unexplained golden changes and M09–M11 editor evidence. |
| Q03 · Release artifacts | Add a regression for inconsistent package versions or missing release content. `uv run pytest --tb=short tests/test_release_metadata.py tests/test_release_preflight.py tests/test_release_workflow.py` | After M07 repeat consumer checks and Q01–Q02 on the final candidate. Verify all targets, migrated samples, migration guidance and editor evidence. Run `uv run python ../.github/scripts/run_release_preflight.py`. Verify wheel, sdist, VSIX, manifest, checksums, consistent versions and all gates below before release acceptance. |

### Repository gates

Before each commit from `cli/`, follow [AGENTS.md](../../../AGENTS.md). Review automatic formatting and investigate baseline shifts. Regenerate golden artifacts only for approved differences with `uv run python scripts/write_golden_artifacts.py --output tests/golden/artifacts` and review the diff before repeating checks.

```powershell
uv run ruff format .
uv run ruff check .
uv run python ../.github/scripts/check_mypy_baseline.py --baseline mypy-baseline.txt -- uv run mypy src/modelable --no-error-summary --show-error-codes
uv run pytest --tb=short
```

From the repository root before each commit, verify system-spec 0.17.5 and all three existing gates. Investigate stale source or evidence pins before proceeding.

```powershell
system-spec --version
system-spec docs/superpowers/specs/system-spec/inventory.yaml --stage inventory --check-artifacts --root .
system-spec docs/superpowers/specs/system-spec/compilation.yaml --stage verification --check-artifacts --root .
system-spec docs/superpowers/specs/system-spec/compilation-contract-proposal.yaml --stage architecture --check-artifacts --root .
```

Before an authorized push, configure `git config core.hooksPath .githooks` at the root and let the clean-tree hook run `uv run --project cli python .github/scripts/run_browser_playground.py`. Stop on any failed or incomplete local gate. Record the PR's required GitHub Build separately. Keep main protected and PR-only.

**Exit** — Resolve unexplained differences and unmet requirements. Record final requester acceptance against the approved revision. Archive completed plans and specs after merge to main.
