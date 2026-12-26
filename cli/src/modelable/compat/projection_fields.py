from __future__ import annotations

from modelable.dependency_graph import resolve_projection_aliases
from modelable.parser.ir import (
    ComputedMapping,
    DirectMapping,
    FieldType,
    MdlFile,
    ModelVersion,
    ProjectionField,
    ProjectionVersion,
    ValueConstraint,
    WireTargetHint,
)


def resolve_projection_field_type_and_optionality(
    field: ProjectionField,
    projection: ProjectionVersion,
    mdl: MdlFile,
    *,
    _visiting: frozenset[tuple[int, str]] = frozenset(),
) -> tuple[FieldType | None, bool | None]:
    """Resolve a projection field's effective type and optionality from its source.

    Computed-mapping fields have no traceable source field, so both values
    are None for them. Direct-mapping fields resolve through the same
    canonical alias walk `dependency_graph.resolve_projection_aliases` uses,
    so this always agrees with how the rest of the compiler resolves "what
    does alias X refer to" for a projection. Handles projections sourced
    from other projections by recursing through the nested projection's own
    mapping, with a cycle guard.
    """
    if isinstance(field.mapping, ComputedMapping):
        return None, None

    key = (id(projection), field.name)
    if key in _visiting:
        return None, None

    aliases = resolve_projection_aliases(projection, mdl)
    resolved = aliases.get(field.mapping.source_alias)
    if resolved is None:
        return None, None

    return _resolve_field_from_version(resolved.version, field.mapping.source_field, mdl, _visiting=_visiting | {key})


def _resolve_field_from_version(
    version: ModelVersion | ProjectionVersion,
    field_name: str,
    mdl: MdlFile,
    *,
    _visiting: frozenset[tuple[int, str]] = frozenset(),
) -> tuple[FieldType | None, bool | None]:
    if isinstance(version, ModelVersion):
        for source_field in version.fields:
            if source_field.name == field_name:
                return source_field.type, source_field.optional
        return None, None

    nested_field = next((f for f in version.fields if f.name == field_name), None)
    if nested_field is None:
        return None, None
    return resolve_projection_field_type_and_optionality(nested_field, version, mdl, _visiting=_visiting)


def resolve_projection_field_constraints(
    field: ProjectionField,
    projection: ProjectionVersion,
    mdl: MdlFile,
    *,
    _visiting: frozenset[tuple[int, str]] = frozenset(),
) -> list[ValueConstraint]:
    """Return explicit projection field constraints or inherit from the resolved direct source."""
    if field.constraints:
        return list(field.constraints)
    if isinstance(field.mapping, ComputedMapping):
        return []
    key = (id(projection), field.name)
    if key in _visiting:
        return []
    aliases = resolve_projection_aliases(projection, mdl)
    resolved = aliases.get(field.mapping.source_alias)
    if resolved is None:
        return []
    version = resolved.version
    if isinstance(version, ModelVersion):
        source_field = next((item for item in version.fields if item.name == field.mapping.source_field), None)
        return list(source_field.constraints) if source_field is not None else []
    nested_field = next((item for item in version.fields if item.name == field.mapping.source_field), None)
    if nested_field is None:
        return []
    return resolve_projection_field_constraints(nested_field, version, mdl, _visiting=_visiting | {key})


def resolve_projection_field_wire(
    field: ProjectionField,
    projection: ProjectionVersion,
    mdl: MdlFile,
    *,
    _visiting: frozenset[tuple[int, str]] = frozenset(),
) -> dict[str, WireTargetHint]:
    """Merge a direct-mapped field's wire targets with its source field's.

    The projection's own annotations win; the source's provide defaults, so a
    `@wire(json: "number")` on an entity field reaches every projection that
    direct-maps it without the hint being repeated. Recurses through a chained
    projection source, merging at each hop with the nearer projection winning.

    Shared because the same value's representation must not depend on which
    target renders it: `emitters/rust.py` resolved this through its own private
    walk while `emitters/typescript.py` read only the projection field's own
    hints, so one value emitted as `number` from the entity and `string` from a
    projection of it (consumer report #981).
    """
    if not isinstance(field.mapping, DirectMapping):
        return field.wire_targets()
    key = (id(projection), field.name)
    if key in _visiting:
        return field.wire_targets()
    resolved = resolve_projection_aliases(projection, mdl).get(field.mapping.source_alias)
    if resolved is None:
        return field.wire_targets()
    version = resolved.version
    if isinstance(version, ModelVersion):
        source_field = next((item for item in version.fields if item.name == field.mapping.source_field), None)
        source_wire = source_field.wire_targets() if source_field is not None else {}
        return {**source_wire, **field.wire_targets()}
    nested_field = next((item for item in version.fields if item.name == field.mapping.source_field), None)
    if nested_field is None:
        return field.wire_targets()
    nested_wire = resolve_projection_field_wire(nested_field, version, mdl, _visiting=_visiting | {key})
    return {**nested_wire, **field.wire_targets()}
