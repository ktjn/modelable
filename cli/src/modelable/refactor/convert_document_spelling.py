"""Respell the retired `json` value type as `document` (migration plan M02g, D3/D6).

C16 added the `document` keyword for the JSON value domain and left the 2.x
`json` spelling parsing with a `MIGRATE` warning. M07a could not reject it, and
recorded why: with no converter, a rejection would point a workspace at a
keyword it had no way to reach. This is that converter.

The two keywords declare one value domain -- they share a `kind`, so every
emitter, canonical signature and compatibility result is identical across the
respelling, and `render_mdl` reproduces whichever keyword was written. Unlike a
representation move, then, this conversion is verifiably *byte*-identical for
every target with no signature tolerance whatsoever. The gate requires exactly
that rather than assuming it.

Only a type position is respelled. `json` also names a mapping's target block,
a field, and the retired `@wire(json: ...)` annotation's target; each is a
different grammar rule, and the conversion rewrites spans located from the
parse tree rather than matching text, so none of them can be caught by it.

Scope is the whole workspace: the spelling is lexical and per occurrence, so
there is no declaration to convert one at a time, and a half-respelled
workspace would be a worse state than either end.
"""

from __future__ import annotations

import difflib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from lark import Tree

from modelable.compiler.workspace import Workspace, WorkspaceDocumentSource, load_workspace, load_workspace_from_sources
from modelable.config import load_config
from modelable.diagnostics.model import render_diagnostic
from modelable.parser.ir import ParseError
from modelable.parser.parse import parse_text
from modelable.refactor._legacy_intake import blocking_errors
from modelable.refactor._projection_source_block import _offset
from modelable.refactor._target_emitters import TARGET_EMITTERS
from modelable.refactor.convert_wire import restore_on_failure
from modelable.registry.signature import compute_semantic_only_signature

_RETIRED_SPELLING_RULE = "pt_json"
"""The grammar's alias for the `json` keyword in a type position.

`document` aliases to `pt_document`, so the tree distinguishes the two
spellings of one value domain exactly, and nothing else in the grammar produces
this rule -- which is what makes a span rewrite safe.
"""


class ConvertDocumentSpellingError(ValueError):
    pass


@dataclass(frozen=True)
class ConvertDocumentSpellingResult:
    changes: dict[Path, str]
    """Every file the conversion rewrites, with its candidate text."""
    occurrences: int
    """How many type positions were respelled."""
    diff_text: str
    workspace: Workspace
    verified_targets: tuple[str, ...]
    """Targets whose artifacts were compared, and matched byte for byte."""
    signature_before: str
    signature_after: str
    """One declaration's semantic-only signature either side of the respelling.

    Empty when the workspace declares nothing to compute one from. These are
    equal by construction -- the spelling is excluded from canonical rendering
    -- and recorded so a regression shows up as a changed value rather than as
    silence.
    """


def _spelling_spans(text: str, tree: Tree[Any]) -> list[tuple[int, int]]:
    lines = text.splitlines(keepends=True)
    spans: list[tuple[int, int]] = []
    for node in tree.find_data(_RETIRED_SPELLING_RULE):
        meta = node.meta
        if meta.empty:
            continue
        spans.append(
            (
                _offset(lines, meta.line, meta.column),
                _offset(lines, meta.end_line, meta.end_column),
            )
        )
    return spans


def discover_json_spellings(sources_by_path: dict[Path, str]) -> list[tuple[Path, int]]:
    """Each file carrying the retired spelling, with its occurrence count --
    the discovery step `modelable migrate --preview` needs."""
    found: list[tuple[Path, int]] = []
    for path, text in sorted(sources_by_path.items()):
        spans = _spelling_spans(text, parse_text(text))
        if spans:
            found.append((path, len(spans)))
    return found


def _respell(text: str, spans: Sequence[tuple[int, int]]) -> str:
    out = text
    for start, end in sorted(spans, reverse=True):
        out = f"{out[:start]}document{out[end:]}"
    return out


def _first_declaration(workspace: Workspace) -> tuple[str, str, int] | None:
    for domain in workspace.mdl.domains:
        for name, versions in sorted(domain.models.items()):
            for version in versions:
                return domain.name, name, version.version
    return None


