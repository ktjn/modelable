"""Parser-free Python projection rendering for supported plan protocols."""

from __future__ import annotations

import keyword
import re
from pathlib import Path
from typing import Any, cast

from modelable.emitters.base import EmittedArtifact, compute_content_hash, render_nested_definitions
from modelable.emitters.base import artifact_id as _artifact_id
from modelable.emitters.diagnostics import type_loss
from modelable.emitters.naming import package_name
from modelable.emitters.naming import pascalize_plain as _pascalize
from modelable.emitters.naming import snake_case as _snake_case
from modelable.emitters.plan_representation import plan_representation
from modelable.planner.protocol import PlanDocument, validate_plan


def emit_python_projection_plan(
    plan: PlanDocument,
    out_dir: Path,
    *,
    named_types: dict[str, tuple[str, str]] | None = None,
) -> EmittedArtifact:
    """Emit one Python projection module from validated plan facts."""
    document = validate_plan(plan)
    domain = _string(document, "domain")
    projection = _string(document, "projection")
    version = _integer(document, "version")
    type_name = f"{_pascalize(domain)}{_pascalize(projection)}V{version}"
    definitions: dict[str, list[str]] = {}
    imports: set[str] = set()
    names = named_types or {}
    warnings: list[str] = []
    field_specs: list[Any] = []

    for index, field in enumerate(_mappings(document.get("fields"))):
        name = _string(field, "name")
        field_type = _source_type(document, field)
        if field_type is None:
            warnings.append(type_loss(f"{domain}.{projection}.{name}"))
            field_specs.append((index, name, "object", False, False, False, "plain"))
            continue
        is_optional = field.get("optional") is True
        is_nullable = field.get("nullable") is True
        optional = is_optional or is_nullable
        annotation = _annotation(
            field_type,
            optional=optional,
            owner_type=type_name,
            path=[name],
            definitions=definitions,
            imports=imports,
            named_types=names,
            current_domain=domain,
        )
        codec = _plan_wire_codec(
            field_type,
            owner_type=type_name,
            path=[name],
            named_types=names,
            current_domain=domain,
            field=field,
            using=_using(document, name),
        )
        field_specs.append((index, name, annotation, optional, is_optional, is_nullable, codec))

    lines = _header_lines(imports)
    lines.extend(_render_dataclass_definition(type_name, field_specs))
    lines.extend(render_nested_definitions(definitions))
    content = "\n".join(lines) + "\n"
    return EmittedArtifact(
        target="python",
        ref=f"{domain}.{projection}@{version}",
        artifact_id=_artifact_id(domain, projection, version),
        path=out_dir / _module_path(domain, type_name),
        content=content,
        content_hash=compute_content_hash(content),
        warnings=warnings,
    )


def _source_type(plan: PlanDocument, field: dict[str, Any]) -> dict[str, Any] | None:
    if field.get("kind") != "direct":
        value = field.get("type")
        return cast(dict[str, Any], value) if isinstance(value, dict) else None
    alias = field.get("source_alias")
    source_name = field.get("source_field")
    relations = [_mapping(plan, "source"), *_mappings(plan.get("joins"))]
    for relation in relations:
        if relation.get("alias") != alias:
            continue
        resolved = relation.get("resolved")
        if not isinstance(resolved, dict):
            continue
        for source in _mappings(resolved.get("fields")):
            if source.get("name") == source_name:
                value = source.get("type")
                return cast(dict[str, Any], value) if isinstance(value, dict) else None
    value = field.get("type")
    return cast(dict[str, Any], value) if isinstance(value, dict) else None


def _annotation(
    field_type: dict[str, Any],
    *,
    optional: bool,
    owner_type: str,
    path: list[str],
    definitions: dict[str, list[str]],
    imports: set[str],
    named_types: dict[str, tuple[str, str]],
    current_domain: str,
) -> str:
    base = _base_annotation(
        field_type,
        owner_type=owner_type,
        path=path,
        definitions=definitions,
        imports=imports,
        named_types=named_types,
        current_domain=current_domain,
    )
    return f"Optional[{base}]" if optional else base


