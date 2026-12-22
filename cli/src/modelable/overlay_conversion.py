"""Convert a 2.x TOML target overlay into an equivalent 3.0 `mapping` declaration (C08, D2).

Preserves effective selector *outcomes* per concrete declared version rather
than the overlay's original wildcard/range authored shape: every
(declaration, field) combination's resolved overlay value is compared
against the declaration's own default, and a difference becomes an explicit
mapping field entry for that exact version. Only overlay keys with a known
3.0 equivalent translate -- today, `table`/`column`, the only keys any
shipped emitter actually reads (`emitters/sql.py`), to a declaration-level or
field-level `as`. Every other key is reported as untranslated rather than
silently dropped or incorrectly mapped.

Does not touch `config.py` or `operations/compilation.py`'s live overlay
loading -- that retires only after every caller has migrated (M07). Overlays
remain fully functional for normal 2.x compilation.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from modelable.overlays import OverlayDocument, resolve_overlay
from modelable.parser.ir import (
    MappingDecl,
    MappingFieldOption,
    MappingTargetBlock,
    MdlFile,
    ModelVersion,
    ProjectionVersion,
    VersionExact,
)
from modelable.registry.mapping_resolver import _declaration_fields

_DECLARATION_LEVEL_KEY = "table"
_FIELD_LEVEL_KEY = "column"
_TRANSLATED_KEYS = frozenset({_DECLARATION_LEVEL_KEY, _FIELD_LEVEL_KEY})


@dataclass(frozen=True)
class UntranslatedOverlayOption:
    """One overlay option with no 3.0 mapping equivalent (reported, never dropped silently)."""

    identity: str
    field_path: str | None
    key: str
    value: object


@dataclass(frozen=True)
class OverlayConversionResult:
    mappings: list[MappingDecl] = field(default_factory=list)
    untranslated: list[UntranslatedOverlayOption] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        """True when every overlay option encountered had a 3.0 mapping equivalent."""
        return not self.untranslated


def convert_overlay_to_mapping(
    document: OverlayDocument,
    mdl: MdlFile,
    *,
    mapping_name: str,
) -> OverlayConversionResult:
    """Convert one overlay document into one mapping per concrete declared version it affects."""
    mappings: list[MappingDecl] = []
    untranslated: list[UntranslatedOverlayOption] = []

    for domain in mdl.domains:
        declarations: list[tuple[str, ModelVersion | ProjectionVersion]] = [
            (name, version) for name, versions in domain.models.items() for version in versions
        ]
        declarations.extend((name, version) for name, versions in domain.projections.items() for version in versions)
        for decl_name, version in declarations:
            converted = _convert_declaration(document, domain.name, decl_name, version, mapping_name, untranslated)
            if converted is not None:
                mappings.append(converted)

    return OverlayConversionResult(mappings=mappings, untranslated=untranslated)


def _convert_declaration(
    document: OverlayDocument,
    domain_name: str,
    decl_name: str,
    version: ModelVersion | ProjectionVersion,
    mapping_name: str,
    untranslated: list[UntranslatedOverlayOption],
) -> MappingDecl | None:
    identity = f"{domain_name}.{decl_name}@{version.version}"
    decl_as_name = _resolve_translated(document, identity, None, _DECLARATION_LEVEL_KEY, identity, untranslated)

    field_options: list[MappingFieldOption] = []
    for source_field in _declaration_fields(version):
        field_as_name = _resolve_translated(
            document, identity, source_field.name, _FIELD_LEVEL_KEY, identity, untranslated
        )
        if field_as_name is not None and field_as_name != source_field.name:
            field_options.append(MappingFieldOption(field_path=source_field.name, as_name=field_as_name))

    if decl_as_name is None and not field_options:
        return None

    return MappingDecl(
        name=mapping_name,
        for_declaration=f"{domain_name}.{decl_name}",
        for_version=VersionExact(version=version.version),
        targets=[
            MappingTargetBlock(
                target=document.target,
                as_name=decl_as_name if decl_as_name != decl_name else None,
                fields=field_options,
            )
        ],
    )


def _resolve_translated(
    document: OverlayDocument,
    identity: str,
    field_path: str | None,
    translated_key: str,
    report_identity: str,
    untranslated: list[UntranslatedOverlayOption],
) -> str | None:
    semantic_path = f"{identity}#{field_path}" if field_path is not None else None
    resolution = resolve_overlay(document, identity, semantic_path)
    translated_value: str | None = None
    for key, value in resolution.values.items():
        if key == translated_key:
            translated_value = str(value)
        elif key not in _TRANSLATED_KEYS:
            untranslated.append(UntranslatedOverlayOption(report_identity, field_path, key, value))
    return translated_value
