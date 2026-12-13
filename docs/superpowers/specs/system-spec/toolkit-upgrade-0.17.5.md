# Published toolkit 0.17.5 upgrade decision

- Date: 2026-12-13. Previous: [0.17.4 decision](toolkit-upgrade-0.17.4.md).
- Scope: replace the committed offline export `tools/system-spec` with PyPI `system-spec-ref==0.17.5`, update agent wiring and provenance manifests, and revalidate every active specification. No specification or source binding changed for this toolkit upgrade.
- [Package receipt](evidence/toolkit-pypi-0.17.5.json): wheel SHA-256 matches PyPI; all 89 exported files are byte-identical to wheel entries; no vendor edits.

## Gate decision

| Review | Disposition |
|---|---|
| Stage validation | `inventory`, `compilation.yaml` (`verification`), `compilation-contract-proposal.yaml` (`architecture`) and `whole-product.yaml` (`architecture`, `verification`) report `VALID` with `--check-artifacts --root .` under both installed `0.17.5` (`system-spec`) and offline `tools/system-spec/reference-implementation/metamodel.py`. No metadata migration required (`Migrate: none`). |
| Schema and validator parity | `schema.json` and `metamodel.py` hashes are unchanged from `0.17.4`. |
| Upstream changes in 0.17.5 | Updated `.github/skills/modelable/SKILL.md` for Modelable 1.16.0 (`.mdl` change kinds, `modelable impact`, `validate-compat` exit codes, `selectolax<1` workaround removed), plus `CHANGELOG.md`, `archive/feedback/modelable-onboarding.md`, `reference-implementation/pyproject.toml`, and `reference-implementation/uv.lock`. |
| Historical preservation | [Prior schema](evidence/schema-before-toolkit-0.17.5.json) and [prior manifest](evidence/adoption-before-toolkit-0.17.5.json) retain exact pre-upgrade bytes. [adoption.json](adoption.json) retains `previous_toolkit_0_17_4` and `previous_toolkit_0_5_0`. |
| Boundaries | Installation and validation do not advance adoption levels, approve the contract proposal or replace native/manual gates. Toolkit version is separate from modeled `system.version`. |
