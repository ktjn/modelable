"""Resolve `mapping ... for <target>` references against workspace declarations (C04, D1).

Runs after domain merge and model-evolution expansion, over the fresh merged
`MdlFile`, so file order never matters and a removed source file leaves no
stale rule. Resolves only identity and field-path existence; applying a
mapping's options at the correct scope is C06's job.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from modelable.diagnostics.model import Diagnostic
from modelable.emitters.naming import apply_case_style
from modelable.overlays import merge_scope_layers
from modelable.parser.ir import (
    DirectMapping,
    DomainDef,
    EnumRefType,
    EnumType,
    FieldDef,
    FieldType,
    FixedBinaryType,
    MappingDecl,
    MapType,
    MdlFile,
    ModelVersion,
    NamedType,
    ObjectType,
    PrimitiveType,
    ProjectionField,
    ProjectionVersion,
    SemanticTypeDecl,
    VersionExact,
    VersionMin,
    VersionPinned,
    VersionRange,
    VersionSpec,
)
from modelable.registry.resolver import (
    _DeclarationCandidate,
    _format_version_spec,
    _iter_candidates_for_name,
    _matches_declaration,
    resolve_model_ref,
    resolve_named_declaration,
)


class MappingOptionConflictError(ValueError):
    """Two mappings at the same scope disagree on an option for the same field."""


class MappingRepresentationError(ValueError):
    """A mapping requests a `using` representation unsupported for the field's value family."""


class MappingSelectionError(ValueError):
    """An explicit mapping selection is unknown or ambiguous, or one is required but missing (C07, D8)."""


def validate_mapping_references(mdl: MdlFile, *, path: str = "<workspace>") -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    by_target: dict[tuple[str, str], list[tuple[str, MappingDecl]]] = {}

    for domain in mdl.domains:
        for mapping in domain.mappings:
            if mapping.for_declaration is None:
                continue
            target_domain, target_name = _qualify(domain.name, mapping.for_declaration)
            candidates = _iter_candidates_for_name(
                mdl, target_domain, target_name, allowed_kinds=frozenset({"model", "projection", "semantic_type"})
            )
            if not candidates:
                diagnostics.append(
                    Diagnostic(
                        code="MAP-001",
                        message=(
                            f"mapping {mapping.name!r} targets unknown declaration "
                            f"{target_domain}.{target_name}: no model, projection or semantic type "
                            "with that name exists"
                        ),
                        severity="error",
                        path=path,
                    )
                )
                continue

            assert mapping.for_version is not None  # for_declaration implies for_version (grammar)
            matching = [
                candidate
                for candidate in candidates
                if _matches_declaration(candidate, mapping.for_version, target_domain, target_name)
            ]
            if not matching:
                diagnostics.append(
                    Diagnostic(
                        code="MAP-005",
                        message=(
                            f"mapping {mapping.name!r} targets {target_domain}.{target_name} "
                            f"@ {_format_version_spec(mapping.for_version)}, but no declared version matches"
                        ),
                        severity="error",
                        path=path,
                    )
                )
                continue

            for candidate in matching:
                if isinstance(candidate.declaration, SemanticTypeDecl):
                    diagnostics.extend(_semantic_target_diagnostics(mapping, candidate, path))
                    continue
                fields = _declaration_fields(candidate.declaration)
                for target_block in mapping.targets:
                    if target_block.naming is not None:
                        diagnostics.append(
                            Diagnostic(
                                code="MAP-006",
                                message=(
                                    f"mapping {mapping.name!r} target {target_block.target!r} declares naming "
                                    f"{target_block.naming!r} for "
                                    f"{target_domain}.{target_name}@{candidate.version_number}, but naming resolves "
                                    "at domain scope only; declare it on a mapping without a `for` clause, or give "
                                    "each field its own `as` name here"
                                ),
                                severity="error",
                                path=path,
                            )
                        )
                    for field_option in target_block.fields:
                        if not _field_path_exists(fields, field_option.field_path.split(".")):
                            diagnostics.append(
                                Diagnostic(
                                    code="MAP-001",
                                    message=(
                                        f"mapping {mapping.name!r} target {target_block.target!r} references "
                                        f"unknown field {field_option.field_path!r} on "
                                        f"{target_domain}.{target_name}@{candidate.version_number}"
                                    ),
                                    severity="error",
                                    path=path,
                                )
                            )

            by_target.setdefault((target_domain, target_name), []).append((domain.name, mapping))

    diagnostics.extend(_reject_conflicting_overlaps(by_target, path))
    return diagnostics


_SEMANTIC_MAPPING_TARGETS = frozenset({"rust", "json"})
"""Targets a `semantic` declaration's mapping may carry (C27).

The same two the annotation accepts: `rust` for the native type inside the
generated newtype, `json` for the encoding every field using the type picks up.
Any other target block would be silently ignored, which is the construct-without-
behavior the truthful-capabilities gate forbids.
"""


