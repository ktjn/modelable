from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.markup import escape

from modelable.compiler.workspace import load_workspace
from modelable.diagnostics.model import Diagnostic, render_diagnostic, render_diagnostic_location
from modelable.parser.ir import ParseError, VersionPinned
from modelable.registry.sources import SourceAdapter


def _encoding_safe_stream(stream: Any) -> Any:
    """Let a stream print characters its encoding cannot represent.

    A workspace's own text reaches the console verbatim -- a conversion diff, a
    `--dry-run` rewrite -- and on Windows a redirected stream defaults to
    cp1252, so a single `->` arrow in a comment aborted the whole command with
    `UnicodeEncodeError` after partial output. Found running
    `modelable migrate --preview > preview.txt` against a real consumer
    workspace, which is how migration evidence gets captured.

    `backslashreplace` rather than `replace`: a silently dropped character in a
    printed diff would misrepresent the source the diff claims to show.
    """
    reconfigure = getattr(stream, "reconfigure", None)
    if reconfigure is None:
        return stream
    try:
        reconfigure(errors="backslashreplace")
    except ValueError, OSError:  # pragma: no cover - stream without a text layer
        return stream
    return stream


class _EncodingSafeConsole(Console):
    """A console whose stream tolerates characters it cannot encode.

    The stream is resolved on every access rather than bound once, because
    rich's own `file` is lazy -- tests and embedders replace `sys.stdout` after
    this module is imported.
    """

    @property
    def file(self) -> Any:
        return _encoding_safe_stream(Console.file.fget(self))  # type: ignore[attr-defined]

    @file.setter
    def file(self, new_file: Any) -> None:
        Console.file.fset(self, new_file)  # type: ignore[attr-defined]


console = _EncodingSafeConsole()


def _group_repeated_diagnostics(
    diagnostics: list[Diagnostic],
) -> list[tuple[Diagnostic, list[str]]]:
    """Collapse diagnostics repeating one message, keeping the extra locations.

    A workspace-wide migration notice otherwise prints its full text once per
    annotation and buries every other diagnostic.
    """
    first: list[Diagnostic] = []
    repeats: dict[tuple[str, str], list[str]] = {}
    for diagnostic in diagnostics:
        key = (diagnostic.code, diagnostic.message)
        if key in repeats:
            repeats[key].append(render_diagnostic_location(diagnostic))
        else:
            repeats[key] = []
            first.append(diagnostic)
    return [(diagnostic, repeats[(diagnostic.code, diagnostic.message)]) for diagnostic in first]


def load_workspace_or_exit(
    path: Path,
    *,
    source_adapter: SourceAdapter | None = None,
    output_console: Console | None = None,
    quiet: bool = False,
) -> Any:
    """Load a workspace, printing diagnostics to ``output_console``.

    ``quiet`` suppresses warning (not error) text, for callers whose stdout is a
    machine-readable payload (e.g. ``--format json``) that warning text would corrupt.
    """
    output = output_console or console
    try:
        workspace = source_adapter.load(path) if source_adapter is not None else load_workspace(path)
    except FileNotFoundError:
        output.print("[yellow]No .mdl files found.[/yellow]")
        sys.exit(0)
    except ParseError as exc:
        output.print(f"[red]ERROR[/red] {escape(render_diagnostic(exc.diagnostic(path=str(path))))}", emoji=False)
        sys.exit(1)

    if workspace.errors:
        for diagnostic in workspace.errors:
            output.print(f"[red]ERROR[/red] {escape(render_diagnostic(diagnostic))}", soft_wrap=True, emoji=False)
        sys.exit(1)

    if not quiet:
        for diagnostic, extra_locations in _group_repeated_diagnostics(workspace.warnings):
            message = f"[yellow]WARNING[/yellow] {escape(render_diagnostic(diagnostic))}"
            if extra_locations:
                locations = ", ".join(escape(location) for location in extra_locations)
                message += f" (+{len(extra_locations)} more at: {locations})"
            output.print(message, soft_wrap=True, emoji=False)

    return workspace


def render_version_spec(version_spec: Any) -> str:
    kind = getattr(version_spec, "kind", None)
    if kind == "exact":
        return str(version_spec.version)
    if kind == "range":
        return f">={version_spec.min_inclusive}<{version_spec.max_exclusive}"
    if kind == "min":
        return f">={version_spec.min_inclusive}"
    if isinstance(version_spec, VersionPinned):
        return f"{version_spec.version}#{version_spec.content_hash}"
    return "?"
