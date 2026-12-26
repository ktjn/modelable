from __future__ import annotations

from typing import Any

from modelable.dependency_graph import resolve_projection_aliases
from modelable.parser.ir import (
    AnnClassification,
    AnnDeprecated,
    AnnKey,
    AnnOwner,
    AnnPii,
    AnnServer,
    ArrayType,
    DecimalType,
    DirectMapping,
    EnumProjectionDecl,
    EnumRefType,
    EnumType,
    FieldDef,
    FieldType,
    FixedBinaryType,
    MapType,
    MdlFile,
    ModelVersion,
    NamedType,
    ObjectType,
    PrimitiveType,
    ProjectionField,
    ProjectionVersion,
    RefType,
    SemanticTypeDecl,
    UnionType,
    ValueConstraint,
    WireTargetHint,
)
from modelable.registry.resolver import (
    resolve_model_ref,
    resolve_named_declaration,
    resolve_ref_key_field,
)

_INTEGER_BOUNDS: dict[str, tuple[int, int]] = {
    "u8": (0, 2**8 - 1),
    "u16": (0, 2**16 - 1),
    "u32": (0, 2**32 - 1),
    "u64": (0, 2**64 - 1),
    "u128": (0, 2**128 - 1),
    "i8": (-(2**7), 2**7 - 1),
    "i16": (-(2**15), 2**15 - 1),
    "i32": (-(2**31), 2**31 - 1),
    "i64": (-(2**63), 2**63 - 1),
    "i128": (-(2**127), 2**127 - 1),
}

_STRING_WIRE_INTEGERS: dict[str, str] = {
    "u64": r"^\d+$",
    "u128": r"^\d+$",
    "i64": r"^-?\d+$",
    "i128": r"^-?\d+$",
}


def _primitive_to_json_schema(kind: str) -> dict[str, Any]:
    if kind in _STRING_WIRE_INTEGERS:
        return {"type": "string", "pattern": _STRING_WIRE_INTEGERS[kind], "x-modelable-integer": kind}
    if kind in _INTEGER_BOUNDS:
        low, high = _INTEGER_BOUNDS[kind]
        return {"type": "integer", "minimum": low, "maximum": high}
    mapping: dict[str, dict[str, Any]] = {
        "string": {"type": "string"},
        "bool": {"type": "boolean"},
        "int": {"type": "integer", "format": "int64"},
        "float": {"type": "number"},
        "uuid": {"type": "string", "format": "uuid"},
        "timestamp": {"type": "string", "format": "date-time"},
        "date": {"type": "string", "format": "date"},
        "time": {"type": "string", "format": "time"},
        "duration": {"type": "string", "format": "duration"},
        "binary": {"type": "string", "contentEncoding": "base64"},
        "json": {},
    }
    return mapping.get(kind, {"type": "string"})


def _definition_name(path: list[str]) -> str:
    return "".join(_pascalize_part(part) for part in path if part)


def _pascalize_part(value: str) -> str:
    return value[:1].upper() + value[1:] if value else value


def _resolve_projection_field_type(
    field: ProjectionField,
    projection: ProjectionVersion,
    mdl: MdlFile,
) -> FieldType | None:
    source_field = _resolve_projection_source_field(field, projection, mdl)
    return source_field.type if source_field is not None else None


def _resolve_projection_source_field(
    field: ProjectionField,
    projection: ProjectionVersion,
    mdl: MdlFile,
) -> FieldDef | None:
    """Resolve the JSON Schema type for a projection field from its source model."""
    if not isinstance(field.mapping, DirectMapping):
        return None

    # Find the source model version that matches the projection source.
    source_fqn = projection.source.model
    try:
        source_domain, source_model = source_fqn.rsplit(".", 1)
    except ValueError:
        return None

    try:
        resolved = resolve_model_ref(mdl, f"{source_domain}.{source_model}", projection.source.version)
    except LookupError:
        return None
    source_mv = resolved.version

    for src_field in source_mv.fields:
        if isinstance(src_field, FieldDef) and src_field.name == field.mapping.source_field:
            return src_field

    return None


