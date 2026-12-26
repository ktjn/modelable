from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from modelable.compiler.workspace import Workspace
from modelable.emitters.base import EmittedArtifact, compute_content_hash, render_nested_definitions
from modelable.emitters.base import artifact_id as _artifact_id
from modelable.emitters.csharp_plan import emit_csharp_projection_plan
from modelable.emitters.diagnostics import type_loss
from modelable.emitters.named_types import resolve_named_ref, resolve_named_types
from modelable.emitters.naming import apply_case_style, find_identifier_collisions
from modelable.emitters.naming import pascalize_titlecase as _pascalize
from modelable.emitters.projection_shapes import projection_field_shape
from modelable.emitters.shapes import TypeShape
from modelable.parser.ir import (
    DomainDef,
    EnumProjectionDecl,
    EnumType,
    MdlFile,
    ModelVersion,
    ProjectionVersion,
    SemanticTypeDecl,
)
from modelable.planner.plans import build_plan_documents
from modelable.planner.protocol import PLAN_V1_SCHEMA
from modelable.registry.mapping_resolver import explain_target_mapping
from modelable.registry.resolver import latest_semantic_type_declarations


def emit_csharp(workspace: Workspace, out_dir: Path) -> list[EmittedArtifact]:
    """Emit C# source files for every model and projection version."""
    artifacts: list[EmittedArtifact] = []
    plans = {
        (plan["domain"], plan["projection"], plan["version"]): plan
        for plan in build_plan_documents(workspace, schema=PLAN_V1_SCHEMA)
    }
    for domain in workspace.mdl.domains:
        named_names, named_shapes = resolve_named_types(
            workspace.mdl,
            current_domain=domain.name,
            model_name=_stable_type_name,
            emit_nominal_enums=True,
        )
        latest_decls = latest_semantic_type_declarations(domain)
        for decl in latest_decls:
            if isinstance(decl.underlying, EnumType):
                artifacts.append(_emit_enum_type(domain, decl, out_dir))
        for decl in domain.semantic_types:
            if isinstance(decl.underlying, EnumType) and decl not in latest_decls:
                artifacts.append(_emit_versioned_enum_type(domain, decl, out_dir))
        for projection in domain.enum_projections:
            artifacts.append(_emit_enum_projection(domain, projection, out_dir))
        for model_name, model_versions in domain.models.items():
            for model_version in model_versions:
                artifacts.append(
                    _emit_model(domain, model_name, model_version, out_dir, named_names, named_shapes, workspace.mdl)
                )
        for projection_name, projection_versions in domain.projections.items():
            for projection_version in projection_versions:
                artifacts.append(
                    _emit_projection(
                        domain,
                        projection_name,
                        projection_version,
                        out_dir,
                        workspace.mdl,
                        named_names,
                        named_shapes,
                        plans[(domain.name, projection_name, projection_version.version)],
                    )
                )
    return artifacts


def _namespace_name(domain: str) -> str:
    return f"Modelable.{_pascalize(domain)}"


def _stable_type_name(domain: str, name: str, version: int) -> str:
    return f"{_pascalize(domain)}{_pascalize(name)}V{version}"


