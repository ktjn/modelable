# Polyglot Inventory Review Remediation Plan

**Target Baseline:** `Modelable v1.16.0` (`70ea1f1f62aa194051772e01be1cad436c9b55f9`)  
**Source Review:** [PR #935](https://github.com/ktjn/modelable/pull/935) (`reviews/polyglot-inventory-review/`)  
**Scope:** Root-cause remediation of findings `F-001` through `F-024` across 8 bounded PRs.

---

## PR Execution Roadmap (8 Dependency-Ordered Slices)

| PR | Scope & Findings | Primary Modules / Targets | Gate & System-Spec Impact | Approval Required? |
|---|---|---|---|---|
| **PR-1 (Active)** | **P0 Security, Parser/IR Soundness & Plan Performance** (`F-001`, `F-003`, `F-004` zip cap, `F-013`, `F-014`, `F-019`) | `registry/sources.py`, `validation/semantic.py`, `emitters/sql*.py`, `package_artifact.py`, `parser/transformer.py`, `compiler/render.py`, `expressions/cel.py`, `identity.py`, `compiler/workspace.py`, `facets.py`, `planner/plans.py` | Unpinned in `compilation.yaml`; must pass `ruff`, `mypy baseline`, `pytest`, `3` `system-spec` checks, and <1s plan benchmark | **No** (clear correctness & security bugs) |
| **PR-2** | **P0 Journal Confinement & Output Path Safety** (`F-001` output paths, `F-002`) | `operations/file_transaction.py`, `operations/compilation.py`, `emitters/*` path writer, TLC `CompilationProtocol.tla`, `MOD-COMP-06` | **Reopens `system-spec` `compilation.yaml` (`MOD-COMP-06`/`MOD-COMP-09`) & updates source pins** after maintainer verification (`AGENTS.md`) | Maintainer spec pin refresh on PR |
| **PR-3** | **P0 Privacy / Governance Fail-Closed Enforcement** (`F-005`, `F-012` multi-hop diffs) | `governance/checker.py`, `governance/por.py`, `planner/planner.py`, `compiler/workspace.py`, `compat/checker.py` | Fail-closed `@pii`/`secret` propagation across `where`, multi-hop projections, `auto reply`, grant principal match, PoR signing | **Yes (Decision #5)** |
| **PR-4** | **P1 Schema & Native Emitter Fixes** (`F-007`, `F-008`, `F-009` DDL bugs, `F-015` lowering) | `emitters/{_schema_mapping,json_schema,avro,typescript,rust,java,python,protobuf,sql,sql_plan,targets}.py` | Native toolchains (`tsc`, `cargo check`, `javac`, `py_compile`, `protoc`, `jsonschema`, `fastavro`, Postgres/ClickHouse container tests) | **No** (clear emitter bugs) |
| **PR-5** | **P1 Cross-Language Wire Conformance & Test Harness** (`F-006`, `F-024`) | `emitters/{typescript,csharp,go,python,rust,java}.py`, `docs/wire-format-contract.md`, polyglot round-trip CI suite | Breaking wire change for JS/TS `i64`/`decimal` strings + C#/Go/Python runtime parity | **Yes (Decision #3)** |
| **PR-6** | **P1 Compatibility Engine & Multi-Hop Impact** (`F-010`, `F-011`, `F-012`) | `compat/diff.py`, `compat/checker.py`, `commands/validate_compat.py` | Fix inverted `fwd_check`/`full_check`, directional request/reply rules, CEL/Protobuf/expression/default breaks, differential CI oracle | **No** |
| **PR-7** | **P1 Distributed Locks, SemVer Diamond & Resolver** (`F-016`, `F-017`, `F-018`) | `registry/{ids,enum_numbers,resolver,oci}.py`, `package_manifest.py`, `planner/lineage.py` | Decentralized IDs/tags, PubGrub single-version diamond resolver, open-range clamping on breaking bumps, cycle diagnostics, remove/implement `oci://` | **Yes (Decision #4)** |
| **PR-8** | **P2/P3/P4 Scale, Architecture, Scope Reduction & Browser Parity** (`F-020`, `F-021`, `F-022`, `F-023`) | `parser/parse.py`, `grammar/modelable.lark`, `language/workspace.py`, `lsp/server.py`, `browser/api.py`, `llm/*`, niche targets | Unambiguous LALR/RD parser, incremental LSP `<100ms`, `10k`-decl `<10s`, Plan-IR plugin dispatch, remove/isolate LLM/FHIR/MCP bloat, enforce DDD boundary contracts | **Yes (Decisions #1 & #2)** |

---

## Explicit Approval-Gated Architectural Decisions (APPROVED for Modelable 2.0.0)

All 5 architectural decisions were approved by the maintainer on 2026-12-13 targeting a new **`2.0.0` major release** on branch `release/2.0-remediation`:

1. **APPROVED (`2.0.0` breaking) — Contract Compiler Scope (`PR-8` / `F-021`):** Restrict cross-domain `ref<>` strictly to explicitly exported/published contracts (disallowing cross-domain references to internal models); release as a new `2.0.0` major version.
2. **APPROVED — Scope Reduction (`PR-8` / `F-023`, `F-004`):** Remove embedded `llm/*` / `workspace.mdl` `ai` config, `fhir-profile`, `mcp`, and unimplemented `oci://` stubs from core Modelable.
3. **APPROVED (`2.0.0` with legacy opt-in) — JSON Wire Encoding (`PR-5` / `F-006`):** Encode `i64` and `decimal` canonically as precision-safe strings across JSON/TypeScript targets by default, with an explicit opt-in option preserving legacy TS `number` encoding.
4. **APPROVED (`2.0.0` breaking) — Decentralized Wire Tagging (`PR-7` / `F-016`):** Retire global sequential Git lockfiles (`registry-ids.lock`, `enum-numbers.lock`, `.modelable/registry.db`) in favor of explicit author tags / domain-scoped namespaces in `2.0.0`.
5. **APPROVED — Fail-Closed Governance Default (`PR-3` / `F-005`):** Enforce fail-closed classification propagation across `where` clauses, multi-hop projections, grant principals, `auto projections` (`reply`/`event`), and PoR verification metadata by default.

---

## Global Definition of Done per PR

Every PR must pass from `cli/`:
1. `uv run ruff format .`
2. `uv run ruff check .`
3. `uv run python ../.github/scripts/check_mypy_baseline.py --baseline mypy-baseline.txt -- uv run mypy src/modelable --no-error-summary --show-error-codes`
4. `uv run pytest --tb=short` (including new targeted TDD tests)
5. Updated `CHANGELOG.md` under `## [Unreleased]`
6. `system-spec` validation (`inventory.yaml`, `compilation.yaml`, `compilation-contract-proposal.yaml`, and `whole-product.yaml` at `--stage architecture` / `verification`) plus `.githooks/pre-push` (`run_browser_playground.py`).