def _semantic_target_diagnostics(
    mapping: MappingDecl,
    candidate: _DeclarationCandidate,
    path: str,
) -> list[Diagnostic]:
    """A `semantic` declaration has no fields, so only the declaration-scope
    `type`/`using` options mean anything on one (C27)."""
    subject = f"{candidate.domain_name}.{candidate.name}@{candidate.version_number}"
    diagnostics: list[Diagnostic] = []
    for target_block in mapping.targets:
        if target_block.target not in _SEMANTIC_MAPPING_TARGETS:
            diagnostics.append(
                Diagnostic(
                    code="MAP-006",
                    message=(
                        f"mapping {mapping.name!r} declares target {target_block.target!r} for semantic type "
                        f"{subject}; only {', '.join(sorted(_SEMANTIC_MAPPING_TARGETS))} are supported there"
                    ),
                    severity="error",
                    path=path,
                )
            )
            continue
        unsupported = [
            label
            for label, value in (("naming", target_block.naming), ("as", target_block.as_name))
            if value is not None
        ]
        if target_block.fields:
            unsupported.append("field options")
        for label in unsupported:
            diagnostics.append(
                Diagnostic(
                    code="MAP-006",
                    message=(
                        f"mapping {mapping.name!r} target {target_block.target!r} declares {label} for semantic type "
                        f"{subject}, which has no fields of its own"
                    ),
                    severity="error",
                    path=path,
                )
            )
    return diagnostics


_WIDE_INTEGER_KINDS = frozenset({"int", "i64", "u64", "i128", "u128"})
"""Integer kinds whose JSON representation a mapping may select.

Deliberately the same set as the annotation's own rule
(`_JSON_ENCODABLE_INT_KINDS` in `validation.semantic`), including plain `int`:
`@wire(json: "string")` is accepted there and honoured by six targets, so a
mapping has to express the same choice or that annotation cannot be converted
at all (C22). The emitter paths were widened with this, never ahead of it --
accepting a representation no target honours would be silent loss.
"""
_TEMPORAL_KINDS = frozenset({"timestamp", "duration"})
_TARGET_USING_VOCABULARY: dict[str, dict[str, frozenset[str]]] = {
    "rust": {
        "uuid": frozenset({"clickhouse_uuid"}),
        "document": frozenset({"clickhouse_string"}),
    },
}
"""Per-target `using` values, available in addition to the family vocabulary below.

`clickhouse_uuid` selects the clickhouse-rs native UUID codec, which only the
rust target understands (C19) -- the destination for `@wire(clickhouse: "uuid")`'s
codec half. The column-type half of that same annotation is C17's `type`.
"""

_USING_VOCABULARY: dict[str, frozenset[str]] = {
    "wide_integer": frozenset({"string", "number"}),
    "temporal": frozenset({"iso8601", "epochMillis", "epochMicros", "epochSeconds"}),
    "enum": frozenset({"string", "int"}),
    "uuid": frozenset({"string", "binary"}),
    "binary": frozenset({"base64", "hex"}),
}


def _value_family(
    field_type: FieldType,
    mdl: MdlFile | None = None,
    domain_name: str | None = None,
) -> str | None:
    if isinstance(field_type, NamedType) and mdl is not None and domain_name is not None:
        # A field declared as a semantic type has that type's value family:
        # `semantic Big : u64` is a wide integer wherever it is used. Without
        # this the family was unknown, so every `using` on such a field was
        # rejected as unsupported -- including the one a semantic declaration's
        # own mapping now contributes at semantic-type scope.
        try:
            resolved = resolve_named_declaration(mdl, domain_name, field_type.name, include_enum_projections=False)
        except LookupError:
            return None
        declaration = resolved.declaration
        if not isinstance(declaration, SemanticTypeDecl):
            return None
        return _value_family(declaration.underlying, mdl, resolved.domain_name)
    if isinstance(field_type, PrimitiveType):
        if field_type.kind in _WIDE_INTEGER_KINDS:
            return "wide_integer"
        if field_type.kind in _TEMPORAL_KINDS:
            return "temporal"
        if field_type.kind == "uuid":
            return "uuid"
        if field_type.kind == "binary":
            return "binary"
        if field_type.kind == "json":
            # `document` and `json` are one value domain spelled two ways (C16),
            # so the family is named for the 3.0 spelling.
            return "document"
        return None
    if isinstance(field_type, MapType):
        # A map *of JSON values* is a JSON document on the wire, which is the
        # emitter's own rule for the clickhouse string codec: rust renders both
        # a `json` field and a `map<string, json>` as `String` with a
        # `serde_json::to_string` conversion, and a map of anything else as a
        # HashMap whatever the encoding says (C29). Deliberately not every map.
        value = field_type.value
        if isinstance(value, PrimitiveType) and value.kind == "json":
            return "document"
        return None
    if isinstance(field_type, FixedBinaryType):
        return "binary"
    if isinstance(field_type, (EnumType, EnumRefType)):
        return "enum"
    return None