def convert_document_spelling(
    root: Path,
    *,
    targets: Sequence[str] | None = None,
) -> ConvertDocumentSpellingResult:
    """Respell every `json` type position in the workspace at `root`.

    `targets` defaults to every implemented target, the strictest choice: this
    conversion claims byte-identity, so there is no reason to verify less.
    """
    root = Path(root)
    try:
        workspace = load_workspace(root)
    except ParseError as exc:
        raise ConvertDocumentSpellingError(str(exc)) from exc
    errors = blocking_errors(workspace.errors)
    if errors:
        raise ConvertDocumentSpellingError(
            "workspace has validation errors: " + "; ".join(render_diagnostic(item) for item in errors)
        )

    sources_by_path = {source.path: source.text for source in workspace.sources if source.path is not None}
    changes: dict[Path, str] = {}
    occurrences = 0
    for path, text in sorted(sources_by_path.items()):
        spans = _spelling_spans(text, parse_text(text))
        if not spans:
            continue
        occurrences += len(spans)
        changes[path] = _respell(text, spans)
    if not changes:
        raise ConvertDocumentSpellingError(
            "no `json` value type found, nothing to convert; the workspace already uses `document`"
        )

    candidate_by_path = {**sources_by_path, **changes}
    candidate_sources = [
        WorkspaceDocumentSource(
            path=candidate_path, uri=candidate_path.resolve().as_uri(), text=candidate_by_path[candidate_path]
        )
        for candidate_path in sorted(candidate_by_path)
    ]
    candidate_workspace = load_workspace_from_sources(candidate_sources, config=load_config(root))
    candidate_errors = blocking_errors(candidate_workspace.errors)
    if candidate_errors:
        raise ConvertDocumentSpellingError(
            "conversion would produce an invalid workspace: "
            + "; ".join(render_diagnostic(item) for item in candidate_errors)
        )

    signature_before = signature_after = ""
    declaration = _first_declaration(workspace)
    if declaration is not None:
        domain, name, version = declaration
        signature_before = compute_semantic_only_signature(workspace.semantic_mdl, domain, name, version)
        signature_after = compute_semantic_only_signature(candidate_workspace.semantic_mdl, domain, name, version)
        if signature_before != signature_after:
            raise ConvertDocumentSpellingError(
                f"{domain}.{name}@{version}: respelling changed the semantic-only signature "
                f"({signature_before} -> {signature_after}); the two keywords are one value domain"
            )

    verified = _assert_identical_target_outputs(workspace, candidate_workspace, targets)

    return ConvertDocumentSpellingResult(
        changes=changes,
        occurrences=occurrences,
        diff_text="".join(
            _build_diff(path, sources_by_path[path], candidate) for path, candidate in sorted(changes.items())
        ),
        workspace=candidate_workspace,
        verified_targets=verified,
        signature_before=signature_before,
        signature_after=signature_after,
    )


def _assert_identical_target_outputs(
    original: Workspace,
    candidate: Workspace,
    targets: Sequence[str] | None,
) -> tuple[str, ...]:
    """Require byte-identity, with no tolerance of any kind.

    A representation move has to tolerate the embedded legacy signature it
    necessarily changes (M02a). A respelling changes nothing a target can see,
    so any difference at all is a defect rather than a decision.
    """
    selected = tuple(TARGET_EMITTERS) if targets is None else tuple(targets)
    mismatches: list[str] = []
    for target_name in selected:
        emitter = TARGET_EMITTERS[target_name]
        out_dir = Path("convert-document-spelling-preview")
        try:
            before = {item.ref: item for item in emitter(original, out_dir)}  # type: ignore[operator]
            after = {item.ref: item for item in emitter(candidate, out_dir)}  # type: ignore[operator]
        except Exception as exc:
            raise ConvertDocumentSpellingError(f"target '{target_name}' failed to generate: {exc}") from exc
        if before.keys() != after.keys():
            mismatches.append(f"{target_name}: artifact set changed")
            continue
        for ref, artifact in before.items():
            if artifact.content != after[ref].content:
                mismatches.append(f"{target_name}:{ref} content differs")
            elif artifact.warnings != after[ref].warnings:
                mismatches.append(f"{target_name}:{ref} warnings differ")
    if mismatches:
        raise ConvertDocumentSpellingError(
            "respelling changed generated output, which one value domain cannot do: " + "; ".join(mismatches)
        )
    return selected


def _build_diff(path: Path, original_text: str, candidate_text: str) -> str:
    return "".join(
        difflib.unified_diff(
            original_text.splitlines(keepends=True),
            candidate_text.splitlines(keepends=True),
            fromfile=f"a/{path.name}",
            tofile=f"b/{path.name}",
        )
    )


def apply_convert_document_spelling(
    root: Path,
    *,
    targets: Sequence[str] | None = None,
) -> ConvertDocumentSpellingResult:
    result = convert_document_spelling(root, targets=targets)
    with restore_on_failure(result.changes, ()):
        for changed, candidate in result.changes.items():
            changed.write_text(candidate, encoding="utf-8", newline="\n")
        reloaded = load_workspace(Path(root))
        reload_errors = blocking_errors(reloaded.errors)
        if reload_errors:
            raise ConvertDocumentSpellingError(
                "reloaded workspace has validation errors: "
                + "; ".join(render_diagnostic(item) for item in reload_errors)
            )
    return result
