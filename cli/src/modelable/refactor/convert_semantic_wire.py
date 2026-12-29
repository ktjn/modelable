"""Convert a `semantic` declaration's inline `@wire` into a mapping (M02d, D1/D2/D6).

The last `@wire` scope without a conversion. M02a-M02c moved a field's hints
and a model's or projection's `fieldCase`; C27 built this scope's destination --
a mapping target block's declaration-scope `type` and `using` -- and this
performs the move.

The annotation is only ever at declaration scope on a `semantic` declaration,
and validation accepts exactly two options there, so the translation table is
two entries wide:

- `@wire(rust.type: "<T>")` becomes `rust { type "<T>" }`
- `@wire(json: "number")` becomes `json { using number }`

Anything else is refused with its reason rather than partially converted, the
same zero-tolerance stance `convert_wire` takes.

The equivalence gate is `convert_wire`'s, unchanged and reused: the
declaration's C10 semantic-only signature must be unchanged, and every verified
target's artifact bytes identical except where the difference is provably
confined to an embedded legacy signature or to the echoed metadata of the hint
being removed. A semantic declaration's own legacy signature necessarily
changes, for the reason D5 anticipated -- the 2.x signature counts a wire
annotation as schema identity.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from lark import Token, Tree

from modelable.compiler.render import _indent, _render_mapping
from modelable.compiler.workspace import Workspace, WorkspaceDocumentSource, load_workspace, load_workspace_from_sources
from modelable.config import load_config
from modelable.diagnostics.model import render_diagnostic
from modelable.parser.ir import MappingDecl, MappingTargetBlock, ParseError, VersionExact
from modelable.parser.parse import parse_text
from modelable.refactor._legacy_intake import blocking_errors
from modelable.refactor._projection_source_block import _domain_name, _offset
from modelable.refactor.convert_wire import (
    ConvertWireError,
    ConvertWireResult,
    _build_diff,
    _collect_wire_spans,
    _compare_target_outputs,
    _reviewed_differences,
    _strip_spans,
    restore_on_failure,
)
from modelable.registry.signature import compute_semantic_only_signature, compute_semantic_signature

_SEMANTIC_RULE = "semantic_decl"


def _semantic_identity(node: Tree[Any]) -> tuple[str, int] | None:
    """A semantic declaration's `(name, version)`.

    An unversioned declaration is version 0, which is both the IR default and
    what a mapping's `for ... @ N` clause names (C27). The version lives in
    `semantic_header`, not as a direct child.
    """
    name = next(
        (str(child) for child in node.children if isinstance(child, Token) and child.type == "IDENT"),
        None,
    )
    if name is None:
        return None
    header = next(
        (child for child in node.children if isinstance(child, Tree) and child.data == "semantic_header"), None
    )
    version = 0
    if header is not None:
        token = next((child for child in header.children if isinstance(child, Token)), None)
        if token is not None:
            version = int(token)
    return name, version


def _find_semantic_declaration(
    sources_by_path: dict[Path, str],
    domain: str,
    name: str,
    version: int,
) -> tuple[Path, str, Tree[Any]]:
    for path, text in sources_by_path.items():
        tree = parse_text(text)
        for domain_node in tree.find_data("domain_decl"):
            if _domain_name(domain_node) != domain:
                continue
            for decl_node in domain_node.find_data(_SEMANTIC_RULE):
                if _semantic_identity(decl_node) == (name, version):
                    return path, text, decl_node
    raise ConvertWireError(f"{domain}.{name}@{version}: semantic declaration not found")


def discover_semantic_wire_annotations(sources_by_path: dict[Path, str]) -> list[tuple[str, str, int]]:
    """List every `(domain, declaration, version)` semantic declaration carrying
    an inline wire hint, for `modelable migrate --preview`'s discovery step."""
    found: list[tuple[str, str, int]] = []
    for text in sources_by_path.values():
        tree = parse_text(text)
        for domain_node in tree.find_data("domain_decl"):
            domain_name = _domain_name(domain_node)
            if domain_name is None:
                continue
            for decl_node in domain_node.find_data(_SEMANTIC_RULE):
                identity = _semantic_identity(decl_node)
                if identity is None:
                    continue
                if any(targets for _, targets in _collect_wire_spans(text, decl_node)):
                    entry = (domain_name, *identity)
                    if entry not in found:
                        found.append(entry)
    return found


def _translate(targets: dict[str, dict[str, str]]) -> tuple[dict[str, MappingTargetBlock], list[str]]:
    """Translate one annotation's options into target blocks, naming whatever
    it cannot translate."""
    blocks: dict[str, MappingTargetBlock] = {}
    untranslatable: list[str] = []
    for target, options in sorted(targets.items()):
        for modifier, value in sorted(options.items()):
            label = f"{target}.{modifier}" if modifier else target
            if target == "rust" and modifier == "type":
                blocks[target] = MappingTargetBlock(target="rust", physical_type=value)
            elif target == "json" and modifier == "" and value == "number":
                blocks[target] = MappingTargetBlock(target="json", using="number")
            else:
                untranslatable.append(f"{label}: {value!r}")
    return blocks, untranslatable