def _named_mapping_candidates(
    domain: DomainDef,
    candidate: _DeclarationCandidate,
    target: str,
) -> list[MappingDecl]:
    """Named (declaration-scoped) mappings whose `for` resolves to `candidate` and
    which carry a block for `target`."""
    candidates: list[MappingDecl] = []
    for mapping in domain.mappings:
        if mapping.for_declaration is None or mapping.for_version is None:
            continue
        target_domain, target_name = _qualify(domain.name, mapping.for_declaration)
        if target_domain != candidate.domain_name or target_name != candidate.name:
            continue
        if not _matches_declaration(candidate, mapping.for_version, target_domain, target_name):
            continue
        if any(block.target == target for block in mapping.targets):
            candidates.append(mapping)
    return candidates


def _parse_mapping_selector(value: str) -> tuple[str, int | None]:
    name, separator, version_text = value.partition("@")
    if not separator:
        return value, None
    if not version_text.isdigit():
        raise MappingSelectionError(f"invalid mapping selector: {value!r}")
    return name, int(version_text)


def validate_mapping_selection(mdl: MdlFile, mapping_selection: str | None) -> None:
    """Fail fast when a requested mapping selection (C07, D8) names no mapping
    declared anywhere in the workspace (T01).

    This is a coarse, workspace-wide existence check -- independent of which
    declaration or codegen target a compilation ultimately targets -- since a
    mapping's own `target` block name (e.g. ``json``) and a codegen target's
    name (e.g. ``json-schema``) are not the same vocabulary and no canonical
    mapping between them exists yet. It still catches the common real
    mistake (an unknown mapping name or version) before any output is
    staged, which is the guarantee this check exists to provide; it does
    not prove the selection is reachable for the specific target being
    compiled.
    """
    if mapping_selection is None:
        return
    name, version = _parse_mapping_selector(mapping_selection)
    matches = [
        mapping
        for domain in mdl.domains
        for mapping in domain.mappings
        if mapping.name == name and (version is None or mapping.version == version)
    ]
    if not matches:
        raise MappingSelectionError(f"unknown mapping selection {mapping_selection!r}")
    if version is None and len({mapping.version for mapping in matches}) > 1:
        raise MappingSelectionError(f"mapping selection {mapping_selection!r} is ambiguous; specify an exact version")


def select_named_mapping(
    domain: DomainDef,
    candidate: _DeclarationCandidate,
    target: str,
    *,
    requested: str | None = None,
) -> MappingDecl | None:
    """Select the one named mapping to apply for one target (C07, D1/D8).

    `None` means no named mapping applies (built-in/domain defaults only).
    With `requested` given (CLI/config selection), only an exact name, or
    name@version when more than one version of that name targets `candidate`,
    matches; an unknown name, unknown version or ambiguous bare name fails
    without substituting a different mapping. With no `requested`, a single
    candidate auto-selects; two or more require an explicit selection.
    """
    candidates = _named_mapping_candidates(domain, candidate, target)
    subject = f"{candidate.domain_name}.{candidate.name}@{candidate.version_number} target {target!r}"
    if requested is not None:
        name, version = _parse_mapping_selector(requested)
        matches = [
            mapping
            for mapping in candidates
            if mapping.name == name and (version is None or mapping.version == version)
        ]
        if not matches:
            raise MappingSelectionError(f"unknown mapping selection {requested!r} for {subject}")
        if len(matches) > 1:
            raise MappingSelectionError(
                f"mapping selection {requested!r} is ambiguous for {subject}; specify an exact version"
            )
        return matches[0]
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]
    names = sorted({mapping.name for mapping in candidates})
    raise MappingSelectionError(f"multiple named mappings ({', '.join(names)}) target {subject}; selection required")


SEMANTIC_JSON_NUMBER_KINDS = frozenset({"int", "i64", "u64", "i128", "u128"})
"""Underlying kinds whose JSON form a semantic declaration may state as `number`."""


