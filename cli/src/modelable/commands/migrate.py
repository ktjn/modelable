from __future__ import annotations

from pathlib import Path

import click

from modelable.commands.common import console
from modelable.migration_manifest import build_migration_manifest, write_migration_manifest
from modelable.operations.compilation import CompilationError
from modelable.operations.file_transaction import FileTransactionError, LockContentionError
from modelable.registry.ids import RegistryIdLockContentionError


def register_migrate_commands(cli_group: click.Group) -> None:
    cli_group.add_command(migrate)


@click.command("migrate")
@click.argument("source", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--prepare",
    is_flag=True,
    help="Capture a 2.3.0 migration manifest under .modelable/migration/ ahead of a 3.0 upgrade.",
)
@click.option(
    "--target",
    "targets",
    multiple=True,
    required=True,
    help="Target to capture artifact/representation fingerprints for (repeatable).",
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
    targets: tuple[str, ...],
    registry_ids_path: Path | None,
    enum_numbers_path: Path | None,
    protobuf_numbers_path: Path | None,
    overlay_path: Path | None,
    domains: tuple[str, ...],
) -> None:
    """Prepare, preview or apply a 2.x -> 3.0 migration.

    Only ``--prepare`` is implemented today; ``--preview``/``--apply`` land with
    the 3.0 mapping and compiler tracks.
    """
    if not prepare:
        raise click.ClickException(
            "modelable migrate requires --prepare; --preview and --apply are not implemented yet."
        )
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
