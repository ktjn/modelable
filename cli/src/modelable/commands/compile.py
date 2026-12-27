from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import click
from rich.console import Console
from rich.markup import escape

from modelable.commands.common import console, load_workspace_or_exit
from modelable.config import load_config
from modelable.diagnostics.model import render_diagnostic
from modelable.emitters.base import EmittedArtifact
from modelable.emitters.markdown import emit_markdown
from modelable.emitters.targets import get_codegen_target, list_implemented_codegen_targets
from modelable.emitters.typescript import use_legacy_numeric_json
from modelable.extensions import (
    ExtensionDescriptorError,
    validate_extension_admission,
)
from modelable.operations.compilation import (
    CompilationDiagnosticsError,
    CompilationError,
    CompilationEvent,
    CompilationRequest,
    CompilationService,
)
from modelable.operations.file_transaction import (
    FileTransactionCommittedError,
    FileTransactionError,
    LockContentionError,
)
from modelable.planner.protocol import PLAN_V1_SCHEMA
from modelable.registry.ids import RegistryIdLockContentionError


def register_compile_commands(cli_group: click.Group) -> None:
    cli_group.add_command(compile)
    cli_group.add_command(docs)


def _configured_out(config_root: Path, configured: Path | None) -> Path | None:
    """Resolve a `[generate.out]` entry against the configuration's own directory."""
    return None if configured is None else config_root / configured


@click.command()
@click.argument("source", default=".", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--target",
    default=None,
    type=click.Choice([target.name for target in list_implemented_codegen_targets()]),
    help=(
        "Artifact target to compile after registry indexing. Omit to build every target listed in "
        "[generate].targets in modelable.toml, each into its own subdirectory of --out."
    ),
)
@click.option(
    "--out",
    "out_dir",
    type=click.Path(path_type=Path),
    default=None,
    help="Directory for target artifacts.",
)
@click.option(
    "--registry",
    "registry_path",
    type=str,
    default=None,
    help="Path to the registry index file. Defaults to <source>/.modelable/registry.db.",
)
@click.option(
    "--snapshot",
    "snapshot_path",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=None,
    help="Validated local registry snapshot to use for offline external references.",
)
@click.option(
    "--registry-ids",
    "registry_ids_path",
    type=click.Path(path_type=Path),
    default=None,
    help="Path to the registry id allocation ledger. Defaults beside the source workspace.",
)
@click.option(
    "--allow-orphaned-registry-ids",
    is_flag=True,
    help="Tolerate ledger entries with no matching 'registry: true' declaration instead of erroring.",
)
@click.option(
    "--enum-numbers",
    "enum_numbers_path",
    type=click.Path(path_type=Path),
    default=None,
    help=(
        "Path to the enum number allocation ledger, used for Protobuf enum numbers and Rust "
        "enum discriminants. Defaults beside the source workspace."
    ),
)
@click.option(
    "--protobuf-numbers",
    "protobuf_numbers_path",
    type=click.Path(path_type=Path),
    default=None,
    help=("Path to the Protobuf message field number allocation ledger. Defaults beside the source workspace."),
)
@click.option(
    "--domain",
    "domains",
    multiple=True,
    default=(),
    help="Restrict compilation to the named domain(s) (repeatable). Omit to compile the whole workspace.",
)
@click.option(
    "--descriptor-set",
    "descriptor_set",
    is_flag=True,
    help="For protobuf and grpc targets, compile generated .proto files into descriptor .pb artifacts.",
)
@click.option(
    "--package",
    "package",
    type=str,
    default=None,
    help="Restrict output to the named package (from workspace package {} blocks). Omit to emit every package.",
)
@click.option(
    "--overlay",
    "overlay_path",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="Workspace overlay file for target-specific configuration.",
)
@click.option(
    "--usage-manifest",
    is_flag=True,
    help="Write a deterministic modelable-usage-manifest.json beside the target artifacts.",
)
@click.option(
    "--legacy-ts-numbers",
    is_flag=True,
    help="Opt in to legacy TypeScript numeric types for 64/128-bit integers and decimals.",
)
def compile(
    source: Path,
    target: str | None,
    out_dir: Path | None,
    registry_path: str | None,
    snapshot_path: Path | None,
    registry_ids_path: Path | None,
    allow_orphaned_registry_ids: bool,
    enum_numbers_path: Path | None,
    protobuf_numbers_path: Path | None,
    domains: tuple[str, ...],
    descriptor_set: bool,
    package: str | None,
    overlay_path: Path | None,
    usage_manifest: bool,
    legacy_ts_numbers: bool,
) -> None:
    """Compile Modelable definitions and write the local registry index."""
    try:
        source_root = source if source.is_dir() else source.parent
        resolved_registry = str(source_root / ".modelable" / "registry.db") if registry_path is None else registry_path
        cache_dir = (
            (source_root / ".modelable")
            if (registry_path is None or resolved_registry.startswith("oci://"))
            else Path(resolved_registry).parent
        )
        if registry_ids_path is None:
            legacy_ids = source_root / "registry-ids.lock"
            registry_ids_path = legacy_ids if legacy_ids.exists() else cache_dir / "registry-ids.lock"
        if enum_numbers_path is None:
            legacy_enums = source_root / "enum-numbers.lock"
            enum_numbers_path = legacy_enums if legacy_enums.exists() else cache_dir / "enum-numbers.lock"
        if protobuf_numbers_path is None:
            legacy_protobuf_numbers = source_root / "protobuf-numbers.lock"
            protobuf_numbers_path = (
                legacy_protobuf_numbers if legacy_protobuf_numbers.exists() else cache_dir / "protobuf-numbers.lock"
            )
        config = load_config(source_root)
        configured_out_dirs = config.generate_out_dirs()
        config_root = config.path.parent if config.path is not None else source_root
        if target is not None:
            # An explicit single target keeps the existing flat --out layout.
            configured_out = configured_out_dirs.get(target)
            resolved_out = out_dir if out_dir is not None else _configured_out(config_root, configured_out)
            build_targets: list[tuple[str, Path | None]] = [(target, resolved_out)]
        else:
            configured = config.generate_targets()
            if not configured:
                raise click.ClickException(
                    "modelable compile needs a target: pass --target, or list targets in "
                    "[generate].targets in modelable.toml."
                )
            # Each target writes its own modelable-artifact-manifest.json, so a
            # multi-target build gives each one its own subdirectory.
            base = out_dir or Path("./dist")
            build_targets = [
                (
                    name,
                    base / name
                    if out_dir is not None
                    else (_configured_out(config_root, configured_out_dirs.get(name)) or base / name),
                )
                for name in configured
            ]

        results = []
        with use_legacy_numeric_json(True if legacy_ts_numbers else None):
            for build_target, build_out_dir in build_targets:
                results.append(
                    CompilationService().execute_direct(
                        CompilationRequest(
                            source=source,
                            target=build_target,
                            out_dir=build_out_dir,
                            registry_path=resolved_registry,
                            snapshot_path=snapshot_path,
                            registry_ids_path=registry_ids_path,
                            allow_orphaned_registry_ids=allow_orphaned_registry_ids,
                            enum_numbers_path=enum_numbers_path,
                            protobuf_numbers_path=protobuf_numbers_path,
                            domains=domains,
                            descriptor_set=descriptor_set,
                            package=package,
                            overlay_path=overlay_path,
                            usage_manifest=usage_manifest,
                        )
                    )
                )
    except CompilationDiagnosticsError as error:
        for diagnostic in error.diagnostics:
            message = f"[red]ERROR[/red] {escape(render_diagnostic(diagnostic))}"
            if error.origin == "workspace":
                console.print(message, soft_wrap=True, emoji=False)
            else:
                console.print(message, emoji=False)
        sys.exit(1)
    except FileTransactionCommittedError as error:
        message = str(error)
        if error.written_paths:
            message += "\nWritten paths:\n" + "\n".join(f"- {path}" for path in error.written_paths)
        raise click.ClickException(message) from error
    except (
        CompilationError,
        FileTransactionError,
        LockContentionError,
        RegistryIdLockContentionError,
        OSError,
        json.JSONDecodeError,
        sqlite3.OperationalError,
    ) as error:
        raise click.ClickException(str(error)) from error

    if not resolved_registry.startswith("oci://"):
        registry_dir = Path(resolved_registry).parent
        if registry_dir.name == ".modelable":
            registry_dir.mkdir(parents=True, exist_ok=True)
            gitignore_path = registry_dir / ".gitignore"
            if not gitignore_path.exists():
                gitignore_path.write_text("*\n", encoding="utf-8")

    for result in results:
        for event in result.events:
            render_compilation_event(event, console)
    sys.exit(0)