def semantic_field_representation(mdl: MdlFile, domain_name: str, type_name: str, target: str) -> str | None:
    """The `using` a field inherits from the semantic type it is declared as.

    D1 places semantic-type scope between a domain's and a declaration's, and
    this is that layer. Every target except rust reads a field's representation
    from the field, so a semantic declaration's own `json { using number }` has
    to reach the fields declared as that type or only the Rust newtype would
    honour it.

    Alias chains are followed, because `semantic Chained : Hinted` states its
    representation through the type it wraps. Only `number` on a
    `SEMANTIC_JSON_NUMBER_KINDS` underlying is inherited, which is exactly what
    the loader's annotation-synthesising predecessor lowered -- widening it to
    every `using` would change output for declarations that never had this
    applied, and belongs to its own change.
    """
    seen: set[tuple[str, str]] = set()
    while (domain_name, type_name) not in seen:
        seen.add((domain_name, type_name))
        try:
            resolved = resolve_named_declaration(mdl, domain_name, type_name, include_enum_projections=False)
        except LookupError:
            return None
        declaration = resolved.declaration
        if not isinstance(declaration, SemanticTypeDecl):
            return None
        if isinstance(declaration.underlying, NamedType):
            domain_name, type_name = resolved.domain_name, declaration.underlying.name
            continue
        if not (
            isinstance(declaration.underlying, PrimitiveType)
            and declaration.underlying.kind in SEMANTIC_JSON_NUMBER_KINDS
        ):
            return None
        try:
            options = resolve_declaration_representation(
                mdl, resolved.domain_name, declaration.name, declaration.version or 0, target
            )
        except MappingOptionConflictError, MappingSelectionError, MappingRepresentationError:
            return None
        using = options.get("using")
        return "number" if using == "number" else None
    return None


def resolve_field_representation(
    mdl: MdlFile,
    domain: DomainDef,
    candidate: _DeclarationCandidate,
    target: str,
    field_path: str,
    *,
    mapping_selection: str | None = None,
) -> tuple[dict[str, Any], dict[str, str]]:
    """Resolve one field's effective name/using for one target (C06/C07, D1/D8).

    Scope order, broadest to narrowest: built-in default name, then a
    ``workspace`` block's naming convention, then a domain-level unnamed
    mapping's, then the selected declaration-scoped named mapping's explicit
    per-field ``as``/``using``. Semantic-type scope has no grammar yet, so it is
    the only scope D1 names that is still unresolved here. Raises :class:`MappingOptionConflictError`
    when two mappings at the same scope disagree, :class:`MappingSelectionError`
    when ``mapping_selection`` is unknown or required but missing/ambiguous,
    and :class:`MappingRepresentationError` when the resolved ``using`` is
    unsupported for the field's value family.
    """
    fields = _declaration_fields(candidate.declaration)
    source_name = field_path.rsplit(".", 1)[-1]
    built_in_layer: list[tuple[Mapping[str, Any], str]] = [({"name": source_name}, "built-in")]

    # Workspace scope is broader than any domain's, so a domain's own convention
    # overrides it (N02, D1). A workspace mapping carries conventions only: one
    # bound to a declaration is rejected when the workspace loads, because
    # nothing here would resolve it.
    workspace_layer: list[tuple[Mapping[str, Any], str]] = [
        ({"name": apply_case_style(source_name, target_block.naming)}, mapping.name)
        for mapping in (mdl.workspace.mappings if mdl.workspace is not None else [])
        if mapping.for_declaration is None
        for target_block in mapping.targets
        if target_block.target == target and target_block.naming is not None
    ]

    domain_layer: list[tuple[Mapping[str, Any], str]] = [
        ({"name": apply_case_style(source_name, target_block.naming)}, mapping.name)
        for mapping in domain.mappings
        if mapping.for_declaration is None
        for target_block in mapping.targets
        if target_block.target == target and target_block.naming is not None
    ]

    field_layer: list[tuple[Mapping[str, Any], str]] = []
    selected = select_named_mapping(domain, candidate, target, requested=mapping_selection)
    if selected is not None:
        for target_block in selected.targets:
            if target_block.target != target:
                continue
            for field_option in target_block.fields:
                if field_option.field_path != field_path:
                    continue
                values: dict[str, Any] = {}
                if field_option.as_name is not None:
                    values["name"] = field_option.as_name
                if field_option.using is not None:
                    values["using"] = field_option.using
                if field_option.physical_type is not None:
                    values["type"] = field_option.physical_type
                if values:
                    field_layer.append((values, selected.name))

    # Semantic-type scope sits between a domain's and a declaration's (D1).
    semantic_layer: list[tuple[Mapping[str, Any], str]] = []
    declared_type = _field_type_at_path(fields, field_path.split("."))
    if isinstance(declared_type, NamedType):
        inherited = semantic_field_representation(mdl, candidate.domain_name, declared_type.name, target)
        if inherited is not None:
            semantic_layer.append(({"using": inherited}, f"semantic {declared_type.name}"))

    values, provenance = merge_scope_layers(
        {},
        [built_in_layer, workspace_layer, domain_layer, semantic_layer, field_layer],
        conflict_error=MappingOptionConflictError,
        label="mapping",
    )

    if "type" in values:
        physical = str(values["type"]).strip()
        if not physical:
            raise MappingRepresentationError(
                f"{candidate.domain_name}.{candidate.name}@{candidate.version_number} field {field_path!r} "
                f"target {target!r} declares an empty physical type"
            )
        if target == "rust":
            # Validated here, at workspace load, rather than at emission: C09
            # rejects an override that cannot hold the field's declared value
            # domain, and a mapping must not become a way around that check.
            # The rule is reused rather than restated -- it is handed the
            # mapped type as the hint it already knows how to judge.
            from modelable.parser.ir import WireTargetHint
            from modelable.validation.semantic import (
                _validate_rust_integer_representation_losslessness,
                is_safe_rust_wire_type,
            )

            if not is_safe_rust_wire_type(physical):
                raise MappingRepresentationError(
                    f"{candidate.domain_name}.{candidate.name}@{candidate.version_number} field {field_path!r} "
                    f"target {target!r} declares an unsafe native type {physical!r}"
                )
            field_def = next((item for item in fields if item.name == field_path.split(".")[0]), None)
            if isinstance(field_def, FieldDef):
                lossy = _validate_rust_integer_representation_losslessness(
                    f"{candidate.domain_name}.{candidate.name}@{candidate.version_number}",
                    field_def,
                    WireTargetHint(type=physical),
                    None,
                    label=field_path,
                    field_type=field_def.type,
                )
                if lossy:
                    raise MappingRepresentationError(lossy[0].message)
        if target.startswith("sql-"):
            # Imported here, not at module scope: emitters.sql imports this
            # module for name resolution, so a top-level import would cycle.
            # The same pattern already gates the legacy `@wire` override, and
            # one definition is shared rather than restated here: a physical
            # type reaches generated DDL verbatim.
            from modelable.emitters.sql import _SAFE_SQL_WIRE_TYPE_RE

            if not _SAFE_SQL_WIRE_TYPE_RE.fullmatch(physical):
                raise MappingRepresentationError(
                    f"{candidate.domain_name}.{candidate.name}@{candidate.version_number} field {field_path!r} "
                    f"target {target!r} declares an unsafe physical type {physical!r}; it reaches generated DDL "
                    "verbatim, so only a plain type expression is accepted"
                )
        values["type"] = physical

    if "using" in values:
        field_type = _field_type_at_path(fields, field_path.split("."))
        if field_type is None and isinstance(candidate.declaration, ProjectionVersion):
            # A projection field carries no type of its own -- it resolves
            # through its source. Without this every `using` on a projection
            # field was rejected as an unsupported representation, whatever the
            # value, because the family could not be determined. Resolved with
            # the same walk T02/T11 use, rather than a second implementation.
            from modelable.compat.projection_fields import resolve_projection_field_type_and_optionality

            projection_field = next((item for item in fields if item.name == field_path.split(".")[0]), None)
            if isinstance(projection_field, ProjectionField):
                field_type, _ = resolve_projection_field_type_and_optionality(
                    projection_field, candidate.declaration, mdl
                )
        family = _value_family(field_type, mdl, candidate.domain_name) if field_type is not None else None
        vocabulary = _USING_VOCABULARY.get(family, frozenset()) if family is not None else frozenset()
        if family is not None:
            vocabulary = vocabulary | _TARGET_USING_VOCABULARY.get(target, {}).get(family, frozenset())
        if not vocabulary or values["using"] not in vocabulary:
            raise MappingRepresentationError(
                f"{candidate.domain_name}.{candidate.name}@{candidate.version_number} field {field_path!r} "
                f"target {target!r} requests unsupported representation {values['using']!r}"
            )

    return values, provenance


