from __future__ import annotations

from pathlib import Path

import click
from rich.markup import escape

from modelable.commands.common import console
from modelable.migration_manifest import build_migration_manifest, write_migration_manifest
from modelable.operations.compilation import CompilationError
from modelable.operations.file_transaction import FileTransactionError, LockContentionError
from modelable.refactor.apply_migration import MigrationApplyError, apply_migration
from modelable.refactor.compare_migration_manifest import (
    MigrationManifestComparisonError,
    compare_against_manifest,
)
from modelable.refactor.convert_generate import ConvertGenerateError
from modelable.refactor.convert_wire import ConvertWireError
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
    "--apply",
    "apply_",
    is_flag=True,
    help=(
        "Apply every discovered conversion whose difference was accepted with --accept. "
        "Writes nothing unless every entry is ready and accepted."
    ),
)
@click.option(
    "--accept",
    "accept",
    multiple=True,
    help=(
        "Acceptance key of one reviewed representation difference, as printed by --preview (repeatable). "
        "A key is bound to that exact comparison and stops matching on any drift."
    ),
)
@click.option(
    "--compare",
    "compare",
    is_flag=True,
    help=(
        "Compare the workspace against its captured migration manifest, reporting any drifted field. Writes nothing."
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
    compare: bool,
    apply_: bool,
    accept: tuple[str, ...],
    targets: tuple[str, ...],
    registry_ids_path: Path | None,
    enum_numbers_path: Path | None,
    protobuf_numbers_path: Path | None,
    overlay_path: Path | None,
    domains: tuple[str, ...],
) -> None:
    """Prepare, compare, preview or apply a 2.x -> 3.0 migration.

    ``--apply`` requires every discovered difference to be accepted by its key
    from ``--preview``. A key is bound to that exact comparison, so any drift
    invalidates it. There is deliberately no ``--force``.
    """
    if compare:
        workspace_root = source if source.is_dir() else source.parent
        try:
            comparison = compare_against_manifest(workspace_root.resolve())
        except MigrationManifestComparisonError as exc:
            raise click.ClickException(str(exc)) from exc
        if comparison.clean:
            console.print("[green]OK[/green] workspace matches its captured migration manifest")
            return
        console.print(
            f"[yellow]DRIFT[/yellow] {len(comparison.drifted_fields)} field(s) differ from the captured manifest:"
        )
        for field_name in comparison.drifted_fields:
            console.print(f"  - {field_name}")
        raise click.ClickException(
            "record each intentional difference against this exact comparison, with reviewer and decision, "
            "before any write; there is no blanket bypass"
        )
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
            subject = "semantic " if wire_entry.scope == "semantic" else ""
            if wire_entry.ready and wire_entry.review_artifacts:
                console.print(f"[yellow]NEEDS REVIEW[/yellow] inline @wire on {subject}{identity}")
                console.print(wire_entry.diff_text or "", markup=False)
                console.print("  changes generated output for:")
                for artifact in wire_entry.review_artifacts:
                    console.print(f"    {escape(artifact)}")
            elif wire_entry.ready:
                console.print(f"[green]READY[/green] inline @wire on {subject}{identity}")
                console.print(wire_entry.diff_text or "", markup=False)
            else:
                console.print(f"[yellow]BLOCKED[/yellow] inline @wire on {subject}{identity}: {wire_entry.error}")
            if wire_entry.ready:
                console.print(f"  accept with: --accept {wire_entry.acceptance_key}")
        for generate_entry in result.generate_conversions:
            scopes = ", ".join(generate_entry.scopes)
            if generate_entry.ready:
                console.print(f"[green]READY[/green] inline `generate {{}}` in {escape(scopes)}")
                console.print(generate_entry.diff_text or "", markup=False)
            else:
                console.print(
                    f"[yellow]BLOCKED[/yellow] inline `generate {{}}` in {escape(scopes)}: "
                    f"{escape(generate_entry.error or '')}"
                )
        for spelling_entry in result.document_spelling_conversions:
            files = ", ".join(path.name for path in spelling_entry.files)
            subject = f"`json` value type in {escape(files)} ({spelling_entry.occurrences} occurrence(s))"
            if spelling_entry.ready:
                console.print(f"[green]READY[/green] {subject}")
                console.print(spelling_entry.diff_text or "", markup=False)
            else:
                console.print(f"[yellow]BLOCKED[/yellow] {subject}: {escape(spelling_entry.error or '')}")
        for reservation_entry in result.reservation_conversions:
            subject = ", ".join(
                f"{domain}.{name}@{version}" for domain, name, version in reservation_entry.declarations
            )
            if reservation_entry.ready:
                console.print(f"[green]READY[/green] `reserved protobuf {{}}` on {escape(subject)}")
                console.print(reservation_entry.diff_text or "", markup=False)
            else:
                console.print(
                    f"[yellow]BLOCKED[/yellow] `reserved protobuf {{}}` on {escape(subject)}: "
                    f"{escape(reservation_entry.error or '')}"
                )
        console.print(f"[green]OK[/green] {result.ready_count} ready, {result.blocked_count} blocked; no files written")
        return
    if apply_:
        workspace_root = source if source.is_dir() else source.parent
        try:
            applied = apply_migration(workspace_root.resolve(), accept=accept)
        except (MigrationApplyError, ConvertWireError, ConvertGenerateError) as exc:
            raise click.ClickException(str(exc)) from exc
        for conversion in applied.applied:
            identity = f"{conversion.domain}.{conversion.declaration}@{conversion.version}"
            paths = ", ".join(str(path) for path in conversion.changed_paths)
            console.print(f"[green]APPLIED[/green] {identity} [dim]{paths}[/dim]")
        count = len(applied.applied)
        if applied.generate is not None:
            paths = ", ".join(str(path) for path in applied.generate.changed_paths)
            applied_targets = ", ".join(applied.generate.targets)
            moved = escape("generate {} -> [generate]")
            console.print(f"[green]APPLIED[/green] {moved} ({escape(applied_targets)}) [dim]{paths}[/dim]")
            count += 1
        for file_conversion in applied.file_conversions:
            paths = ", ".join(str(path) for path in file_conversion.changed_paths)
            console.print(f"[green]APPLIED[/green] {escape(file_conversion.label)} [dim]{paths}[/dim]")
            count += 1
        console.print(f"[green]OK[/green] applied {count} conversion(s)")
        return
    if not prepare:
        raise click.ClickException("modelable migrate requires --prepare, --preview, --compare or --apply.")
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
