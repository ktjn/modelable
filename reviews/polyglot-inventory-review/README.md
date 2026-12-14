# Polyglot Enterprise Inventory System Review

- **Reviewed Target:** `Modelable v1.16.0` ([../../](../../))
- **Reviewed Commit:** `70ea1f1f62aa194051772e01be1cad436c9b55f9`

## Contents

- [rereview-2.0.0.md](rereview-2.0.0.md) — Adversarial re-review of `Modelable v2.0.0` (`9a36c4a3`) against `v1.16.0` (`70ea1f1f`), updated `F-001`–`F-024` matrix, clean `small`–`stress` benchmarks, and updated `0`–`5` scorecard.
- [review-report.md](review-report.md) — Original `v1.16.0` architectural evaluation, capability matrix, `0`–`5` scorecard, benchmarks, 13 failure scenarios, 12 fundamental questions, alternatives comparison, P0–P4 roadmap, approval-gated decisions, and enterprise adoption verdict.
- [findings-ledger.md](findings-ledger.md) — consolidated root-cause findings ledger (`F-001`–`F-024`: 9 Critical, 14 High, 1 Medium) with 15-field evidence, reproduction steps, and acceptance criteria.
- [system-spec-feedback.md](system-spec-feedback.md) — onboarding spec gaps (`docs/superpowers/specs/system-spec/`) and public-safe feedback for upstream `system-spec-ref==0.17.5` and its `modelable` skill.
- [results/](results/) — Measured JSON outputs (`00_env.json` through `07b_benchmarks_clean.json`).
- [scripts/](scripts/) — Evaluation harnesses originally executed against an isolated scratch path (`BASE_DIR`); edit `BASE_DIR` / `MODELABLE_EXE` if re-running directly from this folder.
- [workspace/](workspace/) — Clean source `.mdl` models and config overlays (`full`, `polyglot-probe`, `polyglot-probe-wire`, `keyword-edge`, `hyphen-crash`) excluding derived `.modelable/` caches and lockfiles.