def _base_annotation(
    field_type: dict[str, Any],
    *,
    owner_type: str,
    path: list[str],
    definitions: dict[str, list[str]],
    imports: set[str],
    named_types: dict[str, tuple[str, str]],
    current_domain: str,
) -> str:
    kind = field_type.get("kind")
    if kind == "primitive" or kind in _PRIMITIVE_KINDS:
        primitive_kind = str(field_type.get("type", kind))
        return _primitive_to_python(primitive_kind)
    if kind == "decimal":
        return "Decimal"
    if kind == "fixed_binary":
        return "bytes"
    if kind == "array":
        item = _mapping(field_type, "item")
        return f"list[{_annotation(item, optional=False, owner_type=owner_type, path=[*path, 'Item'], definitions=definitions, imports=imports, named_types=named_types, current_domain=current_domain)}]"
    if kind == "map":
        value = _mapping(field_type, "value")
        return f"dict[str, {_annotation(value, optional=False, owner_type=owner_type, path=[*path, 'Value'], definitions=definitions, imports=imports, named_types=named_types, current_domain=current_domain)}]"
    if kind == "ref":
        return "str"
    if kind == "enum":
        return "str"
    if kind == "enum_ref":
        key = _named_key(str(field_type.get("name", "")), field_type.get("version"))
        resolved = named_types.get(key)
        if resolved is None:
            return "str"
        return _import_named(resolved, imports, current_domain)
    if kind == "named":
        underlying = field_type.get("resolved_underlying_type")
        if isinstance(underlying, dict):
            return _base_annotation(
                underlying,
                owner_type=owner_type,
                path=path,
                definitions=definitions,
                imports=imports,
                named_types=named_types,
                current_domain=current_domain,
            )
        resolved_model = field_type.get("resolved_model")
        if isinstance(resolved_model, dict):
            model_domain = _string(resolved_model, "domain")
            model_name = _string(resolved_model, "name")
            model_version = _integer(resolved_model, "version")
            emitted = f"{_pascalize(model_domain)}{_pascalize(model_name)}V{model_version}"
            return _import_named((emitted, model_domain), imports, current_domain)
        return _pascalize(str(field_type.get("name", "Named")))
    if kind == "object":
        nested_name = _nested_type_name(owner_type, path)
        if nested_name not in definitions:
            specs: list[Any] = []
            for index, field in enumerate(_mappings(field_type.get("fields"))):
                name = _string(field, "name")
                nested_type = field.get("type")
                annotation = "object"
                codec: object = "plain"
                is_opt = field.get("optional") is True
                is_null = field.get("nullable") is True
                optional = is_opt or is_null
                if isinstance(nested_type, dict):
                    annotation = _annotation(
                        nested_type,
                        optional=optional,
                        owner_type=owner_type,
                        path=[*path, name],
                        definitions=definitions,
                        imports=imports,
                        named_types=named_types,
                        current_domain=current_domain,
                    )
                    codec = _plan_wire_codec(
                        nested_type,
                        owner_type=owner_type,
                        path=[*path, name],
                        named_types=named_types,
                        current_domain=current_domain,
                        field=field,
                    )
                specs.append((index, name, annotation, optional, is_opt, is_null, codec))
            definitions[nested_name] = _render_dataclass_definition(nested_name, specs)
        return nested_name
    return "object"


def _import_named(resolved: tuple[str, str], imports: set[str], current_domain: str) -> str:
    emitted, domain = resolved
    if emitted == "":
        return "object"
    local_name = emitted
    if domain != current_domain and not emitted.startswith(_pascalize(domain)):
        local_name = f"{_pascalize(domain)}{emitted}"
    imports.add(
        f"from {package_name(domain)}.{_snake_case(emitted)} import {emitted}"
        f"{f' as {local_name}' if local_name != emitted else ''}"
    )
    return local_name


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


def _encode_wire_expr(expr: str, codec: object) -> str:
    if codec in {"string_int", "decimal", "uuid"}:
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


