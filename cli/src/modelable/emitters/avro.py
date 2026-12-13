from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import PurePath
from typing import Any

from modelable.compiler.workspace import Workspace
from modelable.emitters.avro_plan import emit_avro_projection_plan
from modelable.emitters.base import EmittedArtifact, compute_content_hash
from modelable.emitters.diagnostics import emit_warning, enum_member_collision, type_loss
from modelable.emitters.naming import find_identifier_collisions
from modelable.parser.ir import (
    ArrayType,
    DecimalType,
    EnumRefType,
    EnumType,
    FieldDef,
    FieldType,
    FixedBinaryType,
    MapType,
    ModelVersion,
    NamedType,
    ObjectType,
    PrimitiveType,
    RefType,
    SemanticTypeDecl,
    UnionType,
    VersionMin,
)
from modelable.planner.plans import build_plan_documents
from modelable.planner.protocol import PLAN_V1_SCHEMA
from modelable.registry.resolver import (
    resolve_model_ref,
    resolve_named_declaration,
    resolve_ref_type,
)


@dataclass
class _AvroContext:
    workspace: Any
    namespace: str
    warnings: list[str] = field(default_factory=list)
    named: set[str] = field(default_factory=set)


def emit_avro(workspace: Workspace, out_dir: PurePath) -> list[EmittedArtifact]:
    """Emit deterministic Avro record schemas for models and event projections."""
    artifacts: list[EmittedArtifact] = []
    plans = {
        (plan["domain"], plan["projection"], plan["version"]): plan
        for plan in build_plan_documents(workspace, schema=PLAN_V1_SCHEMA)
    }
    for domain in sorted(workspace.mdl.domains, key=lambda item: item.name):
        for name in sorted(domain.models):
            for model_version in sorted(domain.models[name], key=lambda item: item.version):
                ref = f"{domain.name}.{name}@{model_version.version}"
                artifacts.append(_emit_record(domain.name, name, model_version, ref, workspace, out_dir))
        for name in sorted(domain.projections):
            if not name.endswith("Event"):
                continue
            for projection_version in sorted(domain.projections[name], key=lambda item: item.version):
                ref = f"{domain.name}.{name}@{projection_version.version}"
                plan = plans[(domain.name, name, projection_version.version)]
                artifacts.append(emit_avro_projection_plan(plan, out_dir))
    return artifacts


def _emit_record(
    domain_name: str,
    name: str,
    version: ModelVersion,
    ref: str,
    workspace: Workspace,
    out_dir: PurePath,
) -> EmittedArtifact:
    context = _AvroContext(workspace.mdl, domain_name)
    schema = _record_schema(name, version.fields, version.version, "model", ref, context)
    return _artifact(ref, domain_name, name, version.version, schema, context.warnings, out_dir)


def _record_schema(
    name: str,
    fields: Sequence[FieldDef],
    version: int,
    kind: str,
    ref: str,
    context: _AvroContext,
) -> dict[str, Any]:
    avro_fields: list[dict[str, Any]] = []
    for model_field in fields:
        has_default = getattr(model_field, "default", None) is not None
        field_schema = _field_schema(
            model_field,
            model_field.type,
            context,
            [name, model_field.name],
            has_non_null_default=has_default,
        )
        entry: dict[str, Any] = {"name": _avro_name(model_field.name), "type": field_schema}
        if has_default:
            entry["default"] = _parse_default(model_field.default, field_schema)
        elif model_field.optional or model_field.nullable:
            entry["default"] = None
        avro_fields.append(entry)
    return {
        "type": "record",
        "name": _avro_name(f"{name}V{version}"),
        "namespace": context.namespace,
        "fields": avro_fields,
        "x-modelable": {"ref": ref, "kind": kind, "version": version},
    }


def _union_with_null(schema: Any, *, non_null_first: bool) -> list[Any]:
    branches = list(schema) if isinstance(schema, list) else [schema]
    non_null = [branch for branch in branches if branch != "null"]
    return [*non_null, "null"] if non_null_first else ["null", *non_null]


def _field_schema(
    field: FieldDef,
    field_type: FieldType,
    context: _AvroContext,
    path: list[str],
    *,
    has_non_null_default: bool = False,
) -> Any:
    schema = _type_schema(field_type, context, path)
    if field.nullable or field.optional:
        return _union_with_null(schema, non_null_first=has_non_null_default)
    return schema


