from __future__ import annotations

from typing import Any

from modelable.compat.projection_fields import resolve_projection_field_type_and_optionality
from modelable.dependency_graph import resolve_projection_aliases
from modelable.emitters.shapes import TypeShape
from modelable.parser.ir import DirectMapping, MdlFile, ModelVersion, ProjectionVersion


def projection_field_shape(field: Any, projection: ProjectionVersion, mdl: MdlFile) -> TypeShape | None:
    """Resolve a projection field to the shape of the source field it maps.

    Resolves through the same canonical alias walk every other subsystem
    uses (``dependency_graph.resolve_projection_aliases``), so a field
    mapped from a *joined* source resolves correctly, not only one mapped
    from the projection's primary source. Also resolves through a chained
    projection source (a projection sourced from another projection),
    recursing with a cycle guard, instead of degrading to ``None`` the
    moment the immediate source isn't a model.

    Returns ``None`` when the field is not a direct mapping or the source
    cannot be resolved; callers then degrade the field to their target's
    ``any`` type and record a type-loss warning.
    """
    if not isinstance(field.mapping, DirectMapping):
        return None
    field_type, optional = resolve_projection_field_type_and_optionality(field, projection, mdl)
    if field_type is None:
        return None
    return TypeShape.from_field_type(
        field_type,
        optional=bool(optional),
        nullable=_resolve_nullable(field, projection, mdl),
    )


def _resolve_nullable(
    field: Any,
    projection: ProjectionVersion,
    mdl: MdlFile,
    *,
    _visiting: frozenset[tuple[int, str]] = frozenset(),
) -> bool:
    if not isinstance(field.mapping, DirectMapping):
        return False
    key = (id(projection), field.name)
    if key in _visiting:
        return False
    resolved = resolve_projection_aliases(projection, mdl).get(field.mapping.source_alias)
    if resolved is None:
        return False
    version = resolved.version
    if isinstance(version, ModelVersion):
        source_field = next((item for item in version.fields if item.name == field.mapping.source_field), None)
        return bool(source_field.nullable) if source_field is not None else False
    nested_field = next((item for item in version.fields if item.name == field.mapping.source_field), None)
    if nested_field is None:
        return False
    return _resolve_nullable(nested_field, version, mdl, _visiting=_visiting | {key})
