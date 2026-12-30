"""Move an inline `reserved protobuf {}` block into the field-number ledger
(migration plan M04b, D5/D7).

M04 recorded the schema mismatch that blocked this; M04a removed it by giving
the ledger `unpaired_reserved_numbers` and `unpaired_reserved_names`. This
performs the move.

The conversion computes nothing of its own. `allocate_protobuf_field_numbers`
already carries a block's unpaired evidence onto the allocation it returns, and
M04a made `write_lock_file` persist it, so this runs the production allocation
path, writes the ledger, strips the blocks, and then requires the generated
Protobuf and gRPC bytes to be identical. That identity is the whole claim: the
renderer merges inline and ledger evidence into the same `reserved` statements.
Only those two targets are verified, because only they read the ledger -- the
same scoping `operations/compilation.py` applies when deciding whether to
allocate at all.

One shape is refused rather than converted, and it is the reason
`reserved protobuf {}` still only warns. **Inline evidence is version-scoped by
where the block sits; the ledger's is not.** A block on `Order @ 2` reserving
the name `total` says nothing about `Order @ 1`'s own `total` field, but the
same evidence in the ledger is declaration-wide, so the earlier version's field
reads as a reintroduction and allocation fails. The ledger carries no version,
and guessing one would invent the very relationship M04 refused to invent, so a
block naming a field some version still declares is reported with that name.
Expressing it needs per-version unpaired evidence in the ledger -- a further
schema step, not a conversion fix.

Scope is otherwise the whole workspace: the ledger is a single file, so every
convertible block moves together, the same reasoning `convert_generate` applies
to `[generate]`.
"""

from __future__ import annotations

import difflib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from lark import Token, Tree

from modelable.compiler.workspace import Workspace, WorkspaceDocumentSource, load_workspace, load_workspace_from_sources
from modelable.config import load_config
from modelable.diagnostics.model import render_diagnostic
from modelable.parser.ir import MdlFile, ParseError
from modelable.parser.parse import parse_text
from modelable.refactor._legacy_intake import blocking_errors
from modelable.refactor._projection_source_block import _domain_name, _offset
from modelable.refactor._target_emitters import TARGET_EMITTERS
from modelable.refactor.convert_wire import _strip_spans, restore_on_failure
from modelable.registry.protobuf_numbers import (
    MissingFieldNumberEvidenceError,
    ProtobufFieldAllocation,
    ProtobufFieldNumberConflictError,
    allocate_protobuf_field_numbers,
    read_lock_file,
    write_lock_file,
)

_RESERVATION_RULE = "reservation_block"
_DECLARATION_RULES = ("model_decl", "projection_decl", "model_evolution_decl")
_LEDGER_TARGETS: tuple[str, ...] = ("protobuf", "grpc")
"""The only targets that read the ledger, so the only ones worth verifying."""


class ConvertProtobufReservationsError(ValueError):
    pass


@dataclass(frozen=True)
class ConvertProtobufReservationsResult:
    changes: dict[Path, str]
    """Every source file the conversion rewrites, with its candidate text."""
    ledger_path: Path
    allocations: dict[str, ProtobufFieldAllocation]
    """The allocation the ledger is written from, carrying the moved evidence."""
    diff_text: str
    workspace: Workspace
    verified_targets: tuple[str, ...]


def _declaration_identity(node: Tree[Any]) -> tuple[str, int] | None:
    tokens = [child for child in node.children if isinstance(child, Token)]
    name = next((str(token) for token in tokens if token.type == "IDENT"), None)
    version = next((int(token) for token in tokens if token.type == "INT"), None)
    if version is None:
        header = next(
            (child for child in node.children if isinstance(child, Tree) and child.data == "model_header"), None
        )
        if header is not None:
            version = next((int(token) for token in header.children if isinstance(token, Token)), None)
        elif node.data == "model_decl":
            version = 0
    if name is None or version is None:
        return None
    return name, version


