from __future__ import annotations

import importlib.util
import subprocess
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).parents[2] / ".github" / "scripts" / "run_browser_playground.py"
EXPECTED_NPM_CMD_CALLS = [
    ("cli", ("uv", "run", "ruff", "check", ".")),
    ("cli", ("uv", "run", "ruff", "format", "--check", ".")),
    (
        "cli",
        (
            "uv",
            "run",
            "python",
            "../.github/scripts/check_mypy_baseline.py",
            "--baseline",
            "mypy-baseline.txt",
            "--",
            "uv",
            "run",
            "mypy",
            "src/modelable",
            "--no-error-summary",
            "--show-error-codes",
        ),
    ),
    (
        "cli",
        (
            "uv",
            "run",
            "pytest",
            "--tb=short",
            "--cov=modelable",
            "--cov-report=term-missing",
            "--cov-report=xml",
        ),
    ),
    (
        "cli",
        (
            "uv",
            "run",
            "python",
            "../.github/scripts/check_coverage_ratchet.py",
            "--coverage-xml",
            "coverage.xml",
            "--baseline",
            "coverage-baseline.txt",
        ),
    ),
    (
        ".",
        (
            "uv",
            "run",
            "--project",
            "cli",
            "python",
            "tools/system-spec/reference-implementation/metamodel.py",
            "docs/superpowers/specs/system-spec/inventory.yaml",
            "--stage",
            "inventory",
            "--check-artifacts",
            "--root",
            ".",
        ),
    ),
    (
        ".",
        (
            "uv",
            "run",
            "--project",
            "cli",
            "python",
            "tools/system-spec/reference-implementation/metamodel.py",
            "docs/superpowers/specs/system-spec/compilation.yaml",
            "--stage",
            "verification",
            "--check-artifacts",
            "--root",
            ".",
        ),
    ),
    (
        ".",
        (
            "uv",
            "run",
            "--project",
            "cli",
            "python",
            "tools/system-spec/reference-implementation/metamodel.py",
            "docs/superpowers/specs/system-spec/compilation-contract-proposal.yaml",
            "--stage",
            "architecture",
            "--check-artifacts",
            "--root",
            ".",
        ),
    ),
    (
        ".",
        (
            "uv",
            "run",
            "--project",
            "cli",
            "python",
            "tools/system-spec/reference-implementation/metamodel.py",
            "docs/superpowers/specs/system-spec/whole-product.yaml",
            "--stage",
            "architecture",
            "--check-artifacts",
            "--root",
            ".",
        ),
    ),
    (
        ".",
        (
            "uv",
            "run",
            "--project",
            "cli",
            "python",
            "tools/system-spec/reference-implementation/metamodel.py",
            "docs/superpowers/specs/system-spec/whole-product.yaml",
            "--stage",
            "verification",
            "--check-artifacts",
            "--root",
            ".",
        ),
    ),
    (
        "cli",
        (
            "uv",
            "export",
            "--no-emit-project",
            "--format",
            "requirements-txt",
            "-o",
            "audit-requirements.txt",
        ),
    ),
    (
        "cli",
        (
            "uv",
            "run",
            "--with",
            "pip-audit",
            "pip-audit",
            "--strict",
            "--progress-spinner",
            "off",
            "-r",
            "audit-requirements.txt",
        ),
    ),
    ("web", ("npm.cmd", "ci")),
    ("web", ("npm.cmd", "run", "check")),
    ("web", ("npm.cmd", "test")),
    ("web", ("npm.cmd", "run", "build")),
    ("web", ("npm.cmd", "exec", "--", "playwright", "install", "chromium")),
    ("web", ("npm.cmd", "run", "test:e2e")),
    ("web", ("npm.cmd", "run", "check:budgets")),
    ("vscode", ("npm.cmd", "ci")),
    ("vscode", ("npm.cmd", "run", "check")),
    ("vscode", ("npm.cmd", "run", "build")),
    ("vscode", ("npm.cmd", "test")),
    ("vscode", ("npm.cmd", "run", "package")),
    ("cli", ("uv", "run", "python", "../.github/scripts/run_release_preflight.py")),
]