def resolve_target_declaration_name(
    mdl: MdlFile,
    domain_name: str,
    decl_name: str,
    version: int,
    target: str,
    *,
    mapping_selection: str | None = None,
) -> str | None:
    """Resolve a declaration-level rename (`as "name"`) for one target (T13,
    D7) -- e.g. a storage mapping's SQL table name. Returns ``None`` when no
    selected mapping's target block for ``target`` declares an `as`
    override; the caller then falls back to its own default naming. An
    unknown/ambiguous ``mapping_selection`` still raises
    :class:`MappingSelectionError`, matching :func:`select_named_mapping`.
    """
    domain = next((item for item in mdl.domains if item.name == domain_name), None)
    if domain is None:
        raise LookupError(f"unknown domain {domain_name!r}")
    candidates = [
        candidate
        for candidate in _iter_candidates_for_name(
            mdl, domain_name, decl_name, allowed_kinds=frozenset({"model", "projection"})
        )
        if candidate.version_number == version
    ]
    if not candidates:
        raise LookupError(f"unresolved declaration {domain_name}.{decl_name}@{version}")
    candidate = candidates[0]
    selected = select_named_mapping(domain, candidate, target, requested=mapping_selection)
    if selected is None:
        return None
    for target_block in selected.targets:
        if target_block.target == target:
            return target_block.as_name
    return None


