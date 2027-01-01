"""Discover and preview every 2.x -> 3.0 source conversion available in a
workspace today (Modelable 3.0 migration plan M06, D6/D8 -- preview half
only).

Orchestrates M01's `convert_projection_source`, M02's `convert_overlay`,
M02a's `convert_wire` and M03's `convert_generate` across the whole
workspace: every projection declared with the legacy `{ from ... }` block
source form, every `[[target]]` entry in `modelable.toml` with a configured
overlay, every declaration carrying an inline `@wire(json: ...)` hint, and
every inline `generate {}` block. Writes nothing -- each entry reports
either a ready diff (the underlying converter already verified
byte-identical output) or the exact reason it is blocked.

`--apply` is deliberately not built here. Binding an explicit per-
difference review/acceptance decision to its exact inputs and
invalidating it on drift (D6), rolling back every written file -- sources,
`modelable.toml` and dependency locks -- as one atomic batch on any
failure, and the `--split-mappings` placement option are each substantial
enough to warrant their own reviewed slice rather than being rushed in
alongside preview.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from modelable.compiler.workspace import load_workspace
from modelable.config import ModelableConfig, load_config
from modelable.refactor._projection_source_block import discover_projection_source_blocks
from modelable.refactor.convert_document_spelling import (
    ConvertDocumentSpellingError,
    convert_document_spelling,
    discover_json_spellings,
)
from modelable.refactor.convert_generate import (
    ConvertGenerateError,
    convert_generate,
    discover_generate_blocks,
)
from modelable.refactor.convert_overlay import ConvertOverlayError, convert_overlay
from modelable.refactor.convert_projection_source import ConvertProjectionSourceError, convert_projection_source
from modelable.refactor.convert_protobuf_reservations import (
    ConvertProtobufReservationsError,
    convert_protobuf_reservations,
    discover_protobuf_reservations,
)
from modelable.refactor.convert_semantic_wire import (
    convert_semantic_wire,
    discover_semantic_wire_annotations,
)
from modelable.refactor.convert_wire import (
    WIRE_CONTRACT_TARGETS,
    ConvertWireError,
    ConvertWireResult,
    RepresentationDifferenceError,
    convert_wire,
    discover_wire_annotations,
)

_OVERLAY_TARGET_KEY = re.compile(r"^targets\.(?P<target>.+)\.overlay$")


def acceptance_key(*parts: str) -> str:
    """A short digest binding an acceptance decision to one exact comparison."""
    return hashlib.sha256(" ".join(parts).encode("utf-8")).hexdigest()[:12]


@dataclass(frozen=True)
class ProjectionConversionPreview:
    domain: str
    projection: str
    version: int
    diff_text: str | None
    error: str | None

    @property
    def ready(self) -> bool:
        return self.error is None


@dataclass(frozen=True)
class OverlayConversionPreview:
    target: str
    mdl_diff_text: str | None
    config_diff_text: str | None
    error: str | None

    @property
    def ready(self) -> bool:
        return self.error is None


@dataclass(frozen=True)
class WireConversionPreview:
    domain: str
    declaration: str
    version: int
    diff_text: str | None
    error: str | None
    acceptance_key: str = ""
    """Binds an acceptance decision to this exact comparison (M06a, D6).

    Derived from the entry's identity, its computed diff and the legacy
    signature pair the conversion moves it to, so any drift in the source or in
    the resulting representation yields a different key and a previously
    recorded acceptance stops matching.
    """

    review_artifacts: tuple[str, ...] = ()
    """Artifacts whose content this conversion changes, each needing a decision (M02e).

    Empty for a conversion that preserves every verified target's bytes. A
    non-empty list means the entry is appliable but only against an acceptance
    key covering exactly these refs, so no difference is written on the strength
    of nobody having looked at it.
    """
    scope: str = "declaration"
    """Which converter this entry belongs to (M02d).

    `"declaration"` is a model's or projection's own hints and its fields';
    `"semantic"` is a `semantic` declaration's, whose options are
    declaration-scope and whose conversion is `convert_semantic_wire`. Apply
    dispatches on this rather than guessing from the identity.
    """

    @property
    def ready(self) -> bool:
        return self.error is None


@dataclass(frozen=True)
class DocumentSpellingConversionPreview:
    """The workspace-wide `json` -> `document` respelling (M02g).

    One entry for the whole workspace: the spelling is lexical and per
    occurrence, so there is no declaration to convert one at a time, and a
    half-respelled workspace would be a worse state than either end.
    """

    files: tuple[Path, ...]
    occurrences: int
    diff_text: str | None
    error: str | None

    @property
    def ready(self) -> bool:
        return self.error is None


@dataclass(frozen=True)
class ReservationConversionPreview:
    """The `reserved protobuf {}` move into the field-number ledger (M04b).

    One entry for the whole workspace: the ledger is a single file. A
    version-scoped reservation is reported here as blocked with its own reason
    rather than converted, which is why the form still only warns.
    """

    declarations: tuple[tuple[str, str, int], ...]
    diff_text: str | None
    error: str | None

    @property
    def ready(self) -> bool:
        return self.error is None


@dataclass(frozen=True)
class GenerateConversionPreview:
    scopes: tuple[str, ...]
    targets: tuple[str, ...]
    diff_text: str | None
    error: str | None

    @property
    def ready(self) -> bool:
        return self.error is None


@dataclass(frozen=True)
class MigrationPreview:
    projection_conversions: tuple[ProjectionConversionPreview, ...]
    overlay_conversions: tuple[OverlayConversionPreview, ...]
    wire_conversions: tuple[WireConversionPreview, ...] = ()
    generate_conversions: tuple[GenerateConversionPreview, ...] = ()
    document_spelling_conversions: tuple[DocumentSpellingConversionPreview, ...] = ()
    reservation_conversions: tuple[ReservationConversionPreview, ...] = ()

    @property
    def _entries(
        self,
    ) -> tuple[
        ProjectionConversionPreview
        | OverlayConversionPreview
        | WireConversionPreview
        | GenerateConversionPreview
        | DocumentSpellingConversionPreview
        | ReservationConversionPreview,
        ...,
    ]:
        return (
            *self.projection_conversions,
            *self.overlay_conversions,
            *self.wire_conversions,
            *self.generate_conversions,
            *self.document_spelling_conversions,
            *self.reservation_conversions,
        )

    @property
    def ready_count(self) -> int:
        return sum(1 for entry in self._entries if entry.ready)

    @property
    def blocked_count(self) -> int:
        return sum(1 for entry in self._entries if not entry.ready)


def _configured_overlay_targets(config: ModelableConfig) -> list[str]:
    targets: list[str] = []
    for key in config.values:
        match = _OVERLAY_TARGET_KEY.match(key)
        if match is not None:
            targets.append(match.group("target"))
    return sorted(targets)


def _wire_preview(
    workspace_root: Path,
    domain: str,
    declaration: str,
    version: int,
    *,
    convert: Callable[..., ConvertWireResult],
    scope: str,
) -> WireConversionPreview:
    """Preview one wire conversion, reviewing a content difference rather than
    reporting it as blocked (M02e).

    A difference is re-converted with that exact artifact list accepted, so the
    preview shows the same diff the apply will write, and the acceptance key
    covers the artifacts as well as the diff and the signature pair: a decision
    recorded against one difference set stops matching another.
    """
    accepted: tuple[str, ...] = ()
    try:
        result = convert(workspace_root, domain, declaration, version, targets=WIRE_CONTRACT_TARGETS)
    except RepresentationDifferenceError as exc:
        accepted = exc.artifacts
        try:
            result = convert(
                workspace_root,
                domain,
                declaration,
                version,
                targets=WIRE_CONTRACT_TARGETS,
                accept_differences=accepted,
            )
        except ConvertWireError as inner:
            return WireConversionPreview(domain, declaration, version, None, str(inner), scope=scope)
    except ConvertWireError as exc:
        return WireConversionPreview(domain, declaration, version, None, str(exc), scope=scope)
    return WireConversionPreview(
        domain,
        declaration,
        version,
        result.diff_text,
        None,
        acceptance_key=acceptance_key(
            f"{domain}.{declaration}@{version}",
            result.diff_text,
            result.legacy_signature_before,
            result.legacy_signature_after,
            *accepted,
        ),
        review_artifacts=accepted,
        scope=scope,
    )


def preview_migration(workspace_root: Path) -> MigrationPreview:
    """Discover and preview every eligible projection-source-block and
    overlay conversion in the workspace at `workspace_root`. Writes
    nothing; each entry is either ready (with its diff) or blocked (with
    the exact reason), never a partial or silently-dropped result."""
    workspace = load_workspace(workspace_root)
    sources_by_path: dict[Path, str] = {
        source.path: source.text for source in workspace.sources if source.path is not None
    }

    projection_previews: list[ProjectionConversionPreview] = []
    for domain, projection, version in discover_projection_source_blocks(sources_by_path):
        try:
            result = convert_projection_source(workspace_root, domain, projection, version)
            projection_previews.append(ProjectionConversionPreview(domain, projection, version, result.diff_text, None))
        except ConvertProjectionSourceError as exc:
            projection_previews.append(ProjectionConversionPreview(domain, projection, version, None, str(exc)))

    config = load_config(workspace_root)
    overlay_previews: list[OverlayConversionPreview] = []
    for target in _configured_overlay_targets(config):
        try:
            overlay_result = convert_overlay(workspace_root, target)
            overlay_previews.append(
                OverlayConversionPreview(target, overlay_result.mdl_diff, overlay_result.config_diff, None)
            )
        except ConvertOverlayError as exc:
            overlay_previews.append(OverlayConversionPreview(target, None, None, str(exc)))

    wire_previews: list[WireConversionPreview] = []
    for domain, declaration, version in discover_wire_annotations(sources_by_path):
        wire_previews.append(
            _wire_preview(workspace_root, domain, declaration, version, convert=convert_wire, scope="declaration")
        )
    for domain, declaration, version in discover_semantic_wire_annotations(sources_by_path):
        wire_previews.append(
            _wire_preview(workspace_root, domain, declaration, version, convert=convert_semantic_wire, scope="semantic")
        )

    generate_previews: list[GenerateConversionPreview] = []
    generate_sites = discover_generate_blocks(sources_by_path)
    if generate_sites:
        scopes = tuple(scope for _, scope in generate_sites)
        try:
            generate_result = convert_generate(workspace_root)
            generate_previews.append(
                GenerateConversionPreview(scopes, generate_result.targets, generate_result.diff_text, None)
            )
        except ConvertGenerateError as exc:
            generate_previews.append(GenerateConversionPreview(scopes, (), None, str(exc)))

    document_previews: list[DocumentSpellingConversionPreview] = []
    spelling_sites = discover_json_spellings(sources_by_path)
    if spelling_sites:
        files = tuple(path for path, _ in spelling_sites)
        occurrences = sum(count for _, count in spelling_sites)
        try:
            spelling_result = convert_document_spelling(workspace_root)
            document_previews.append(
                DocumentSpellingConversionPreview(files, occurrences, spelling_result.diff_text, None)
            )
        except ConvertDocumentSpellingError as exc:
            document_previews.append(DocumentSpellingConversionPreview(files, occurrences, None, str(exc)))

    reservation_previews: list[ReservationConversionPreview] = []
    reservation_sites = discover_protobuf_reservations(sources_by_path)
    if reservation_sites:
        declarations = tuple(reservation_sites)
        try:
            reservation_result = convert_protobuf_reservations(workspace_root)
            reservation_previews.append(ReservationConversionPreview(declarations, reservation_result.diff_text, None))
        except ConvertProtobufReservationsError as exc:
            reservation_previews.append(ReservationConversionPreview(declarations, None, str(exc)))

    return MigrationPreview(
        tuple(projection_previews),
        tuple(overlay_previews),
        tuple(wire_previews),
        tuple(generate_previews),
        tuple(document_previews),
        tuple(reservation_previews),
    )
