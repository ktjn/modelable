"""Apply every reviewed 2.x -> 3.0 source conversion a workspace offers
(Modelable 3.0 migration plan M06a, D6 -- the apply half M06 deferred).

M06 built discovery and preview and deliberately stopped there: binding an
explicit per-difference acceptance decision to its exact comparison and
invalidating it on drift, and rolling back every written file as one batch,
each needed its own reviewed slice.

Acceptance is a key, not a flag. Every preview entry derives a short digest
over its identity and its exact computed difference -- for a wire conversion,
the diff plus the legacy signature pair the conversion moves it to. The caller
passes back the keys it reviewed. A key is therefore bound to one comparison:
any drift in the source, the diff or the resulting signature produces a
different key, so a previously recorded acceptance stops matching rather than
silently authorizing a changed conversion. There is deliberately no `--force`
and no blanket bypass.

Nothing is written unless *every* discovered entry is both ready and accepted.
A blocked entry blocks the whole apply, so the workspace is never left between
states with half its declarations converted.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from modelable.compiler.workspace import load_workspace
from modelable.diagnostics.model import render_diagnostic
from modelable.refactor._legacy_intake import blocking_errors
from modelable.refactor.convert_document_spelling import convert_document_spelling
from modelable.refactor.convert_generate import convert_generate
from modelable.refactor.convert_protobuf_reservations import (
    apply_convert_protobuf_reservations,
    convert_protobuf_reservations,
)
from modelable.refactor.convert_semantic_wire import convert_semantic_wire
from modelable.refactor.convert_wire import (
    WIRE_CONTRACT_TARGETS,
    ConvertWireError,
    ConvertWireResult,
    convert_wire,
    restore_on_failure,
)
from modelable.refactor.plan_migration import WireConversionPreview, preview_migration


class MigrationApplyError(ValueError):
    pass


class UnacceptedDifferenceError(MigrationApplyError):
    """Raised when an entry's representation difference was not accepted.

    Lists every entry still needing review with its current acceptance key, so
    the caller can re-run having reviewed exactly those comparisons.
    """


@dataclass(frozen=True)
class AppliedConversion:
    domain: str
    declaration: str
    version: int
    acceptance_key: str
    changed_paths: tuple[Path, ...]
    created_paths: tuple[Path, ...]


@dataclass(frozen=True)
class AppliedGenerateConversion:
    """The workspace-wide `generate {}` -> `[generate]` move (M03).

    Recorded separately from `AppliedConversion`: `[generate]` is one
    workspace-level table, so every block converts together and the entry has
    no single declaration identity. It carries no acceptance key either -- the
    conversion is verified byte-identical for every target it selects, so there
    is no representation difference to review.
    """

    scopes: tuple[str, ...]
    targets: tuple[str, ...]
    changed_paths: tuple[Path, ...]
    created_paths: tuple[Path, ...]


@dataclass(frozen=True)
class AppliedFileConversion:
    """A whole-workspace conversion that has no per-declaration identity.

    The `json` respelling (M02g) and the `reserved protobuf {}` move (M04b)
    both rewrite files and, in the reservation case, the ledger. They were
    applied without being reported, so `migrate --apply` could write files and
    still print "applied 0 conversion(s)".
    """

    label: str
    changed_paths: tuple[Path, ...]


@dataclass(frozen=True)
class MigrationApplyResult:
    applied: tuple[AppliedConversion, ...]
    generate: AppliedGenerateConversion | None = None
    file_conversions: tuple[AppliedFileConversion, ...] = ()


def _convert(
    workspace_root: Path,
    entry: WireConversionPreview,
    *,
    targets: Sequence[str],
    split_mappings: bool,
) -> ConvertWireResult:
    """Run the converter the preview entry's scope names (M02d).

    A `semantic` declaration's options are declaration-scope and its conversion
    is a separate function, so the scope is carried on the entry rather than
    inferred from the identity. `--split-mappings` is a placement option for a
    declaration's own mapping file and does not apply to the semantic scope.
    """
    if entry.scope == "semantic":
        return convert_semantic_wire(
            workspace_root,
            entry.domain,
            entry.declaration,
            entry.version,
            targets=targets,
            accept_differences=entry.review_artifacts,
        )
    return convert_wire(
        workspace_root,
        entry.domain,
        entry.declaration,
        entry.version,
        targets=targets,
        split_mappings=split_mappings,
        accept_differences=entry.review_artifacts,
    )


def apply_migration(
    workspace_root: Path,
    *,
    accept: Iterable[str] = (),
    split_mappings: bool = False,
    targets: Sequence[str] | None = None,
) -> MigrationApplyResult:
    """Apply every discovered conversion whose difference the caller accepted.

    Writes nothing unless every discovered entry is ready and accepted. On any
    failure mid-batch, every file this call wrote is restored to its exact
    original bytes and every file it created is removed; a file it never
    touched is neither read nor written, so unrelated edits survive.
    """
    workspace_root = Path(workspace_root)
    accepted = set(accept)
    preview = preview_migration(workspace_root)
    selected_targets = tuple(targets) if targets is not None else WIRE_CONTRACT_TARGETS

    blocked = [
        f"{entry.domain}.{entry.declaration}@{entry.version}: {entry.error}"
        for entry in preview.wire_conversions
        if not entry.ready
    ]
    blocked += [
        f"{entry.domain}.{entry.projection}@{entry.version}: {entry.error}"
        for entry in preview.projection_conversions
        if not entry.ready
    ]
    blocked += [f"overlay '{entry.target}': {entry.error}" for entry in preview.overlay_conversions if not entry.ready]
    blocked += [f"generate block(s): {entry.error}" for entry in preview.generate_conversions if not entry.ready]
    blocked += [
        f"`json` value type: {entry.error}" for entry in preview.document_spelling_conversions if not entry.ready
    ]
    if blocked:
        raise MigrationApplyError(
            "the workspace has blocked conversion(s); resolve them before applying any: " + "; ".join(blocked)
        )

    unaccepted = [
        f"{entry.domain}.{entry.declaration}@{entry.version} (key {entry.acceptance_key})"
        for entry in preview.wire_conversions
        if entry.acceptance_key not in accepted
    ]
    if unaccepted:
        raise UnacceptedDifferenceError(
            "each representation difference needs individual review and explicit acceptance of its exact "
            "comparison; not accepted: " + "; ".join(unaccepted)
        )

    planned = [
        _convert(workspace_root, entry, targets=selected_targets, split_mappings=split_mappings)
        for entry in preview.wire_conversions
    ]
    generate_entry = next(iter(preview.generate_conversions), None)
    planned_generate = convert_generate(workspace_root) if generate_entry is not None else None
    reservation_entry = next(iter(preview.reservation_conversions), None)
    planned_reservations = convert_protobuf_reservations(workspace_root) if reservation_entry is not None else None
    spelling_entry = next(iter(preview.document_spelling_conversions), None)
    planned_spelling = convert_document_spelling(workspace_root) if spelling_entry is not None else None

    all_changes = {path: text for result in planned for path, text in result.changes.items()}
    if planned_generate is not None:
        all_changes.update(planned_generate.changes)
    if planned_spelling is not None:
        all_changes.update(planned_spelling.changes)
    if planned_reservations is not None:
        all_changes.update(planned_reservations.changes)
    all_created = tuple(path for result in planned for path in result.created)
    if planned_generate is not None:
        all_created += planned_generate.created

    applied: list[AppliedConversion] = []
    file_conversions: list[AppliedFileConversion] = []
    applied_generate: AppliedGenerateConversion | None = None
    with restore_on_failure(all_changes, all_created):
        for entry in preview.wire_conversions:
            # Recomputed against current disk state rather than reusing the
            # planned text: an earlier entry in this batch may share the file,
            # and each conversion's own gate must still hold after that write.
            fresh = _convert(workspace_root, entry, targets=selected_targets, split_mappings=split_mappings)
            for changed, candidate in fresh.changes.items():
                changed.write_text(candidate, encoding="utf-8", newline="\n")
            applied.append(
                AppliedConversion(
                    domain=entry.domain,
                    declaration=entry.declaration,
                    version=entry.version,
                    acceptance_key=entry.acceptance_key,
                    changed_paths=tuple(sorted(fresh.changes)),
                    created_paths=fresh.created,
                )
            )
        if generate_entry is not None:
            # Recomputed last, against current disk state: a wire conversion in
            # this batch may have rewritten the same file, which moves the
            # block spans this conversion strips.
            fresh_generate = convert_generate(workspace_root)
            for changed, candidate in fresh_generate.changes.items():
                changed.write_text(candidate, encoding="utf-8", newline="\n")
            applied_generate = AppliedGenerateConversion(
                scopes=fresh_generate.scopes,
                targets=fresh_generate.targets,
                changed_paths=tuple(sorted(fresh_generate.changes)),
                created_paths=fresh_generate.created,
            )
        if reservation_entry is not None:
            # Writes the ledger as well as the sources, and restores both: a
            # workspace whose blocks are gone but whose ledger does not yet
            # carry them is the one state that loses evidence (M04b).
            fresh_reservations = apply_convert_protobuf_reservations(workspace_root)
            file_conversions.append(
                AppliedFileConversion(
                    label="reserved protobuf {} -> field-number ledger",
                    changed_paths=(*sorted(fresh_reservations.changes), fresh_reservations.ledger_path),
                )
            )
        if spelling_entry is not None:
            # Recomputed last, like the generate conversion and for the same
            # reason: an earlier write in this batch moves the spans this one
            # rewrites.
            fresh_spelling = convert_document_spelling(workspace_root)
            for changed, candidate in fresh_spelling.changes.items():
                changed.write_text(candidate, encoding="utf-8", newline="\n")
            file_conversions.append(
                AppliedFileConversion(
                    label="`json` value type -> `document`",
                    changed_paths=tuple(sorted(fresh_spelling.changes)),
                )
            )
        reloaded = load_workspace(workspace_root)
        reload_errors = blocking_errors(reloaded.errors)
        if reload_errors:
            raise ConvertWireError(
                "reloaded workspace has validation errors: "
                + "; ".join(render_diagnostic(item) for item in reload_errors)
            )

    return MigrationApplyResult(
        applied=tuple(applied),
        generate=applied_generate,
        file_conversions=tuple(file_conversions),
    )