def resolve_declaration_representation(
    mdl: MdlFile,
    domain_name: str,
    decl_name: str,
    version: int,
    target: str,
    *,
    mapping_selection: str | None = None,
) -> dict[str, str]:
    """Resolve a declaration's own `type`/`using` for one target (C27, D7).

    The whole-declaration counterpart of
    :func:`resolve_target_declaration_name`, for a declaration whose
    representation is not per-field: a `semantic` declaration has no fields of
    its own, so its Rust type and JSON encoding attach to the target block.
    Returns an empty mapping when no selected mapping declares either.
    """
    domain = next((item for item in mdl.domains if item.name == domain_name), None)
    if domain is None:
        raise LookupError(f"unknown domain {domain_name!r}")
    candidates = [
        candidate
        for candidate in _iter_candidates_for_name(
            mdl, domain_name, decl_name, allowed_kinds=frozenset({"model", "projection", "semantic_type"})
        )
        if candidate.version_number == version
    ]
    if not candidates:
        raise LookupError(f"unresolved declaration {domain_name}.{decl_name}@{version}")
    selected = select_named_mapping(domain, candidates[0], target, requested=mapping_selection)
    if selected is None:
        return {}
    resolved: dict[str, str] = {}
    for target_block in selected.targets:
        if target_block.target != target:
            continue
        if target_block.physical_type is not None:
            resolved["type"] = target_block.physical_type
        if target_block.using is not None:
            resolved["using"] = target_block.using
    return resolved


def explain_target_mapping(
    mdl: MdlFile,
    domain_name: str,
    decl_name: str,
    version: int,
    target: str,
    *,
    mapping_selection: str | None = None,
    _chain: frozenset[tuple[str, str, int]] = frozenset(),
) -> dict[str, tuple[dict[str, Any], dict[str, str]]]:
    """Return every top-level field's effective name/using and origin for one target (C07, D8).

    The underlying query for `modelable explain` and the browser (not yet
    built as a command); resolves exactly as compilation would with the same
    `mapping_selection`. Only top-level field paths are enumerated; nested
    object paths resolve correctly through :func:`resolve_field_representation`
    but are not auto-discovered here.
    """
    domain = next((item for item in mdl.domains if item.name == domain_name), None)
    if domain is None:
        raise LookupError(f"unknown domain {domain_name!r}")
    candidates = [
        candidate
        for candidate in _iter_candidates_for_name(
            mdl, domain_name, decl_name, allowed_kinds=frozenset({"model", "projection"})
        )
        if candidate.version_number == version
    ]
    if not candidates:
        raise LookupError(f"unresolved declaration {domain_name}.{decl_name}@{version}")
    candidate = candidates[0]
    fields = _declaration_fields(candidate.declaration)
    resolved = {
        field.name: resolve_field_representation(
            mdl, domain, candidate, target, field.name, mapping_selection=mapping_selection
        )
        for field in fields
    }
    if isinstance(candidate.declaration, ProjectionVersion):
        inherited = _inherited_source_representation(
            mdl,
            candidate.declaration,
            target,
            mapping_selection=mapping_selection,
            chain=_chain | {(domain_name, decl_name, version)},
        )
        for field_name, (options, origin) in inherited.items():
            own_options, own_origin = resolved.get(field_name, ({}, {}))
            # Only an *explicit* entry on the projection wins. Its built-in
            # default must not beat an inherited explicit option, or inheriting
            # a name would be impossible: the default name is always present.
            explicit = {key for key, value in own_origin.items() if value not in (None, "built-in")}
            merged_options = {**own_options, **{k: v for k, v in options.items() if k not in explicit}}
            merged_origin = {**own_origin, **{k: v for k, v in origin.items() if k not in explicit}}
            resolved[field_name] = (merged_options, merged_origin)
    return resolved


def _inherited_source_representation(
    mdl: MdlFile,
    projection: ProjectionVersion,
    target: str,
    *,
    mapping_selection: str | None = None,
    chain: frozenset[tuple[str, str, int]] = frozenset(),
) -> dict[str, tuple[dict[str, Any], dict[str, str]]]:
    """A direct-mapped field's representation inherited from its source declaration.

    A mapping declared for a model reaches every projection that maps it, or
    converting an annotation to a mapping would silently drop the hint for every
    derived projection -- which is exactly what `samples/mvp/customer.mdl`
    showed. The projection's own entry still wins, option by option.

    A source that is itself a projection resolves the same way, so the chain is
    walked to the model that started it. A cyclic chain is already refused when
    the workspace loads; `chain` carries the declarations resolved so far so
    that resolving one anyway terminates.
    """
    source = projection.source
    if source is None or source.version is None or "." not in source.model:
        return {}
    source_domain_name, source_model = source.model.rsplit(".", 1)
    try:
        # Through the registry resolver, since a source may be pinned by a range
        # or minimum rather than an exact version.
        resolved = resolve_model_ref(mdl, f"{source_domain_name}.{source_model}", source.version).version
    except LookupError, ValueError:
        return {}
    if not isinstance(resolved, ModelVersion | ProjectionVersion):
        return {}
    if (source_domain_name, source_model, resolved.version) in chain:
        return {}
    try:
        source_options = explain_target_mapping(
            mdl,
            source_domain_name,
            source_model,
            resolved.version,
            target,
            mapping_selection=mapping_selection,
            _chain=chain,
        )
    except LookupError:
        return {}
    except MappingSelectionError:
        # The selection names a mapping declared for the projection, not for its
        # source. A selection applies to whichever declaration declares it, so
        # the source falls back to its own default rather than failing.
        try:
            source_options = explain_target_mapping(
                mdl, source_domain_name, source_model, resolved.version, target, _chain=chain
            )
        except LookupError:
            return {}
    inherited: dict[str, tuple[dict[str, Any], dict[str, str]]] = {}
    for field in projection.fields:
        if not isinstance(field.mapping, DirectMapping):
            continue
        options, origin = source_options.get(field.mapping.source_field, ({}, {}))
        carried = {key: value for key, value in options.items() if origin.get(key) not in (None, "built-in")}
        if carried:
            inherited[field.name] = (carried, {key: origin[key] for key in carried})
    return inherited