def _emit_model(
    domain: DomainDef,
    model_name: str,
    version: ModelVersion,
    out_dir: Path,
    named_names: dict[str, str],
    named_shapes: dict[str, TypeShape],
    mdl: MdlFile,
) -> EmittedArtifact:
    artifact_id = _artifact_id(domain.name, model_name, version.version)
    type_name = _stable_type_name(domain.name, model_name, version.version)
    imports: set[str] = set()
    nested_definitions: dict[str, list[str]] = {}
    warnings: list[str] = []

    declaration_json_wire = version.wire_targets().get("json")
    field_case = declaration_json_wire.field_case if declaration_json_wire is not None else None
    # A mapping's `using` option (C06/C07, T08) takes priority over the
    # legacy `@wire(json: ...)` encoding hint for a wide integer field's
    # JSON attribute choice, and its explicit per-field `as` (T08a) names the
    # JSON property outright, winning over a declaration-level
    # `@wire(json.fieldCase: ...)` convention.
    effective_options = explain_target_mapping(mdl, domain.name, model_name, version.version, "json")
    mapped_names = {
        name: options["name"]
        for name, (options, origin) in effective_options.items()
        if options.get("name") is not None and origin.get("name") != "built-in"
    }
    params: list[str] = []
    for field in version.fields:
        shape = TypeShape.from_field_type(
            field.type, optional=field.optional, nullable=getattr(field, "nullable", False)
        )
        csharp_type = _shape_to_csharp(
            shape,
            owner_type=type_name,
            path=[field.name],
            definitions=nested_definitions,
            imports=imports,
            warnings=warnings,
            named_names=named_names,
            named_shapes=named_shapes,
            mdl=mdl,
            current_domain=domain.name,
        )
        wire_targets = field.wire_targets()
        json_name = mapped_names.get(field.name, apply_case_style(field.name, field_case) if field_case else field.name)
        params.append(f'    [JsonPropertyName("{json_name}")]')
        if shape.optional and not shape.nullable:
            params.append("    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]")
        using = effective_options.get(field.name, ({}, {}))[0].get("using")
        attrs = _csharp_json_attrs(
            shape, wire_targets, using=using, named_shapes=named_shapes, current_domain=domain.name
        )
        params.extend(f"    {attr}" for attr in attrs)
        prefix = "required " if not shape.optional else ""
        params.append(f"    public {prefix}{csharp_type} {_property_name(field.name)} {{ get; init; }}")

    lines = _header_lines(_namespace_name(domain.name), imports)
    lines.append(f"public sealed record {type_name}")
    lines.append("{")
    lines.extend(params)
    lines.append("}")
    lines.extend(render_nested_definitions(nested_definitions))
    if any("ModelableDecimalJsonConverter" in line for line in params) or any(
        "ModelableDecimalJsonConverter" in line for defs in nested_definitions.values() for line in defs
    ):
        lines.extend(_decimal_converter_lines())

    text = "\n".join(lines) + "\n"
    return EmittedArtifact(
        target="csharp",
        ref=f"{domain.name}.{model_name}@{version.version}",
        artifact_id=artifact_id,
        path=out_dir / f"{artifact_id}.cs",
        content=text,
        content_hash=compute_content_hash(text),
        warnings=warnings,
    )


def _emit_projection(
    domain: DomainDef,
    projection_name: str,
    version: ProjectionVersion,
    out_dir: Path,
    mdl: MdlFile,
    named_names: dict[str, str],
    named_shapes: dict[str, TypeShape],
    plan: dict[str, object],
) -> EmittedArtifact:
    return emit_csharp_projection_plan(
        plan,
        out_dir,
        named_types=_named_plan_types(domain.name, version, mdl, named_names, named_shapes),
    )


def _named_plan_types(
    current_domain: str,
    version: ProjectionVersion,
    mdl: MdlFile,
    named_names: dict[str, str],
    named_shapes: dict[str, TypeShape],
) -> dict[str, tuple[str, str]]:
    result: dict[str, tuple[str, str]] = {}

    def visit(shape: TypeShape) -> None:
        if shape.kind == "named":
            declaring_domain, named_name, _ = resolve_named_ref(
                mdl,
                current_domain=current_domain,
                ref=shape.ref or "",
                names=named_names,
                shapes=named_shapes,
                emit_nominal_enums=True,
                emit_nominal_enum_projections=True,
                exact_version=shape.version,
            )
            if declaring_domain is not None and named_name is not None:
                result[f"{shape.ref}|{shape.version if shape.version is not None else '?'}"] = (
                    named_name,
                    declaring_domain,
                )
            return
        if shape.kind == "array" and shape.element is not None:
            visit(shape.element)
        elif shape.kind == "map":
            if shape.key is not None:
                visit(shape.key)
            if shape.value is not None:
                visit(shape.value)
        elif shape.kind == "object":
            for field in shape.fields:
                visit(field.shape)

    for field in version.fields:
        shape = projection_field_shape(field, version, mdl)
        if shape is not None:
            visit(shape)
    return result


def _unwrap_shape(shape: TypeShape, named_shapes: Mapping[str, TypeShape], current_domain: str) -> TypeShape:
    seen: set[tuple[str, int | None]] = set()
    cur = shape
    while cur.kind == "named":
        key = (cur.ref or "", cur.version)
        if key in seen:
            break
        seen.add(key)
        resolved = named_shapes.get(f"{cur.ref}|{cur.version if cur.version is not None else '?'}") or named_shapes.get(
            f"{current_domain}.{cur.ref}|{cur.version if cur.version is not None else '?'}"
        )
        if resolved is None:
            for k, v in named_shapes.items():
                if k.startswith(f"{cur.ref}|") or k.endswith(f".{cur.ref}|?"):
                    resolved = v
                    break
        if resolved is None:
            break
        cur = resolved
    return cur


