from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

CLI_QUALITY_COMMANDS = (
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
)

SYSTEM_SPEC_COMMANDS = (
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
)

DEPENDENCY_AUDIT_COMMANDS = (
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
)

WEB_COMMANDS = (
    ("web", ("npm", "ci")),
    ("web", ("npm", "run", "check")),
    ("web", ("npm", "test")),
    ("web", ("npm", "run", "build")),
    ("web", ("npm", "exec", "--", "playwright", "install", "chromium")),
    ("web", ("npm", "run", "test:e2e")),
    ("web", ("npm", "run", "check:budgets")),
)

VSCODE_COMMANDS = (
    ("vscode", ("npm", "ci")),
    ("vscode", ("npm", "run", "check")),
    ("vscode", ("npm", "run", "build")),
    ("vscode", ("npm", "test")),
    ("vscode", ("npm", "run", "package")),
)

RELEASE_COMMANDS = (("cli", ("uv", "run", "python", "../.github/scripts/run_release_preflight.py")),)

COMMANDS = (
    CLI_QUALITY_COMMANDS
    + SYSTEM_SPEC_COMMANDS
    + DEPENDENCY_AUDIT_COMMANDS
    + WEB_COMMANDS
    + VSCODE_COMMANDS
    + RELEASE_COMMANDS
)

DOCS_ONLY_PATH_PREFIXES = ("docs/",)
DOCS_ONLY_ROOT_FILES = frozenset({"README.md", "ROADMAP.md", "CHANGELOG.md", "CONTRIBUTING.md", "LICENSE"})


def is_docs_only(changed_paths: Sequence[str]) -> bool:
    """True when every changed path is documentation that no gate besides
    the system-spec artifact checks depends on. An empty diff counts as
    docs-only: there is nothing for the skippable groups to verify."""
    for path in changed_paths:
        normalized = path.replace("\\", "/")
        if normalized.startswith(DOCS_ONLY_PATH_PREFIXES):
            continue
        if normalized in DOCS_ONLY_ROOT_FILES:
            continue
        return False
    return True


def changed_paths_since(repo_root: Path, base_ref: str) -> list[str]:
    result = subprocess.run(
        ["git", "diff", "--name-only", f"{base_ref}..HEAD"],
        cwd=repo_root,
        check=True,
        capture_output=True,
        text=True,
    )
    return [line for line in result.stdout.splitlines() if line]


def external_commands() -> tuple[tuple[str, tuple[str, ...], dict[str, str]], ...]:
    return (
        (
            "cli",
            (
                "uv",
                "run",
                "--with",
                "datacontract-cli",
                "pytest",
                "tests/test_emit_odcs.py",
                "--tb=short",
                "-q",
            ),
            {"MODELABLE_DATACONTRACT_CLI": "1"},
        ),
        (
            "cli",
            ("uv", "run", "pytest", "tests/test_openmetadata_testcontainers.py", "--tb=short", "-q"),
            {"MODELABLE_OPENMETADATA_TESTCONTAINERS": "1"},
        ),
        (
            "cli",
            ("uv", "run", "pytest", "tests/test_openlineage_testcontainers.py", "--tb=short", "-q"),
            {"MODELABLE_OPENLINEAGE_TESTCONTAINERS": "1"},
        ),
    )


CommandRunner = Callable[..., object]
COMMAND_TIMEOUT_SECONDS = 20 * 60


def resolve_npm_executable() -> str:
    if sys.platform != "win32":
        return "npm"
    npm = shutil.which("npm.cmd")
    if npm is None:
        raise FileNotFoundError("npm.cmd was not found on PATH")
    return npm


def run_commands(
    *,
    repo_root: Path,
    runner: CommandRunner = subprocess.run,
    npm_executable: str | None = None,
    skip_install: bool = False,
    include_external: bool = True,
    command_timeout_seconds: float = COMMAND_TIMEOUT_SECONDS,
    changed_paths: Sequence[str] | None = None,
) -> None:
    npm = resolve_npm_executable() if npm_executable is None else npm_executable
    docs_only = changed_paths is not None and is_docs_only(changed_paths)
    commands = CLI_QUALITY_COMMANDS + SYSTEM_SPEC_COMMANDS if docs_only else COMMANDS
    for directory, command in commands:
        if skip_install and command == ("npm", "ci"):
            continue
        argv = [npm if value == "npm" else value for value in command]
        runner(
            argv,
            cwd=repo_root / directory,
            check=True,
            timeout=command_timeout_seconds,
        )
    if include_external and not docs_only:
        for ext_directory, ext_command, ext_command_env in external_commands():
            environment = os.environ.copy()
            environment.update(ext_command_env)
            runner(
                list(ext_command),
                cwd=repo_root / ext_directory,
                check=True,
                timeout=command_timeout_seconds,
                env=environment,
            )


def _parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the complete browser playground gate.")
    parser.add_argument(
        "--skip-install",
        action="store_true",
        help="skip npm ci when dependencies are already installed",
    )
    parser.add_argument(
        "--base-ref",
        default=None,
        help=(
            "git ref to diff against HEAD; when every changed path is documentation, "
            "skip the dependency audit, web, vscode, release-preflight and external groups"
        ),
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    repo_root = Path(__file__).resolve().parents[2]
    changed_paths = changed_paths_since(repo_root, args.base_ref) if args.base_ref else None
    run_commands(
        repo_root=repo_root,
        skip_install=args.skip_install,
        changed_paths=changed_paths,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
