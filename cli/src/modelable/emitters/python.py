from __future__ import annotations

import keyword
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from modelable.compiler.workspace import Workspace
from modelable.emitters.base import EmittedArtifact, compute_content_hash, render_nested_definitions
from modelable.emitters.base import artifact_id as _artifact_id
from modelable.emitters.named_types import resolve_named_ref, resolve_named_types
from modelable.emitters.naming import find_identifier_collisions, package_name
from modelable.emitters.naming import pascalize_plain as _pascalize
from modelable.emitters.naming import snake_case as _snake_case
from modelable.emitters.projection_shapes import projection_field_shape
from modelable.emitters.python_plan import emit_python_projection_plan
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
from modelable.registry.resolver import latest_semantic_type_declarations, resolve_named_declaration


def emit_python(workspace: Workspace, out_dir: Path) -> list[EmittedArtifact]:
    """Emit Python dataclass modules for every published model and projection version."""
    artifacts: list[EmittedArtifact] = []
    plans = {
        (plan["domain"], plan["projection"], plan["version"]): plan
        for plan in build_plan_documents(workspace, schema=PLAN_V1_SCHEMA)
    }
    for domain in workspace.mdl.domains:
        named_names, named_shapes = resolve_named_types(
            workspace.mdl, current_domain=domain.name, model_name=_stable_type_name, emit_nominal_enums=True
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


def _stable_type_name(domain: str, name: str, version: int) -> str:
    return f"{_pascalize(domain)}{_pascalize(name)}V{version}"


def _module_filename(type_name: str) -> str:
    return f"{_snake_case(type_name)}.py"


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
    nested_definitions: dict[str, list[str]] = {}
    imports: set[str] = set()
    # A mapping's `using` option (C06/C07, T10) takes priority over the
    # legacy `@wire(json: ...)` encoding hint for a wide integer field's
    # wire codec choice.
    effective_options = explain_target_mapping(mdl, domain.name, model_name, version.version, "json")
    field_specs = _field_specs_from_model_fields(
        version.fields,
        owner_type=type_name,
        path=[],
        definitions=nested_definitions,
        imports=imports,
        named_names=named_names,
        named_shapes=named_shapes,
        mdl=mdl,
        current_domain=domain.name,
        effective_options=effective_options,
    )

    lines = _header_lines(imports)
    lines.extend(_render_dataclass_definition(type_name, field_specs))
    lines.extend(render_nested_definitions(nested_definitions))

    text = "\n".join(lines) + "\n"
    return EmittedArtifact(
        target="python",
        ref=f"{domain.name}.{model_name}@{version.version}",
        artifact_id=artifact_id,
        path=out_dir / _module_path(domain.name, type_name),
        content=text,
        content_hash=compute_content_hash(text),
        warnings=[],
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
    return emit_python_projection_plan(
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
                key = f"{shape.ref}|{shape.version if shape.version is not None else '?'}"
                result[key] = (named_name, declaring_domain)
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


def _header_lines(imports: set[str]) -> list[str]:
    return [
        "from __future__ import annotations",
        "",
        "import base64",
        "from collections.abc import Mapping",
        "from dataclasses import dataclass",
        "from datetime import date, datetime, time, timedelta",
        "from decimal import Decimal",
        "from typing import Any, Optional",
        "from uuid import UUID",
        *sorted(imports),
        "",
    ]


def _module_path(domain: str, type_name: str) -> Path:
    return Path(*_package_name(domain).split(".")) / _module_filename(type_name)


def _package_name(domain: str) -> str:
    return package_name(domain)


def _enum_member_name(value: str) -> str:
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", value)
    text = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_").upper()
    if text and text[0].isdigit():
        text = f"_{text}"
    return text or "UNKNOWN"


def _validate_enum_members(owner: str, values: list[str]) -> None:
    for identifier, members in find_identifier_collisions(values, _enum_member_name).items():
        joined_members = ", ".join(repr(member) for member in members)
        raise ValueError(f"{owner}: Python enum members {joined_members} all generate identifier {identifier!r}")


def _emit_enum_type(domain: DomainDef, decl: SemanticTypeDecl, out_dir: Path) -> EmittedArtifact:
    """Emit one reusable Python ``StrEnum`` for an enum-backed semantic
    declaration (evolution plan E8), imported everywhere it's referenced
    instead of degrading to a bare ``str`` annotation.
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
    lines = [
        "from __future__ import annotations",
        "",
        "from enum import StrEnum",
        "",
        "",
        f"class {type_name}(StrEnum):",
        *(f"    {_enum_member_name(value)} = {value!r}" for value in values),
    ]
    text = "\n".join(lines) + "\n"
    return EmittedArtifact(
        target="python",
        ref=ref,
        artifact_id=artifact_id,
        path=out_dir / _module_path(domain.name, type_name),
        content=text,
        content_hash=compute_content_hash(text),
        warnings=[],
    )


def _field_name(value: str) -> str:
    ident = re.sub(r"[^A-Za-z0-9_]", "_", value)
    if not ident or ident[0].isdigit():
        ident = f"_{ident}"
    return f"{ident}_" if keyword.iskeyword(ident) else ident


def _encode_wire_expr(expr: str, codec: object) -> str:
    if codec == "string_int" or codec == "decimal" or codec == "uuid":
        return f"str({expr})"
    if codec in {"datetime", "date", "time"}:
        return f"{expr}.isoformat()"
    if codec == "timedelta":
        return f"{expr}.total_seconds()"
    if codec == "bytes":
        return f'base64.b64encode({expr}).decode("ascii")'
    if isinstance(codec, tuple):
        kind = codec[0]
        if kind == "enum":
            return f'{expr}.value if hasattr({expr}, "value") else str({expr})'
        if kind == "object":
            return f"{expr}.to_json_dict()"
        if kind == "array":
            return f"[{_encode_wire_expr('_item', codec[1])} for _item in {expr}]"
        if kind == "map":
            return f"{{str(_k): {_encode_wire_expr('_v', codec[1])} for _k, _v in {expr}.items()}}"
    return expr


def _decode_wire_expr(expr: str, codec: object) -> str:
    if codec == "string_int":
        return f"int({expr})"
    if codec == "decimal":
        return f"Decimal(str({expr}))"
    if codec == "uuid":
        return f"{expr} if isinstance({expr}, UUID) else UUID(str({expr}))"
    if codec == "datetime":
        return f"{expr} if isinstance({expr}, datetime) else datetime.fromisoformat(str({expr}))"
    if codec == "date":
        return f"{expr} if isinstance({expr}, date) else date.fromisoformat(str({expr}))"
    if codec == "time":
        return f"{expr} if isinstance({expr}, time) else time.fromisoformat(str({expr}))"
    if codec == "timedelta":
        return f"{expr} if isinstance({expr}, timedelta) else timedelta(seconds=float({expr}))"
    if codec == "bytes":
        return f"{expr} if isinstance({expr}, bytes) else base64.b64decode({expr})"
    if isinstance(codec, tuple):
        kind = codec[0]
        if kind == "enum":
            enum_cls = codec[1]
            return f"{expr} if isinstance({expr}, {enum_cls}) else {enum_cls}({expr})"
        if kind == "object":
            obj_cls = codec[1]
            return f"{expr} if isinstance({expr}, {obj_cls}) else {obj_cls}.from_json_dict({expr})"
        if kind == "array":
            return f"[{_decode_wire_expr('_item', codec[1])} for _item in {expr}]"
        if kind == "map":
            return f"{{str(_k): {_decode_wire_expr('_v', codec[1])} for _k, _v in {expr}.items()}}"
    return expr


def _shape_wire_codec(
    shape: TypeShape,
    *,
    owner_type: str,
    path: list[str],
    named_names: dict[str, str],
    named_shapes: dict[str, TypeShape],
    mdl: MdlFile,
    current_domain: str,
    wire_targets: Any = None,
    using: str | None = None,
) -> object:
    json_hint = wire_targets.get("json") if hasattr(wire_targets, "get") else None
    encoding = using if using is not None else getattr(json_hint, "encoding", None) if json_hint is not None else None
    if shape.kind == "primitive":
        kind = shape.ref or "string"
        if kind in {"i64", "u64", "i128", "u128"} and encoding != "number":
            return "string_int"
        if encoding == "string" and kind == "int":
            return "string_int"
        if kind == "uuid":
            return "uuid"
        if kind == "timestamp":
            return "datetime"
        if kind in {"date", "time"}:
            return kind
        if kind == "duration":
            return "timedelta"
        if kind == "binary":
            return "bytes"
        return "plain"
    if shape.kind == "decimal":
        return "plain" if encoding == "number" else "decimal"
    if shape.kind == "fixed_binary":
        return "bytes"
    if shape.kind == "array":
        element = shape.element or TypeShape(kind="primitive", ref="object")
        return (
            "array",
            _shape_wire_codec(
                element,
                owner_type=owner_type,
                path=[*path, "Item"],
                named_names=named_names,
                named_shapes=named_shapes,
                mdl=mdl,
                current_domain=current_domain,
            ),
        )
    if shape.kind == "map":
        value = shape.value or TypeShape(kind="primitive", ref="object")
        return (
            "map",
            _shape_wire_codec(
                value,
                owner_type=owner_type,
                path=[*path, "Value"],
                named_names=named_names,
                named_shapes=named_shapes,
                mdl=mdl,
                current_domain=current_domain,
            ),
        )
    if shape.kind == "object":
        return ("object", _nested_type_name(owner_type, path))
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
            local_name = named_name
            if (
                declaring_domain is not None
                and named_name != owner_type
                and declaring_domain != current_domain
                and not named_name.startswith(_pascalize(declaring_domain))
            ):
                local_name = f"{_pascalize(declaring_domain)}{named_name}"
            if inline_shape is not None and inline_shape.kind == "enum":
                return ("enum", local_name)
            try:
                resolved_decl = resolve_named_declaration(
                    mdl,
                    current_domain,
                    shape.ref or "",
                    exact_version=shape.version,
                    include_enum_projections=True,
                )
            except LookupError:
                resolved_decl = None
            if resolved_decl is not None and (
                isinstance(resolved_decl.declaration, EnumProjectionDecl)
                or (
                    isinstance(resolved_decl.declaration, SemanticTypeDecl)
                    and isinstance(resolved_decl.declaration.underlying, EnumType)
                )
            ):
                return ("enum", local_name)
            return ("object", local_name)
        if inline_shape is not None:
            return _shape_wire_codec(
                inline_shape,
                owner_type=owner_type,
                path=path,
                named_names=named_names,
                named_shapes=named_shapes,
                mdl=mdl,
                current_domain=current_domain,
                wire_targets=wire_targets,
                using=using,
            )
    return "plain"


def _render_dataclass_definition(type_name: str, field_specs: list[Any]) -> list[str]:
    lines = ["@dataclass(frozen=True, slots=True)", f"class {type_name}:"]
    if not field_specs:
        lines.extend(
            [
                "    pass",
                "",
                "    def to_json_dict(self) -> dict[str, Any]:",
                "        return {}",
                "",
                "    @classmethod",
                f"    def from_json_dict(cls, data: Mapping[str, Any]) -> {type_name}:",
                "        return cls()",
            ]
        )
        return lines
    for spec in sorted(field_specs, key=lambda item: (item[3], item[0])):
        _, name, annotation, default_none = spec[:4]
        line = f"    {_field_name(name)}: {annotation}"
        if default_none:
            line += " = None"
        lines.append(line)
    lines.extend(["", "    def to_json_dict(self) -> dict[str, Any]:", "        out: dict[str, Any] = {}"])
    for spec in field_specs:
        name = spec[1]
        py_name = _field_name(name)
        is_optional = spec[4] if len(spec) > 4 else spec[3]
        is_nullable = spec[5] if len(spec) > 5 else False
        codec = spec[6] if len(spec) > 6 else "plain"
        encoded = _encode_wire_expr(f"self.{py_name}", codec)
        if is_optional:
            lines.append(f"        if self.{py_name} is not None:")
            lines.append(f"            out[{name!r}] = {encoded}")
        elif is_nullable:
            lines.append(f"        out[{name!r}] = None if self.{py_name} is None else {encoded}")
        else:
            lines.append(f"        out[{name!r}] = {encoded}")
    lines.extend(
        [
            "        return out",
            "",
            "    @classmethod",
            f"    def from_json_dict(cls, data: Mapping[str, Any]) -> {type_name}:",
            "        return cls(",
        ]
    )
    for spec in field_specs:
        name = spec[1]
        py_name = _field_name(name)
        is_optional = spec[4] if len(spec) > 4 else spec[3]
        is_nullable = spec[5] if len(spec) > 5 else False
        codec = spec[6] if len(spec) > 6 else "plain"
        if is_optional or is_nullable:
            decoded = _decode_wire_expr(f"data[{name!r}]", codec)
            lines.append(f"            {py_name}=None if data.get({name!r}) is None else {decoded},")
        else:
            decoded = _decode_wire_expr(f"data[{name!r}]", codec)
            lines.append(f"            {py_name}={decoded},")
    lines.append("        )")
    return lines


def _field_specs_from_model_fields(
    fields: Any,
    *,
    owner_type: str,
    path: list[str],
    definitions: dict[str, list[str]],
    imports: set[str],
    named_names: dict[str, str],
    named_shapes: dict[str, TypeShape],
    mdl: MdlFile,
    current_domain: str,
    effective_options: Mapping[str, tuple[dict[str, Any], dict[str, str]]] | None = None,
) -> list[Any]:
    specs: list[Any] = []
    for index, field in enumerate(fields):
        shape = TypeShape.from_field_type(
            field.type, optional=field.optional, nullable=getattr(field, "nullable", False)
        )
        annotation = _shape_annotation(
            shape,
            owner_type=owner_type,
            path=[*path, field.name],
            definitions=definitions,
            imports=imports,
            named_names=named_names,
            named_shapes=named_shapes,
            mdl=mdl,
            current_domain=current_domain,
        )
        using = (effective_options or {}).get(field.name, ({}, {}))[0].get("using")
        codec = _shape_wire_codec(
            shape,
            owner_type=owner_type,
            path=[*path, field.name],
            named_names=named_names,
            named_shapes=named_shapes,
            mdl=mdl,
            current_domain=current_domain,
            wire_targets=field.wire_targets(),
            using=using,
        )
        default_none = shape.optional or shape.nullable
        specs.append((index, field.name, annotation, default_none, shape.optional, shape.nullable, codec))
    return specs


def _field_specs_from_object_fields(
    fields: Any,
    *,
    owner_type: str,
    path: list[str],
    definitions: dict[str, list[str]],
    imports: set[str],
    named_names: dict[str, str],
    named_shapes: dict[str, TypeShape],
    mdl: MdlFile,
    current_domain: str,
) -> list[Any]:
    specs: list[Any] = []
    for index, field in enumerate(fields):
        annotation = _shape_annotation(
            field.shape,
            owner_type=owner_type,
            path=[*path, field.name],
            definitions=definitions,
            imports=imports,
            named_names=named_names,
            named_shapes=named_shapes,
            mdl=mdl,
            current_domain=current_domain,
        )
        codec = _shape_wire_codec(
            field.shape,
            owner_type=owner_type,
            path=[*path, field.name],
            named_names=named_names,
            named_shapes=named_shapes,
            mdl=mdl,
            current_domain=current_domain,
            wire_targets=field.wire_targets,
        )
        default_none = field.optional or field.shape.optional or field.shape.nullable
        is_opt = field.optional or field.shape.optional
        is_null = getattr(field, "nullable", False) or field.shape.nullable
        specs.append((index, field.name, annotation, default_none, is_opt, is_null, codec))
    return specs


def _shape_annotation(
    shape: TypeShape,
    *,
    owner_type: str,
    path: list[str],
    definitions: dict[str, list[str]],
    imports: set[str],
    named_names: dict[str, str],
    named_shapes: dict[str, TypeShape],
    mdl: MdlFile,
    current_domain: str,
) -> str:
    base = _shape_base_annotation(
        shape,
        owner_type=owner_type,
        path=path,
        definitions=definitions,
        imports=imports,
        named_names=named_names,
        named_shapes=named_shapes,
        mdl=mdl,
        current_domain=current_domain,
    )
    if shape.optional or shape.nullable:
        return f"Optional[{base}]"
    return base


def _shape_base_annotation(
    shape: TypeShape,
    *,
    owner_type: str,
    path: list[str],
    definitions: dict[str, list[str]],
    imports: set[str],
    named_names: dict[str, str],
    named_shapes: dict[str, TypeShape],
    mdl: MdlFile,
    current_domain: str,
) -> str:
    if shape.kind == "primitive":
        return _primitive_to_python(shape.ref or "string")
    if shape.kind == "decimal":
        return "Decimal"
    if shape.kind == "fixed_binary":
        return "bytes"
    if shape.kind == "array":
        element = shape.element or TypeShape(kind="primitive", ref="object")
        element_type = _shape_annotation(
            element,
            owner_type=owner_type,
            path=[*path, "Item"],
            definitions=definitions,
            imports=imports,
            named_names=named_names,
            named_shapes=named_shapes,
            mdl=mdl,
            current_domain=current_domain,
        )
        return f"list[{element_type}]"
    if shape.kind == "map":
        value = shape.value or TypeShape(kind="primitive", ref="object")
        value_type = _shape_annotation(
            value,
            owner_type=owner_type,
            path=[*path, "Value"],
            definitions=definitions,
            imports=imports,
            named_names=named_names,
            named_shapes=named_shapes,
            mdl=mdl,
            current_domain=current_domain,
        )
        return f"dict[str, {value_type}]"
    if shape.kind == "ref":
        return "str"
    if shape.kind == "enum":
        return "str"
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
            local_name = named_name
            if declaring_domain is not None and named_name != owner_type:
                if declaring_domain != current_domain and not named_name.startswith(_pascalize(declaring_domain)):
                    local_name = f"{_pascalize(declaring_domain)}{named_name}"
                imports.add(
                    f"from {_package_name(declaring_domain)}.{_module_filename(named_name)[:-3]} import "
                    f"{named_name}{f' as {local_name}' if local_name != named_name else ''}"
                )
            return local_name
        if inline_shape is not None:
            return _shape_base_annotation(
                inline_shape,
                owner_type=owner_type,
                path=path,
                definitions=definitions,
                imports=imports,
                named_names=named_names,
                named_shapes=named_shapes,
                mdl=mdl,
                current_domain=current_domain,
            )
        return _pascalize(shape.ref or "Named")
    if shape.kind == "object":
        type_name = _nested_type_name(owner_type, path)
        if type_name not in definitions:
            definitions[type_name] = _render_dataclass_definition(
                type_name,
                _field_specs_from_object_fields(
                    shape.fields,
                    owner_type=owner_type,
                    path=path,
                    definitions=definitions,
                    imports=imports,
                    named_names=named_names,
                    named_shapes=named_shapes,
                    mdl=mdl,
                    current_domain=current_domain,
                ),
            )
        return type_name
    return "object"


def _primitive_to_python(kind: str) -> str:
    mapping = {
        "string": "str",
        "bool": "bool",
        "int": "int",
        "float": "float",
        "uuid": "UUID",
        "timestamp": "datetime",
        "date": "date",
        "time": "time",
        "duration": "timedelta",
        "binary": "bytes",
        "u8": "int",
        "u16": "int",
        "u32": "int",
        "u64": "int",
        "u128": "int",
        "i8": "int",
        "i16": "int",
        "i32": "int",
        "i64": "int",
        "i128": "int",
    }
    return mapping.get(kind, "str")


def _nested_type_name(owner_type: str, path: list[str]) -> str:
    suffix = "".join(_pascalize(part) for part in path)
    return f"{owner_type}{suffix}" if suffix else owner_type


def _emit_enum_projection(domain: DomainDef, projection: EnumProjectionDecl, out_dir: Path) -> EmittedArtifact:
    return _emit_enum_artifact(
        domain,
        type_name=f"{_pascalize(domain.name)}{projection.name}V{projection.version}",
        values=projection.members,
        ref=f"{domain.name}.{projection.name}@{projection.version}",
        artifact_id=f"{domain.name}.{projection.name}.v{projection.version}",
        out_dir=out_dir,
    )


def _emit_versioned_enum_type(domain: DomainDef, decl: SemanticTypeDecl, out_dir: Path) -> EmittedArtifact:
    assert isinstance(decl.underlying, EnumType)
    return _emit_enum_artifact(
        domain,
        type_name=f"{_pascalize(domain.name)}{decl.name}V{decl.version}",
        values=decl.underlying.values,
        ref=f"{domain.name}.{decl.name}@{decl.version}",
        artifact_id=f"{domain.name}.{decl.name}.v{decl.version}",
        out_dir=out_dir,
    )