def validate_mapping_options(mdl: MdlFile, *, path: str = "<workspace>") -> list[Diagnostic]:
    """Resolve every mapping field's effective name/using, reporting conflicts and
    unsupported representations (C06, D1). Runs after :func:`validate_mapping_references`
    has already confirmed every target and field path exists.
    """
    diagnostics: list[Diagnostic] = _validate_workspace_mappings(mdl, path)
    for domain in mdl.domains:
        diagnostics.extend(_validate_naming_vocabulary(domain.mappings, path))
        diagnostics.extend(_validate_domain_naming_conflicts(domain, path))
        for mapping in domain.mappings:
            if mapping.for_declaration is None or mapping.for_version is None:
                continue
            target_domain, target_name = _qualify(domain.name, mapping.for_declaration)
            candidates = [
                candidate
                for candidate in _iter_candidates_for_name(
                    mdl, target_domain, target_name, allowed_kinds=frozenset({"model", "projection"})
                )
                if _matches_declaration(candidate, mapping.for_version, target_domain, target_name)
            ]
            for candidate in candidates:
                for target_block in mapping.targets:
                    for field_option in target_block.fields:
                        try:
                            resolve_field_representation(
                                mdl, domain, candidate, target_block.target, field_option.field_path
                            )
                        except MappingSelectionError:
                            # Multiple named mappings legitimately coexist as alternatives;
                            # an explicit selection is only required when actually compiling
                            # or explaining a specific target (C07), not at load/validate time.
                            continue
                        except (MappingOptionConflictError, MappingRepresentationError) as error:
                            diagnostics.append(
                                Diagnostic(code="MAP-002", message=str(error), severity="error", path=path)
                            )
    return diagnostics


MAPPING_NAMING_CASES = (
    "snake_case",
    "camelCase",
    "PascalCase",
    "SCREAMING_SNAKE_CASE",
    "kebab-case",
    "preserve",
)
"""Every case convention a mapping's `naming` accepts.

`apply_case_style` returns its input unchanged for anything it does not
recognise, and the grammar is `"naming" IDENT`, so without this an author's
typo was accepted and silently converted nothing. `preserve` is a member rather
than the unnamed default so that asking for no conversion is expressible and a
typo cannot be mistaken for it.
"""


def _validate_naming_vocabulary(mappings: Sequence[MappingDecl], path: str) -> list[Diagnostic]:
    """Reject a `naming` value outside the closed vocabulary, at any scope."""
    return [
        Diagnostic(
            code="MAP-002",
            message=(
                f"mapping {mapping.name!r} target {target_block.target!r} declares naming "
                f"{target_block.naming!r}, which is not a case convention; accepted: "
                f"{', '.join(MAPPING_NAMING_CASES)}"
            ),
            severity="error",
            path=path,
        )
        for mapping in mappings
        for target_block in mapping.targets
        if target_block.naming is not None and target_block.naming not in MAPPING_NAMING_CASES
    ]


def _validate_workspace_mappings(mdl: MdlFile, path: str) -> list[Diagnostic]:
    """A `workspace` block's mappings carry conventions and nothing narrower.

    Resolution reads only an unbound workspace mapping's `naming`, so a `for`
    clause there would be accepted and never applied -- the silent loss the
    gates forbid. The declaration it names belongs in its own domain, where
    every scope below workspace can reach it.
    """
    if mdl.workspace is None:
        return []
    diagnostics = _validate_naming_vocabulary(mdl.workspace.mappings, path)
    diagnostics.extend(
        Diagnostic(
            code="MAP-006",
            message=(
                f"mapping {mapping.name!r} in the workspace block binds "
                f"{mapping.for_declaration!r}; a workspace mapping carries conventions for every domain, so "
                "declare a declaration-bound mapping in that declaration's domain instead"
            ),
            severity="error",
            path=path,
        )
        for mapping in mdl.workspace.mappings
        if mapping.for_declaration is not None
    )
    return diagnostics


