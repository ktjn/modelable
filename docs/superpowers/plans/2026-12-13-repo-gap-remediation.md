# Repository Gap Remediation Plan

- Date: 2026-12-13
- Scope: Address gaps identified in the repository review across broken CI/release-workflow tests, Rust union capability admission, undocumented/SQL-injectable runtime adapter removal, system-spec artifact freshness, gate/formal/coverage blind spots, incremental target capability parity, and local-state/frontend hardening.
- Explicitly deferred (non-goals):
  - OCI package distribution (`modelable package push`/`pull`, `cli/src/modelable/registry/oci.py`), package attestations, and OCI TLA+ package resolution (`ROADMAP.md` P0/P1).
  - Streaming runtime/materialization, live catalog publishing, and VS Code Marketplace publishing.
  - Whole-product Level 3 release acceptance (requires maintainer-defined performance/scalability/observability budgets and manual WebGPU/WebLLM conformance).
- Accepted defaults:
  - Remove `modelable runtime`, `PostgresAdapter`, and `psycopg[binary]` to align with `README.md` / `ROADMAP.md` and eliminate raw SQL interpolation.
  - Keep `.github/workflows/validate.yml` browser-build-only (`test_validation_workflow_is_build_only`), and enforce `system-spec` + TLC checks in `.github/scripts/run_browser_playground.py`.
  - Fix Rust `unions` immediately in Phase 1; handle broader target capability parity incrementally in Phase 4.

## Phase 1 — Immediate Broken Tests, Rust Union Bug & Runtime Removal

- Fix Dependabot-broken exact action version pins in `cli/tests/test_release_workflow.py` (`actions/setup-node@v7`, `astral-sh/setup-uv@v10`, `actions/checkout@v7` prefix checks while retaining `_assert_workflow_actions_are_pinned`).
- Fix Rust `union<discriminator>` support:
  - Add `"unions"` to `rust` in `cli/src/modelable/emitters/targets.py`.
  - Implement `kind == "union"` rendering and nested `definitions` header scanning in `cli/src/modelable/emitters/rust_plan.py` matching `cli/src/modelable/emitters/rust.py`.
  - Add TDD tests in `cli/tests/test_emit_rust_union_types.py` (CLI `compile --target rust`, projection plan rendering, collision detection) and `cli/tests/test_extension_capabilities.py` (Rust admitted, Avro/TypeScript rejected).
- Remove `modelable runtime`:
  - Delete `cli/src/modelable/commands/runtime.py`, `cli/src/modelable/runtime/**`, and `cli/tests/test_postgres_adapter.py`.
  - Unregister `register_runtime_commands` in `cli/src/modelable/cli.py`.
  - Remove `psycopg[binary]>=3.2` and `psycopg.*` mypy override from `cli/pyproject.toml`, and update `cli/uv.lock` via `uv lock` (retain `psycopg` in `cli/tests/test_browser_packaging.py` forbidden imports).
  - Add CLI regression test confirming `modelable runtime` is unregistered.
- Add `CHANGELOG.md` entries under `## [Unreleased]`.
- Exit criteria: `ruff format --check .`, `ruff check .`, `check_mypy_baseline.py`, and full `pytest` pass from `cli/`.

## Phase 2 — System-Spec Hashes, Evidence & README Diagram

- Verify `c4a3beb0` diff on `cli/src/modelable/operations/compilation.py` preserves modeled contract clauses.
- Re-run the bounded characterization suite in `docs/superpowers/specs/system-spec/README.md` on clean `HEAD` and record fresh source-bound evidence (retaining historical evidence untouched).
- Refresh `subject_bindings` hashes and evidence in `compilation.yaml`, `compilation-contract-proposal.yaml`, `whole-product.yaml`, and `adoption.json`.
- Update `inventory.yaml` version (`1.15.1` -> current) and regenerate the verbatim Mermaid diagram in `README.md` via `system-spec docs/superpowers/specs/system-spec/inventory.yaml --diagram`.
- Align installed `system-spec` CLI (`0.17.4`) or follow `tools/system-spec/WIRING.md` fresh-export upgrade to `0.17.5`.
- Exit criteria: all five `system-spec ... --check-artifacts --root .` commands and offline `tools/system-spec/reference-implementation/metamodel.py` pass with exit code `0`.