def _reservation_sites(text: str, tree: Tree[Any]) -> list[tuple[str, str, int, tuple[int, int]]]:
    """Each `(domain, declaration, version, span)` carrying a reservation block."""
    lines = text.splitlines(keepends=True)
    sites: list[tuple[str, str, int, tuple[int, int]]] = []
    for domain_node in tree.find_data("domain_decl"):
        domain = _domain_name(domain_node)
        if domain is None:
            continue
        for rule in _DECLARATION_RULES:
            for declaration in domain_node.find_data(rule):
                identity = _declaration_identity(declaration)
                if identity is None:
                    continue
                for block in declaration.find_data(_RESERVATION_RULE):
                    meta = block.meta
                    if meta.empty:
                        continue
                    sites.append(
                        (
                            domain,
                            identity[0],
                            identity[1],
                            (
                                _offset(lines, meta.line, meta.column),
                                _offset(lines, meta.end_line, meta.end_column),
                            ),
                        )
                    )
    return sites


def discover_protobuf_reservations(sources_by_path: dict[Path, str]) -> list[tuple[str, str, int]]:
    """Each `(domain, declaration, version)` carrying an inline reservation
    block -- the discovery step `modelable migrate --preview` needs."""
    found: list[tuple[str, str, int]] = []
    for text in sources_by_path.values():
        for domain, name, version, _ in _reservation_sites(text, parse_text(text)):
            entry = (domain, name, version)
            if entry not in found:
                found.append(entry)
    return found


def _version_scoped_names(mdl: MdlFile, domain: str, declaration: str) -> dict[str, set[str]]:
    """Reserved names a version of `declaration` still declares as a field.

    Keyed by reserved name, valued by the versions declaring it. Non-empty means
    the block's evidence is version-scoped and the ledger cannot hold it without
    changing meaning.
    """
    domain_def = next((item for item in mdl.domains if item.name == domain), None)
    if domain_def is None:
        return {}
    versions = list(domain_def.models.get(declaration, ())) + list(domain_def.projections.get(declaration, ()))
    reserved: set[str] = set()
    for version in versions:
        if version.protobuf_reservations is not None:
            reserved |= set(version.protobuf_reservations.names)
    declared: dict[str, set[str]] = {}
    for version in versions:
        for field in version.fields:
            if field.name in reserved:
                declared.setdefault(field.name, set()).add(f"@{version.version}")
    return declared


def convert_protobuf_reservations(
    root: Path,
    *,
    ledger_path: Path | None = None,
) -> ConvertProtobufReservationsResult:
    """Move every inline reservation block in the workspace at `root` into the
    field-number ledger, verifying the Protobuf and gRPC bytes are unchanged."""
    root = Path(root)
    ledger = ledger_path if ledger_path is not None else root / "protobuf-numbers.lock"
    try:
        workspace = load_workspace(root)
    except ParseError as exc:
        raise ConvertProtobufReservationsError(str(exc)) from exc
    errors = blocking_errors(workspace.errors)
    if errors:
        raise ConvertProtobufReservationsError(
            "workspace has validation errors: " + "; ".join(render_diagnostic(item) for item in errors)
        )

    sources_by_path = {source.path: source.text for source in workspace.sources if source.path is not None}
    sites = [site for text in sources_by_path.values() for site in _reservation_sites(text, parse_text(text))]
    if not sites:
        raise ConvertProtobufReservationsError("no inline `reserved protobuf {}` block found, nothing to convert")

    refusals: list[str] = []
    for domain, declaration, _, _ in sites:
        for name, declaring in sorted(_version_scoped_names(workspace.mdl, domain, declaration).items()):
            refusals.append(
                f"{domain}.{declaration} reserves the name {name!r}, which version(s) "
                f"{', '.join(sorted(declaring))} still declare as a field"
            )
    if refusals:
        raise ConvertProtobufReservationsError(
            "these reservations are version-scoped and the ledger carries no version, so moving them would "
            "reject a field an earlier version legitimately declares: "
            + "; ".join(dict.fromkeys(refusals))
            + ". Expressing them needs per-version unpaired evidence in the ledger"
        )

    changes: dict[Path, str] = {}
    for path, text in sorted(sources_by_path.items()):
        spans = [span for _, _, _, span in _reservation_sites(text, parse_text(text))]
        if spans:
            changes[path] = _strip_spans(text, spans)

    # The production path, not a reimplementation: the allocator carries the
    # block's unpaired evidence onto the allocation, which the ledger persists.
    try:
        allocations = allocate_protobuf_field_numbers(workspace.mdl, read_lock_file(ledger))
    except (ProtobufFieldNumberConflictError, MissingFieldNumberEvidenceError) as exc:
        raise ConvertProtobufReservationsError(f"allocation failed before conversion: {exc}") from exc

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
        raise ConvertProtobufReservationsError(
            "conversion would produce an invalid workspace: "
            + "; ".join(render_diagnostic(item) for item in candidate_errors)
        )

    try:
        candidate_allocations = allocate_protobuf_field_numbers(candidate_workspace.mdl, allocations)
    except (ProtobufFieldNumberConflictError, MissingFieldNumberEvidenceError) as exc:
        raise ConvertProtobufReservationsError(
            f"the stripped workspace no longer allocates: {exc}; the ledger did not carry the evidence"
        ) from exc

    verified = _assert_identical_ledger_target_outputs(
        workspace, candidate_workspace, before=allocations, after=candidate_allocations
    )

    return ConvertProtobufReservationsResult(
        changes=changes,
        ledger_path=ledger,
        allocations=candidate_allocations,
        diff_text="".join(
            _build_diff(path, sources_by_path[path], candidate) for path, candidate in sorted(changes.items())
        ),
        workspace=candidate_workspace,
        verified_targets=verified,
    )


