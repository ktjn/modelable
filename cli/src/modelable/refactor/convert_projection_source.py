"""Convert a projection's legacy `{ from ... }` block source form into
Modelable 3.0's inline `from ...` form (migration plan M01, D1/D6).

Purely a syntactic rewrite: the grammar already parses both forms to the
same `source_clause` IR node (`parser/transformer.py::projection_decl`),
so this module only removes the wrapping braces found by
`_projection_source_block.find_projection_source_block` -- nothing else in
the file changes, and lineage/output are verified identical before and
after via the same byte-for-byte target-emitter comparison A2 already
uses for `expand_version`/`compact_version`.
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass
from pathlib import Path

from modelable.compiler.workspace import Workspace, WorkspaceDocumentSource, load_workspace, load_workspace_from_sources
from modelable.diagnostics.model import render_diagnostic
from modelable.parser.ir import ParseError
from modelable.refactor._projection_source_block import find_projection_source_block
from modelable.refactor._target_emitters import TARGET_EMITTERS


class ConvertProjectionSourceError(ValueError):
    pass


@dataclass(frozen=True)
class ConvertProjectionSourceResult:
    written_path: Path
    diff_text: str
    workspace: Workspace


def convert_projection_source(root: Path, domain: str, projection: str, version: int) -> ConvertProjectionSourceResult:
    try:
        workspace = load_workspace(root)
    except ParseError as exc:
        raise ConvertProjectionSourceError(str(exc)) from exc
    error_diagnostics = [d for d in workspace.errors if d.severity == "error"]
    if error_diagnostics:
        rendered = "; ".join(render_diagnostic(d) for d in error_diagnostics)
        raise ConvertProjectionSourceError(f"workspace has validation errors: {rendered}")

    domain_def = next((d for d in workspace.mdl.domains if d.name == domain), None)
    if domain_def is None:
        raise ConvertProjectionSourceError(f"domain '{domain}' not found")
    if not any(v.version == version for v in domain_def.projections.get(projection, [])):
        raise ConvertProjectionSourceError(f"{domain}.{projection}@{version}: projection version not found")

    sources_by_path = {source.path: source.text for source in workspace.sources if source.path is not None}
    try:
        span = find_projection_source_block(sources_by_path, domain, projection, version)
    except ValueError as exc:
        raise ConvertProjectionSourceError(str(exc)) from exc

    original_text = sources_by_path[span.path]
    candidate_text = original_text[: span.block_start] + span.inner_text + original_text[span.block_end :]
    candidate_text_by_path = dict(sources_by_path)
    candidate_text_by_path[span.path] = candidate_text

    candidate_sources = [
        WorkspaceDocumentSource(path=path, uri=path.resolve().as_uri(), text=candidate_text_by_path[path])
        for path in sorted(candidate_text_by_path)
    ]
    candidate_workspace = load_workspace_from_sources(candidate_sources)
    candidate_errors = [d for d in candidate_workspace.errors if d.severity == "error"]
    if candidate_errors:
        rendered = "; ".join(render_diagnostic(d) for d in candidate_errors)
        raise ConvertProjectionSourceError(f"conversion would produce an invalid workspace: {rendered}")

    _assert_identical_target_outputs(workspace, candidate_workspace)

    diff_text = _build_diff(span.path, original_text, candidate_text)
    return ConvertProjectionSourceResult(written_path=span.path, diff_text=diff_text, workspace=candidate_workspace)


def apply_convert_projection_source(
    root: Path, domain: str, projection: str, version: int
) -> ConvertProjectionSourceResult:
    result = convert_projection_source(root, domain, projection, version)
    candidate_text = next(source.text for source in result.workspace.sources if source.path == result.written_path)
    original_bytes = result.written_path.read_bytes()
    try:
        result.written_path.write_text(candidate_text, encoding="utf-8", newline="\n")
        reloaded = load_workspace(root)
        reload_errors = [d for d in reloaded.errors if d.severity == "error"]
        if reload_errors:
            rendered = "; ".join(render_diagnostic(d) for d in reload_errors)
            raise ConvertProjectionSourceError(f"reloaded workspace has validation errors: {rendered}")
    except Exception:
        result.written_path.write_bytes(original_bytes)
        raise
    return result


def _assert_identical_target_outputs(original: Workspace, candidate: Workspace) -> None:
    mismatches: list[str] = []
    for target_name, emitter in TARGET_EMITTERS.items():
        out_dir = Path("convert-projection-source-preview")
        try:
            original_artifacts = {a.ref: a for a in emitter(original, out_dir)}  # type: ignore[operator]
            candidate_artifacts = {a.ref: a for a in emitter(candidate, out_dir)}  # type: ignore[operator]
        except Exception as exc:
            raise ConvertProjectionSourceError(f"target '{target_name}' failed to generate: {exc}") from exc
        if original_artifacts.keys() != candidate_artifacts.keys():
            mismatches.append(f"{target_name}: artifact set changed")
            continue
        for ref, original_artifact in original_artifacts.items():
            candidate_artifact = candidate_artifacts[ref]
            if original_artifact.content != candidate_artifact.content:
                mismatches.append(f"{target_name}:{ref} content differs")
            if original_artifact.warnings != candidate_artifact.warnings:
                mismatches.append(f"{target_name}:{ref} warnings differ")
    if mismatches:
        raise ConvertProjectionSourceError(
            "conversion would change generated output, which M01 forbids: " + "; ".join(mismatches)
        )


def _build_diff(path: Path, original_text: str, candidate_text: str) -> str:
    diff = difflib.unified_diff(
        original_text.splitlines(keepends=True),
        candidate_text.splitlines(keepends=True),
        fromfile=str(path),
        tofile=str(path),
    )
    return "".join(diff)
