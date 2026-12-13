from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / ".github" / "scripts" / "run_tla_verification.py"
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "formal-verification.yml"


def _load_runner() -> ModuleType:
    spec = importlib.util.spec_from_file_location("run_tla_verification", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_default_specs_include_lifecycle_and_compilation_protocol_configs() -> None:
    module = _load_runner()
    specs = [(model.as_posix(), cfg.as_posix()) for model, cfg in module.DEFAULT_SPECS]

    assert ("formal/tla/ModelLifecycle.tla", "formal/tla/ModelLifecycle.cfg") in specs
    for cfg_name in (
        "A_no_faults.cfg",
        "B_rollback_may_fail.cfg",
        "C_crash.cfg",
        "D_all_faults_safety.cfg",
    ):
        assert (
            "docs/superpowers/specs/system-spec/evidence/formal/CompilationProtocol.tla",
            f"docs/superpowers/specs/system-spec/evidence/formal/{cfg_name}",
        ) in specs

    for model, cfg in module.DEFAULT_SPECS:
        assert (REPO_ROOT / model).is_file()
        assert (REPO_ROOT / cfg).is_file()


def test_formal_verification_workflow_triggers_on_compilation_and_ledger_paths() -> None:
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    expected = {
        "formal/**",
        "docs/superpowers/specs/system-spec/evidence/formal/**",
        "cli/src/modelable/operations/compilation.py",
        "cli/src/modelable/operations/file_transaction.py",
        "cli/src/modelable/registry/ids.py",
        "cli/src/modelable/registry/enum_numbers.py",
        ".github/scripts/run_tla_verification.py",
        ".github/workflows/formal-verification.yml",
    }
    assert expected <= set(workflow[True]["pull_request"]["paths"])
    assert expected <= set(workflow[True]["push"]["branches"] and workflow[True]["push"]["paths"])