def _field_to_json_schema(
    field: FieldDef | ProjectionField,
    field_type: FieldType | None = None,
    defs: dict[str, dict[str, Any]] | None = None,
    path: list[str] | None = None,
    *,
    mdl: MdlFile | None = None,
    ref_base: str = "#/$defs/",
    inherited_constraints: tuple[ValueConstraint, ...] = (),
    effective_using: str | None = None,
) -> dict[str, Any]:
    prop = (
        _type_to_json_schema(field_type, defs=defs, path=path, mdl=mdl, ref_base=ref_base)
        if field_type is not None
        else {}
    )

    if getattr(field, "nullable", False):
        if isinstance(prop.get("type"), str):
            prop["type"] = [prop["type"], "null"]
        else:
            prop = {"anyOf": [prop, {"type": "null"}]}

    wire_targets = field.wire_targets()
    if effective_using is not None:
        # A mapping's resolved `using` (C06/C07, T06a) states the same JSON
        # representation an inline `@wire(json: ...)` hint used to, so it is
        # folded into the same hint view: the declared type choice below and
        # the emitted `x-modelable-wire` metadata both follow from one source,
        # and moving an option from the annotation into a mapping leaves this
        # target's output unchanged.
        existing = wire_targets.get("json")
        wire_targets = {
            **wire_targets,
            "json": (
                existing.model_copy(update={"encoding": effective_using})
                if existing is not None
                else WireTargetHint(encoding=effective_using)
            ),
        }
    if wire_targets:
        prop["x-modelable-wire"] = {target: _wire_hint_to_json(hint) for target, hint in sorted(wire_targets.items())}

    for ann in field.annotations:
        if isinstance(ann, AnnKey):
            prop["x-modelable-field"] = {**(prop.get("x-modelable-field") or {}), "key": True}
        elif isinstance(ann, AnnPii):
            prop["x-modelable-field"] = {**(prop.get("x-modelable-field") or {}), "pii": True}
        elif isinstance(ann, AnnClassification):
            prop["x-modelable-classification"] = ann.level
        elif isinstance(ann, AnnDeprecated):
            prop["deprecated"] = True
            prop["x-modelable-field"] = {
                **(prop.get("x-modelable-field") or {}),
                "replacedBy": ann.replaced_by,
            }
        elif isinstance(ann, AnnOwner):
            prop["x-modelable-field"] = {
                **(prop.get("x-modelable-field") or {}),
                "owner": ann.team,
            }
        elif isinstance(ann, AnnServer):
            prop["x-modelable-field"] = {
                **(prop.get("x-modelable-field") or {}),
                "server": True,
            }

    constraint_keys = {
        "min_length": "minLength",
        "max_length": "maxLength",
        "min_items": "minItems",
        "max_items": "maxItems",
        "unique_items": "uniqueItems",
    }
    for constraint in [*getattr(field, "constraints", []), *inherited_constraints]:
        if constraint.kind in {"min", "max"} and isinstance(constraint.value, (int, float)):
            prop["minimum" if constraint.kind == "min" else "maximum"] = constraint.value
        elif constraint.kind in constraint_keys:
            prop[constraint_keys[constraint.kind]] = constraint.value
        elif constraint.kind in {"pattern", "format"}:
            prop[constraint.kind] = constraint.value

    is_nullable = bool(getattr(field, "nullable", False))
    json_hint = wire_targets.get("json")
    if json_hint is not None and json_hint.encoding == "number":
        if isinstance(field_type, PrimitiveType) and field_type.kind in _INTEGER_BOUNDS:
            low, high = _INTEGER_BOUNDS[field_type.kind]
            prop["type"] = ["integer", "null"] if is_nullable else "integer"
            prop["minimum"] = low
            prop["maximum"] = high
            prop.pop("pattern", None)
            prop.pop("x-modelable-integer", None)
        elif isinstance(field_type, DecimalType):
            prop["type"] = ["number", "null"] if is_nullable else "number"
            prop.pop("pattern", None)
    elif (
        json_hint is not None
        and json_hint.encoding == "string"
        and (
            isinstance(field_type, DecimalType) or (isinstance(field_type, PrimitiveType) and field_type.kind == "int")
        )
    ):
        prop["type"] = ["string", "null"] if is_nullable else "string"
        prop.pop("format", None)

    return prop


def _decimal_pattern(precision: int, scale: int) -> str:
    """Build a precision/scale-bounded regex pattern for decimal string wire values."""
    if scale <= 0:
        return rf"^-?\d{{1,{max(1, precision)}}}$"
    if precision <= scale:
        return rf"^-?0(?:\.\d{{1,{scale}}})?$"
    return rf"^-?\d{{1,{precision - scale}}}(?:\.\d{{1,{scale}}})?$"


