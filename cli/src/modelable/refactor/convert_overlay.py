"""Convert a configured 2.x SQL TOML overlay into an equivalent 3.0
`mapping` declaration, written into the workspace, with the overlay key
removed from `modelable.toml` (migration plan M02, D1/D2).

Reuses C08's `overlay_conversion.convert_overlay_to_mapping` for the
translation itself; this module is the apply step C08 deliberately left
undone -- rendering the computed `MappingDecl`s into real source text,
removing the now-redundant `[[target]].overlay` key, and verifying SQL
output is byte-identical before and after (T13's mapping-over-overlay
priority means the newly added mapping already shadows the still-present
overlay, so removing the overlay key changes nothing observable).
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass
from pathlib import Path

from modelable.compiler.render import _indent, _render_mapping
from modelable.compiler.workspace import Workspace, WorkspaceDocumentSource, load_workspace, load_workspace_from_sources
from modelable.config import load_config
from modelable.diagnostics.model import render_diagnostic
from modelable.emitters.sql import emit_sql
from modelable.overlay_conversion import convert_overlay_to_mapping
from modelable.overlays import load_overlay
from modelable.parser.ir import MappingDecl
from modelable.parser.parse import parse_text
from modelable.refactor._projection_source_block import _domain_name, _offset


class ConvertOverlayError(ValueError):
    pass


@dataclass(frozen=True)
class ConvertOverlayResult:
    mdl_path: Path
    mdl_diff: str
    config_path: Path
    config_diff: str
    workspace: Workspace
    candidate_config_text: str


def _find_domain_insert_offset(sources_by_path: dict[Path, str], domain_name: str) -> tuple[Path, int]:
    for path, text in sources_by_path.items():
        tree = parse_text(text)
        for domain_node in tree.find_data("domain_decl"):
            if _domain_name(domain_node) != domain_name:
                continue
            lines = text.splitlines(keepends=True)
            end_offset = _offset(lines, domain_node.meta.end_line, domain_node.meta.end_column)
            return path, end_offset - 1
    raise ConvertOverlayError(f"domain '{domain_name}' not found")


def _remove_overlay_key(config_text: str, target_name: str) -> str:
    lines = config_text.splitlines(keepends=True)
    in_target = False
    target_name_literal = f'"{target_name}"'
    out: list[str] = []
    for text_line in lines:
        stripped = text_line.strip()
        if stripped.startswith("[[target]]"):
            in_target = False
        elif stripped.startswith("name") and target_name_literal in stripped:
            in_target = True
        if in_target and stripped.startswith("overlay") and "=" in stripped:
            continue
        out.append(text_line)
    return "".join(out)


def convert_overlay(root: Path, target_name: str) -> ConvertOverlayResult:
    root = Path(root)
    config = load_config(root)
    if config.path is None:
        raise ConvertOverlayError("no modelable.toml found under this workspace")
    overlay_rel = config.overlay_for_target(target_name)
    if overlay_rel is None:
        raise ConvertOverlayError(f"[[target]] '{target_name}' has no configured overlay")
    overlay_path = config.path.parent / overlay_rel
    document = load_overlay(overlay_path)
    if not document.target.startswith("sql-"):
        raise ConvertOverlayError(
            f"overlay target {document.target!r} is not a SQL target; only sql-* overlays are supported by this slice"
        )
    dialect = document.target.removeprefix("sql-")

    workspace = load_workspace(root)
    error_diagnostics = [d for d in workspace.errors if d.severity == "error"]
    if error_diagnostics:
        rendered = "; ".join(render_diagnostic(d) for d in error_diagnostics)
        raise ConvertOverlayError(f"workspace has validation errors: {rendered}")

    conversion = convert_overlay_to_mapping(document, workspace.mdl, mapping_name=f"{target_name}-overlay")
    if not conversion.complete:
        detail = "; ".join(
            f"{u.identity}{'#' + u.field_path if u.field_path else ''}: {u.key!r}" for u in conversion.untranslated
        )
        raise ConvertOverlayError(f"overlay has untranslatable option(s), not converting: {detail}")
    if not conversion.mappings:
        raise ConvertOverlayError("overlay has no effective difference from declaration defaults, nothing to convert")

    mappings_by_domain: dict[str, list[MappingDecl]] = {}
    for mapping in conversion.mappings:
        if mapping.for_declaration is None:
            raise ConvertOverlayError(f"mapping '{mapping.name}' has no 'for' declaration; cannot place it in a domain")
        domain_name = mapping.for_declaration.split(".", 1)[0]
        mappings_by_domain.setdefault(domain_name, []).append(mapping)

    sources_by_path = {source.path: source.text for source in workspace.sources if source.path is not None}
    candidate_text_by_path = dict(sources_by_path)
    for domain_name, mappings in mappings_by_domain.items():
        path, insert_offset = _find_domain_insert_offset(sources_by_path, domain_name)
        insertion_lines: list[str] = []
        for mapping in mappings:
            insertion_lines.append("")
            insertion_lines.extend(_indent(_render_mapping(mapping), 2))
        insertion_text = "\n".join(insertion_lines) + "\n"
        text = candidate_text_by_path[path]
        candidate_text_by_path[path] = text[:insert_offset] + insertion_text + text[insert_offset:]

    candidate_sources = [
        WorkspaceDocumentSource(path=path, uri=path.resolve().as_uri(), text=candidate_text_by_path[path])
        for path in sorted(candidate_text_by_path)
    ]
    candidate_workspace = load_workspace_from_sources(candidate_sources, config=config)
    candidate_errors = [d for d in candidate_workspace.errors if d.severity == "error"]
    if candidate_errors:
        rendered = "; ".join(render_diagnostic(d) for d in candidate_errors)
        raise ConvertOverlayError(f"conversion would produce an invalid workspace: {rendered}")

    original_artifacts = {a.ref: a for a in emit_sql(workspace, Path("convert-overlay-preview"), dialect, document)}
    candidate_artifacts = {
        a.ref: a for a in emit_sql(candidate_workspace, Path("convert-overlay-preview"), dialect, None)
    }
    mismatches: list[str] = []
    if original_artifacts.keys() != candidate_artifacts.keys():
        mismatches.append("artifact set changed")
    else:
        for ref, original_artifact in original_artifacts.items():
            candidate_artifact = candidate_artifacts[ref]
            if original_artifact.content != candidate_artifact.content:
                mismatches.append(f"{ref}: content differs")
            if original_artifact.warnings != candidate_artifact.warnings:
                mismatches.append(f"{ref}: warnings differ")
    if mismatches:
        raise ConvertOverlayError(
            "conversion would change generated SQL output, which M02 forbids: " + "; ".join(mismatches)
        )

    config_text = config.path.read_text(encoding="utf-8")
    candidate_config_text = _remove_overlay_key(config_text, target_name)

    changed_mdl_paths = [path for path in sources_by_path if sources_by_path[path] != candidate_text_by_path[path]]
    if len(changed_mdl_paths) != 1:
        raise ConvertOverlayError(
            "this slice only supports an overlay whose converted mappings all belong to one source file "
            f"(found {len(changed_mdl_paths)})"
        )
    mdl_path = changed_mdl_paths[0]
    mdl_diff = _build_diff(mdl_path, sources_by_path[mdl_path], candidate_text_by_path[mdl_path])
    config_diff = _build_diff(config.path, config_text, candidate_config_text)

    return ConvertOverlayResult(
        mdl_path=mdl_path,
        mdl_diff=mdl_diff,
        config_path=config.path,
        config_diff=config_diff,
        workspace=candidate_workspace,
        candidate_config_text=candidate_config_text,
    )


def apply_convert_overlay(root: Path, target_name: str) -> ConvertOverlayResult:
    result = convert_overlay(root, target_name)
    candidate_mdl_text = next(source.text for source in result.workspace.sources if source.path == result.mdl_path)
    original_mdl_bytes = result.mdl_path.read_bytes()
    original_config_bytes = result.config_path.read_bytes()
    try:
        result.mdl_path.write_text(candidate_mdl_text, encoding="utf-8", newline="\n")
        result.config_path.write_text(result.candidate_config_text, encoding="utf-8", newline="\n")
        reloaded = load_workspace(root)
        reload_errors = [d for d in reloaded.errors if d.severity == "error"]
        if reload_errors:
            rendered = "; ".join(render_diagnostic(d) for d in reload_errors)
            raise ConvertOverlayError(f"reloaded workspace has validation errors: {rendered}")
    except Exception:
        result.mdl_path.write_bytes(original_mdl_bytes)
        result.config_path.write_bytes(original_config_bytes)
        raise
    return result


def _build_diff(path: Path, original_text: str, candidate_text: str) -> str:
    diff = difflib.unified_diff(
        original_text.splitlines(keepends=True),
        candidate_text.splitlines(keepends=True),
        fromfile=str(path),
        tofile=str(path),
    )
    return "".join(diff)