def _plan_wire_codec(
    field_type: dict[str, Any],
    *,
    owner_type: str,
    path: list[str],
    named_types: dict[str, tuple[str, str]],
    current_domain: str,
    field: dict[str, Any] | None = None,
    using: str | None = None,
) -> object:
    encoding = None
    for ann in _mappings((field or {}).get("annotations")):
        if ann.get("kind") == "wire":
            targets = ann.get("targets")
            if isinstance(targets, dict) and isinstance(targets.get("json"), dict):
                encoding = targets["json"].get("encoding")
    # A mapping's resolved `using` wins over the legacy hint (C24).
    encoding = using if using is not None else encoding
    kind = field_type.get("kind")
    if kind == "primitive" or kind in _PRIMITIVE_KINDS:
        pk = str(field_type.get("type", kind))
        if pk in {"i64", "u64", "i128", "u128"} and encoding != "number":
            return "string_int"
        if encoding == "string" and pk == "int":
            return "string_int"
        if pk == "uuid":
            return "uuid"
        if pk == "timestamp":
            return "datetime"
        if pk in {"date", "time"}:
            return pk
        if pk == "duration":
            return "timedelta"
        if pk == "binary":
            return "bytes"
        return "plain"
    if kind == "decimal":
        return "plain" if encoding == "number" else "decimal"
    if kind == "fixed_binary":
        return "bytes"
    if kind == "array":
        return (
            "array",
            _plan_wire_codec(
                _mapping(field_type, "item"),
                owner_type=owner_type,
                path=[*path, "Item"],
                named_types=named_types,
                current_domain=current_domain,
            ),
        )
    if kind == "map":
        return (
            "map",
            _plan_wire_codec(
                _mapping(field_type, "value"),
                owner_type=owner_type,
                path=[*path, "Value"],
                named_types=named_types,
                current_domain=current_domain,
            ),
        )
    if kind == "enum_ref":
        resolved = named_types.get(_named_key(str(field_type.get("name", "")), field_type.get("version")))
        if resolved is None:
            return "plain"
        emitted, domain = resolved
        local_name = (
            f"{_pascalize(domain)}{emitted}"
            if domain != current_domain and not emitted.startswith(_pascalize(domain))
            else emitted
        )
        return ("enum", local_name)
    if kind == "named":
        underlying = field_type.get("resolved_underlying_type")
        if isinstance(underlying, dict):
            return _plan_wire_codec(
                underlying,
                owner_type=owner_type,
                path=path,
                named_types=named_types,
                current_domain=current_domain,
                field=field,
            )
        resolved_model = field_type.get("resolved_model")
        if isinstance(resolved_model, dict):
            model_domain = _string(resolved_model, "domain")
            model_name = _string(resolved_model, "name")
            model_version = _integer(resolved_model, "version")
            emitted = f"{_pascalize(model_domain)}{_pascalize(model_name)}V{model_version}"
            return ("object", emitted)
        if isinstance(field_type.get("values"), list):
            resolved = named_types.get(_named_key(str(field_type.get("name", "")), field_type.get("version")))
            if resolved is not None:
                emitted, domain = resolved
                local_name = (
                    f"{_pascalize(domain)}{emitted}"
                    if domain != current_domain and not emitted.startswith(_pascalize(domain))
                    else emitted
                )
                return ("enum", local_name)
    if kind == "object":
        return ("object", _nested_type_name(owner_type, path))
    return "plain"


def _field_name(value: str) -> str:
    ident = re.sub(r"[^A-Za-z0-9_]", "_", value)
    if not ident or ident[0].isdigit():
        ident = f"_{ident}"
    return f"{ident}_" if keyword.iskeyword(ident) else ident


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


def _primitive_to_python(kind: str) -> str:
    return {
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
    }.get(kind, "str")


def _nested_type_name(owner_type: str, path: list[str]) -> str:
    return f"{owner_type}{''.join(_pascalize(part) for part in path)}"


def _module_path(domain: str, type_name: str) -> Path:
    return Path(*package_name(domain).split(".")) / f"{_snake_case(type_name)}.py"


def _mapping(mapping: dict[str, object], key: str) -> dict[str, Any]:
    value = mapping.get(key)
    return cast(dict[str, Any], value) if isinstance(value, dict) else {}


def _mappings(value: object) -> list[dict[str, Any]]:
    return [cast(dict[str, Any], item) for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _string(mapping: dict[str, object], key: str) -> str:
    return str(mapping.get(key, ""))


def _integer(mapping: dict[str, object], key: str) -> int:
    value = mapping.get(key)
    if not isinstance(value, int):
        raise TypeError(f"{key} must be an integer")
    return value


def _named_key(name: str, version: object) -> str:
    return f"{name}|{version if isinstance(version, int) else '?'}"


_PRIMITIVE_KINDS = {
    "string",
    "int",
    "float",
    "bool",
    "date",
    "time",
    "timestamp",
    "uuid",
    "duration",
    "binary",
    "json",
    "u8",
    "u16",
    "u32",
    "u64",
    "u128",
    "i8",
    "i16",
    "i32",
    "i64",
    "i128",
}


def _using(plan: PlanDocument, field_name: str) -> str | None:
    """This target's resolved `using` for one field, from the plan sidecar (C24)."""
    return plan_representation(plan).get(field_name, {}).get("using")