def _legacy_semantic_signature(workspace: Workspace, domain: str, name: str, version: int) -> str:
    domain_def = next((item for item in workspace.mdl.domains if item.name == domain), None)
    if domain_def is None:
        raise ConvertWireError(f"domain '{domain}' not found")
    for declaration in domain_def.semantic_types:
        if declaration.name == name and declaration.version == version:
            return compute_semantic_signature(domain, declaration)
    raise ConvertWireError(f"{domain}.{name}@{version}: semantic declaration not found in the resolved workspace")


def convert_semantic_wire(
    root: Path,
    domain: str,
    name: str,
    version: int,
    *,
    targets: Sequence[str] | None = None,
    accept_differences: Sequence[str] | None = None,
) -> ConvertWireResult:
    """Convert one semantic declaration's inline wire hints, verifying `targets`.

    `targets` defaults to every implemented target, the strictest choice,
    matching :func:`convert_wire`.
    """
    root = Path(root)
    try:
        workspace = load_workspace(root)
    except ParseError as exc:
        raise ConvertWireError(str(exc)) from exc
    errors = blocking_errors(workspace.errors)
    if errors:
        raise ConvertWireError(
            "workspace has validation errors: " + "; ".join(render_diagnostic(item) for item in errors)
        )

    sources_by_path = {source.path: source.text for source in workspace.sources if source.path is not None}
    path, text, decl_node = _find_semantic_declaration(sources_by_path, domain, name, version)
    spans = [entry for entry in _collect_wire_spans(text, decl_node) if entry[1]]
    if not spans:
        raise ConvertWireError(f"{domain}.{name}@{version}: no inline wire hint found, nothing to convert")

    blocks: dict[str, MappingTargetBlock] = {}
    untranslatable: list[str] = []
    for _, annotation_targets in spans:
        translated, refused = _translate(annotation_targets)
        blocks.update(translated)
        untranslatable.extend(refused)
    if untranslatable:
        raise ConvertWireError(
            f"{domain}.{name}@{version} has untranslatable wire option(s), not converting: " + "; ".join(untranslatable)
        )

    mapping = MappingDecl(
        name=f"{name}Json",
        for_declaration=name,
        for_version=VersionExact(version=version),
        targets=[blocks[target] for target in sorted(blocks)],
    )

    rendered = "\n".join(_indent(_render_mapping(mapping), 2))
    stripped = _strip_spans(text, [(span.start, span.end) for span, _ in spans])
    lines = text.splitlines(keepends=True)
    insert_offset = _offset(lines, decl_node.meta.end_line, decl_node.meta.end_column)
    shift = len(stripped) - len(text)
    changes: dict[Path, str] = {
        path: stripped[: insert_offset + shift] + "\n\n" + rendered + stripped[insert_offset + shift :]
    }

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
        raise ConvertWireError(
            "conversion would produce an invalid workspace: "
            + "; ".join(render_diagnostic(item) for item in candidate_errors)
        )

    semantic_before = compute_semantic_only_signature(workspace.semantic_mdl, domain, name, version)
    semantic_after = compute_semantic_only_signature(candidate_workspace.semantic_mdl, domain, name, version)
    if semantic_before != semantic_after:
        raise ConvertWireError(
            f"{domain}.{name}@{version}: conversion changed the semantic-only signature "
            f"({semantic_before} -> {semantic_after}); it must be semantically inert"
        )

    old_digest = _legacy_semantic_signature(workspace, domain, name, version)
    new_digest = _legacy_semantic_signature(candidate_workspace, domain, name, version)
    moved_hint_targets = sorted({target for _, annotation_targets in spans for target in annotation_targets})
    signature_only, metadata_only, differences = _compare_target_outputs(
        workspace,
        candidate_workspace,
        old_digest=old_digest,
        new_digest=new_digest,
        targets=targets,
        moved_hint_targets=moved_hint_targets,
    )
    reviewed = _reviewed_differences(f"{domain}.{name}@{version}", differences, accept_differences)

    return ConvertWireResult(
        path=path,
        changes=changes,
        created=(),
        diff_text="".join(
            _build_diff(changed, sources_by_path.get(changed, ""), changes[changed]) for changed in sorted(changes)
        ),
        mapping=mapping,
        workspace=candidate_workspace,
        semantic_signature=semantic_after,
        legacy_signature_before=old_digest,
        legacy_signature_after=new_digest,
        signature_only_artifacts=tuple(signature_only),
        wire_metadata_only_artifacts=tuple(metadata_only),
        accepted_difference_artifacts=reviewed,
    )


def apply_convert_semantic_wire(
    root: Path,
    domain: str,
    name: str,
    version: int,
    *,
    targets: Sequence[str] | None = None,
    accept_differences: Sequence[str] | None = None,
) -> ConvertWireResult:
    result = convert_semantic_wire(root, domain, name, version, targets=targets, accept_differences=accept_differences)
    with restore_on_failure(result.changes, result.created):
        for changed, candidate in result.changes.items():
            changed.write_text(candidate, encoding="utf-8", newline="\n")
        reloaded = load_workspace(Path(root))
        reload_errors = blocking_errors(reloaded.errors)
        if reload_errors:
            raise ConvertWireError(
                "reloaded workspace has validation errors: "
                + "; ".join(render_diagnostic(item) for item in reload_errors)
            )
    return result