def _type_schema(field_type: FieldType, context: _AvroContext, path: list[str]) -> Any:
    if isinstance(field_type, PrimitiveType):
        return _primitive_schema(field_type, context)
    if isinstance(field_type, DecimalType):
        return {"type": "bytes", "logicalType": "decimal", "precision": field_type.precision, "scale": field_type.scale}
    if isinstance(field_type, FixedBinaryType):
        return {"type": "fixed", "name": _avro_name("".join(path) + "Fixed"), "size": field_type.length}
    if isinstance(field_type, ArrayType):
        return {"type": "array", "items": _type_schema(field_type.item, context, [*path, "Item"])}
    if isinstance(field_type, MapType):
        if not isinstance(field_type.key, PrimitiveType) or field_type.key.kind != "string":
            context.warnings.append(type_loss(f"Avro map key at {'.'.join(path)}; Avro requires string keys"))
        return {"type": "map", "values": _type_schema(field_type.value, context, [*path, "Value"])}
    if isinstance(field_type, EnumType):
        name = _avro_name("".join(path) + "Enum")
        for identifier, members in find_identifier_collisions(field_type.values, _avro_name).items():
            context.warnings.append(enum_member_collision("avro", ".".join(path), identifier, members))
        return {"type": "enum", "name": name, "symbols": [_avro_name(value) for value in field_type.values]}
    if isinstance(field_type, EnumRefType):
        return _enum_ref_schema(field_type, context, path)
    if isinstance(field_type, ObjectType):
        return _object_schema(field_type, context, path)
    if isinstance(field_type, RefType):
        try:
            resolved = resolve_ref_type(field_type, context.workspace)
        except LookupError:
            context.warnings.append(type_loss(f"unresolved Avro reference {field_type.target}"))
            return "string"
        if not isinstance(resolved.version, ModelVersion):
            context.warnings.append(type_loss(f"Avro reference target is not a model {field_type.target}"))
            return "string"
        key = next((item for item in resolved.version.fields if item.is_key), None)
        if key is None:
            context.warnings.append(type_loss(f"Avro reference target without a key {field_type.target}"))
            return "string"
        return _type_schema(key.type, context, [*path, "Ref"])
    if isinstance(field_type, NamedType):
        try:
            resolved = resolve_named_declaration(
                context.workspace,
                context.namespace,
                field_type.name,
                include_enum_projections=False,
            )
            semantic = resolved.declaration if isinstance(resolved.declaration, SemanticTypeDecl) else None
        except LookupError, TypeError:
            semantic = None
        if semantic is not None:
            return _type_schema(semantic.underlying, context, [*path, field_type.name])
        model_ref = field_type.name if "." in field_type.name else f"{context.namespace}.{field_type.name}"
        try:
            resolved = resolve_model_ref(context.workspace, model_ref, VersionMin(min_inclusive=1))
        except LookupError:
            context.warnings.append(type_loss(f"unresolved Avro named type {field_type.name}"))
            return "string"
        if isinstance(resolved.version, ModelVersion):
            return _named_record_schema(resolved.version, context, path)
        context.warnings.append(type_loss(f"Avro named type target is not a model {field_type.name}"))
        return "string"
    if isinstance(field_type, UnionType):
        context.warnings.append(
            emit_warning("EMIT002", f"Avro discriminator '{field_type.discriminator}' is not represented in a union")
        )
        return [_type_schema(variant.type, context, [*path, variant.tag]) for variant in field_type.variants]
    return "string"


def _enum_ref_schema(field_type: EnumRefType, context: _AvroContext, path: list[str]) -> Any:
    """Render an exact-versioned enum-backed semantic reference as one
    qualified named Avro enum (evolution plan E9), reused via Avro's
    named-type string reference on every repeat instead of re-declaring a
    fresh field-local enum per occurrence.
    """
    try:
        resolved = resolve_named_declaration(
            context.workspace,
            context.namespace,
            field_type.name,
            exact_version=field_type.version,
            include_enum_projections=False,
        )
    except LookupError:
        context.warnings.append(type_loss(f"unresolved Avro enum reference {field_type.name}"))
        return "string"
    if not isinstance(resolved.declaration, SemanticTypeDecl):
        context.warnings.append(type_loss(f"unresolved Avro enum reference {field_type.name}"))
        return "string"
    declaring_domain = resolved.domain_name
    decl = resolved.declaration
    if not isinstance(decl.underlying, EnumType):
        context.warnings.append(type_loss(f"Avro enum reference target is not enum-backed {field_type.name}"))
        return "string"
    avro_name = _avro_name(decl.name)
    qualified_name = f"{declaring_domain}.{avro_name}"
    tracking_key = f"enum:{qualified_name}"
    if tracking_key in context.named:
        return qualified_name
    context.named.add(tracking_key)
    for identifier, members in find_identifier_collisions(decl.underlying.values, _avro_name).items():
        context.warnings.append(enum_member_collision("avro", qualified_name, identifier, members))
    return {
        "type": "enum",
        "name": avro_name,
        "namespace": declaring_domain,
        "symbols": [_avro_name(value) for value in decl.underlying.values],
    }