def _csharp_json_attrs(
    field_type: object,
    wire_targets: object,
    *,
    using: str | None = None,
    named_shapes: Mapping[str, TypeShape] | None = None,
    current_domain: str = "",
) -> list[str]:
    json_hint = wire_targets.get("json") if hasattr(wire_targets, "get") else None
    encoding = using if using is not None else getattr(json_hint, "encoding", None) if json_hint is not None else None
    if encoding == "number":
        return []
    resolved = (
        _unwrap_shape(field_type, named_shapes, current_domain)
        if isinstance(field_type, TypeShape) and named_shapes is not None
        else field_type
    )
    if isinstance(resolved, TypeShape):
        if resolved.kind == "decimal":
            return ["[JsonConverter(typeof(ModelableDecimalJsonConverter))]"]
        if resolved.kind == "primitive" and (
            resolved.ref in {"i64", "u64", "i128", "u128"}
            or (encoding == "string" and resolved.ref in {"int", "float"})
        ):
            return [
                "[JsonNumberHandling(JsonNumberHandling.AllowReadingFromString | JsonNumberHandling.WriteAsString)]"
            ]
        return []
    kind = getattr(resolved, "kind", None)
    if type(resolved).__name__ == "DecimalType":
        return ["[JsonConverter(typeof(ModelableDecimalJsonConverter))]"]
    if kind in {"i64", "u64", "i128", "u128"} or (encoding == "string" and kind in {"int", "float"}):
        return ["[JsonNumberHandling(JsonNumberHandling.AllowReadingFromString | JsonNumberHandling.WriteAsString)]"]
    return []


def _decimal_converter_lines() -> list[str]:
    return [
        "",
        "file sealed class ModelableDecimalJsonConverter : JsonConverter<decimal>",
        "{",
        "    public override decimal Read(ref Utf8JsonReader reader, Type typeToConvert, JsonSerializerOptions options) =>",
        "        reader.TokenType == JsonTokenType.String",
        "            ? decimal.Parse(reader.GetString()!, System.Globalization.CultureInfo.InvariantCulture)",
        "            : reader.GetDecimal();",
        "",
        "    public override void Write(Utf8JsonWriter writer, decimal value, JsonSerializerOptions options) =>",
        "        writer.WriteStringValue(value.ToString(System.Globalization.CultureInfo.InvariantCulture));",
        "}",
    ]


def _header_lines(namespace: str, imports: set[str]) -> list[str]:
    return [
        "#nullable enable",
        "using System;",
        "using System.Collections.Generic;",
        "using System.Text.Json;",
        "using System.Text.Json.Serialization;",
        *sorted(imports),
        "",
        f"namespace {namespace};",
        "",
    ]


def _property_name(value: str) -> str:
    return _pascalize(value)


def _shape_to_csharp(
    shape: TypeShape,
    *,
    owner_type: str,
    path: list[str],
    definitions: dict[str, list[str]],
    imports: set[str],
    warnings: list[str],
    named_names: dict[str, str],
    named_shapes: dict[str, TypeShape],
    mdl: MdlFile,
    current_domain: str,
) -> str:
    base = _shape_base_to_csharp(
        shape,
        owner_type=owner_type,
        path=path,
        definitions=definitions,
        imports=imports,
        warnings=warnings,
        named_names=named_names,
        named_shapes=named_shapes,
        mdl=mdl,
        current_domain=current_domain,
    )
    if shape.optional or shape.nullable:
        return f"{base}?"
    return base