def _load_runner() -> ModuleType:
    spec = importlib.util.spec_from_file_location("run_browser_playground", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_runs_every_command_in_order_with_platform_safe_argv() -> None:
    module = _load_runner()
    calls: list[tuple[tuple[str, ...], Path, bool, float]] = []

    def fake_run(command: Sequence[str], *, cwd: Path, check: bool, timeout: float) -> None:
        assert isinstance(command, list)
        calls.append((tuple(command), cwd, check, timeout))

    module.run_commands(
        repo_root=SCRIPT.parents[2],
        runner=fake_run,
        npm_executable="npm.cmd",
        include_external=False,
    )

    expected = [
        (command, SCRIPT.parents[2] / directory, True, module.COMMAND_TIMEOUT_SECONDS)
        for directory, command in EXPECTED_NPM_CMD_CALLS
    ]
    assert calls == expected


def test_skip_install_omits_all_npm_ci_commands() -> None:
    module = _load_runner()
    calls: list[tuple[str, ...]] = []

    def fake_run(command: Sequence[str], *, cwd: Path, check: bool, timeout: float) -> None:
        calls.append(tuple(command))

    module.run_commands(
        repo_root=SCRIPT.parents[2],
        runner=fake_run,
        npm_executable="npm",
        skip_install=True,
        include_external=False,
    )

    assert ("npm", "ci") not in calls
    assert ("npm", "run", "package") in calls
    assert calls[-1] == ("uv", "run", "python", "../.github/scripts/run_release_preflight.py")
    assert len(calls) == len(module.COMMANDS) - 2


def test_stops_immediately_when_a_command_fails() -> None:
    module = _load_runner()
    calls: list[tuple[tuple[str, ...], Path, bool, float]] = []

    def fake_run(command: Sequence[str], *, cwd: Path, check: bool, timeout: float) -> None:
        calls.append((tuple(command), cwd, check, timeout))
        if len(calls) == 3:
            raise subprocess.CalledProcessError(1, command)

    with pytest.raises(subprocess.CalledProcessError):
        module.run_commands(
            repo_root=SCRIPT.parents[2],
            runner=fake_run,
            npm_executable="npm.cmd",
            include_external=False,
        )

    expected = [
        (command, SCRIPT.parents[2] / directory, True, module.COMMAND_TIMEOUT_SECONDS)
        for directory, command in EXPECTED_NPM_CMD_CALLS
    ]
    assert calls == expected[:3]
    assert not any(call in calls for call in expected[3:])


def test_passes_configured_timeout_to_each_command() -> None:
    module = _load_runner()
    timeouts: list[float] = []

    def fake_run(command: Sequence[str], *, cwd: Path, check: bool, timeout: float) -> None:
        del command, cwd, check
        timeouts.append(timeout)

    module.run_commands(
        repo_root=SCRIPT.parents[2],
        runner=fake_run,
        npm_executable="npm",
        skip_install=True,
        include_external=False,
        command_timeout_seconds=1.5,
    )

    assert timeouts == [1.5] * (len(module.COMMANDS) - 2)


def test_resolves_npm_cmd_with_shutil_which_on_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_runner()
    lookups: list[str] = []

    def fake_which(executable: str) -> str:
        lookups.append(executable)
        return "C:\\Program Files\\nodejs\\npm.cmd"

    monkeypatch.setattr(module.sys, "platform", "win32")
    monkeypatch.setattr(module.shutil, "which", fake_which)

    assert module.resolve_npm_executable() == "C:\\Program Files\\nodejs\\npm.cmd"
    assert lookups == ["npm.cmd"]


def test_external_commands_require_validator_and_set_smoke_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    module = _load_runner()
    monkeypatch.setenv("MODELABLE_FHIR_VALIDATOR_JAR", "C:\\tools\\validator_cli.jar")

    commands = module.external_commands()

    assert len(commands) == 4
    assert commands[0][2] == {"MODELABLE_DATACONTRACT_CLI": "1"}
    assert commands[-1][2] == {
        "MODELABLE_FHIR_VALIDATOR": "1",
        "MODELABLE_FHIR_VALIDATOR_JAR": "C:\\tools\\validator_cli.jar",
    }
