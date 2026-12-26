# Published toolkit 0.18.0 upgrade decision

- Date: 2026-12-26. Previous: [0.17.5 decision](toolkit-upgrade-0.17.5.md).
- Scope: replace the committed offline export `tools/system-spec` with PyPI `system-spec-ref==0.18.0` and revalidate every active specification. No specification, source binding or evidence pin changed for this toolkit upgrade.
- [Package receipt](evidence/toolkit-pypi-0.18.0.json): wheel SHA-256 matches the PyPI digest; all 121 exported files are byte-identical to the wheel's `system_spec_ref/toolkit/` entries (verified by comparing every file's SHA-256 against its wheel entry, with no file on either side unmatched); no vendor edits.

## Gate decision

| Review | Disposition |
|---|---|
| Stage validation | `inventory.yaml` (`inventory`), `compilation.yaml` (`verification`), `compilation-contract-proposal.yaml` (`architecture`) and `whole-product.yaml` (`architecture`, `verification`) report `VALID` with `--check-artifacts --root .` under the offline `tools/system-spec/reference-implementation/metamodel.py`, run through `.github/scripts/run_browser_playground.py`, and under the installed `0.18.0` CLI. No metadata migration required. |
| Schema and validator parity | `schema.json` is byte-identical to `0.17.5` (`ce3b0aea…`), so no specification metadata migration applies. `metamodel.py` changed (`cea225a1…` → `2207f276…`); `docs/superpowers/specs/system-spec/schema.json` continues to match the vendored `reference-implementation/schema.json`. |
| `COMPAT-10` (new) | Not applicable: no repository gate, hook or CI workflow runs `--compat`. The migration note's requirement to bump reported requirement versions therefore has nothing to act on here. |
| `--json` stage output (new advice) | Not applicable: `run_browser_playground.py` checks exit codes and parses only `git diff` output, never stage text. |
| `--check-drift` nested-block fix | Applies to this repository's own `.mdl` inputs (`constraint`, `reserved protobuf` blocks) but needs no action: no gate runs `--check-drift`. `Migrate: none`. |
| Upstream guidance change | `.github/skills/modelable/SKILL.md` now requires independently verified compatibility and publication evidence, and adds a "Before Publication" section (independent dialect validator, explicit `pick` allowlists, tracing classified data through predicates and indirect derivations). This is guidance for agents using the skill, not a validator rule, and no active specification records a compatibility or publication gate whose evidence it invalidates. Reviewing existing gate evidence against the strengthened guidance is recorded as an open obligation, not performed by this upgrade. |
| New upstream content | `bench/` (M0 agent benchmark), `examples/greenfield/lean/` and `.github/workflows/lean-pilot.yml` are vendored as exported. They are toolkit material only; no repository workflow references them. |
| Historical preservation | [Prior schema](evidence/schema-before-toolkit-0.18.0.json) and [prior manifest](evidence/adoption-before-toolkit-0.18.0.json) retain exact pre-upgrade bytes. [adoption.json](adoption.json) retains `previous_toolkit_0_17_5`, `previous_toolkit_0_17_4` and `previous_toolkit_0_5_0`; every earlier receipt, pin and capture decision is carried forward unrelabelled. |
| Boundaries | Installation and validation do not advance adoption levels, approve the contract proposal or replace native/manual gates. Toolkit version is separate from modeled `system.version`. |