def _assert_identical_ledger_target_outputs(
    original: Workspace,
    candidate: Workspace,
    *,
    before: dict[str, ProtobufFieldAllocation],
    after: dict[str, ProtobufFieldAllocation],
) -> tuple[str, ...]:
    """Require byte-identity for the two targets that read the ledger.

    Each side is emitted with its own allocation, the way the compiler emits it:
    the inline side's evidence comes from the block, the converted side's from
    the ledger, and the rendered `reserved` statements must match exactly.
    """
    mismatches: list[str] = []
    for target_name in _LEDGER_TARGETS:
        emitter = TARGET_EMITTERS[target_name]
        out_dir = Path("convert-reservations-preview")
        try:
            original_artifacts = {
                item.ref: item
                for item in emitter(original, out_dir, protobuf_numbers=before)  # type: ignore[operator]
            }
            candidate_artifacts = {
                item.ref: item
                for item in emitter(candidate, out_dir, protobuf_numbers=after)  # type: ignore[operator]
            }
        except Exception as exc:
            raise ConvertProtobufReservationsError(f"target '{target_name}' failed to generate: {exc}") from exc
        if original_artifacts.keys() != candidate_artifacts.keys():
            mismatches.append(f"{target_name}: artifact set changed")
            continue
        for ref, artifact in original_artifacts.items():
            if artifact.content != candidate_artifacts[ref].content:
                mismatches.append(f"{target_name}:{ref} content differs")
            elif artifact.warnings != candidate_artifacts[ref].warnings:
                mismatches.append(f"{target_name}:{ref} warnings differ")
    if mismatches:
        raise ConvertProtobufReservationsError(
            "moving the reservations changed generated output: " + "; ".join(mismatches)
        )
    return _LEDGER_TARGETS


def _build_diff(path: Path, original_text: str, candidate_text: str) -> str:
    return "".join(
        difflib.unified_diff(
            original_text.splitlines(keepends=True),
            candidate_text.splitlines(keepends=True),
            fromfile=f"a/{path.name}",
            tofile=f"b/{path.name}",
        )
    )


def apply_convert_protobuf_reservations(
    root: Path,
    *,
    ledger_path: Path | None = None,
) -> ConvertProtobufReservationsResult:
    """Write the ledger and the stripped sources, restoring both on failure.

    The ledger is written first: a workspace whose blocks are gone but whose
    ledger does not yet carry them is the one state that loses evidence.
    """
    result = convert_protobuf_reservations(root, ledger_path=ledger_path)
    existing_ledger = result.ledger_path.read_text(encoding="utf-8") if result.ledger_path.exists() else None
    created: Sequence[Path] = () if existing_ledger is not None else (result.ledger_path,)
    restorable = dict(result.changes)
    if existing_ledger is not None:
        restorable[result.ledger_path] = existing_ledger
    with restore_on_failure(restorable, created):
        write_lock_file(result.ledger_path, result.allocations)
        for changed, candidate in result.changes.items():
            changed.write_text(candidate, encoding="utf-8", newline="\n")
        reloaded = load_workspace(Path(root))
        reload_errors = blocking_errors(reloaded.errors)
        if reload_errors:
            raise ConvertProtobufReservationsError(
                "reloaded workspace has validation errors: "
                + "; ".join(render_diagnostic(item) for item in reload_errors)
            )
    return result