def render_compilation_event(event: CompilationEvent, output_console: Console) -> None:
    if event.level == "ok":
        if event.content_hash is not None:
            output_console.print(f"[green]OK[/green] {event.message} [dim]{event.content_hash}[/dim]")
        else:
            output_console.print(f"[green]OK[/green] {event.message}")
    elif event.level == "warning":
        if event.message == "No artifacts generated." or event.message == "No .mdl files found.":
            output_console.print(f"[yellow]{event.message}[/yellow]")
        else:
            output_console.print(f"[yellow]WARN[/yellow] {event.message}")
    else:
        output_console.print(event.message)


@click.command()
@click.argument("source", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--out",
    "out_dir",
    type=click.Path(path_type=Path),
    default=None,
    help="Directory for generated documentation.",
)
def docs(source: Path, out_dir: Path | None) -> None:
    """Generate Markdown documentation from Modelable definitions at SOURCE."""
    workspace = load_workspace_or_exit(source)

    try:
        target_descriptor = get_codegen_target("markdown").extension_descriptor()
        validate_extension_admission(target_descriptor, workspace.mdl, plan_version=PLAN_V1_SCHEMA)
    except ExtensionDescriptorError as error:
        raise click.ClickException(str(error)) from error

    output = out_dir or Path("./dist/docs")
    output.mkdir(parents=True, exist_ok=True)
    artifacts = emit_markdown(workspace, output)
    for artifact in artifacts:
        assert isinstance(artifact.content, str)
        Path(artifact.path).write_text(artifact.content, encoding="utf-8")
        _print_artifact_result(artifact)
    if not artifacts:
        console.print("[yellow]No artifacts generated.[/yellow]")
    sys.exit(0)


def _print_artifact_result(artifact: EmittedArtifact) -> None:
    for warning in artifact.warnings:
        console.print(f"[yellow]WARN[/yellow] {warning}")
    console.print(f"[green]OK[/green] {artifact.path} [dim]{artifact.content_hash}[/dim]")
