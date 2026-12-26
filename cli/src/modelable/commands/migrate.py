from __future__ import annotations

from pathlib import Path

import click

from modelable.commands.common import console
from modelable.migration_manifest import build_migration_manifest, write_migration_manifest
from modelable.operations.compilation import CompilationError
from modelable.operations.file_transaction import FileTransactionError, LockContentionError
from modelable.refactor.plan_migration import preview_migration
from modelable.registry.ids import RegistryIdLockContentionError


def register_migrate_commands(cli_group: click.Group) -> None:
    cli_group.add_command(migrate)


@click.command("migrate")
@click.argument("source", default=".", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--prepare",
    is_flag=True,
    help="Capture a 2.3.0 migration manifest under .modelable/migration/ ahead of a 3.0 upgrade.",
)
@click.option(
    "--preview",
    "preview",
    is_flag=True,
    help=(
        "Discover and preview every projection-source-block, overlay and inline @wire conversion "
        "available today. Writes nothing."
    ),
)
@click.option(
    "--target",
    "targets",
    multiple=True,
    help="Target to capture artifact/representation fingerprints for (repeatable). Required for --prepare.",
)
@click.option(
    "--registry-ids",
    "registry_ids_path",
    type=click.Path(path_type=Path),
    default=None,
    help="Path to the registry id allocation ledger. Defaults beside the source workspace.",
)
@click.option(
    "--enum-numbers",
    "enum_numbers_path",
    type=click.Path(path_type=Path),
    default=None,
    help="Path to the enum number allocation ledger. Defaults beside the source workspace.",
)
@click.option(
    "--protobuf-numbers",
    "protobuf_numbers_path",
    type=click.Path(path_type=Path),
    default=None,
    help="Path to the Protobuf message field number allocation ledger. Defaults beside the source workspace.",
)
@click.option(
    "--overlay",
    "overlay_path",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="Workspace overlay file for target-specific configuration.",
)
@click.option(
    "--domain",
    "domains",
    multiple=True,
    default=(),
    help="Restrict capture to the named domain(s) (repeatable). Omit to capture the whole workspace.",
)
def migrate(
    source: Path,
    prepare: bool,
    preview: bool,
    targets: tuple[str, ...],
    registry_ids_path: Path | None,
    enum_numbers_path: Path | None,
    protobuf_numbers_path: Path | None,
    overlay_path: Path | None,
    domains: tuple[str, ...],
) -> None:
    """Prepare, preview or apply a 2.x -> 3.0 migration.

    ``--apply`` is not implemented yet; binding an explicit per-difference
    review/acceptance decision and an all-or-nothing rollback across every
    written file land with a later slice.
    """
    if preview:
        workspace_root = source if source.is_dir() else source.parent
        result = preview_migration(workspace_root.resolve())
        for entry in result.projection_conversions:
            identity = f"{entry.domain}.{entry.projection}@{entry.version}"
            if entry.ready:
                console.print(f"[green]READY[/green] {identity}")
                console.print(entry.diff_text or "", markup=False)
            else:
                console.print(f"[yellow]BLOCKED[/yellow] {identity}: {entry.error}")
        for overlay_entry in result.overlay_conversions:
            if overlay_entry.ready:
                console.print(f"[green]READY[/green] overlay for target '{overlay_entry.target}'")
                console.print(overlay_entry.mdl_diff_text or "", markup=False)
                console.print(overlay_entry.config_diff_text or "", markup=False)
            else:
                console.print(
                    f"[yellow]BLOCKED[/yellow] overlay for target '{overlay_entry.target}': {overlay_entry.error}"
                )
        for wire_entry in result.wire_conversions:
            identity = f"{wire_entry.domain}.{wire_entry.declaration}@{wire_entry.version}"
            if wire_entry.ready:
                console.print(f"[green]READY[/green] inline @wire on {identity}")
                console.print(wire_entry.diff_text or "", markup=False)
            else:
                console.print(f"[yellow]BLOCKED[/yellow] inline @wire on {identity}: {wire_entry.error}")
        console.print(
            f"[green]OK[/green] {result.ready_count} ready, {result.blocked_count} blocked; "
            "no files written (--apply is not implemented yet)"
        )
        return
    if not prepare:
        raise click.ClickException("modelable migrate requires --prepare or --preview; --apply is not implemented yet.")
    if not targets:
        raise click.ClickException("modelable migrate --prepare requires at least one --target.")
    try:
        manifest = build_migration_manifest(
            source,
            targets=targets,
            registry_ids_path=registry_ids_path,
            enum_numbers_path=enum_numbers_path,
            protobuf_numbers_path=protobuf_numbers_path,
            overlay_path=overlay_path,
            domains=domains,
        )
    except (CompilationError, FileTransactionError, LockContentionError, RegistryIdLockContentionError) as error:
        raise click.ClickException(str(error)) from error

    workspace_root = source if source.is_dir() else source.parent
    manifest_path = write_migration_manifest(workspace_root.resolve(), manifest)
    console.print(f"[green]OK[/green] wrote migration manifest [dim]{manifest_path}[/dim]")