## Phase 3 — Gate, Formal Verification & Coverage Ratchet Blind Spots

- Add offline `metamodel.py --check-artifacts --root .` checks to `.github/scripts/run_browser_playground.py` and update `cli/tests/test_browser_playground_runner.py`.
- Extend `.github/scripts/run_tla_verification.py` and `.github/workflows/formal-verification.yml` to verify `docs/superpowers/specs/system-spec/evidence/formal/CompilationProtocol.tla` across its 4 `.cfg` configs and trigger on `operations/{compilation,file_transaction}.py` and `registry/{ids,enum_numbers}.py`.
- Expand `cli/coverage-baseline.txt` to include `operations/compilation.py`, `operations/file_transaction.py`, `extension_host.py`, `registry/snapshot.py`, `browser/api.py`, and `lsp/server.py`, and fix its broken `docs/correction-and-capability-plan.md` reference.
- Remove orphaned `.github/scripts/detect_validate_surfaces.py` and `cli/tests/test_validate_surface_detection.py`.
- Exit criteria: `test_browser_playground_runner.py`, `test_release_workflow.py`, `check_coverage_ratchet.py`, and `run_tla_verification.py` pass.

## Phase 4 — Target Capability Parity & Emitter Consistency

- Incrementally audit and enable `composite-keys`, `enum-projections`, and `constraints` across targets whose emitters cleanly support them (starting with the 6 language targets plus `json-schema`, `openapi`, `sql-postgres`, `sql-clickhouse`), adding cross-surface conformance fixtures.
- Replace raw `ORDER BY tuple(); -- TODO: set ORDER BY for production use` in `cli/src/modelable/emitters/sql.py` and `cli/src/modelable/emitters/sql_plan.py` with an explicit `EMIT` diagnostic when no key/sort-order exists, and regenerate golden artifacts if needed.
- Document the exact per-target capability matrix in `docs/compiler-reference.md` and update `CHANGELOG.md`.
- Exit criteria: `test_extension_capabilities.py`, `test_golden_artifacts.py`, and conformance tests pass and match `modelable capabilities`.

## Phase 5 — Local-State, Persistence & Static-Check Hardening

- Make `LocalRegistry.push`/`pull` (`cli/src/modelable/registry/local.py`) and `build_registry` (`cli/src/modelable/registry/index.py`) atomic via temp-file + `os.replace`.
- Harden `RegistryIdLock` stale-lock reclamation (`cli/src/modelable/registry/ids.py`) and add a targeted test for enum-ledger changes between `preview` and `apply`.
- Flush pending debounced workspace saves on unmount (or test/document) in `web/src/usePersistentWorkspace.ts`, verify `vite-plugin-pwa` update behavior while dirty in `web/vite.config.ts`, and reconcile `docs/playground-design.md` store list with code.
- Retire empty `cli/mypy-baseline.txt` ratchet wrapper if redundant and add a linter/formatter check to `web/` and `vscode/` `check` scripts wired into `run_browser_playground.py`.
- Exit criteria: full `run_browser_playground.py` gate passes (Python, web vitest + Playwright E2E, VS Code `npm test`, release preflight).

## Phase 6 — System-Spec Acceptance Track (Maintainer-Gated)

- Run VS Code extension-host suite and bind passing evidence to `MOD-PROD-06` in `whole-product.yaml`.
- Map `registry/snapshot.py` and browser AI/worker lifetimes, complete `MOD-ADOPT-03` data classification review, and record `formal_assessment` on components.
- Decide maintainer disposition on `compilation-contract-proposal.yaml` (2.0 failure catalog) and define measurable performance/scalability/observability budgets (`MOD-ADOPT-02`) to retire open waivers before Level 3 acceptance.
- Run manual real-model WebLLM chat conformance (`npm run test:e2e:manual` in `web/`) on WebGPU hardware.