def _named_record_schema(version: ModelVersion, context: _AvroContext, path: list[str]) -> Any:
    """Render a resolved named type (value or entity) as its own Avro record."""
    name = _avro_name("".join(path))
    if name in context.named:
        return name
    context.named.add(name)
    fields_out: list[dict[str, Any]] = []
    for item in version.fields:
        has_default = item.default is not None
        item_schema = _field_schema(item, item.type, context, [*path, item.name], has_non_null_default=has_default)
        entry: dict[str, Any] = {"name": _avro_name(item.name), "type": item_schema}
        if has_default:
            entry["default"] = _parse_default(item.default, item_schema)
        elif item.optional or item.nullable:
            entry["default"] = None
        fields_out.append(entry)
    return {
        "type": "record",
        "name": name,
        "fields": fields_out,
    }


def _object_schema(field_type: ObjectType, context: _AvroContext, path: list[str]) -> dict[str, Any] | str:
    name = _avro_name("".join(path))
    if name in context.named:
        return name
    context.named.add(name)
    fields_out: list[dict[str, Any]] = []
    for obj_field in field_type.fields:
        has_default = obj_field.default is not None
        item_schema = _field_schema(
            obj_field, obj_field.type, context, [*path, obj_field.name], has_non_null_default=has_default
        )
        entry: dict[str, Any] = {"name": _avro_name(obj_field.name), "type": item_schema}
        if has_default:
            entry["default"] = _parse_default(obj_field.default, item_schema)
        elif obj_field.optional or obj_field.nullable:
            entry["default"] = None
        fields_out.append(entry)
    return {
        "type": "record",
        "name": name,
        "fields": fields_out,
    }


def _primitive_schema(field_type: PrimitiveType, context: _AvroContext) -> Any:
    kind = field_type.kind
    if kind == "bool":
        return "boolean"
    if kind in {"int", "i8", "i16", "i32", "u8", "u16", "u32"}:
        return "int"
    if kind in {"i64", "u64"}:
        return "long"
    if kind in {"i128", "u128"}:
        fixed_name = f"Modelable{kind.upper()}"
        if fixed_name in context.named:
            return fixed_name
        context.named.add(fixed_name)
        return {"type": "fixed", "name": fixed_name, "size": 16}
    if kind == "float":
        return "double"
    if kind == "binary":
        return "bytes"
    if kind == "date":
        return {"type": "int", "logicalType": "date"}
    if kind == "time":
        return {"type": "int", "logicalType": "time-millis"}
    if kind == "timestamp":
        return {"type": "long", "logicalType": "timestamp-millis"}
    if kind == "duration":
        if "ModelableDuration" in context.named:
            return "ModelableDuration"
        context.named.add("ModelableDuration")
        return {"type": "fixed", "name": "ModelableDuration", "size": 12, "logicalType": "duration"}
    if kind == "uuid":
        return {"type": "string", "logicalType": "uuid"}
    if kind in {"json", "string"}:
        return "string"
    return "string"


def _parse_default(value: str | None, schema: Any) -> Any:
    if value is None:
        return None
    if isinstance(schema, list):
        schema = next((branch for branch in schema if branch != "null"), schema[0])
    if schema == "boolean":
        return value.lower() == "true"
    if isinstance(schema, str) and schema in {"int", "long", "float", "double"}:
        try:
            return float(value) if schema in {"float", "double"} else int(value)
        except ValueError:
            return value
    return value.strip('"')


def _artifact(
    ref: str,
    domain: str,
    name: str,
    version: int,
    schema: dict[str, Any],
    warnings: list[str],
    out_dir: PurePath,
) -> EmittedArtifact:
    artifact_id = f"{domain}.{name}.v{version}"
    return EmittedArtifact(
        target="avro",
        ref=ref,
        artifact_id=artifact_id,
        path=out_dir / domain / f"{name}.v{version}.avsc",
        content=schema,
        content_hash=compute_content_hash(schema),
        warnings=warnings,
    )


def _avro_name(value: str) -> str:
    result = re.sub(r"[^A-Za-z0-9_]", "_", value)
    if not result or result[0].isdigit():
        result = f"_{result}"
    return result