def _shape_base_to_csharp(
    shape: TypeShape,
    *,
    owner_type: str,
    path: list[str],
    definitions: dict[str, list[str]],
    imports: set[str],
    warnings: list[str],
    named_names: dict[str, str],
    named_shapes: dict[str, TypeShape],
    mdl: MdlFile,
    current_domain: str,
) -> str:
    if shape.kind == "primitive":
        return _primitive_to_csharp(shape.ref or "string")
    if shape.kind == "decimal":
        return "decimal"
    if shape.kind == "fixed_binary":
        field_ref = f"{owner_type}.{'.'.join(path)}"
        warnings.append(type_loss(f"{field_ref} (binary({shape.length}) length is not enforced by the C# type system)"))
        return "byte[]"
    if shape.kind == "array":
        element = shape.element or TypeShape(kind="primitive", ref="object")
        inner = _shape_to_csharp(
            element,
            owner_type=owner_type,
            path=[*path, "Item"],
            definitions=definitions,
            imports=imports,
            warnings=warnings,
            named_names=named_names,
            named_shapes=named_shapes,
            mdl=mdl,
            current_domain=current_domain,
        )
        return f"List<{inner}>"
    if shape.kind == "map":
        value = shape.value or TypeShape(kind="primitive", ref="object")
        inner = _shape_to_csharp(
            value,
            owner_type=owner_type,
            path=[*path, "Value"],
            definitions=definitions,
            imports=imports,
            warnings=warnings,
            named_names=named_names,
            named_shapes=named_shapes,
            mdl=mdl,
            current_domain=current_domain,
        )
        return f"Dictionary<string, {inner}>"
    if shape.kind == "ref":
        return "string"
    if shape.kind == "enum":
        return "string"
    if shape.kind == "named":
        declaring_domain, named_name, inline_shape = resolve_named_ref(
            mdl,
            current_domain=current_domain,
            ref=shape.ref or "",
            names=named_names,
            shapes=named_shapes,
            emit_nominal_enums=True,
            emit_nominal_enum_projections=True,
            exact_version=shape.version,
        )
        if named_name is not None:
            if declaring_domain is not None and declaring_domain != current_domain:
                imports.add(f"using {_namespace_name(declaring_domain)};")
            return named_name
        if inline_shape is not None:
            return _shape_base_to_csharp(
                inline_shape,
                owner_type=owner_type,
                path=path,
                definitions=definitions,
                imports=imports,
                warnings=warnings,
                named_names=named_names,
                named_shapes=named_shapes,
                mdl=mdl,
                current_domain=current_domain,
            )
        return _pascalize(shape.ref or "Named")
    if shape.kind == "object":
        type_name = _nested_type_name(owner_type, path)
        if type_name not in definitions:
            definitions[type_name] = _build_record_definition(
                type_name,
                shape,
                owner_type=owner_type,
                path=path,
                definitions=definitions,
                imports=imports,
                warnings=warnings,
                named_names=named_names,
                named_shapes=named_shapes,
                mdl=mdl,
                current_domain=current_domain,
            )
        return type_name
    return "object"


def _primitive_to_csharp(kind: str) -> str:
    mapping = {
        "string": "string",
        "bool": "bool",
        "int": "int",
        "float": "double",
        "uuid": "Guid",
        "timestamp": "DateTime",
        "date": "DateOnly",
        "time": "TimeOnly",
        "duration": "TimeSpan",
        "binary": "byte[]",
        "u8": "byte",
        "u16": "ushort",
        "u32": "uint",
        "u64": "ulong",
        "u128": "UInt128",
        "i8": "sbyte",
        "i16": "short",
        "i32": "int",
        "i64": "long",
        "i128": "Int128",
    }
    return mapping.get(kind, "string")


def _nested_type_name(owner_type: str, path: list[str]) -> str:
    suffix = "".join(_pascalize(part) for part in path)
    return f"{owner_type}{suffix}" if suffix else owner_type


def _build_record_definition(
    type_name: str,
    shape: TypeShape,
    *,
    owner_type: str,
    path: list[str],
    definitions: dict[str, list[str]],
    imports: set[str],
    warnings: list[str],
    named_names: dict[str, str],
    named_shapes: dict[str, TypeShape],
    mdl: MdlFile,
    current_domain: str,
) -> list[str]:
    lines = [f"public sealed record {type_name}", "{"]
    for field in shape.fields:
        child_shape = field.shape
        child_type = _shape_to_csharp(
            child_shape,
            owner_type=owner_type,
            path=[*path, field.name],
            definitions=definitions,
            imports=imports,
            warnings=warnings,
            named_names=named_names,
            named_shapes=named_shapes,
            mdl=mdl,
            current_domain=current_domain,
        )
        prefix = "required " if not child_shape.optional else ""
        lines.append(f'    [JsonPropertyName("{field.name}")]')
        if child_shape.optional and not child_shape.nullable:
            lines.append("    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]")
        lines.extend(
            f"    {attr}"
            for attr in _csharp_json_attrs(child_shape, {}, named_shapes=named_shapes, current_domain=current_domain)
        )
        lines.append(f"    public {prefix}{child_type} {_property_name(field.name)} {{ get; init; }}")
    lines.append("}")
    return lines