def _type_to_json_schema(
    field_type: FieldType | None,
    defs: dict[str, dict[str, Any]] | None = None,
    path: list[str] | None = None,
    *,
    mdl: MdlFile | None = None,
    ref_base: str = "#/$defs/",
) -> dict[str, Any]:
    if isinstance(field_type, PrimitiveType):
        schema = _primitive_to_json_schema(field_type.kind)
        if field_type.kind == "uuid" and field_type.version == 7:
            schema = {**schema, "x-modelable-uuid-version": 7}
        return schema
    if isinstance(field_type, DecimalType):
        return {
            "type": "string",
            "pattern": _decimal_pattern(field_type.precision, field_type.scale),
            "x-modelable-field": {"decimalPrecision": field_type.precision, "decimalScale": field_type.scale},
        }
    if isinstance(field_type, FixedBinaryType):
        return {
            "type": "string",
            "contentEncoding": "base64",
            "x-modelable-fixed-length": field_type.length,
        }
    if isinstance(field_type, ArrayType):
        return {
            "type": "array",
            "items": _type_to_json_schema(field_type.item, defs=defs, path=path, mdl=mdl, ref_base=ref_base),
        }
    if isinstance(field_type, MapType):
        return {
            "type": "object",
            "additionalProperties": _type_to_json_schema(
                field_type.value, defs=defs, path=path, mdl=mdl, ref_base=ref_base
            ),
        }
    if isinstance(field_type, RefType):
        if mdl is not None:
            try:
                resolved, key_field = resolve_ref_key_field(field_type, mdl)
            except LookupError:
                resolved, key_field = None, None
            if resolved is not None:
                if ref_base == "#/components/schemas/":
                    if key_field is not None:
                        return _type_to_json_schema(key_field.type, defs=defs, path=path, mdl=mdl, ref_base=ref_base)
                    return {"type": "string", "x-modelable-ref": field_type.target}
                def_name = f"{resolved.domain_name}.{resolved.model_name}.v{resolved.version.version}"
                if defs is not None and def_name not in defs:
                    defs[def_name] = {"title": resolved.model_name, "type": "object"}
                    ref_props: dict[str, dict[str, Any]] = {}
                    ref_req: list[str] = []
                    if isinstance(resolved.version, ModelVersion):
                        for target_field in resolved.version.fields:
                            ref_props[target_field.name] = _field_to_json_schema(
                                target_field,
                                target_field.type,
                                defs=defs,
                                path=[resolved.model_name, target_field.name],
                                mdl=mdl,
                                ref_base=ref_base,
                            )
                            if not target_field.optional:
                                ref_req.append(target_field.name)
                    elif isinstance(resolved.version, ProjectionVersion):
                        alias_map = resolve_projection_aliases(resolved.version, mdl)
                        for proj_field in resolved.version.fields:
                            src_field_def: FieldDef | None = None
                            resolved_type: FieldType = PrimitiveType(kind="string")
                            if isinstance(proj_field.mapping, DirectMapping):
                                src_target = alias_map.get(proj_field.mapping.source_alias)
                                if src_target is not None:
                                    cand = next(
                                        (
                                            f
                                            for f in src_target.version.fields
                                            if f.name == proj_field.mapping.source_field
                                        ),
                                        None,
                                    )
                                    if isinstance(cand, FieldDef):
                                        src_field_def = cand
                                        resolved_type = cand.type
                            schema_field: FieldDef | ProjectionField = (
                                src_field_def if src_field_def is not None else proj_field
                            )
                            ref_props[proj_field.name] = _field_to_json_schema(
                                schema_field,
                                resolved_type,
                                defs=defs,
                                path=[resolved.model_name, proj_field.name],
                                mdl=mdl,
                                ref_base=ref_base,
                            )
                            if not (src_field_def.optional if src_field_def is not None else False):
                                ref_req.append(proj_field.name)
                    target_def: dict[str, Any] = {
                        "title": resolved.model_name,
                        "type": "object",
                        "properties": ref_props,
                    }
                    if ref_req:
                        target_def["required"] = ref_req
                    defs[def_name] = target_def
                return {"$ref": f"{ref_base}{def_name}"}
        return {
            "type": "string",
            "x-modelable-ref": field_type.target,
        }
    if isinstance(field_type, EnumType):
        return {
            "type": "string",
            "enum": field_type.values,
        }
    if isinstance(field_type, EnumRefType):
        if mdl is not None:
            try:
                resolved = resolve_named_declaration(
                    mdl,
                    "",
                    field_type.name,
                    exact_version=field_type.version,
                    include_enum_projections=True,
                )
            except LookupError:
                pass
            else:
                if isinstance(resolved.declaration, SemanticTypeDecl) and isinstance(
                    resolved.declaration.underlying, EnumType
                ):
                    return _enum_values_to_json_schema(
                        resolved.domain_name,
                        resolved.declaration.name,
                        resolved.declaration.underlying.values,
                        defs=defs,
                        ref_base=ref_base,
                    )
                if isinstance(resolved.declaration, EnumProjectionDecl):
                    return _enum_values_to_json_schema(
                        resolved.domain_name,
                        resolved.declaration.name,
                        resolved.declaration.members,
                        defs=defs,
                        ref_base=ref_base,
                    )
        return {"type": "string"}
    if isinstance(field_type, NamedType):
        if mdl is not None:
            try:
                resolved = resolve_named_declaration(
                    mdl,
                    "",
                    field_type.name,
                    include_enum_projections=True,
                )
            except (LookupError, TypeError):  # fmt: skip
                resolved = None
            if resolved is not None:
                if isinstance(resolved.declaration, SemanticTypeDecl) and isinstance(
                    resolved.declaration.underlying, EnumType
                ):
                    return _enum_values_to_json_schema(
                        resolved.domain_name,
                        resolved.declaration.name,
                        resolved.declaration.underlying.values,
                        defs=defs,
                        ref_base=ref_base,
                    )
                if isinstance(resolved.declaration, EnumProjectionDecl):
                    return _enum_values_to_json_schema(
                        resolved.domain_name,
                        resolved.declaration.name,
                        resolved.declaration.members,
                        defs=defs,
                        ref_base=ref_base,
                    )
        def_name = _definition_name([field_type.name])
        if defs is not None:
            defs.setdefault(
                def_name,
                {
                    "title": field_type.name,
                    "type": "object",
                    "x-modelable-field": {"namedType": field_type.name},
                },
            )
            return {"$ref": f"{ref_base}{def_name}"}
        return {
            "type": "object",
            "x-modelable-field": {"namedType": field_type.name},
        }
    if isinstance(field_type, ObjectType):
        def_name = _definition_name(path or ["InlineObject"])
        if defs is not None:
            defs.setdefault(
                def_name, _object_type_to_json_schema(field_type, defs=defs, path=path, mdl=mdl, ref_base=ref_base)
            )
            return {"$ref": f"{ref_base}{def_name}"}
        return _object_type_to_json_schema(field_type, defs=defs, path=path, mdl=mdl, ref_base=ref_base)
    if isinstance(field_type, UnionType):
        variants = []
        mapping = {}
        for variant in field_type.variants:
            variant_path = [*(path or ["Union"]), variant.tag]
            variant_schema = _type_to_json_schema(
                variant.type, defs=defs, path=variant_path, mdl=mdl, ref_base=ref_base
            )
            variants.append(
                {
                    "allOf": [
                        variant_schema,
                        {
                            "type": "object",
                            "properties": {field_type.discriminator: {"const": variant.tag}},
                            "required": [field_type.discriminator],
                        },
                    ]
                }
            )
            mapping[variant.tag] = variant_schema.get("$ref", "#")
        return {
            "oneOf": variants,
            "discriminator": {"propertyName": field_type.discriminator, "mapping": mapping},
        }

    return {"type": "object"}


