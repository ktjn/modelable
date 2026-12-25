from __future__ import annotations

import re
from pathlib import Path

import click

from modelable.commands.common import console, load_workspace_or_exit
from modelable.refactor.explain_declaration import ExplainDeclarationError, explain_declaration

_DECLARATION_PATTERN = re.compile(r"^(?P<domain>[^.]+)\.(?P<name>[^@]+)@(?P<version>\d+)$")


def register_explain_commands(cli_group: click.Group) -> None:
    cli_group.add_command(explain)


def _parse_declaration(value: str) -> tuple[str, str, int]:
    match = _DECLARATION_PATTERN.match(value)
    if match is None:
        raise click.ClickException(f"DECLARATION must look like 'domain.Name@version', got {value!r}")
    return match.group("domain"), match.group("name"), int(match.group("version"))


@click.command("explain")
@click.argument("declaration")
@click.argument("source", default=".", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--target",
    "target",
    default=None,
    help="Narrow to one target's resolved mapping. Omit to show every target with an explicit mapping configured.",
)
def explain(declaration: str, source: Path, target: str | None) -> None:
    """Explain DECLARATION's ('domain.Name@version') semantic signature and
    effective per-target mapping resolution (name, using, origin)."""
    domain_name, decl_name, version = _parse_declaration(declaration)
    workspace = load_workspace_or_exit(source)
    try:
        result = explain_declaration(workspace, domain_name, decl_name, version, target=target)
    except ExplainDeclarationError as exc:
        raise click.ClickException(str(exc)) from exc

    console.print(f"[bold]Semantic[/bold] {result.domain}.{result.declaration}@{result.version}")
    console.print(f"  signature: [dim]{result.semantic_signature}[/dim]")
    if not result.targets:
        console.print("  no target has an explicit mapping configured for this declaration")
    for target_explanation in result.targets:
        console.print(f"[bold]Representation[/bold] target={target_explanation.target}")
        for field_name, (values, provenance) in sorted(target_explanation.fields.items()):
            console.print(f"  {field_name}:")
            for key, value in sorted(values.items()):
                origin = provenance.get(key, "default")
                console.print(f"    {key} = {value!r} [dim](origin: {origin})[/dim]")