def _enum_member_name(value: str) -> str:
    return _pascalize(value)


def _validate_enum_members(owner: str, values: list[str]) -> None:
    for identifier, members in find_identifier_collisions(values, _enum_member_name).items():
        joined_members = ", ".join(repr(member) for member in members)
        raise ValueError(f"{owner}: C# enum members {joined_members} all generate identifier {identifier!r}")


def _emit_enum_type(domain: DomainDef, decl: SemanticTypeDecl, out_dir: Path) -> EmittedArtifact:
    """Emit one reusable C# ``enum`` for an enum-backed semantic declaration
    (evolution plan E8), imported everywhere it's referenced instead of
    degrading to a bare ``string``.

    C# enum members can't carry per-value data the way a Java or Rust enum
    can, so the wire mapping lives on companion extension methods
    (``ToWireValue()``/``ToXyz(string)``) instead of relying on
    ``Enum.ToString()``, which would emit the PascalCase member name rather
    than the canonical wire value.
    """
    assert isinstance(decl.underlying, EnumType)
    return _emit_enum_artifact(
        domain,
        type_name=decl.name,
        values=decl.underlying.values,
        ref=f"{domain.name}.{decl.name}",
        artifact_id=f"{domain.name}.{decl.name}",
        out_dir=out_dir,
    )


def _emit_enum_artifact(
    domain: DomainDef,
    *,
    type_name: str,
    values: list[str],
    ref: str,
    artifact_id: str,
    out_dir: Path,
) -> EmittedArtifact:
    _validate_enum_members(ref, values)
    members = [(_enum_member_name(value), value) for value in values]

    lines = [
        "#nullable enable",
        "using System;",
        "",
        f"namespace {_namespace_name(domain.name)};",
        "",
        f"public enum {type_name}",
        "{",
        *(f"    {member}," for member, _ in members),
        "}",
        "",
        f"public static class {type_name}Extensions",
        "{",
        f"    public static string ToWireValue(this {type_name} value) => value switch",
        "    {",
        *(f'        {type_name}.{member} => "{value}",' for member, value in members),
        f'        _ => throw new ArgumentOutOfRangeException(nameof(value), value, "Unknown {type_name}"),',
        "    };",
        "",
        f"    public static {type_name} To{type_name}(this string value) => value switch",
        "    {",
        *(f'        "{value}" => {type_name}.{member},' for member, value in members),
        f'        _ => throw new ArgumentException($"Unknown {type_name} wire value: {{value}}", nameof(value)),',
        "    };",
        "}",
    ]
    text = "\n".join(lines) + "\n"
    return EmittedArtifact(
        target="csharp",
        ref=ref,
        artifact_id=artifact_id,
        path=out_dir / f"{artifact_id}.cs",
        content=text,
        content_hash=compute_content_hash(text),
        warnings=[],
    )


def _emit_enum_projection(domain: DomainDef, projection: EnumProjectionDecl, out_dir: Path) -> EmittedArtifact:
    type_name = f"{_pascalize(domain.name)}{projection.name}V{projection.version}"
    return _emit_enum_artifact(
        domain,
        type_name=type_name,
        values=projection.members,
        ref=f"{domain.name}.{projection.name}@{projection.version}",
        artifact_id=f"{domain.name}.{projection.name}.v{projection.version}",
        out_dir=out_dir,
    )


def _emit_versioned_enum_type(domain: DomainDef, decl: SemanticTypeDecl, out_dir: Path) -> EmittedArtifact:
    assert isinstance(decl.underlying, EnumType)
    type_name = f"{_pascalize(domain.name)}{decl.name}V{decl.version}"
    return _emit_enum_artifact(
        domain,
        type_name=type_name,
        values=decl.underlying.values,
        ref=f"{domain.name}.{decl.name}@{decl.version}",
        artifact_id=f"{domain.name}.{decl.name}.v{decl.version}",
        out_dir=out_dir,
    )