def _enum_values_to_json_schema(
    declaring_domain: str,
    name: str,
    values: list[str],
    *,
    defs: dict[str, dict[str, Any]] | None,
    ref_base: str,
) -> dict[str, Any]:
    """Render an enum-backed semantic or enum-projection declaration as one
    reusable named schema referenced via ``$ref``.
    """
    def_name = _definition_name([declaring_domain, name])
    schema = {"title": name, "type": "string", "enum": list(values)}
    if defs is not None:
        defs.setdefault(def_name, schema)
        return {"$ref": f"{ref_base}{def_name}"}
    return schema


def _object_type_to_json_schema(
    field_type: ObjectType,
    defs: dict[str, dict[str, Any]] | None = None,
    path: list[str] | None = None,
    *,
    mdl: MdlFile | None = None,
    ref_base: str = "#/$defs/",
) -> dict[str, Any]:
    prop: dict[str, Any] = {"title": _definition_name(path or ["InlineObject"]), "type": "object"}
    props: dict[str, dict[str, Any]] = {}
    req: list[str] = []
    for f in field_type.fields:
        child_path = [*(path or []), f.name]
        props[f.name] = _field_to_json_schema(f, f.type, defs=defs, path=child_path, mdl=mdl, ref_base=ref_base)
        if not f.optional:
            req.append(f.name)
    prop["properties"] = props
    if req:
        prop["required"] = req
    return prop


def _wire_hint_to_json(hint: Any) -> dict[str, object]:
    data: dict[str, object] = {}
    if hint.encoding is not None:
        data["encoding"] = hint.encoding
    if hint.type is not None:
        data["type"] = hint.type
    if hint.case is not None:
        data["case"] = hint.case
    if hint.overrides:
        data["overrides"] = {key: hint.overrides[key] for key in sorted(hint.overrides)}
    return data