def _validate_domain_naming_conflicts(domain: DomainDef, path: str) -> list[Diagnostic]:
    """Two domain-level unnamed mappings disagreeing on one target's naming convention
    conflict even before any field is resolved through them (equal scope, no override)."""
    diagnostics: list[Diagnostic] = []
    by_target: dict[str, list[tuple[str, str]]] = {}
    for mapping in domain.mappings:
        if mapping.for_declaration is not None:
            continue
        for target_block in mapping.targets:
            if target_block.naming is not None:
                by_target.setdefault(target_block.target, []).append((mapping.name, target_block.naming))
    for target, entries in by_target.items():
        conventions = {naming for _, naming in entries}
        if len(conventions) > 1:
            names = ", ".join(f"{mapping_name!r} ({naming!r})" for mapping_name, naming in entries)
            diagnostics.append(
                Diagnostic(
                    code="MAP-002",
                    message=f"domain {domain.name!r} target {target!r} has conflicting naming conventions: {names}",
                    severity="error",
                    path=path,
                )
            )
    return diagnostics


def _field_type_at_path(fields: list[FieldDef] | list[ProjectionField], segments: list[str]) -> FieldType | None:
    current: list[FieldDef] | list[ProjectionField] = fields
    for index, segment in enumerate(segments):
        field = next((item for item in current if item.name == segment), None)
        if field is None:
            return None
        field_type = getattr(field, "type", None)
        if index == len(segments) - 1:
            return field_type
        if not isinstance(field_type, ObjectType):
            return None
        current = field_type.fields
    return None


def _qualify(domain_name: str, declaration_ref: str) -> tuple[str, str]:
    if "." in declaration_ref:
        domain, _, name = declaration_ref.partition(".")
        return domain, name
    return domain_name, declaration_ref


def _declaration_fields(declaration: object) -> list[FieldDef] | list[ProjectionField]:
    if isinstance(declaration, ModelVersion):
        return declaration.fields
    if isinstance(declaration, ProjectionVersion):
        return declaration.fields
    return []


def _field_path_exists(fields: list[FieldDef] | list[ProjectionField], segments: list[str]) -> bool:
    if not segments or not segments[0]:
        return False
    current: list[FieldDef] | list[ProjectionField] = fields
    for index, segment in enumerate(segments):
        field = next((item for item in current if item.name == segment), None)
        if field is None:
            return False
        if index == len(segments) - 1:
            return True
        field_type = getattr(field, "type", None)
        if not isinstance(field_type, ObjectType):
            return False
        current = field_type.fields
    return False


def _version_bounds(version_spec: VersionSpec) -> tuple[int, int | None]:
    """Return (inclusive low, inclusive high or None for unbounded)."""
    if isinstance(version_spec, (VersionExact, VersionPinned)):
        return version_spec.version, version_spec.version
    if isinstance(version_spec, VersionRange):
        return version_spec.min_inclusive, version_spec.max_exclusive - 1
    if isinstance(version_spec, VersionMin):
        return version_spec.min_inclusive, None
    raise TypeError(f"unsupported version selector: {version_spec!r}")


def _ranges_overlap(a: VersionSpec, b: VersionSpec) -> bool:
    a_low, a_high = _version_bounds(a)
    b_low, b_high = _version_bounds(b)
    low = max(a_low, b_low)
    if a_high is None and b_high is None:
        return True
    high = min(h for h in (a_high, b_high) if h is not None)
    return low <= high


def _contains(outer: VersionSpec, inner: VersionSpec) -> bool:
    outer_low, outer_high = _version_bounds(outer)
    inner_low, inner_high = _version_bounds(inner)
    if outer_high is None:
        return inner_low >= outer_low
    if inner_high is None:
        return False
    return outer_low <= inner_low and inner_high <= outer_high


def _reject_conflicting_overlaps(
    by_target: dict[tuple[str, str], list[tuple[str, MappingDecl]]],
    path: str,
) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    for (target_domain, target_name), entries in by_target.items():
        for i in range(len(entries)):
            for j in range(i + 1, len(entries)):
                _, mapping_a = entries[i]
                _, mapping_b = entries[j]
                version_a = mapping_a.for_version
                version_b = mapping_b.for_version
                if version_a is None or version_b is None or not _ranges_overlap(version_a, version_b):
                    continue
                if _contains(version_a, version_b) or _contains(version_b, version_a):
                    continue
                diagnostics.append(
                    Diagnostic(
                        code="MAP-003",
                        message=(
                            f"mappings {mapping_a.name!r} ({_format_version_spec(version_a)}) and "
                            f"{mapping_b.name!r} ({_format_version_spec(version_b)}) both target "
                            f"{target_domain}.{target_name} with overlapping version ranges where neither "
                            "contains the other; narrow or reorder the selectors."
                        ),
                        severity="error",
                        path=path,
                    )
                )
    return diagnostics
